# MAB REMORA input regeneration

The packaged workflow is in `make_inputs/`. The default dates are
2011-09-01 through 2012-12-31.

```bash
cd /global/homes/d/dylan617/repos/icom/marine_heat_waves/make_inputs
python regenerate_mab_inputs.py --all --dry-run
python regenerate_mab_inputs.py --all
```

Run a subset:

```bash
python regenerate_mab_inputs.py --initial --boundary --climatology
python regenerate_mab_inputs.py --river
python regenerate_mab_inputs.py --era5
python regenerate_mab_inputs.py --nudging
```

Preview commands without running them:

```bash
python regenerate_mab_inputs.py --all --dry-run
```

Custom dates:

```bash
python regenerate_mab_inputs.py --start 2011-09-01 --end 2012-12-31 --all
```

Stages:

- `--grid`: regenerate the horizontal ROMS/REMORA grid.
- `--download-glorys`: download missing daily and monthly GLORYS data.
- `--initial`: generate monthly initial conditions.
- `--boundary`: generate daily GLORYS boundary forcing grouped into monthly NetCDF files.
- `--climatology`: convert initial-condition fields to monthly interior climatology.
- `--nudging`: generate climatology nudging coefficients.
- `--river`: generate USGS river forcing over the requested date range.
- `--era5`: generate monthly ERA5 surface forcing.

`--all` enables every generation stage except GLORYS downloads. Use
`--download-glorys` separately when source downloads are required.
