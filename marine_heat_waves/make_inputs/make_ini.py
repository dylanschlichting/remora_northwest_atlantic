#!/usr/bin/env python3

from pathlib import Path
from datetime import datetime
import subprocess

from roms_tools import Grid, InitialConditions


# ============================================================
# Paths
# ============================================================

path_grid = Path(
    "/global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/grid/grid.nc"
)

glorys_dir = Path(
    "/global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/GLORYS_2012/monthly"
)

output_dir = Path(
    "/global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/initial_conditions"
)

output_dir.mkdir(parents=True, exist_ok=True)


# ============================================================
# Skip if final output already exists
# ============================================================

# Check for existing files and skip if they are complete
for month in range(1, 13):
    year_month = f"2012{month:02d}"
    output_nc = output_dir / f"ini_{year_month}01.nc"

    if output_nc.exists() and output_nc.stat().st_size > 0:
        print(f"Skipping existing file: {output_nc}")
        continue


# ============================================================
# Configuration
# ============================================================

use_dask=True


# ============================================================
# Load grid
# ============================================================

print("Loading ROMS grid...")

grid = Grid(filename=str(path_grid))


# ============================================================
# Generate initial conditions
# ============================================================

for month in range(1, 13):
    year_month = f"2012{month:02d}"
    path_glorys = glorys_dir / f"GLORYS_monthly_{year_month[:4]}_{year_month[4:]}.nc"
    output_nc = output_dir / f"ini_{year_month}01.nc"
    temporary_nc = output_dir / f"ini_{year_month}01_netcdf4.nc"

    # Skip if final output already exists
    if output_nc.exists() and output_nc.stat().st_size > 0:
        print(f"Skipping existing file: {output_nc}")
        continue

    # Check if GLORYS file exists
    if not path_glorys.exists():
        raise FileNotFoundError(path_glorys)

    ini_time = datetime(2012, month, 1, 0, 0, 0)
    print(f"Generating {output_nc.name} from {path_glorys.name}...")

    ini = InitialConditions(
        grid=grid,
        ini_time=ini_time,
        source={
            "name": "GLORYS",
            "path": str(path_glorys),
        },
        use_dask=use_dask,
        bypass_validation=True,
    )

    print("Saving temporary NetCDF output...")

    ini.save(str(temporary_nc))

    # Convert to NetCDF3 64-bit offset (CDF-2)
    print("Converting to NetCDF3 64-bit offset...")

    subprocess.run(
        [
            "ncks",
            "-6",
            "-O",
            str(temporary_nc),
            str(output_nc),
        ],
        check=True,
    )

    # Remove temporary NetCDF4 file
    temporary_nc.unlink(missing_ok=True)
    print(f"Saved: {output_nc}")

print("\nAll initial conditions generated successfully.")
