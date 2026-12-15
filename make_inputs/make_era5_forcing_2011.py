#!/usr/bin/env python3
"""Build monthly 2011 REMORA surface forcing files from local ERA5 extracts.

Forcing remains on the native ERA5 rectilinear latitude/longitude grid.
REMORA (with the lat-lon forcing regridding support from PR #751) performs
bilinear interpolation onto the level-0 model grid at runtime.

Output:
    era5_frc_201109.nc ... era5_frc_201112.nc

Variables:
    Uwind, Vwind, Tair, qair, Pair, rain, swrad, lwrad

Time coordinates:
    wind_time  : Uwind, Vwind
    ocean_time : all bulk-flux fields

Humidity is written as relative humidity in the range 0-1 (fraction), so
remora.qair_is_percent should remain false.
"""

from __future__ import annotations

import calendar
import logging
import re
from datetime import datetime
from pathlib import Path

import numpy as np
import xarray as xr


# ---------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------

ERA5_DIR = Path("/global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/ERA5")
GRID_FILE = Path(
    "/pscratch/sd/d/dylan617/mab_heat_waves/grid/"
    "parent_hgrid_2km_SRTM15_bathy_gshhg_mask_v2.nc"
)
OUTPUT_DIR = ERA5_DIR
YEAR = 2011
START_MONTH = 9
END_MONTH = 12
BUFFER_DEGREES = 8.0

# REMORA time series: days since 2000-01-01 00:00:00.
UNIX_TO_MODEL_SECONDS = 62135596800.0
UNIX_EPOCH = np.datetime64("1970-01-01T00:00:00", "ns")
ERA5_EPOCH = np.datetime64("1900-01-01T00:00:00", "ns")

ANALYSIS_FIELDS = {
    "u10": ("128_165_10u", "VAR_10U"),
    "v10": ("128_166_10v", "VAR_10V"),
    "t2m": ("128_167_2t", "VAR_2T"),
    "d2m": ("128_168_2d", "VAR_2D"),
    "sp": ("128_134_sp", "SP"),
}


# ---------------------------------------------------------------------
# Grid and coordinate handling
# ---------------------------------------------------------------------

def normalize_longitude(ds: xr.Dataset) -> xr.Dataset:
    """Convert longitude to [-180, 180) and sort it."""
    lon = ds["longitude"]
    if float(lon.max()) > 180.0:
        ds = ds.assign_coords(longitude=((lon + 180.0) % 360.0) - 180.0)
    return ds.sortby("longitude")


def grid_source_bounds(
    grid: xr.Dataset,
) -> tuple[float, float, float, float]:
    """Get ERA5 extraction bounds from the ROMS grid, with a buffer."""
    grid_lon = ((grid["lon_rho"] + 180.0) % 360.0) - 180.0
    lat_min = float(grid["lat_rho"].min()) - BUFFER_DEGREES
    lat_max = float(grid["lat_rho"].max()) + BUFFER_DEGREES
    lon_min = float(grid_lon.min()) - BUFFER_DEGREES
    lon_max = float(grid_lon.max()) + BUFFER_DEGREES
    return lat_min, lat_max, lon_min, lon_max


def subset_region(
    ds: xr.Dataset,
    bounds: tuple[float, float, float, float],
) -> xr.Dataset:
    """Subset ERA5 and return increasing latitude/longitude coordinates."""
    lat_min, lat_max, lon_min, lon_max = bounds
    ds = normalize_longitude(ds).sortby("latitude")
    return ds.sel(
        latitude=slice(lat_min, lat_max),
        longitude=slice(lon_min, lon_max),
    )


# ---------------------------------------------------------------------
# ERA5 analysis fields
# ---------------------------------------------------------------------

