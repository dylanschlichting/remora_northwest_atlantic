# ============================================================
# GLORYS BOUNDARY FORCING FOR REMORA
# ============================================================

import argparse
import glob
import shutil
from pathlib import Path
from datetime import datetime, timedelta
import re

import dask
import numpy as np
import xarray as xr
from netCDF4 import Dataset as NetCDFDataset

from roms_tools import Grid as ROMSToolsGrid
from roms_tools import BoundaryForcing


# ============================================================
# ARGUMENTS
# ============================================================

parser = argparse.ArgumentParser(
    description="Generate GLORYS boundary forcing for REMORA"
)
parser.add_argument("--start", default="2011-09-01")
parser.add_argument("--end", default="2012-12-31")
parser.add_argument(
    "--grid",
    type=Path,
    default=Path(
        "/pscratch/sd/d/dylan617/mab_heat_waves/grid/"
        "parent_hgrid_2km_SRTM15_bathy_gshhg_mask_v2.nc"
    ),
)
parser.add_argument(
    "--glorys-root",
    type=Path,
    default=Path("/global/cfs/cdirs/m3780/dylan617/remora_mab/inputs"),
)
parser.add_argument(
    "--out",
    type=Path,
    default=Path(
        "/global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/bry"
    ),
)
parser.add_argument(
    "--convert-only",
    action="store_true",
    help="convert existing staging files without rerunning ROMS-Tools",
)
args = parser.parse_args()


# ============================================================
# PATHS AND TIME RANGE
# ============================================================

GRID_FILE = str(args.grid)
OUTPUT_DIR = args.out
STAGING_DIR = OUTPUT_DIR / "roms_tools_staging"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
STAGING_DIR.mkdir(parents=True, exist_ok=True)

START_TIME = datetime.strptime(args.start, "%Y-%m-%d")
END_TIME = datetime.strptime(args.end, "%Y-%m-%d")
if END_TIME < START_TIME:
    parser.error("end must not precede start")


# ============================================================
# REMORA MODEL CLOCK
#
# REMORA default time_ref = 0:
# seconds since 0001-01-01 00:00:00
#
# ROMS-Tools:
# days since 2000-01-01 00:00:00
# ============================================================

DAYS_FROM_YEAR_1_TO_2000 = 730119.0
SECONDS_PER_DAY = 86400.0


# ============================================================
# GLORYS INPUT FILES
# ============================================================

glorys_files = []
for year in range(START_TIME.year, END_TIME.year + 1):
    glorys_dir = args.glorys_root / f"GLORYS_{year}" / "daily"
    for pattern in sorted(glob.glob(str(glorys_dir / "*.nc"))):
        name = Path(pattern).name
        try:
            date_text = name.rsplit("_", 1)[-1].removesuffix(".nc")
            file_date = datetime.strptime(date_text, "%Y-%m-%d")
        except ValueError:
            continue
        if START_TIME <= file_date <= END_TIME:
            glorys_files.append(pattern)

glorys_files = sorted(glorys_files)

if not glorys_files:
    raise FileNotFoundError(
        f"No GLORYS NetCDF files found from {args.start} to {args.end}"
    )

print(f"Found {len(glorys_files)} GLORYS files")
print(f"First file: {Path(glorys_files[0]).name}")
print(f"Last file:  {Path(glorys_files[-1]).name}")

invalid_files = []
for path in glorys_files:
    try:
        with NetCDFDataset(path, "r") as ds:
            required = {"thetao", "so", "uo", "vo", "zos"}
            if not required.issubset(ds.variables):
                invalid_files.append((path, "missing required GLORYS variables"))
    except Exception as exc:
        invalid_files.append((path, str(exc)))

if invalid_files:
    details = "\n".join(
        f"  {Path(path).name}: {reason}"
        for path, reason in invalid_files
    )
    raise RuntimeError(
        "Invalid or unreadable GLORYS files:\n" + details
    )


# ============================================================
# LOAD EXISTING ROMS GRID AND GENERATE FORCING
# ============================================================

if not args.convert_only:
    print("\nLoading ROMS grid...")

    grid = ROMSToolsGrid(filename=GRID_FILE)

    print("Grid loaded")
    print(grid.ds.sizes)

    for old_file in STAGING_DIR.glob("bry_*.nc"):
        old_file.unlink()

    print("\nGenerating GLORYS boundary forcing...")

    with dask.config.set(num_workers=32):

        bf = BoundaryForcing(
            grid=grid,

            start_time=START_TIME,
            end_time=END_TIME,

            boundaries={
                "west": True,
                "south": True,
                "east": True,
                "north": True,
            },

            source={
                "name": "GLORYS",
                "path": glorys_files,
            },

            use_dask=True,
            bypass_validation=False,
            apply_2d_horizontal_fill=True,
        )

        bf.save(
            str(STAGING_DIR / "bry.nc"),
            group=True,
            format="NETCDF3_64BIT_OFFSET",
        )


