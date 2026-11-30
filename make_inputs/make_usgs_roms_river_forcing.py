#!/usr/bin/env python3
"""Convert daily USGS streamflow and temperature records to a ROMS river file.

The station table supplies gauge coordinates; the time-series CSV supplies
daily discharge (USGS parameter 00060, ft3/s) and water temperature (parameter
00010, degC). Gauges are snapped to the nearest coastal land rho point, subject
to a distance limit. Output variables use the standard ROMS river-forcing
names and dimensions.
"""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd
import xarray as xr
from scipy.ndimage import binary_dilation
from scipy.spatial import cKDTree


DEFAULT_GRID = Path(
    "/pscratch/sd/d/dylan617/mab_heat_waves/grid/"
    "parent_hgrid_2km_SRTM15_bathy_gshhg_mask_v2.nc"
)
DEFAULT_RIVER_DIR = Path(
    "/global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/river"
)
SECONDS_PER_CUBIC_FOOT = 0.028316846592
EARTH_RADIUS_KM = 6371.0

# The Trenton gauge is far upstream from the Delaware estuary. Snapping its
# coordinates directly to the nearest ocean-facing coast point lands it in the
# wrong basin (near the Raritan). Map it to the lower Delaware River near
# Wilmington instead; this is the same estuary cell used for Brandywine Creek.
RIVER_OUTLET_OVERRIDES = {"01463500": (39.68, -75.55)}


def unit_xyz(lat: np.ndarray, lon: np.ndarray) -> np.ndarray:
    """Convert geographic coordinates to 3-D unit-sphere coordinates."""
    lat_r = np.deg2rad(lat)
    lon_r = np.deg2rad(lon)
    return np.column_stack(
        (np.cos(lat_r) * np.cos(lon_r), np.cos(lat_r) * np.sin(lon_r), np.sin(lat_r))
    )


def choose_temp_column(group: pd.DataFrame, columns: list[str]) -> str | None:
    """Choose one temperature series per station, favoring coverage then generic data."""
    available = []
    for column in columns:
        count = pd.to_numeric(group[column], errors="coerce").notna().sum()
        if count:
            # For equal coverage, prefer the site-wide daily mean, then an
            # explicitly published surface/top series, then other mean series.
            lower = column.lower()
            if column == "00010_Mean":
                priority = 3
            elif "published top" in lower or "surface" in lower or "top_mean" in lower:
                priority = 2
            elif "discontinued" in lower:
                priority = 0
            else:
                priority = 1
            available.append((int(count), priority, column))
    return max(available)[2] if available else None


def prepare_station_series(
    timeseries_path: Path,
    station_path: Path,
    dates: pd.DatetimeIndex,
    min_coverage: float,
) -> list[dict]:
    """Read the wide NWIS daily-values CSV and return complete paired station records."""
    header = pd.read_csv(timeseries_path, nrows=0).columns.tolist()
    temp_columns = [
        name for name in header if name.startswith("00010") and name.endswith("_Mean")
    ]
    if "site_no" not in header or "datetime" not in header or "00060_Mean" not in header:
        raise ValueError("USGS time-series CSV must contain site_no, datetime, and 00060_Mean")
    if not temp_columns:
        raise ValueError("USGS time-series CSV contains no daily 00010 water-temperature series")

    data = pd.read_csv(
        timeseries_path,
        usecols=["site_no", "datetime", "00060_Mean", *temp_columns],
        dtype={"site_no": "string"},
        low_memory=False,
    )
    data["site_no"] = data["site_no"].str.strip()
    data["datetime"] = pd.to_datetime(data["datetime"], utc=True).dt.tz_convert(None).dt.normalize()
    for column in ["00060_Mean", *temp_columns]:
        data[column] = pd.to_numeric(data[column], errors="coerce")

    stations = pd.read_csv(station_path, dtype={"site_no": "string"})
    stations["site_no"] = stations["site_no"].str.strip()
    stations = stations.drop_duplicates("site_no").set_index("site_no")
    records: list[dict] = []

    for site_no, group in data.groupby("site_no", sort=False):
        if site_no not in stations.index:
            continue
        # USGS daily values are one row per day; mean duplicates defensively.
        group = group.groupby("datetime", sort=True).mean(numeric_only=True)
        temp_column = choose_temp_column(group, temp_columns)
        if temp_column is None:
            continue
        paired = pd.DataFrame(
            {
                "flow_cfs": group["00060_Mean"],
                "temp_c": group[temp_column],
            }
        ).reindex(dates)
        paired["flow_cms"] = paired["flow_cfs"] * SECONDS_PER_CUBIC_FOOT
        paired.loc[paired["flow_cms"] < 0, "flow_cms"] = 0.0
        coverage = float(paired[["flow_cms", "temp_c"]].notna().all(axis=1).mean())
        if coverage < min_coverage:
            continue
        # Fill short gaps and occasional missing endpoints; every included
        # station has enough observed paired days to support this interpolation.
        paired = paired.interpolate(method="time", limit_direction="both")
        if paired[["flow_cms", "temp_c"]].isna().any().any():
            continue
        site = stations.loc[site_no]
        lat = pd.to_numeric(site.get("dec_lat_va"), errors="coerce")
        lon = pd.to_numeric(site.get("dec_long_va"), errors="coerce")
        if not np.isfinite(lat) or not np.isfinite(lon):
            continue
        records.append(
            {
                "site_no": site_no,
                "name": str(site.get("station_nm", site_no)),
                "lat": float(lat),
                "lon": float(lon),
                "coverage": coverage,
                "temp_column": temp_column,
                "flow": paired["flow_cms"].to_numpy(dtype=np.float64),
                "temp": paired["temp_c"].to_numpy(dtype=np.float64),
            }
        )
    return records


