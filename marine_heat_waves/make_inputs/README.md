# REMORA input-generation scripts

This directory contains the packaged scripts used to create the MAB REMORA grid
and forcing inputs for the 2011-09-01 through 2012-12-31 period. It is the
canonical workflow location for GitHub; run it from this directory.

The scripts are intended for a Perlmutter CPU compute node. Do not generate
large GLORYS, climatology, boundary, or ERA5 files on a login node.

Run the packaged workflow from `make_inputs`:

```bash
cd /global/homes/d/dylan617/repos/icom/marine_heat_waves/make_inputs
python regenerate_mab_inputs.py --all --dry-run
python regenerate_mab_inputs.py --all
```

`--all` runs grid, initial conditions, boundaries, climatology, rivers, ERA5,
and nudging. It does not download GLORYS automatically; add
`--download-glorys` only when missing source files must be retrieved.

## 1. Allocate a compute node

```bash
cd /global/homes/d/dylan617/repos/icom/marine_heat_waves/make_inputs
salloc -N 1 -C cpu -q interactive -A m3780 -t 04:00:00
```

If the interactive allocation is unavailable, submit or launch commands with:

```bash
srun -n 1 -c 32 --time=04:00:00 --qos=interactive \
  -A m3780 -C cpu bash
```

Activate the environment used by these scripts:

```bash
conda activate /global/u2/d/dylan617/miconda3/envs/xroms_new
export PROJ_LIB=$CONDA_PREFIX/share/proj
which python
python -c 'import roms_tools, pyproj; print(roms_tools.__file__)'
```

The expected Python and ROMS-Tools paths are under
`/global/u2/d/dylan617/miconda3/envs/xroms_new`. Confirm that the environment
provides `ncks`, `ncrcat`, `ncap2`, `ncatted`, `ncks`, `copernicusmarine`, and
Dask. NCO is located in the environment's `bin` directory.

## 2. Source data locations

The scripts use these primary locations:

- Grid: `/pscratch/sd/d/dylan617/mab_heat_waves/grid/`
- GLORYS and ERA5 inputs: `/global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/`
- Generated REMORA initial conditions: `.../inputs/initial_conditions/`
- Generated climatology: `.../inputs/climatology/`
- Generated boundary forcing: `.../inputs/bry/`
- Generated surface forcing: `.../inputs/ERA5/`
- Generated rivers: `.../inputs/river/`

The work directory should normally be `/pscratch` for large intermediate data.
The persistent input directory is under `/global/cfs`.

## 3. Generate or verify the grid first

```bash
python make_grid.py
```

This produces:

- `/pscratch/sd/d/dylan617/mab_heat_waves/grid/parent_hgrid_2km_SRTM15_bathy_gshhg_mask_v2.nc`
- `/pscratch/sd/d/dylan617/mab_heat_waves/inputs/netcdf3/grid_remora.nc`

`modify_grid_properties.py` is retained as a compatibility wrapper and runs
`make_grid.py`. It is not necessary to run both.

Required inputs are:

- `SRTM15_MAB_filled.nc`
- `GSHHS_shp/f/GSHHS_f_L1.shp`

The script deletes and recreates both grid outputs.

## 4. Download GLORYS

GLORYS uses the Copernicus Marine Service client. Accept the required licence,
log in or configure credentials with `copernicusmarine`, and then run:

```bash
YEAR=2011 START_MONTH=9 END_MONTH=12 \
  ./download_glorys.sh

YEAR=2011 START_MONTH=9 END_MONTH=12 \
  ./download_glorys_clm.sh

YEAR=2012 START_MONTH=1 END_MONTH=12 \
  ./download_glorys.sh

YEAR=2012 START_MONTH=1 END_MONTH=12 \
  ./download_glorys_clm.sh
```

Daily files are needed for boundary forcing and monthly files for initial
conditions and climatology:

- Daily: `/global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/GLORYS_YYYY/daily/`
- Monthly: `/global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/GLORYS_YYYY/monthly/`

The download scripts skip existing non-empty files. Verify the expected dates:

