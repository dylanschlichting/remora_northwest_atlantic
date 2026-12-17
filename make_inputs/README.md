# MAB REMORA input preparation

This directory contains scripts for creating the Northwest Atlantic / MAB grid
and model inputs. The scripts do not currently form a fully parameterized,
end-to-end workflow: several stages are fixed to specific years and paths.
Follow the stage instructions below and check each script's output before
running REMORA.

## Environment

Run data generation on a Perlmutter compute node, not a login node. Example
interactive CPU allocation:

```bash
salloc -N 1 -C cpu -q interactive -A m3780 -t 04:00:00
```

Activate the environment used by the scripts:

```bash
conda activate /global/u2/d/dylan617/miconda3/envs/xroms_new
export PROJ_LIB=$CONDA_PREFIX/share/proj
which python
python -c 'import roms_tools, pyproj; print(roms_tools.__file__)'
```

The environment should include ROMS-Tools, xarray, Dask, GeoPandas, regionmask,
netCDF4, `dataretrieval`, and NCO tools (`ncks`, `ncrcat`, `ncap2`, `ncatted`).
The GLORYS download scripts use the Copernicus Marine client and configured
credentials.

## Data locations

The scripts currently use these paths:

- Grid and topography: `/pscratch/sd/d/dylan617/mab_heat_waves/`
- REMORA input root: `/global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/`
- GLORYS: `inputs/GLORYS_2011/` and `inputs/GLORYS_2012/`
- ERA5 source data and generated files: `inputs/ERA5/`
- Initial conditions: `inputs/initial_conditions/`
- Climatology: `inputs/climatology/`
- Boundary files: `inputs/bry/`
- River data: `inputs/river/`
- Nudging coefficients: `inputs/nudging/`

Most paths are constants inside the scripts rather than command-line options.
Review those constants before adapting the workflow to another machine or case.

## 1. Generate the grid

Required source files:

- `/pscratch/sd/d/dylan617/mab_heat_waves/SRTM15_MAB_filled.nc`
- `/pscratch/sd/d/dylan617/mab_heat_waves/GSHHS_shp/f/GSHHS_f_L1.shp`

Run:

```bash
python make_grid.py
```

The script creates:

- `grid/parent_hgrid_2km_SRTM15_bathy_gshhg_mask_v2.nc`
- `inputs/netcdf3/grid_remora.nc`

It **deletes and recreates both outputs** when they already exist. Back them up
if they contain changes that must be retained. `modify_grid_properties.py` is a
separate legacy converter: it expects `inputs/netcdf3/grid.nc` and writes
`grid_remora.nc`; it does not call `make_grid.py`.

## 2. Download GLORYS source data

Daily files are downloaded by `download_glorys.sh`. It accepts `YEAR`,
`START_MONTH`, and `END_MONTH` environment variables and writes daily files
under `inputs/GLORYS_YEAR/daily/`. For example:

```bash
YEAR=2011 START_MONTH=9 END_MONTH=12 ./download_glorys.sh
YEAR=2012 START_MONTH=1 END_MONTH=12 ./download_glorys.sh
```

The script skips existing valid daily files and redownloads invalid ones.
The daily product is used by `create_bry.py`.

Monthly files are downloaded by `download_glorys_clm.sh` under
`inputs/GLORYS_2012/monthly/`. **This script is hard-coded to 2012** and does
not honor a `YEAR` environment variable. It skips existing nonempty files.
`make_ini.py` needs monthly 2011 files, so obtain those separately or update the
monthly downloader before running that stage for 2011.

## 3. Generate initial conditions

Run:

```bash
python make_ini.py
```

`make_ini.py` has no command-line options. It is fixed to September–December
2011 and reads monthly files from `inputs/GLORYS_2011/monthly/`. It writes
`ini_20110901.nc` through `ini_20111201.nc` under `inputs/initial_conditions/`,
converts them to NetCDF3 64-bit-offset format, and skips existing nonempty
outputs. Passing date, grid, or output arguments does not change its behavior.
It does **not** create initial conditions for 2012.

## 4. Generate boundary forcing

