#!/usr/bin/env python3

import argparse
import calendar
from datetime import datetime
from pathlib import Path

import numpy as np
from netCDF4 import Dataset
from roms_tools import BoundaryForcing, Grid

DAILY_DIR = Path("/global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/GLORYS_2012/daily")
GRID_FILE = Path("/global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/grid/grid.nc")
OUTPUT_DIR = Path("/global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/boundary_conditions")


def validate(path: Path) -> None:
    with Dataset(path) as ds:
        if "bry_time" not in ds.variables:
            raise RuntimeError(f"{path}: missing bry_time")

        time = np.asarray(ds.variables["bry_time"][:], dtype=np.float64)
        if time.size < 2:
            raise RuntimeError(f"{path}: fewer than two bry_time records")
        if not np.all(np.diff(time) > 0):
            raise RuntimeError(f"{path}: bry_time is not strictly increasing")

        bad = []
        for name, var in ds.variables.items():
            if name.startswith("temp_"):
                values = np.asarray(var[:])
                if not np.isfinite(values).all():
                    bad.append(name)
        if bad:
            raise RuntimeError(f"{path}: non-finite temperature variables: {bad}")


def regenerate(month: int) -> None:
    last_day = calendar.monthrange(2012, month)[1]
    start = datetime(2012, month, 1)
    end = datetime(2012, month, last_day)

    source_files = sorted(DAILY_DIR.glob(f"GLORYS_daily_2012-{month:02d}-*.nc"))
    expected = last_day
    if len(source_files) != expected:
        raise RuntimeError(
            f"2012-{month:02d}: found {len(source_files)} daily files; expected {expected}"
        )

    grid = Grid(filename=str(GRID_FILE))
    forcing = BoundaryForcing(
        grid=grid,
        start_time=start,
        end_time=end,
        boundaries={"west": True, "south": True, "east": True, "north": True},
        source={"name": "GLORYS", "path": [str(path) for path in source_files]},
        use_dask=True,
        bypass_validation=False,
        apply_2d_horizontal_fill=True,
    )

    prefix = OUTPUT_DIR / "bry"
    forcing.save(str(prefix), group=True, format="NETCDF3_64BIT")

    candidate = OUTPUT_DIR / f"bry_2012{month:02d}.nc"
    validate(candidate)

    with Dataset(candidate, "a") as ds:
        time_var = ds.variables["bry_time"]
        time_var.units = "days since 2000-01-01 00:00:00"
        time_var.calendar = "proleptic_gregorian"
        time_var.long_name = "relative time: days since 2000-01-01 00:00:00"

    validate(candidate)
    print(f"Validated {candidate}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--month", type=int, choices=range(1, 13))
    args = parser.parse_args()

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    months = [args.month] if args.month else range(1, 13)
    for month in months:
        regenerate(month)


if __name__ == "__main__":
    main()