def map_to_coast(record: dict, grid: xr.Dataset, coast_tree: cKDTree, coast_j, coast_i):
    """Snap a station to its nearest coastal land point and choose its wet face."""
    map_lat = record.get("map_lat", record["lat"])
    map_lon = record.get("map_lon", record["lon"])
    distance_chord, k = coast_tree.query(unit_xyz(np.array([map_lat]), np.array([map_lon]))[0])
    distance_km = float(2 * EARTH_RADIUS_KM * np.arcsin(min(1.0, distance_chord / 2)))
    j, i = int(coast_j[k]), int(coast_i[k])
    mask = grid["mask_rho"].values.astype(bool)
    lat = grid["lat_rho"].values
    lon = ((grid["lon_rho"].values + 180.0) % 360.0) - 180.0
    ny, nx = mask.shape

    # The coastal rho point must have a cardinal wet neighbor. Choose the wet
    # neighbor farthest from the inland gauge to point the source toward water.
    wet_neighbors = []
    for dj, di in ((0, -1), (0, 1), (-1, 0), (1, 0)):
        jj, ii = j + dj, i + di
        if 0 <= jj < ny and 0 <= ii < nx and mask[jj, ii]:
            d = unit_xyz(
                np.array([map_lat, lat[jj, ii]]),
                np.array([map_lon, lon[jj, ii]]),
            )
            chord = np.linalg.norm(d[0] - d[1])
            wet_neighbors.append((chord, dj, di))
    if not wet_neighbors:
        return None
    _, dj, di = max(wet_neighbors, key=lambda x: x[0])

    # ROMS stores rho-point indices as Fortran (1-based) indices. river_direction
    # is 0 for xi and 1 for eta; transport sign follows increasing/decreasing index.
    if di:
        direction, sign = 0, int(np.sign(di))
    else:
        direction, sign = 1, int(np.sign(dj))
    if not (0 <= i < nx - 1 and 0 <= j < ny - 1):
        return None
    return {**record, "j": j, "i": i, "direction": direction, "sign": sign, "distance_km": distance_km}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--grid", type=Path, default=DEFAULT_GRID)
    p.add_argument("--timeseries", type=Path, default=DEFAULT_RIVER_DIR / "usgs_east_coast_timeseries_2012.csv")
    p.add_argument("--stations", type=Path, default=DEFAULT_RIVER_DIR / "usgs_east_coast_gauges_2012.csv")
    p.add_argument("--out", type=Path, default=DEFAULT_RIVER_DIR / "river_forcing_usgs_2012.nc")
    p.add_argument("--start", default="2012-01-01")
    p.add_argument("--end", default="2012-12-31")
    p.add_argument("--minimum-coverage", type=float, default=0.90)
    p.add_argument("--minimum-mean-discharge", type=float, default=1.0, help="m3/s")
    p.add_argument("--max-coast-distance-km", type=float, default=55.0)
    p.add_argument("--reference-date", default="2000-01-01 00:00:00")
    a = p.parse_args()
    if not 0 < a.minimum_coverage <= 1:
        p.error("--minimum-coverage must be in (0, 1]")
    if a.max_coast_distance_km <= 0 or a.minimum_mean_discharge < 0:
        p.error("distance must be positive and minimum discharge nonnegative")

    dates = pd.date_range(a.start, a.end, freq="D")
    if len(dates) == 0:
        p.error("start must not be after end")
    records = prepare_station_series(a.timeseries, a.stations, dates, a.minimum_coverage)

    grid = xr.open_dataset(a.grid)
    required = {"lat_rho", "lon_rho", "mask_rho"}
    missing = required.difference(grid.variables)
    if missing:
        p.error(f"grid is missing required variables: {', '.join(sorted(missing))}")
    if "s_rho" not in grid.sizes:
        p.error("grid has no s_rho dimension")
    mask = grid["mask_rho"].values.astype(bool)
    coast = ~mask & binary_dilation(mask, structure=np.array([[0, 1, 0], [1, 1, 1], [0, 1, 0]], dtype=bool))
    coast_j, coast_i = np.where(coast)
    if len(coast_j) == 0:
        p.error("grid contains no coastal land rho points")
    coast_tree = cKDTree(unit_xyz(grid.lat_rho.values[coast_j, coast_i], ((grid.lon_rho.values[coast_j, coast_i] + 180) % 360) - 180))

    mapped = []
    for record in records:
        if record["site_no"] in RIVER_OUTLET_OVERRIDES:
            record = {**record, "map_lat": RIVER_OUTLET_OVERRIDES[record["site_no"]][0],
                      "map_lon": RIVER_OUTLET_OVERRIDES[record["site_no"]][1]}
        candidate = map_to_coast(record, grid, coast_tree, coast_j, coast_i)
        if candidate is None or candidate["distance_km"] > a.max_coast_distance_km:
            continue
        mapped.append(candidate)
    if not mapped:
        p.error("no gauges pass the data-coverage, discharge, and coastal-distance filters")

    # Gauges that map to the same model river cell represent one forcing point.
    # Combine their discharge and calculate daily discharge-weighted temperature.
    by_cell: dict[tuple[int, int], list[dict]] = {}
    for rec in mapped:
        key = (rec["j"], rec["i"])
        by_cell.setdefault(key, []).append(rec)
    combined = []
    for (j, i), gauges in by_cell.items():
        flows = np.stack([r["flow"] for r in gauges])
        temps = np.stack([r["temp"] for r in gauges])
        total_flow = flows.sum(axis=0)
        weighted_temp = np.divide(
            (flows * temps).sum(axis=0),
            total_flow,
            out=temps.mean(axis=0),
            where=total_flow > 0,
        )
        representative = max(gauges, key=lambda r: np.mean(r["flow"]))
        combined.append({
            **representative,
            "j": j,
            "i": i,
            "flow": total_flow,
            "temp": weighted_temp,
            "site_no": ";".join(r["site_no"] for r in gauges),
            "name": " + ".join(r["name"] for r in gauges),
            "coverage": min(r["coverage"] for r in gauges),
            "gauge_count": len(gauges),
        })
    # Apply the discharge cutoff to the combined river at each model cell so
    # smaller gauges on the same river contribute when their total is >= limit.
    mapped = [r for r in combined if np.mean(r["flow"]) >= a.minimum_mean_discharge]
    mapped = sorted(mapped, key=lambda x: x["site_no"])
    if not mapped:
        p.error("no combined river cells pass the minimum mean discharge")

    nr = len(mapped)
    nz = grid.sizes["s_rho"]
    reference = pd.Timestamp(a.reference_date)
    river_time = (dates - reference).total_seconds().to_numpy() / 86400.0
    # Positive transport flows toward increasing rho index; negative toward decreasing.
    transport = np.stack([r["flow"] * r["sign"] for r in mapped], axis=1)
    temp = np.stack([r["temp"] for r in mapped], axis=1)
    ds = xr.Dataset(
        data_vars={
            "river": ("river", np.arange(1, nr + 1, dtype=np.int32)),
            "river_Xposition": ("river", np.array([r["i"] + 1 for r in mapped], dtype=np.int32)),
            "river_Eposition": ("river", np.array([r["j"] + 1 for r in mapped], dtype=np.int32)),
            "river_direction": ("river", np.array([r["direction"] for r in mapped], dtype=np.int32)),
            "river_Vshape": (("s_rho", "river"), np.full((nz, nr), 1.0 / nz, dtype=np.float32)),
            "river_transport": (("river_time", "river"), transport.astype(np.float32)),
            "river_temp": (("river_time", "s_rho", "river"), np.broadcast_to(temp[:, None, :], (len(dates), nz, nr)).astype(np.float32)),
            "river_salt": (("river_time", "s_rho", "river"), np.zeros((len(dates), nz, nr), dtype=np.float32)),
            "river_name": ("river", np.asarray([r["name"] for r in mapped], dtype=str)),
            "usgs_site_no": ("river", np.asarray([r["site_no"] for r in mapped], dtype=str)),
            "river_latitude": ("river", np.array([r["lat"] for r in mapped], dtype=np.float32)),
            "river_longitude": ("river", np.array([r["lon"] for r in mapped], dtype=np.float32)),
            "mapping_target_to_coast_distance": ("river", np.array([r["distance_km"] for r in mapped], dtype=np.float32)),
            "paired_data_coverage": ("river", np.array([r["coverage"] for r in mapped], dtype=np.float32)),
            "gauges_per_river": ("river", np.array([r["gauge_count"] for r in mapped], dtype=np.int32)),
        },
        coords={
            "river_time": ("river_time", river_time),
            "s_rho": grid["sigma_r"].values.astype(np.float32)
            if "sigma_r" in grid
            else np.arange(nz, dtype=np.float32),
        },
        attrs={
            "title": "2012 USGS river discharge and observed temperature forcing for ROMS",
            "source": "USGS daily values, parameter 00060 discharge and parameter 00010 water temperature",
            "discharge_conversion": "00060 in ft3/s multiplied by 0.028316846592 to m3/s; negative values clipped to zero before applying ROMS face sign",
            "temperature_source": "USGS daily mean water temperature (00010), degrees Celsius; best-covered Mean field selected per gauge",
            "location_method": f"Gauge locations snapped to nearest coastal land rho point; Delaware River site 01463500 mapped to the lower Delaware estuary near Wilmington; maximum snap distance {a.max_coast_distance_km:g} km",
            "missing_data_method": "Paired daily discharge and water temperature linearly interpolated over missing dates after station coverage filter",
            "salinity": "Zero PSU (fresh water)",
            "time_reference": f"days since {reference.strftime('%Y-%m-%d %H:%M:%S')}",
        },
    )
    ds["river_time"].attrs = {"long_name": "river runoff time", "units": f"days since {reference.strftime('%Y-%m-%d %H:%M:%S')}", "calendar": "gregorian"}
    ds["river"].attrs = {"long_name": "river runoff identification number", "units": "nondimensional"}
    ds["river_Xposition"].attrs = {"long_name": "river XI-position at RHO-points", "valid_min": 1, "valid_max": grid.sizes["xi_rho"] - 1}
    ds["river_Eposition"].attrs = {"long_name": "river ETA-position at RHO-points", "valid_min": 1, "valid_max": grid.sizes["eta_rho"] - 1}
    ds["river_direction"].attrs = {"long_name": "river runoff direction (0=xi, 1=eta)", "valid_min": 0, "valid_max": 1}
    ds["river_Vshape"].attrs = {"long_name": "river runoff mass transport vertical profile", "units": "nondimensional"}
    ds["river_transport"].attrs = {"long_name": "river runoff vertically integrated mass transport", "units": "m3 s-1", "time": "river_time"}
    ds["river_temp"].attrs = {"long_name": "river runoff potential temperature", "units": "degree_Celsius", "time": "river_time"}
    ds["river_salt"].attrs = {"long_name": "river runoff salinity", "units": "PSU", "time": "river_time"}
    ds["mapping_target_to_coast_distance"].attrs = {"long_name": "distance from station or manually mapped outlet target to selected coastal rho point", "units": "km"}
    ds["paired_data_coverage"].attrs = {"long_name": "fraction of daily discharge and temperature records observed before interpolation", "units": "1"}
    ds.attrs["grid_file"] = str(a.grid)

    a.out.parent.mkdir(parents=True, exist_ok=True)
    ds.to_netcdf(a.out)
    print(f"Wrote {nr} rivers x {len(dates)} days x {nz} vertical levels: {a.out}")
    print(f"Filters: paired coverage >= {a.minimum_coverage:.0%}, combined-cell mean Q >= {a.minimum_mean_discharge:g} m3/s, coastal distance <= {a.max_coast_distance_km:g} km")
    print(f"Combined {sum(r['gauge_count'] for r in mapped)} gauges into {len(mapped)} river cells; mean river temperature range {float(ds.river_temp.mean(('river_time', 's_rho')).min()):.2f} to {float(ds.river_temp.mean(('river_time', 's_rho')).max()):.2f} degC")
    for r in mapped:
        print(f"  {r['site_no']} {r['name']}: {np.mean(r['flow']):.2f} m3/s, mean T={np.mean(r['temp']):.2f} C, coast gap={r['distance_km']:.1f} km")
    grid.close()


if __name__ == "__main__":
    main()