```bash
ls GLORYS_2011/daily/GLORYS_daily_2011-09-*.nc | wc -l
ls GLORYS_2012/daily/GLORYS_daily_2012-*.nc | wc -l
```

For 2011, September should contribute 30 daily files, October 31, November 30,
and December 31.

## 5. Download ERA5

ERA5 is already collected in
`/global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/ERA5` for the scripts.
The conversion script expects the ECMWF operational archive layout:

```text
ERA5/
├── e5.oper.an.sfc/YYYYMM/*.nc
├── e5.accumulated_tp_1h/YYYYMM/*.nc
└── e5.oper.fc.sfc.meanflux/YYYYMM/*_msnswrf.ll025sc.*.nc
                                  *_msnlwrf.ll025sc.*.nc
```

For a new retrieval, use the ECMWF/Climate Data Store ERA5 operational
archives or CDS API. Request the MAB subset with approximately 22-67 degrees
north and 89 degrees west to 37 degrees west. The required variables are:

- 10-m eastward and northward wind
- 2-m temperature
- 2-m dew point
- Surface pressure
- One-hour accumulated total precipitation
- Mean net shortwave radiation
- Mean net longwave radiation

Keep monthly files as `YYYYMM` directories and retain the ERA5 variable names
and units used by `make_era5_forcing_2012.py`.

## 6. Generate initial conditions

Run the parameterized initial-condition script for the full period:

```bash
python make_ini.py \
  --start 2011-09-01 \
  --end 2012-12-31 \
  --grid /pscratch/sd/d/dylan617/mab_heat_waves/grid/parent_hgrid_2km_SRTM15_bathy_gshhg_mask_v2.nc \
  --glorys-root /global/cfs/cdirs/m3780/dylan617/remora_mab/inputs \
  --out /global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/initial_conditions
```

This generates one NetCDF3 file per month, for example:
`ini_20110901.nc` through `ini_20121201.nc`.

## 7. Generate climatology

Climatology is produced from the monthly initial-condition files:

```bash
INI_DIR=/global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/initial_conditions \
CLM_DIR=/global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/climatology \
NCO_BIN=$CONDA_PREFIX/bin \
./convert_ini_to_clm_nco.sh
```

This creates `clm_YYYYMM.nc` monthly climatology files by interpolating or
end-point-converting each pair of monthly GLORYS initial conditions.

For 2011-09 through 2012-12, generate the initial-condition files first; the
December 2012 climatology uses December 2012 and the following-year fallback.

## 8. Generate boundary forcing

```bash
python create_bry.py \
  --start 2011-09-01 \
  --end 2012-12-31 \
  --grid /pscratch/sd/d/dylan617/mab_heat_waves/grid/parent_hgrid_2km_SRTM15_bathy_gshhg_mask_v2.nc \
  --glorys-root /global/cfs/cdirs/m3780/dylan617/remora_mab/inputs \
  --out /global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/bry
```

The script selects all GLORYS daily files in the requested range and writes
monthly `bry_YYYYMM.nc` files in REMORA convention. Check the output time
axis and boundary variables:

```bash
ncdump -h /global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/bry/bry_201109.nc
```

## 9. Generate river forcing

### USGS river forcing

Download the USGS station table and daily-values CSV for parameter 00060
(discharge) and parameter 00010 (water temperature), for the east-coast MAB
stations. Store the files at:

```text
/global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/river/
  usgs_east_coast_gauges_2012.csv
  usgs_east_coast_timeseries_2012.csv
```

Names from 2012 may remain when only the script defaults are used, but the
actual CSV should cover 2011-09-01 through 2012-12-31. Generate the river file:

```bash
python make_usgs_roms_river_forcing.py \
  --grid /pscratch/sd/d/dylan617/mab_heat_waves/grid/parent_hgrid_2km_SRTM15_bathy_gshhg_mask_v2.nc \
  --timeseries /global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/river/usgs_east_coast_timeseries_2012.csv \
  --stations /global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/river/usgs_east_coast_gauges_2012.csv \
  --start 2011-09-01 \
  --end 2012-12-31 \
  --out /global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/river/river_forcing_usgs_2011-09-2012.nc
```