def analysis_field(
    year_month: str,
    file_token: str,
    variable: str,
    name: str,
    bounds: tuple[float, float, float, float],
) -> xr.DataArray:
    """Read one monthly ERA5 analysis field."""
    matches = sorted(
        (ERA5_DIR / "e5.oper.an.sfc" / year_month).glob(
            f"*{file_token}*.nc"
        )
    )
    if len(matches) != 1:
        raise FileNotFoundError(
            f"Expected one analysis file for {year_month} {file_token}; "
            f"found {matches}"
        )

    with xr.open_dataset(matches[0], chunks={"time": 24}) as ds:
        ds = subset_region(ds, bounds)
        if variable not in ds:
            raise KeyError(f"{variable} is missing from {matches[0]}")
        result = ds[variable].rename(name).load()

    # Fail early if the source units differ from the ERA5 files inspected.
    expected_units = {
        "VAR_10U": ("m s**-1", "m s-1"),
        "VAR_10V": ("m s**-1", "m s-1"),
        "VAR_2T": ("K",),
        "VAR_2D": ("K",),
        "SP": ("Pa",),
    }
    units = str(result.attrs.get("units", "")).strip()
    if variable in expected_units and units not in expected_units[variable]:
        raise ValueError(
            f"{matches[0].name}:{variable} has unexpected units {units!r}"
        )

    return result


# ---------------------------------------------------------------------
# ERA5 forecast mean-flux fields
# ---------------------------------------------------------------------

def forecast_initial_times(ds: xr.Dataset) -> np.ndarray:
    """Decode forecast_initial_time values expressed as hours since an epoch."""
    coord = ds["forecast_initial_time"]
    values = np.asarray(coord.values)

    if np.issubdtype(values.dtype, np.datetime64):
        return values.astype("datetime64[ns]")

    units = str(coord.attrs.get("units", ""))
    match = re.match(
        r"\s*hours?\s+since\s+(\d{4}-\d{2}-\d{2})(?:[ T](\d{2}:\d{2}:\d{2}))?",
        units,
        flags=re.IGNORECASE,
    )
    if match:
        epoch_text = match.group(1) + "T" + (match.group(2) or "00:00:00")
        epoch = np.datetime64(epoch_text, "ns")
    else:
        # ERA5 operational mean-flux files commonly encode this coordinate
        # as integer hours since 1900. Refuse other undocumented encodings.
        if units and "1900-01-01" not in units:
            raise ValueError(
                "Cannot interpret forecast_initial_time units "
                f"{units!r} in {ds.encoding.get('source', 'forecast file')}"
            )
        epoch = ERA5_EPOCH

    return epoch + values.astype("int64").astype("timedelta64[h]")


def forecast_flux(
    year_month: str,
    short_name: str,
    variable: str,
    bounds: tuple[float, float, float, float],
    month_start: np.datetime64,
    month_end: np.datetime64,
) -> xr.DataArray:
    """Read forecast mean flux and map forecast hours to valid times."""
    year = int(year_month[:4])
    month = int(year_month[4:])
    previous_year, previous_month = (
        (year - 1, 12) if month == 1 else (year, month - 1)
    )

    directories = [
        ERA5_DIR / "e5.oper.fc.sfc.meanflux"
        / f"{previous_year:04d}{previous_month:02d}",
        ERA5_DIR / "e5.oper.fc.sfc.meanflux" / year_month,
    ]
    files = sorted(
        path
        for directory in directories
        if directory.exists()
        for path in directory.glob(f"*_{short_name}.ll025sc.*.nc")
    )
    if not files:
        raise FileNotFoundError(
            f"No ERA5 forecast files found for {short_name} {year_month}"
        )

    def crop(ds: xr.Dataset) -> xr.Dataset:
        return subset_region(ds, bounds)[[variable]]

    forecasts = xr.open_mfdataset(
        files,
        combine="by_coords",
        preprocess=crop,
        decode_times=False,
        chunks={"forecast_initial_time": 1, "forecast_hour": 12},
        data_vars="minimal",
        coords="minimal",
        compat="override",
    )

    try:
        da = forecasts[variable].transpose(
            "forecast_initial_time",
            "forecast_hour",
            "latitude",
            "longitude",
        )

        init_times = forecast_initial_times(forecasts)
        lead_coord = forecasts["forecast_hour"]
        lead_units = str(lead_coord.attrs.get("units", "hour")).lower()
        if lead_units not in ("hour", "hours", "h", ""):
            raise ValueError(
                f"Expected forecast_hour in hours, found {lead_units!r}"
            )
        lead_hours = np.asarray(lead_coord.values, dtype=np.int64)

        valid_time = (
            init_times[:, None]
            + lead_hours[None, :].astype("timedelta64[h]")
        ).reshape(-1)

        values = da.data.reshape(
            (-1, da.sizes["latitude"], da.sizes["longitude"])
        )

        keep = (valid_time >= month_start) & (valid_time < month_end)
        valid_time = valid_time[keep]
        values = values[keep]

        order = np.argsort(valid_time)
        valid_time = valid_time[order]
        values = values[order]

        valid_time, unique_indices = np.unique(
            valid_time, return_index=True
        )
        values = values[unique_indices].compute()

        result = xr.DataArray(
            values,
            dims=("time", "latitude", "longitude"),
            coords={
                "time": valid_time,
                "latitude": da["latitude"].values,
                "longitude": da["longitude"].values,
            },
            name=variable,
            attrs=da.attrs,
        )

        expected_time = np.arange(
            month_start,
            month_end,
            np.timedelta64(1, "h"),
            dtype="datetime64[ns]",
        )
        missing = np.setdiff1d(expected_time, result["time"].values)
        if missing.size:
            logging.warning(
                "%s %s: %d missing hourly radiation records; "
                "filling boundary/interior gaps from nearest values",
                year_month,
                short_name,
                missing.size,
            )
            result = result.reindex(time=expected_time)
            result = result.bfill(dim="time").ffill(dim="time")
    finally:
        forecasts.close()

    return result


