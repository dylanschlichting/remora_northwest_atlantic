#!/usr/bin/env python3
"""Regenerate MAB REMORA grid and forcing inputs."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path


HERE = Path(__file__).resolve().parent
GRID_DIR = Path("/pscratch/sd/d/dylan617/mab_heat_waves/grid")
CFS_INPUTS = Path("/global/cfs/cdirs/m3780/dylan617/remora_mab/inputs")
GRID_FILE = GRID_DIR / "parent_hgrid_2km_SRTM15_bathy_gshhg_mask_v2.nc"


def run(command: list[str], env: dict[str, str] | None = None) -> None:
    print("\n$ " + " ".join(command), flush=True)
    subprocess.run(command, cwd=HERE, env=env, check=True)


def month_range(start: date, end: date):
    year, month = start.year, start.month
    while (year, month) <= (end.year, end.month):
        yield year, month
        if month == 12:
            year += 1
            month = 1
        else:
            month += 1


def preflight() -> None:
    required = [
        "make_grid.py",
        "make_ini.py",
        "create_bry.py",
        "convert_ini_to_clm_nco.sh",
        "make_usgs_roms_river_forcing.py",
        "make_era5_forcing_2012.py",
        "create_nudgecoeff.py",
    ]
    missing = [str(HERE / name) for name in required if not (HERE / name).exists()]
    if missing:
        raise FileNotFoundError("Missing workflow scripts:\n" + "\n".join(missing))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", default="2011-09-01", help="inclusive YYYY-MM-DD")
    parser.add_argument("--end", default="2012-12-31", help="inclusive YYYY-MM-DD")
    parser.add_argument("--grid", action="store_true", help="regenerate the horizontal grid")
    parser.add_argument("--download-glorys", action="store_true", help="download missing GLORYS data")
    parser.add_argument("--initial", action="store_true", help="generate monthly initial conditions")
    parser.add_argument("--boundary", action="store_true", help="generate monthly boundary forcing")
    parser.add_argument("--climatology", action="store_true", help="convert initial conditions to climatology")
    parser.add_argument("--river", action="store_true", help="generate USGS river forcing")
    parser.add_argument("--era5", action="store_true", help="generate monthly ERA5 surface forcing")
    parser.add_argument("--nudging", action="store_true", help="generate climatology nudging coefficients")
    parser.add_argument("--all", action="store_true", help="run every generation stage; does not download GLORYS")
    parser.add_argument("--dry-run", action="store_true", help="print commands without executing")
    args = parser.parse_args()

    start = datetime.strptime(args.start, "%Y-%m-%d").date()
    end = datetime.strptime(args.end, "%Y-%m-%d").date()
    if end < start:
        parser.error("end must not precede start")

    stages = {
        "grid": args.grid or args.all,
        "initial": args.initial or args.all,
        "boundary": args.boundary or args.all,
        "climatology": args.climatology or args.all,
        "river": args.river or args.all,
        "era5": args.era5 or args.all,
        "nudging": args.nudging or args.all,
    }
    if not any(stages.values()) and not args.download_glorys:
        parser.print_help()
        return

    preflight()

    if args.dry_run:
        def dry_run(command: list[str], env: dict[str, str] | None = None) -> None:
            print("DRY-RUN: " + " ".join(command))
        global run
        run = dry_run

    if stages["grid"]:
        run([sys.executable, str(HERE / "make_grid.py")])

    if args.download_glorys:
        for year, month in month_range(start, end):
            env = os.environ.copy()
            env.update(YEAR=str(year), START_MONTH=str(month), END_MONTH=str(month))
            run(["bash", str(HERE / "download_glorys_clm.sh")], env)
            run(["bash", str(HERE / "download_glorys.sh")], env)

    if stages["initial"]:
        run([
            sys.executable, str(HERE / "make_ini.py"),
            "--start", args.start, "--end", args.end,
            "--grid", str(GRID_FILE),
            "--glorys-root", str(CFS_INPUTS),
            "--out", str(CFS_INPUTS / "initial_conditions"),
        ])

    if stages["boundary"]:
        run([
            sys.executable, str(HERE / "create_bry.py"),
            "--start", args.start, "--end", args.end,
            "--grid", str(GRID_FILE),
            "--glorys-root", str(CFS_INPUTS),
            "--out", str(CFS_INPUTS / "bry"),
        ])

    if stages["climatology"]:
        env = os.environ.copy()
        env.update(
            INI_DIR=str(CFS_INPUTS / "initial_conditions"),
            CLM_DIR=str(CFS_INPUTS / "climatology"),
        )
        run(["bash", str(HERE / "convert_ini_to_clm_nco.sh")], env)

    if stages["nudging"]:
        env = os.environ.copy()
        env.update(
            REMORA_GRID_FILE=str(GRID_FILE),
            REMORA_NUDGING_OUTPUT=str(CFS_INPUTS / "nudging" / "nudging_coefficients_MAB.nc"),
        )
        run([sys.executable, str(HERE / "create_nudgecoeff.py")], env)

    if stages["river"]:
        run([
            sys.executable, str(HERE / "make_usgs_roms_river_forcing.py"),
            "--grid", str(GRID_FILE),
            "--timeseries", str(CFS_INPUTS / "river" / f"usgs_east_coast_timeseries_{end.year}.csv"),
            "--stations", str(CFS_INPUTS / "river" / f"usgs_east_coast_gauges_{end.year}.csv"),
            "--out", str(CFS_INPUTS / "river" / f"river_forcing_usgs_{start.year}_{end.year}.nc"),
            "--start", args.start, "--end", args.end,
        ])

    if stages["era5"]:
        for year, month in month_range(start, end):
            run([
                sys.executable, str(HERE / "make_era5_forcing_2012.py"),
                "--year", str(year), "--start-month", str(month), "--end-month", str(month),
                "--era5-dir", str(CFS_INPUTS / "ERA5"),
                "--output-dir", str(CFS_INPUTS / "ERA5"),
                "--grid-file", str(GRID_FILE),
            ])


if __name__ == "__main__":
    main()
