#!/usr/bin/env python3
"""Create ROMS-Tools tidal forcing from Perlmutter's shared TPXO10.v2a atlas.

TPXO is a harmonic atlas, not a time series for each calendar year. The output
contains constituent fields; ``model_reference_date`` must match the time origin
used by the ROMS run. The default below is suitable only when the run's time
origin is 2011-01-01.

The shared TPXO files and ROMS-Tools usage are documented at:
https://roms-tools.readthedocs.io/en/latest/tides.html
"""

from __future__ import annotations

import argparse
from datetime import datetime
from pathlib import Path

from roms_tools import Grid, TidalForcing

DEFAULT_GRID = Path(
    "/pscratch/sd/d/dylan617/mab_heat_waves/grid/"
    "parent_hgrid_2km_SRTM15_bathy_gshhg_mask_v2.nc"
)
DEFAULT_TPXO_DIR = Path("/anvil/projects/x-ees250129/Datasets/TPXO/TPXO10.v2a")
DEFAULT_OUTPUT = Path(
    "/global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/"
    "tidal_forcing_2011-01-01.nc"
)
TPXO_FILES = {
    "grid": "grid_tpxo10v2a.nc",
    "h": "h_tpxo10.v2a.nc",
    "u": "u_tpxo10.v2a.nc",
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Create a ROMS-Tools tidal-forcing NetCDF using the shared "
            "TPXO10.v2a atlas on Perlmutter."
        )
    )
    parser.add_argument("--grid", type=Path, default=DEFAULT_GRID, help="ROMS-Tools grid NetCDF")
    parser.add_argument(
        "--tpxo-dir",
        type=Path,
        default=DEFAULT_TPXO_DIR,
        help="Directory containing the three TPXO10.v2a NetCDF files",
    )
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="Output forcing NetCDF")
    parser.add_argument(
        "--reference-date",
        default="2011-01-01",
        help="ROMS model-time origin as YYYY-MM-DD (default: 2011-01-01)",
    )
    parser.add_argument(
        "--ntides",
        type=int,
        default=15,
        help="Number of tidal constituents, from 1 to 15 (default: 15)",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Replace the output file if it already exists",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()

    if not args.grid.is_file():
        raise FileNotFoundError(f"ROMS grid file not found: {args.grid}")
    if not 1 <= args.ntides <= 15:
        raise ValueError("--ntides must be between 1 and 15")

    try:
        reference_date = datetime.strptime(args.reference_date, "%Y-%m-%d")
    except ValueError as exc:
        raise ValueError("--reference-date must use YYYY-MM-DD format") from exc

    tpxo_paths = {key: args.tpxo_dir / filename for key, filename in TPXO_FILES.items()}
    missing = [path for path in tpxo_paths.values() if not path.is_file()]
    if missing:
        missing_list = "\n".join(f"  - {path}" for path in missing)
        raise FileNotFoundError(
            "Required TPXO10.v2a files are missing. Check the shared dataset "
            "location or pass --tpxo-dir:\n" + missing_list
        )

    if args.output.exists() and not args.overwrite:
        raise FileExistsError(
            f"Output already exists: {args.output}. Pass --overwrite to replace it."
        )

    args.output.parent.mkdir(parents=True, exist_ok=True)
    print(f"Loading ROMS grid: {args.grid}")
    grid = Grid.from_file(str(args.grid))

    print(f"Using TPXO10.v2a files from: {args.tpxo_dir}")
    tidal_forcing = TidalForcing(
        grid=grid,
        source={"name": "TPXO", "path": {k: str(v) for k, v in tpxo_paths.items()}},
        ntides=args.ntides,
        model_reference_date=reference_date,
        use_dask=True,
    )

    print(f"Writing tidal forcing: {args.output}")
    tidal_forcing.save(str(args.output))
    print("Done. Confirm that --reference-date matches the ROMS time origin.")


if __name__ == "__main__":
    main()