`create_bry.py` accepts a date range and paths. Example for the full target
period:

```bash
python create_bry.py \
  --start 2011-09-01 \
  --end 2012-12-31 \
  --grid /pscratch/sd/d/dylan617/mab_heat_waves/grid/parent_hgrid_2km_SRTM15_bathy_gshhg_mask_v2.nc \
  --glorys-root /global/cfs/cdirs/m3780/dylan617/remora_mab/inputs \
  --out /global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/bry
```

It selects the daily GLORYS files in the requested period, creates monthly
`bry_YYYYMM.nc` files in REMORA convention, and converts the output to NetCDF3
64-bit-offset format. Check a result with:

```bash
ncdump -h /global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/bry/bry_201109.nc
```

## 5. Generate climatology

Run:

```bash
./convert_ini_to_clm_nco.sh
```

This script has no command-line options and uses hard-coded input, output, and
NCO paths. It processes `ini_2012MM01.nc` files only and writes
`clm_2012MM.nc` files. For each month it uses the next month's initial
condition when present; if that file is absent, it uses the current month's
file for both endpoints. It therefore does not produce a complete climatology
for the full 2011-09 through 2012-12 interval as currently configured.

## 6. Generate ERA5 surface forcing

The ERA5 converters expect source data in this layout:

```text
ERA5/
├── e5.oper.an.sfc/YYYYMM/*.nc
├── e5.accumulated_tp_1h/e5.accumulated_tp_1h.YYYYMM.nc
└── e5.oper.fc.sfc.meanflux/YYYYMM/*_msnswrf.ll025sc.*.nc
                                  *_msnlwrf.ll025sc.*.nc
```

Required fields are 10 m eastward/northward wind, 2 m air temperature and dew
point, surface pressure, 1 h accumulated precipitation, and mean net shortwave
and longwave radiation. The converters subset these global/source files to the
model-grid bounds plus an 8-degree buffer.

- `make_era5_forcing_2011.py` is fixed to September–December 2011 and has no
  command-line options. Existing nonempty outputs are skipped.
- `make_era5_forcing_2012.py` is fixed to all months of 2012. Its only option is
  `--overwrite`, which regenerates existing monthly files.

Run the applicable script from this directory. The 2012 example is:

```bash
python make_era5_forcing_2012.py --overwrite
```

Both scripts write `era5_frc_YYYYMM.nc` files to
`/global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/ERA5/` as NetCDF3
64-bit-offset files. The REMORA input deck currently points to
`inputs/forcing/ERA5/`; either update its paths or configure/copy the generated
files to that directory. The scripts do not accept `--year`, `--start-month`,
`--end-month`, `--era5-dir`, `--output-dir`, or `--grid-file` arguments.

Each output has `Uwind`, `Vwind`, `Tair`, `qair`, `Pair`, `rain`, `swrad`, and
`lwrad`. Wind variables use `wind_time`; the other surface fields use
`ocean_time`. `qair` is relative humidity as a fraction from 0 to 1.

## 7. Generate river data

### U.S. East Coast stations

`download_usgs_rivers.py` downloads USGS daily discharge (parameter 00060) and
water temperature (parameter 00010) for listed U.S. East Coast states, for
2011-09-01 through 2012-12-31. It has no command-line options and writes:

- `inputs/river/usgs_east_coast_gauges_2012.csv`
- `inputs/river/usgs_east_coast_timeseries_2012.csv`

This is a U.S. East Coast dataset, not a source for the St. Lawrence River.
Convert these files to ROMS river forcing with:

```bash
python make_usgs_roms_river_forcing.py \
  --grid /pscratch/sd/d/dylan617/mab_heat_waves/grid/parent_hgrid_2km_SRTM15_bathy_gshhg_mask_v2.nc \
  --timeseries /global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/river/usgs_east_coast_timeseries_2012.csv \
  --stations /global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/river/usgs_east_coast_gauges_2012.csv \
  --start 2011-09-01 \
  --end 2012-12-31 \
  --out /global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/river/river_forcing_usgs_2011_2012.nc
```

