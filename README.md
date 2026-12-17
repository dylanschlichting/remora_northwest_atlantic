# REMORA Northwest Atlantic inputs

This repository contains scripts and configuration for Northwest Atlantic and
MAB REMORA runs.

## MAB input-generation workflow

The MAB grid and forcing workflow is packaged under:

```text
make_inputs/
```

Detailed instructions, data-download steps, compute-node setup, and command
examples are in:

```text
make_inputs/README.md
```

The main launcher is:

```bash
cd make_inputs
python regenerate_mab_inputs.py --all --dry-run
python regenerate_mab_inputs.py --all
```

The workflow generates the MAB grid, GLORYS initial conditions, boundary
forcing, climatology, USGS or GloFAS rivers, ERA5 surface forcing, and
climatology nudging coefficients for a selected date range.

## Current MAB model configuration

The active run deck is [`make_inputs/inputs`](make_inputs/inputs). It configures
the MAB case with a September 1, 2011 model-time reference and zero start time.
The grid has 1,251 by 851 horizontal cells and 45 vertical levels, with the
vertical domain extending to 6,500 m. The deck reads the initial condition and
REMORA grid from the paths listed in that file.

The configured timestep is 20 seconds and `max_step` is 777,600, which gives a
180-day integration. The boundary, climatology, and ERA5 file lists cover
September 2011 through December 2012, so the available forcing spans longer
than the configured run.

Open-boundary conditions use Orlanski radiation/nudging for 3D temperature,
salinity, and velocity; Flather for barotropic velocity; Chapman for sea-level
elevation; and outflow for TKE. Surface forcing uses ERA5 bulk fluxes with
automatic regridding and rotation. River forcing uses the combined USGS and
Water Survey of Canada file at
`/global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/river/river_forcing_usgs_2012.nc`.

The model uses a nonlinear equation of state, GLS vertical mixing, constant
horizontal mixing, quadratic bottom stress, upstream3 tracer advection, and
file-based Coriolis forcing. Climatology nudging is enabled for 3D momentum,
temperature, and salinity; 2D momentum nudging is disabled.