# ---------------------------------------------------------------------
# Unit conversions
# ---------------------------------------------------------------------

def precipitation_rate(tp: xr.DataArray) -> xr.DataArray:
    """Convert one-hour accumulated ERA5 precipitation to kg m-2 s-1."""
    units = str(tp.attrs.get("units", "")).lower()
    units = units.replace(" ", "").replace("**", "^")

    if units in {"m", "mofwater", "mofwaterequivalent"}:
        result = tp * (1000.0 / 3600.0)
    elif units in {"mm", "mmofwater"}:
        result = tp / 3600.0
    elif units in {
        "kgm^-2", "kgm-2", "kg/m^2", "kgm^-2water",
    }:
        result = tp / 3600.0
    else:
        raise ValueError(
            f"Unrecognized precipitation units {tp.attrs.get('units')!r}. "
            "Inspect the accumulated_tp_1h file before converting."
        )

    result.attrs.update(
        long_name="precipitation rate",
        units="kg m-2 s-1",
    )
    return result


def radiation_flux(da: xr.DataArray) -> xr.DataArray:
    """Return hourly mean or accumulated radiation as W m-2."""
    units = str(da.attrs.get("units", "")).lower()
    units = units.replace(" ", "").replace("**", "^")

    if units in {
        "wm^-2", "wm-2", "w/m^2", "wattm^-2", "wattsm^-2",
    }:
        result = da
    elif units in {
        "jm^-2", "jm-2", "j/m^2", "joulem^-2",
    }:
        result = da / 3600.0
    else:
        raise ValueError(
            f"Unrecognized radiation units {da.attrs.get('units')!r}. "
            "Inspect the meanflux file before converting."
        )

    result.attrs.update(units="W m-2")
    return result


# ---------------------------------------------------------------------
# Relative humidity
# ---------------------------------------------------------------------

def relative_humidity_fraction(
    temperature_k: xr.DataArray,
    dewpoint_k: xr.DataArray,
) -> xr.DataArray:
    """Calculate relative humidity as a fraction (0-1)."""
    temperature_c = temperature_k - 273.15
    dewpoint_c = dewpoint_k - 273.15

    def saturation_vapor_pressure(temp_c: xr.DataArray) -> xr.DataArray:
        return 6.112 * np.exp(
            17.67 * temp_c / (temp_c + 243.5)
        )

    rh = (
        saturation_vapor_pressure(dewpoint_c)
        / saturation_vapor_pressure(temperature_c)
    ).clip(min=0.0, max=1.0)

    rh.name = "qair"
    rh.attrs.update(
        long_name="surface air relative humidity",
        units="1",
    )
    return rh


# ---------------------------------------------------------------------
# REMORA model time
# ---------------------------------------------------------------------

def model_clock(time: np.ndarray) -> np.ndarray:
    """Convert datetime64 values to days since 2000-01-01."""
    time = np.asarray(time).astype("datetime64[ns]")
    reference = np.datetime64("2000-01-01T00:00:00", "ns")
    days = (time - reference) / np.timedelta64(1, "D")
    return days.astype(np.float64)


