#!/usr/bin/env python3
"""Create a ROMS-Tools river forcing file, retaining the 100 largest rivers.

Input `--river-source` must be the ROMS-Tools GloFAS mouth-catalogue NetCDF
(the output of its documented GloFAS/LDD preprocessing workflow), not raw GRIB.
The raw GloFAS download from download_glofas.py must first be processed with
the corresponding GloFAS LDD and upstream-area auxiliary data.

The result uses ROMS-Tools' river forcing schema: `river_time`,
`river_volume`, `river_tracer`, `river_index`, and `river_fraction`. Raw GloFAS
GRIB/ZIP files cannot be used directly because they do not identify coastal
river mouths; they must first be converted to the documented station NetCDF.
"""
from __future__ import annotations

import argparse
from datetime import datetime
from pathlib import Path

import numpy as np
import xarray as xr
from roms_tools import Grid, RiverForcing


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--grid", type=Path, required=True)
    p.add_argument("--river-source", type=Path, required=True)
    p.add_argument("--start", required=True, help="inclusive YYYY-MM-DD")
    p.add_argument("--end", required=True, help="inclusive YYYY-MM-DD")
    p.add_argument(
        "--out",
        type=Path,
        default=Path(
            "/global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/river/river_forcing.nc"
        ),
    )
    p.add_argument("--top-n", type=int, default=100)
    a = p.parse_args()
    start = datetime.strptime(a.start, "%Y-%m-%d")
    # ROMS-Tools end_time is an inclusive datetime; use midnight on requested day.
    end = datetime.strptime(a.end, "%Y-%m-%d")
    if end < start or a.top_n < 1:
        p.error("end must not precede start and top-n must be positive")

    # GloFAS yearly archives (such as glofas_v4_dis24_2012.zip) contain gridded
    # discharge. ROMS-Tools needs coastal river-mouth stations, derived using
    # the GloFAS LDD and upstream-area auxiliary fields.
    if a.river_source.suffix.lower() in {".zip", ".grib", ".grb", ".grb2"}:
        p.error(
            f"{a.river_source} is raw GloFAS gridded discharge, not a river "
            "mouth catalogue. First run the ROMS-Tools GloFAS preprocessing "
            "workflow with the LDD and upstream-area auxiliary NetCDFs, then "
            "pass its station NetCDF here (lat_mou, lon_mou, FLOW, ratio_m2s, "
            "riv_name, time). A single annual GRIB cannot locate river mouths "
            "on the coast by itself."
        )
    if not a.river_source.is_file():
        p.error(f"river source does not exist: {a.river_source}")

    # ROMS-Tools renamed its file constructor in v5.4; support both APIs.
    if hasattr(Grid, "from_file"):
        grid = Grid.from_file(str(a.grid))
    elif hasattr(Grid, "_from_file"):
        grid = Grid._from_file(str(a.grid))
    else:
        p.error("installed ROMS-Tools Grid class cannot load a grid from file")
    rf = RiverForcing(
        grid=grid,
        start_time=start,
        end_time=end,
        source={"name": "GLOFAS", "path": str(a.river_source)},
        convert_to_climatology="never",
        domain_edge_buffer=5,
        coast_snap_buffer_km=50,
    )
    ds = rf.ds.copy()
    # ROMS-Tools sorts rivers by source volume; rank directly from the saved
    # discharge series, so the requested subset is explicit and reproducible.
    flux = ds["river_volume"]
    time_dim = "river_time" if "river_time" in flux.dims else flux.dims[0]
    score = flux.mean(time_dim, skipna=True).fillna(0).values
    keep = np.argsort(score)[::-1][: min(a.top_n, score.size)]
    keep = np.sort(keep)  # preserve ROMS-Tools' river id ordering
    ds = ds.isel(nriver=keep)

    # Remap the rho-point river index map so only retained rivers are active and
    # their ids are contiguous 1..N.  Preserve per-cell flow fractions.
    if "river_index" in ds and "nriver" in ds["river_index"].dims:
        raise RuntimeError("Unexpected river_index layout; refusing unsafe remap")
    original = rf.ds["river_index"].values
    mapping = {int(old) + 1: new + 1 for new, old in enumerate(keep)}
    remapped = np.zeros_like(original)
    for old_id, new_id in mapping.items():
        remapped[original == old_id] = new_id
    ds["river_index"].values[:] = remapped
    # Keep the file's river coordinate consistent with the remapped map IDs.
    ds = ds.assign_coords(nriver=np.arange(1, len(keep) + 1, dtype=np.int32))
    if "river_fraction" in ds:
        ds["river_fraction"].values[:] *= (remapped != 0)

    # Expose temperature and salinity as named fields as well as entries in
    # river_tracer. Keep ROMS-Tools' recommended river temperature, but use
    # zero salinity for freshwater discharge.
    tracer_names = [str(value) for value in ds["tracer_name"].values]
    if "temp" not in tracer_names or "salt" not in tracer_names:
        raise RuntimeError("ROMS-Tools river_tracer must contain temp and salt")
    temp_i = tracer_names.index("temp")
    salt_i = tracer_names.index("salt")
    ds["river_tracer"].loc[
        {"ntracers": ds["ntracers"].values[salt_i]}
    ] = 0.0
    ds["river_temp"] = ds["river_tracer"].isel(ntracers=temp_i, drop=True)
    ds["river_salt"] = ds["river_tracer"].isel(ntracers=salt_i, drop=True)
    ds["river_salt"].attrs["long_name"] = "river salinity"
    ds["river_salt"].attrs["units"] = "PSU"
    ds["river_salt"].attrs["comment"] = "Set to 0 PSU for freshwater river discharge."

    ds.attrs["river_selection"] = f"Top {len(keep)} in-domain rivers by mean GloFAS discharge"
    ds.attrs["river_selection_period"] = f"{a.start} through {a.end}"
    a.out.parent.mkdir(parents=True, exist_ok=True)
    ds.to_netcdf(a.out)
    names = ds["river_name"].values if "river_name" in ds else [str(i + 1) for i in range(len(keep))]
    print(f"Wrote {len(keep)} rivers to {a.out}")
    print("Largest retained rivers:")
    for j in np.argsort(score[keep])[::-1][:10]:
        print(f"  {names[j]}: {score[keep[j]]:.2f} m3/s")


if __name__ == "__main__":
    main()