The script converts cubic feet per second to m³/s, snaps gauges to coastal
rho-point faces, combines gauges that map to the same cell, and writes observed
river temperature plus zero river salinity.

### GloFAS river forcing

Raw GloFAS download:

```bash
python download_glofas.py --start-year 2011 --end-year 2012
```

This requires EWDS/CDS credentials and acceptance of the CEMS-FLOODS licence.
It creates raw yearly GRIB/ZIP files under
`/global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/river/`.

Raw GloFAS discharge cannot locate coastal river mouths. It must first be
preprocessed with the ROMS-Tools GloFAS workflow using an LDD file and
upstream-area file to create the river-mouth catalogue NetCDF required by
`make_river_forcing.py`. Pass that processed station NetCDF, not a ZIP or GRIB:

```bash
python make_river_forcing.py \
  --grid /pscratch/sd/d/dylan617/mab_heat_waves/grid/parent_hgrid_2km_SRTM15_bathy_gshhg_mask_v2.nc \
  --river-source /global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/river/GLOFAS_mouth_catalogue.nc \
  --start 2011-09-01 \
  --end 2012-12-31 \
  --top-n 100 \
  --out /global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/river/river_forcing.nc
```

## 10. Generate ERA5 surface forcing

For September through December 2011:

```bash
python make_era5_forcing_2012.py \
  --year 2011 \
  --start-month 9 \
  --end-month 12 \
  --era5-dir /global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/ERA5 \
  --output-dir /global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/ERA5 \
  --grid-file /pscratch/sd/d/dylan617/mab_heat_waves/grid/parent_hgrid_2km_SRTM15_bathy_gshhg_mask_v2.nc
```

For all of 2012:

```bash
python make_era5_forcing_2012.py \
  --year 2012 \
  --start-month 1 \
  --end-month 12 \
  --era5-dir /global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/ERA5 \
  --output-dir /global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/ERA5 \
  --grid-file /pscratch/sd/d/dylan617/mab_heat_waves/grid/parent_hgrid_2km_SRTM15_bathy_gshhg_mask_v2.nc
```

This creates `era5_frc_YYYYMM.nc`. Existing non-empty files are skipped.

## 11. Generate climatology nudging coefficients

```bash
export REMORA_GRID_FILE=/pscratch/sd/d/dylan617/mab_heat_waves/grid/parent_hgrid_2km_SRTM15_bathy_gshhg_mask_v2.nc
export REMORA_NUDGING_OUTPUT=/global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/nudging/nudging_coefficients_MAB.nc
mkdir -p "$(dirname "$REMORA_NUDGING_OUTPUT")"
python create_nudgecoeff.py
```

## 12. Verify generated inputs

```bash
find /global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/initial_conditions -name 'ini_*.nc' -printf '%f %s\n' | sort
find /global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/climatology -name 'clm_*.nc' -printf '%f %s\n' | sort
find /global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/bry -name 'bry_*.nc' -printf '%f %s\n' | sort
find /global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/ERA5 -name 'era5_frc_*.nc' -printf '%f %s\n' | sort
```

Useful checks:

```bash
ncdump -h <file.nc>
ncks -m <file.nc> | head -80
ncdump -v ocean_time <file.nc> | tail -20
```

Confirm that all files use NetCDF3 64-bit-offset format where expected and that
monthly names cover the requested period without gaps.

## 13. Notes

- Existing scripts may skip a completed output. Remove or rename a file before
  deliberately rebuilding it.
- Boundary and initial-condition generation require complete GLORYS downloads;
  missing source files cause explicit errors.
- GloFAS is optional when the USGS river file is used; do not pass raw ZIP or
  GRIB discharge directly to `make_river_forcing.py`.
- ERA5 and GLORYS are separate source datasets and may use separate credentials.
- `make_era5_forcing_2012.py` and `make_usgs_roms_river_forcing.py` contain
  2012 in legacy names and descriptions, but their command-line periods are
  year or date parameterized where shown above.

## Plotting utilities

- `plot_hgrid.ipynb`
- `plot_hgrid_parent.ipynb`
- `plot_usgs_rivers.ipynb`
