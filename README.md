# REMORA Northwest Atlantic inputs

This repository contains scripts and configuration for Northwest Atlantic and
MAB REMORA runs.

## MAB input-generation workflow

The MAB grid and forcing workflow is packaged under:

```text
marine_heat_waves/make_inputs/
```

Detailed instructions, data-download steps, compute-node setup, and command
examples are in:

```text
marine_heat_waves/make_inputs/README.md
```

The main launcher is:

```bash
cd marine_heat_waves/make_inputs
python regenerate_mab_inputs.py --all --dry-run
python regenerate_mab_inputs.py --all
```

The workflow generates the MAB grid, GLORYS initial conditions, boundary
forcing, climatology, USGS or GloFAS rivers, ERA5 surface forcing, and
climatology nudging coefficients for a selected date range.
