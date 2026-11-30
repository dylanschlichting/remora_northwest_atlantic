
#!/usr/bin/env python3

from pathlib import Path
from datetime import datetime
import subprocess

from roms_tools import Grid, InitialConditions


# ============================================================
# Paths
# ============================================================

path_grid = Path(
    "/pscratch/sd/d/dylan617/mab_heat_waves/grid/"
    "parent_hgrid_2km_SRTM15_bathy_gshhg_mask_v2.nc"
)

path_glorys = Path(
    "/global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/"
    "GLORYS_2012/monthly/GLORYS_monthly_2012_01.nc"
)

output_dir = Path(
    "/global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/netcdf3"
)

output_dir.mkdir(parents=True, exist_ok=True)

output_nc = output_dir / "ini_20120101.nc"
temporary_nc = output_dir / "ini_20120101_netcdf4.nc"


# ============================================================
# Skip if final output already exists
# ============================================================

if output_nc.exists() and output_nc.stat().st_size > 0:
    print(f"Skipping existing file: {output_nc}")
    raise SystemExit(0)


# ============================================================
# Configuration
# ============================================================

ini_time = datetime(2012, 1, 1, 0, 0, 0)
horizontal_chunk_size = 10


# ============================================================
# Load grid
# ============================================================

print("Loading ROMS grid...")

grid = Grid.from_file(str(path_grid))


# ============================================================
# Generate initial conditions
# ============================================================

print("Generating initial conditions from GLORYS...")

ini = InitialConditions(
    grid=grid,
    ini_time=ini_time,
    source={
        "name": "GLORYS",
        "path": str(path_glorys),
    },
    horizontal_chunk_size=horizontal_chunk_size,
    bypass_validation=True,
)

print("Saving temporary NetCDF output...")

ini.save(str(temporary_nc))


# ============================================================
# Convert to NetCDF3 64-bit offset (CDF-2)
# ============================================================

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
temporary_nc.unlink()

print("\nInitial conditions generated successfully.")
print(f"Output: {output_nc}")
print(f"Size: {output_nc.stat().st_size / 1e9:.2f} GB")