# ---------------------------------------------------------------------
# Assemble one monthly REMORA forcing file
# ---------------------------------------------------------------------

def make_monthly_forcing(
    year_month: str,
    bounds: tuple[float, float, float, float],
    output_path: Path,
) -> None:
    year = int(year_month[:4])
    month = int(year_month[4:])

    month_start = np.datetime64(datetime(year, month, 1), "ns")
    last_day = calendar.monthrange(year, month)[1]
    month_end = (
        np.datetime64(datetime(year, month, last_day), "ns")
        + np.timedelta64(1, "D")
    )

    expected_time = np.arange(
        month_start,
        month_end,
        np.timedelta64(1, "h"),
        dtype="datetime64[ns]",
    )

    logging.info("Reading ERA5 analysis fields for %s", year_month)
    arrays = {}
    for name, (file_token, variable) in ANALYSIS_FIELDS.items():
        arrays[name] = analysis_field(
            year_month, file_token, variable, name, bounds
        )

    # Hourly accumulated total precipitation.
    precip_file = (
        ERA5_DIR / "e5.accumulated_tp_1h"
        / f"e5.accumulated_tp_1h.{year_month}.nc"
    )
    if not precip_file.exists():
        raise FileNotFoundError(precip_file)

    with xr.open_dataset(precip_file, chunks={"time": 24}) as ds:
        ds = subset_region(ds, bounds)
        if "tp" not in ds:
            raise KeyError(f"'tp' not found in {precip_file}")
        tp = ds["tp"].sel(time=expected_time).load()
    arrays["tp"] = tp

    logging.info("Reading ERA5 radiation fields for %s", year_month)
    swrad = forecast_flux(
        year_month, "msnswrf", "MSNSWRF",
        bounds, month_start, month_end,
    )
    lwrad = forecast_flux(
        year_month, "msnlwrf", "MSNLWRF",
        bounds, month_start, month_end,
    )
    arrays["swrad"] = radiation_flux(swrad).rename("swrad")
    arrays["lwrad"] = radiation_flux(lwrad).rename("lwrad")

    # Confirm that all source fields share exactly the same hourly axes.
    combined = xr.merge(
        list(arrays.values()),
        join="exact",
        compat="override",
    ).sel(time=expected_time)

    if combined.sizes.get("time") != expected_time.size:
        raise ValueError(
            f"{year_month}: expected {expected_time.size} hourly records, "
            f"found {combined.sizes.get('time')}"
        )
    if not np.array_equal(combined["time"].values, expected_time):
        raise ValueError(
            f"{year_month}: time coordinate is incomplete or misaligned"
        )

    # ERA5 units: wind m/s, temperature/dewpoint K, pressure Pa.
    tair = (combined["t2m"] - 273.15).rename("Tair")
    pair = (combined["sp"] / 100.0).rename("Pair")
    qair = relative_humidity_fraction(
        combined["t2m"], combined["d2m"]
    )
    rain = precipitation_rate(combined["tp"]).rename("rain")

    # REMORA uses wind_time for Uwind/Vwind and ocean_time for bulk fields.
    model_time = model_clock(combined["time"].values)
    lat = combined["latitude"].values.astype(np.float64)
    lon = combined["longitude"].values.astype(np.float64)

    coords = {
        "wind_time": xr.DataArray(
            model_time,
            dims=("wind_time",),
            attrs={
                "long_name": "surface wind forcing time",
                "units": "days since 2000-01-01 00:00:00",
                "calendar": "gregorian",
            },
        ),
        "ocean_time": xr.DataArray(
            model_time,
            dims=("ocean_time",),
            attrs={
                "long_name": "surface bulk forcing time",
                "units": "days since 2000-01-01 00:00:00",
                "calendar": "gregorian",
            },
        ),
        "latitude": xr.DataArray(
            lat,
            dims=("latitude",),
            attrs={"long_name": "latitude", "units": "degrees_north"},
        ),
        "longitude": xr.DataArray(
            lon,
            dims=("longitude",),
            attrs={"long_name": "longitude", "units": "degrees_east"},
        ),
    }

    field_specs = {
        "Uwind": (
            combined["u10"], "10 metre eastward wind", "m s-1", "wind_time"
        ),
        "Vwind": (
            combined["v10"], "10 metre northward wind", "m s-1", "wind_time"
        ),
        "Tair": (
            tair, "2 metre air temperature", "degree_C", "ocean_time"
        ),
        "qair": (
            qair, "surface air relative humidity", "1", "ocean_time"
        ),
        "Pair": (
            pair, "surface air pressure", "hPa", "ocean_time"
        ),
        "rain": (
            rain, "precipitation rate", "kg m-2 s-1", "ocean_time"
        ),
        "swrad": (
            combined["swrad"], "net shortwave radiation flux",
            "W m-2", "ocean_time"
        ),
        "lwrad": (
            combined["lwrad"], "net longwave radiation flux",
            "W m-2", "ocean_time"
        ),
    }

    variables = {}
    for name, (field, long_name, units, time_name) in field_specs.items():
        field = field.transpose("time", "latitude", "longitude")
        variables[name] = xr.DataArray(
            field.data,
            dims=(time_name, "latitude", "longitude"),
            coords={
                time_name: coords[time_name],
                "latitude": coords["latitude"],
                "longitude": coords["longitude"],
            },
            attrs={
                "long_name": long_name,
                "units": units,
                "coordinates": "latitude longitude",
            },
        )

    output = xr.Dataset(variables, coords=coords)
    output.attrs.update(
        title=f"ERA5 surface forcing for REMORA, {year_month}",
        source="ECMWF ERA5 analysis and forecast mean-flux fields",
        Conventions="CF-1.8",
        description=(
            "Native ERA5 rectilinear latitude-longitude forcing. "
            "REMORA bilinearly interpolates the fields onto the level-0 "
            "model grid. Uwind and Vwind are eastward and northward "
            "components; REMORA rotates them onto the model-grid axes "
            "when remora.frc_rotate = auto. qair is relative humidity "
            "as a fraction (0-1). lwrad is net longwave radiation."
        ),
    )

    # Check for missing values before writing.
    for name in field_specs:
        if not np.isfinite(output[name].values).all():
            raise ValueError(
                f"{year_month}: {name} contains NaN or infinite values"
            )

    logging.info(
        "Writing %s: %d wind times, %d bulk times, "
        "%d latitudes, %d longitudes",
        output_path.name,
        output.sizes["wind_time"],
        output.sizes["ocean_time"],
        output.sizes["latitude"],
        output.sizes["longitude"],
    )

    partial_path = output_path.with_name(f".{output_path.name}.partial")
    partial_path.unlink(missing_ok=True)

    encoding = {
        name: {"dtype": "float32"} for name in field_specs
    }
    encoding.update({
        "wind_time": {"dtype": "float64"},
        "ocean_time": {"dtype": "float64"},
        "latitude": {"dtype": "float64"},
        "longitude": {"dtype": "float64"},
    })

    try:
        output.to_netcdf(
            partial_path,
            engine="netcdf4",
            format="NETCDF3_64BIT",
            unlimited_dims=["wind_time"],  # NetCDF3 classic permits only one unlimited dimension.
            encoding=encoding,
        )
        partial_path.replace(output_path)
    except Exception:
        partial_path.unlink(missing_ok=True)
        raise
    finally:
        output.close()
        combined.close()

    logging.info(
        "Wrote %s (%.2f GiB)",
        output_path,
        output_path.stat().st_size / 2**30,
    )


# ---------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------

def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    with xr.open_dataset(GRID_FILE) as grid:
        bounds = grid_source_bounds(grid)

    logging.info("ERA5 extraction bounds: %s", bounds)
    logging.info("Output directory: %s", OUTPUT_DIR)

    for month in range(START_MONTH, END_MONTH + 1):
        year_month = f"{YEAR}{month:02d}"
        output_path = OUTPUT_DIR / f"era5_frc_{year_month}.nc"

        if output_path.exists() and output_path.stat().st_size > 0:
            logging.info("Skipping existing output: %s", output_path)
            continue

        make_monthly_forcing(year_month, bounds, output_path)

    logging.info(
        "All %d monthly ERA5 forcing files are ready in %s",
        YEAR,
        OUTPUT_DIR,
    )


if __name__ == "__main__":
    main()
