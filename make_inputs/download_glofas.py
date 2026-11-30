#!/usr/bin/env python3
"""Download daily GloFAS v4 discharge for a user-selected region and period.

Requires Copernicus EWDS credentials/licence acceptance and `ecmwf-datastores-client`.
This fetches raw discharge data. ROMS-Tools' GloFAS preprocessing (LDD + upstream
area files) is still needed to turn the raw grid into the river-mouth catalogue
consumed by make_river_forcing.py.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path

import cdsapi


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--start-year", type=int, required=True)
    p.add_argument("--end-year", type=int, required=True)
    p.add_argument("--north", type=float, default=65.0)
    p.add_argument("--west", type=float, default=-100.0)
    p.add_argument("--south", type=float, default=20.0)
    p.add_argument("--east", type=float, default=-40.0)
    p.add_argument(
        "--out",
        type=Path,
        default=Path("/global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/river"),
    )
    a = p.parse_args()
    if a.end_year < a.start_year:
        p.error("end-year must be >= start-year")
    a.out.mkdir(parents=True, exist_ok=True)
    # Force the EWDS service even if CDSAPI_URL or ~/.cdsapirc still points to
    # the old CDS host. The key is taken from CDSAPI_KEY or the configured
    # cdsapi rc file (usually ~/.cdsapirc).
    client = cdsapi.Client(
        url="https://ewds.climate.copernicus.eu/api",
        key=os.environ.get("CDSAPI_KEY"),
    )
    # EWDS current product interface; each year is kept as an individual GRIB.
    # Accept the CEMS-FLOODS licence in your EWDS account before running.
    for year in range(a.start_year, a.end_year + 1):
        target = a.out / f"glofas_v4_dis24_{year}.zip"
        if target.exists() and target.stat().st_size:
            print(f"Exists, skipping {target}")
            continue
        request = {
            "system_version": ["version_4_0"],
            "hydrological_model": ["lisflood"],
            "product_type": ["consolidated"],
            "variable": ["average_river_discharge_in_the_last_24_hours"],
            "timespan": "time_mean",
            "year": [str(year)],
            "month": [f"{m:02d}" for m in range(1, 13)],
            "day": [f"{d:02d}" for d in range(1, 32)],
            "data_format": "grib",
            "download_format": "zip",
            "area": [a.north, a.west, a.south, a.east],
        }
        print(f"Requesting {year} -> {target}")
        client.retrieve("cems-glofas-historical", request).download(str(target))


if __name__ == "__main__":
    main()