# ============================================================
# CONVERT ROMS-TOOLS OUTPUT TO REMORA CONVENTIONS
# ============================================================

raw_files = sorted(STAGING_DIR.glob("bry_*.nc"))

if not raw_files:
    raise RuntimeError(
        "ROMS-Tools did not produce any monthly boundary files."
    )

print(f"\nConverting {len(raw_files)} monthly files for REMORA...")


required_variables = [
    f"{variable}_{side}"
    for side in ["west", "south", "east", "north"]
    for variable in [
        "u", "v", "ubar", "vbar",
        "temp", "salt", "zeta"
    ]
]


for raw_file in raw_files:

    print(f"\nProcessing {raw_file.name}")

    # Read numeric ROMS-Tools time values without automatic decoding.
    with xr.open_dataset(
        raw_file,
        decode_times=False,
    ) as ds_in:

        ds = ds_in.load()

    # --------------------------------------------------------
    # Check expected ROMS boundary variables
    # --------------------------------------------------------

    missing = [
        variable
        for variable in required_variables
        if variable not in ds.data_vars
    ]

    if missing:
        raise ValueError(
            f"{raw_file.name} is missing boundary variables: {missing}"
        )

    if "bry_time" not in ds:
        raise ValueError(
            f"{raw_file.name} does not contain bry_time."
        )

    # --------------------------------------------------------
    # Keep bry_time in days on the REMORA 2000-01-01 model clock.
    # --------------------------------------------------------

    bry_time_days = ds["bry_time"].values.astype(np.float64)

    if bry_time_days.size == 1:
        match = re.fullmatch(r"bry_(\d{4})(\d{2})\.nc", raw_file.name)
        if match is None:
            raise ValueError(f"Cannot determine month from {raw_file.name}")

        year = int(match.group(1))
        month = int(match.group(2))
        next_month = datetime(year + (month == 12), 1 if month == 12 else month + 1, 1)
        month_end = next_month - timedelta(days=1)
        second_time = (
            month_end - datetime(2000, 1, 1)
        ).days

        ds = xr.concat([ds, ds], dim="bry_time")
        ds = ds.assign_coords(bry_time=("bry_time", [bry_time_days[0], float(second_time)]))
        bry_time_days = ds["bry_time"].values.astype(np.float64)

    ds["bry_time"].attrs = {
        "axis": "T",
        "standard_name": "time",
        "long_name": "relative time: days since 2000-01-01 00:00:00",
        "units": "days since 2000-01-01 00:00:00",
        "calendar": "proleptic_gregorian",
    }

    if "abs_time" in ds.variables:
        ds = ds.drop_vars("abs_time")

    if bry_time_days.size < 2:
        raise ValueError(
            f"{raw_file.name} does not contain at least two bry_time records"
        )

    if not np.all(np.diff(bry_time_days) > 0):
        raise ValueError(
            f"Non-monotonic bry_time in {raw_file.name}"
        )

    # --------------------------------------------------------
    # Write REMORA-compatible NetCDF3 file
    # --------------------------------------------------------

    output_file = OUTPUT_DIR / raw_file.name
    temporary_file = output_file.with_suffix(".tmp.nc")

    encoding = {
        variable: {"_FillValue": None}
        for variable in ds.data_vars
    }

    encoding["bry_time"] = {
        "dtype": "float64",
        "_FillValue": None,
    }

    ds.to_netcdf(
        temporary_file,
        format="NETCDF3_64BIT",
        unlimited_dims=["bry_time"],
        encoding=encoding,
    )

    temporary_file.replace(output_file)

    print(f"Saved: {output_file}")

    print(
        "Time range:",
        bry_time_days[0],
        "to",
        bry_time_days[-1],
    )

    ds.close()


# =========================================================
# FINAL SUMMARY
# ============================================================

final_files = sorted(OUTPUT_DIR.glob("bry_*.nc"))

print("\n" + "=" * 60)
print("BOUNDARY FORCING GENERATION COMPLETE")
print("=" * 60)

print(f"Number of monthly files: {len(final_files)}")
print(f"Output directory: {OUTPUT_DIR}")

for file in final_files:
    print(file.name)