The converter filters ordinary USGS stations by paired flow/temperature
coverage, maps gauges to coastal grid cells, combines gauges at the same cell,
converts USGS flow to m³/s, and writes zero salinity. The downloader explicitly
includes the major Chesapeake tributary gauges (Susquehanna, Potomac, James,
Rappahannock, Patuxent, Choptank, Nanticoke, and the Pamunkey and Mattaponi
branches of the York). The converter maps those gauges to their river mouths
in the model grid and uses daily GLORYS near-surface temperature there. The
Dead Run gauge is omitted because its flow is already included in the Potomac
gauge at Little Falls. This set improves the Bay inflow representation but
does not include all ungauged incremental runoff, so its sum is not a complete
Chesapeake Bay inflow estimate.

River transport signs are grid-relative: positive is toward increasing xi for
u-face rivers or increasing eta for v-face rivers. The converter places each
source on the face between a dry coastal rho cell and its adjacent wet cell,
and signs discharge toward that wet cell. Therefore positive and negative
values can both represent freshwater entering the ocean.

The converter also reads the WSC discharge CSV by default
(`--wsc-timeseries`) and pairs that flow with daily GLORYS near-surface
temperature from the nearest valid water cell to the modeled St. Lawrence
inlet. GLORYS daily files are read from `inputs/` by default (`--glorys-dir`).
The LaSalle WSC gauge is upstream of the modeled domain, so its flow is mapped
to the St. Lawrence inlet inside the grid. The output is written in CDF5
(NetCDF3 64-bit data) for PnetCDF compatibility; river names and site numbers
are stored as fixed-width character arrays.

### Canadian St. Lawrence discharge

`download_wsc_rivers.py` downloads daily mean discharge from the Canadian
Water Survey of Canada HYDAT station SAINT-LAURENT (FLEUVE) A LASALLE, station
`02OA016`. Example:

```bash
python download_wsc_rivers.py --start 2011-09-01 --end 2012-12-31
```

It writes a station-specific CSV under `inputs/river/`, with discharge in m³/s.
The river-forcing converter reads this CSV and uses daily GLORYS near-surface
temperature for the St. Lawrence river temperature; the downloader itself
still provides discharge only.

## 8. Generate nudging coefficients

Run:

```bash
python create_nudgecoeff.py
```

The script uses hard-coded grid and output paths, 45 vertical levels, and a
10-cell sponge. It writes
`inputs/nudging/nudging_coefficients_MAB.nc` as NetCDF3 64-bit-offset. It does
not read the `REMORA_GRID_FILE` or `REMORA_NUDGING_OUTPUT` environment
variables.

## 9. Optional tidal forcing

`create_tpxo_tidal_forcing.py` creates constituent-based forcing from the shared
TPXO10.v2a atlas. It accepts `--grid`, `--tpxo-dir`, `--output`,
`--reference-date`, `--ntides`, and `--overwrite`. The reference date must
match the model-time origin in the REMORA inputs. Check the three required
atlas files before running it.

## Orchestrator status

`regenerate_mab_inputs.py` can select workflow stages and print a dry run, but
it is not currently a reliable full-workflow command: it passes unsupported
options to `make_era5_forcing_2012.py`, requests date ranges that
`make_ini.py` ignores, and its climatology and monthly GLORYS stages are fixed
to 2012. Run the individual scripts above and use their actual supported
options until the orchestrator and stage scripts are brought into sync.

## Verify outputs

List generated files and sizes:

```bash
find /global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/initial_conditions -name 'ini_*.nc' -printf '%f %s\n' | sort
find /global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/climatology -name 'clm_*.nc' -printf '%f %s\n' | sort
find /global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/bry -name 'bry_*.nc' -printf '%f %s\n' | sort
find /global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/ERA5 -name 'era5_frc_*.nc' -printf '%f %s\n' | sort
```

Inspect headers and time coordinates with `ncdump -h <file.nc>` and
`ncdump -v ocean_time <file.nc>`. Confirm that monthly files cover the
intended period and that the configured paths in the REMORA inputs file point
to the generated outputs.
