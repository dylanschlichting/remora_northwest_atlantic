#!/usr/bin/env python3
"""Convert USGS and WSC streamflow records to a ROMS river file.

USGS flow and temperature come from the NWIS daily-values CSV. WSC flow comes
from the HYDAT daily-mean CSV, and its temperature is sampled from the nearest
valid GLORYS near-surface cell. Gauges are snapped to coastal land rho points,
subject to a distance limit, with manual outlet targets for upstream gauges.
Output variables use the standard ROMS river-forcing names and dimensions.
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
DEFAULT_WSC_TIMESERIES = (
    DEFAULT_RIVER_DIR / "wsc_st_lawrence_discharge_02OA016_20110901_20121231.csv"
)
DEFAULT_GLORYS_DIR = Path(
    "/global/cfs/cdirs/m3780/dylan617/remora_mab/inputs"
)
SECONDS_PER_CUBIC_FOOT = 0.028316846592
EARTH_RADIUS_KM = 6371.0

# These gauges are upstream from the modeled coast. Map them to their river
# outlets inside the model domain instead of snapping the gauge coordinates to
# an unrelated basin or dropping them as too far from the coast.
RIVER_OUTLET_OVERRIDES = {
    "01463500": (39.68, -75.55),  # Trenton gauge -> lower Delaware near Wilmington
    "02OA016": (46.87, -70.936),  # LaSalle gauge -> modeled St. Lawrence inlet
    # Discharge gauges above the Chesapeake shore are placed at their modeled
    # tributary mouths so their flows enter the Bay at representative locations.
    "01578310": (39.56, -76.10),  # Susquehanna at Conowingo -> head of the Bay
    "01646500": (38.03, -76.32),  # Potomac -> Chesapeake mouth
    "02037500": (37.05, -76.37),  # James -> Hampton Roads
    "01668000": (37.59, -76.29),  # Rappahannock -> Chesapeake mouth
    "01594440": (38.30, -76.45),  # Patuxent -> Chesapeake mouth
    "01491000": (38.69, -76.17),  # Choptank -> Chesapeake mouth
    "01487000": (38.20, -75.90),  # Nanticoke -> Chesapeake mouth
    "01673000": (37.35, -76.50),  # Pamunkey -> York River mouth
    "01674500": (37.35, -76.50),  # Mattaponi -> York River mouth
}
CHESAPEAKE_GAUGES = set(RIVER_OUTLET_OVERRIDES) - {"01463500", "02OA016"}
# Dead Run is upstream of the Potomac gauge at Little Falls, so adding both
# records as independent inflows would count that tributary twice.
NESTED_GAUGES_TO_SKIP = {"01646305"}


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
        if site_no in NESTED_GAUGES_TO_SKIP:
            continue
        if site_no not in stations.index:
            continue
        # USGS daily values are one row per day; mean duplicates defensively.
        group = group.groupby("datetime", sort=True).mean(numeric_only=True)
        # Use one consistent near-surface source for the Bay-mouth outlets;
        # some major discharge gauges have no usable daily water-temperature
        # record, and gauge-site water temperatures are not representative of
        # an outlet tens of kilometres downstream.
        temp_column = (
            None
            if site_no in CHESAPEAKE_GAUGES
            else choose_temp_column(group, temp_columns)
        )
        if temp_column is None and site_no not in CHESAPEAKE_GAUGES:
            continue
        paired = pd.DataFrame({"flow_cfs": group["00060_Mean"]}).reindex(dates)
        if temp_column is not None:
            paired["temp_c"] = group[temp_column].reindex(dates)
        paired["flow_cms"] = paired["flow_cfs"] * SECONDS_PER_CUBIC_FOOT
        paired.loc[paired["flow_cms"] < 0, "flow_cms"] = 0.0
        coverage_columns = ["flow_cms"] if site_no in CHESAPEAKE_GAUGES else ["flow_cms", "temp_c"]
        coverage = float(paired[coverage_columns].notna().all(axis=1).mean())
        if coverage < min_coverage:
            continue
        # Fill short gaps and occasional missing endpoints; every included
        # station has enough observed paired days to support this interpolation.
        paired["flow_cms"] = paired["flow_cms"].interpolate(method="time", limit_direction="both")
        if temp_column is not None:
            paired["temp_c"] = paired["temp_c"].interpolate(method="time", limit_direction="both")
        if paired["flow_cms"].isna().any() or (temp_column is not None and paired["temp_c"].isna().any()):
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
                "temp_column": temp_column or "GLORYS thetao at 0.494 m depth",
                "flow": paired["flow_cms"].to_numpy(dtype=np.float64),
                "temp": paired["temp_c"].to_numpy(dtype=np.float64)
                if temp_column is not None
                else None,
            }
        )
    return records


def add_glorys_temperatures(
    records: list[dict],
    glorys_dir: Path,
    dates: pd.DatetimeIndex,
) -> list[dict]:
    """Use daily GLORYS near-surface temperatures for discharge-only gauges."""
    pending = [r for r in records if r["site_no"] in CHESAPEAKE_GAUGES and r["temp"] is None]
    if not pending:
        return records
    first_path = glorys_dir / f"GLORYS_{dates[0].year}" / "daily" / (
        f"GLORYS_daily_{dates[0]:%Y-%m-%d}.nc"
    )
    if not first_path.exists():
        raise FileNotFoundError(f"Missing GLORYS daily temperature file: {first_path}")
    cells = []
    for record in pending:
        target_lat, target_lon = RIVER_OUTLET_OVERRIDES[record["site_no"]]
        j, i, glorys_lat, glorys_lon, distance_km = nearest_glorys_surface_cell(
            first_path, target_lat, target_lon
        )
        cells.append((j, i))
        print(
            f"USGS {record['site_no']} river temperature: nearest GLORYS thetao surface "
            f"cell ({glorys_lat:.4f}, {glorys_lon:.4f}), {distance_km:.1f} km from "
            f"the modeled outlet ({target_lat:.4f}, {target_lon:.4f})"
        )
    jj = xr.DataArray([cell[0] for cell in cells], dims="river_sample")
    ii = xr.DataArray([cell[1] for cell in cells], dims="river_sample")
    values = [[] for _ in pending]
    for day in dates:
        path = glorys_dir / f"GLORYS_{day.year}" / "daily" / (
            f"GLORYS_daily_{day:%Y-%m-%d}.nc"
        )
        if not path.exists():
            raise FileNotFoundError(f"Missing GLORYS daily temperature file: {path}")
        with xr.open_dataset(path) as source:
            day_values = source["thetao"].isel(
                time=0, depth=0, latitude=jj, longitude=ii
            ).load().values
        for i, value in enumerate(day_values):
            values[i].append(float(value) if np.isfinite(value) else np.nan)
    result = {r["site_no"]: r for r in records}
    for record, record_values in zip(pending, values):
        temp = pd.Series(record_values, index=dates)
        coverage = float(temp.notna().mean())
        if coverage < 0.90:
            raise ValueError(
                f"GLORYS temperature coverage {coverage:.1%} is below 90% for "
                f"USGS station {record['site_no']}"
            )
        temp = temp.interpolate(method="time", limit_direction="both")
        if temp.isna().any():
            raise ValueError(f"GLORYS temperature remains missing for USGS {record['site_no']}")
        result[record["site_no"]] = {**record, "temp": temp.to_numpy(dtype=np.float64)}
    return [result[r["site_no"]] for r in records]


def nearest_glorys_surface_cell(
    sample_path: Path,
    target_lat: float,
    target_lon: float,
) -> tuple[int, int, float, float, float]:
    """Find the nearest wet GLORYS surface cell to a target coordinate."""
    with xr.open_dataset(sample_path) as source:
        if "thetao" not in source or not {"latitude", "longitude", "depth", "time"}.issubset(source.sizes):
            raise ValueError(f"GLORYS file has no expected thetao grid: {sample_path}")
        surface = source["thetao"].isel(time=0, depth=0).load().values
        lat = source["latitude"].values
        lon = ((source["longitude"].values + 180.0) % 360.0) - 180.0

    valid_j, valid_i = np.where(np.isfinite(surface))
    if len(valid_j) == 0:
        raise ValueError(f"GLORYS surface temperature contains no wet cells: {sample_path}")
    tree = cKDTree(unit_xyz(lat[valid_j], lon[valid_i]))
    chord, k = tree.query(unit_xyz(np.array([target_lat]), np.array([target_lon]))[0])
    j, i = int(valid_j[k]), int(valid_i[k])
    distance_km = float(2 * EARTH_RADIUS_KM * np.arcsin(min(1.0, chord / 2)))
    return j, i, float(lat[j]), float(lon[i]), distance_km


def prepare_wsc_series(
    timeseries_path: Path,
    glorys_dir: Path,
    dates: pd.DatetimeIndex,
    min_coverage: float,
) -> dict:
    """Read WSC discharge and pair it with daily GLORYS near-surface temperature."""
    data = pd.read_csv(timeseries_path, dtype={"station_number": "string"})
    required = {
        "station_number", "station_name", "date", "discharge_m3_s", "longitude", "latitude"
    }
    missing = required.difference(data.columns)
    if missing:
        raise ValueError(
            f"WSC CSV is missing required columns: {', '.join(sorted(missing))}"
        )
    data["station_number"] = data["station_number"].str.strip()
    station_numbers = data["station_number"].dropna().unique()
    if len(station_numbers) != 1:
        raise ValueError("WSC CSV must contain exactly one station")
    station_names = data["station_name"].dropna().astype(str)
    if station_names.empty:
        raise ValueError("WSC CSV has no station name")
    station_name = station_names.iloc[0]
    data["date"] = pd.to_datetime(data["date"], errors="coerce").dt.normalize()
    data["discharge_m3_s"] = pd.to_numeric(data["discharge_m3_s"], errors="coerce")
    data["longitude"] = pd.to_numeric(data["longitude"], errors="coerce")
    data["latitude"] = pd.to_numeric(data["latitude"], errors="coerce")
    data = data.dropna(subset=["date"]).groupby("date", sort=True).mean(numeric_only=True)

    paired = pd.DataFrame(
        {"flow_cms": data["discharge_m3_s"]}, index=data.index
    ).reindex(dates)
    paired.loc[paired["flow_cms"] < 0, "flow_cms"] = 0.0
    coverage = float(paired["flow_cms"].notna().mean())
    if coverage < min_coverage:
        raise ValueError(
            f"WSC discharge coverage {coverage:.1%} is below the "
            f"minimum {min_coverage:.1%} for {dates[0]:%Y-%m-%d} to {dates[-1]:%Y-%m-%d}"
        )
    paired["flow_cms"] = paired["flow_cms"].interpolate(
        method="time", limit_direction="both"
    )

    station = data.iloc[0]
    site_no = str(station_numbers[0])
    lat = float(station["latitude"])
    lon = float(station["longitude"])
    target_lat, target_lon = RIVER_OUTLET_OVERRIDES.get(site_no, (lat, lon))
    first_path = glorys_dir / f"GLORYS_{dates[0].year}" / "daily" / (
        f"GLORYS_daily_{dates[0]:%Y-%m-%d}.nc"
    )
    if not first_path.exists():
        raise FileNotFoundError(f"Missing GLORYS daily temperature file: {first_path}")
    j, i, glorys_lat, glorys_lon, distance_km = nearest_glorys_surface_cell(
        first_path, target_lat, target_lon
    )
    print(
        f"WSC {site_no} river temperature: nearest GLORYS thetao surface cell "
        f"({glorys_lat:.4f}, {glorys_lon:.4f}), {distance_km:.1f} km from "
        f"the modeled inlet target ({target_lat:.4f}, {target_lon:.4f})"
    )

    temperatures = []
    for day in dates:
        path = glorys_dir / f"GLORYS_{day.year}" / "daily" / (
            f"GLORYS_daily_{day:%Y-%m-%d}.nc"
        )
        if not path.exists():
            raise FileNotFoundError(f"Missing GLORYS daily temperature file: {path}")
        with xr.open_dataset(path) as source:
            value = source["thetao"].isel(
                time=0, depth=0, latitude=j, longitude=i
            ).load().item()
        temperatures.append(float(value) if np.isfinite(value) else np.nan)

    paired["temp_c"] = pd.Series(temperatures, index=dates)
    temp_coverage = float(paired["temp_c"].notna().mean())
    if temp_coverage < min_coverage:
        raise ValueError(
            f"GLORYS near-surface temperature coverage {temp_coverage:.1%} is below "
            f"the minimum {min_coverage:.1%}"
        )
    paired = paired.interpolate(method="time", limit_direction="both")
    if paired[["flow_cms", "temp_c"]].isna().any().any():
        raise ValueError("WSC discharge or GLORYS temperature remains missing after interpolation")

    return {
        "site_no": site_no,
        "name": station_name,
        "lat": lat,
        "lon": lon,
        "coverage": min(coverage, temp_coverage),
        "temp_column": "GLORYS thetao at 0.494 m depth",
        "flow": paired["flow_cms"].to_numpy(dtype=np.float64),
        "temp": paired["temp_c"].to_numpy(dtype=np.float64),
    }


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

    # ROMS stores face indices as Fortran (1-based) indices. A u face at (i,j)
    # lies between rho cells (i-1,j) and (i,j); a v face lies between
    # (i,j-1) and (i,j). Put the source on the face between the dry coastal
    # rho cell and its selected wet neighbor, then sign transport toward water.
    if di:
        direction, sign = 0, int(np.sign(di))
        face_i, face_j = i + (1 if di > 0 else 0), j
    else:
        direction, sign = 1, int(np.sign(dj))
        face_i, face_j = i, j + (1 if dj > 0 else 0)
    if not (0 <= face_i < nx - 1 and 0 <= face_j < ny - 1):
        return None
    if direction == 0:
        wet_i = face_i if sign > 0 else face_i - 1
        land_i = face_i - 1 if sign > 0 else face_i
        if not (mask[j, wet_i] and not mask[j, land_i]):
            return None
    else:
        wet_j = face_j if sign > 0 else face_j - 1
        land_j = face_j - 1 if sign > 0 else face_j
        if not (mask[wet_j, i] and not mask[land_j, i]):
            return None
    return {
        **record,
        "j": face_j,
        "i": face_i,
        "direction": direction,
        "sign": sign,
        "distance_km": distance_km,
    }


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--grid", type=Path, default=DEFAULT_GRID)
    p.add_argument("--timeseries", type=Path, default=DEFAULT_RIVER_DIR / "usgs_east_coast_timeseries_2012.csv")
    p.add_argument("--stations", type=Path, default=DEFAULT_RIVER_DIR / "usgs_east_coast_gauges_2012.csv")
    p.add_argument("--wsc-timeseries", type=Path, default=DEFAULT_WSC_TIMESERIES)
    p.add_argument("--glorys-dir", type=Path, default=DEFAULT_GLORYS_DIR)
    p.add_argument("--out", type=Path, default=DEFAULT_RIVER_DIR / "river_forcing_usgs_2012.nc")
    p.add_argument("--start", default="2011-09-01")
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
    records = add_glorys_temperatures(records, a.glorys_dir, dates)
    records.append(
        prepare_wsc_series(
            a.wsc_timeseries, a.glorys_dir, dates, a.minimum_coverage
        )
    )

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
            "title": f"River discharge and temperature forcing for ROMS ({dates[0]:%Y-%m-%d} to {dates[-1]:%Y-%m-%d})",
            "source": "USGS daily values (parameters 00060 and 00010), WSC HYDAT daily mean discharge, and GLORYS near-surface temperature",
            "discharge_conversion": "USGS 00060 in ft3/s multiplied by 0.028316846592 to m3/s; WSC HYDAT discharge already in m3/s; negative values clipped to zero before applying ROMS face sign",
            "temperature_source": "USGS daily mean water temperature (00010) for ordinary U.S. gauges; GLORYS daily near-surface thetao for the Chesapeake mouth gauges and WSC station 02OA016",
            "location_method": f"Gauge locations snapped to nearest coastal land rho point; selected Chesapeake gauges mapped to Susquehanna, Potomac, James, Rappahannock, Patuxent, Choptank, Nanticoke, and York River mouths; Delaware River site 01463500 mapped to the lower Delaware estuary near Wilmington; WSC station 02OA016 mapped to the modeled St. Lawrence inlet at 46.87 N, 70.936 W; maximum snap distance {a.max_coast_distance_km:g} km",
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
    ds.to_netcdf(
        a.out,
        engine="netcdf4",
        format="NETCDF3_64BIT_DATA",
        encoding={
            "river_name": {"dtype": "S1"},
            "usgs_site_no": {"dtype": "S1"},
        },
    )
    print(f"Wrote {nr} rivers x {len(dates)} days x {nz} vertical levels: {a.out}")
    print(f"Filters: paired coverage >= {a.minimum_coverage:.0%}, combined-cell mean Q >= {a.minimum_mean_discharge:g} m3/s, coastal distance <= {a.max_coast_distance_km:g} km")
    print(f"Combined {sum(r['gauge_count'] for r in mapped)} gauges into {len(mapped)} river cells; mean river temperature range {float(ds.river_temp.mean(('river_time', 's_rho')).min()):.2f} to {float(ds.river_temp.mean(('river_time', 's_rho')).max()):.2f} degC")
    bay_reference_sites = {
        "01578310", "01646500", "01649500", "02037500", "01668000",
        "01594440", "01491000", "01487000", "01673000", "01674500",
        "02042500",
    }
    bay_flow = [
        r["flow"]
        for r in mapped
        if bay_reference_sites.intersection(r["site_no"].split(";"))
    ]
    if bay_flow:
        print(
            "Mapped Chesapeake tributary-gauge sum: "
            f"{np.mean(np.sum(np.stack(bay_flow), axis=0)):.1f} m3/s "
            "(not a complete Bay-wide inflow estimate; ungauged incremental runoff is not included)"
        )
    for r in mapped:
        print(f"  {r['site_no']} {r['name']}: {np.mean(r['flow']):.2f} m3/s, mean T={np.mean(r['temp']):.2f} C, coast gap={r['distance_km']:.1f} km")
    grid.close()


if __name__ == "__main__":
    main()
