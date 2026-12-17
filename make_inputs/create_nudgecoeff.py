import numpy as np
import xarray as xr
from pathlib import Path


GRID_FILE = (
    "/pscratch/sd/d/dylan617/mab_heat_waves/grid/parent_hgrid_2km_SRTM15_bathy_gshhg_mask_v2.nc"
)

OUTFILE = (
    "/global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/nudging/nudging_coefficients_MAB.nc"
)

NLEVELS = 45

SPONGE_WIDTH = 10

TAU_MIN = 1.0       # Days, boundary grid cell
TAU_MAX = 10.0      # Days, tenth grid cell inward from the boundary

# ============================================================
# Open grid
# ============================================================

grid = xr.open_dataset(GRID_FILE)

mask_rho = grid["mask_rho"].values.astype(bool)

ny, nx = mask_rho.shape

mask_u = (
    grid["mask_u"].values.astype(bool)
    if "mask_u" in grid
    else mask_rho[:, :-1] & mask_rho[:, 1:]
)

mask_v = (
    grid["mask_v"].values.astype(bool)
    if "mask_v" in grid
    else mask_rho[:-1, :] & mask_rho[1:, :]
)

print("Grid dimensions:")
print(f"  rho: {mask_rho.shape}")
print(f"  u:   {mask_u.shape}")
print(f"  v:   {mask_v.shape}")
print(f"  Vertical levels: {NLEVELS}")

# ============================================================
# Generate tapered relaxation coefficients
# ============================================================

# Exponentially increasing relaxation timescale
# from 1 day at the boundary
# to 10 days at the tenth grid cell inward from the boundary.

tau = TAU_MIN * (
    TAU_MAX / TAU_MIN
) ** (
    np.arange(SPONGE_WIDTH) / (SPONGE_WIDTH - 1)
)

coefficients = 1.0 / tau

print("\nSponge relaxation profile:")

for d, (t, c) in enumerate(zip(tau, coefficients), start=1):
    print(
        f"  Grid point {d:2d}: "
        f"tau = {t:6.3f} days, "
        f"coefficient = {c:7.5f} day-1"
    )

# ============================================================
# Function to construct sponge on any C-grid
# ============================================================

def create_sponge(mask, width, coefficients):

    ny, nx = mask.shape

    sponge_coeff = np.zeros(
        (ny, nx),
        dtype=np.float32
    )

    # South and north boundaries
    for d in range(width):

        c = coefficients[d]

        sponge_coeff[d, :] = np.maximum(
            sponge_coeff[d, :], c
        )

        sponge_coeff[-(d + 1), :] = np.maximum(
            sponge_coeff[-(d + 1), :], c
        )

    # West and east boundaries
    for d in range(width):

        c = coefficients[d]

        sponge_coeff[:, d] = np.maximum(
            sponge_coeff[:, d], c
        )

        sponge_coeff[:, -(d + 1)] = np.maximum(
            sponge_coeff[:, -(d + 1)], c
        )

    # Zero coefficients over land
    sponge_coeff[~mask] = 0.0

    return sponge_coeff


# ============================================================
# Create rho, u, and v coefficients
# ============================================================

coeff_rho = create_sponge(
    mask_rho,
    SPONGE_WIDTH,
    coefficients
)

coeff_u = create_sponge(
    mask_u,
    SPONGE_WIDTH,
    coefficients
)

coeff_v = create_sponge(
    mask_v,
    SPONGE_WIDTH,
    coefficients
)

# ============================================================
# Extend coefficients vertically
# ============================================================

def extend_vertical(coeff_2d):

    return np.broadcast_to(
        coeff_2d[None, :, :],
        (NLEVELS, *coeff_2d.shape)
    ).copy().astype(np.float32)


temp_coeff = extend_vertical(coeff_rho)
salt_coeff = extend_vertical(coeff_rho)
m3_coeff = extend_vertical(coeff_rho)

u_coeff = extend_vertical(coeff_u)
v_coeff = extend_vertical(coeff_v)

# ============================================================
# Create NetCDF dataset
# ============================================================

ds = xr.Dataset(

    data_vars={

        "temp_NudgeCoef": (
            ("s_rho", "eta_rho", "xi_rho"),
            temp_coeff,
        ),

        "salt_NudgeCoef": (
            ("s_rho", "eta_rho", "xi_rho"),
            salt_coeff,
        ),

        "u_NudgeCoef": (
            ("s_rho", "eta_rho", "xi_u"),
            u_coeff,
        ),

        "v_NudgeCoef": (
            ("s_rho", "eta_v", "xi_rho"),
            v_coeff,
        ),

        "M2_NudgeCoef": (
            ("eta_rho", "xi_rho"),
            coeff_rho,
        ),

        "M3_NudgeCoef": (
            ("s_rho", "eta_rho", "xi_rho"),
            m3_coeff,
        ),

    },

    coords={
        "s_rho": np.arange(NLEVELS),
    },

    attrs={
        "description": (
            "Tapered boundary nudging coefficients "
            "for MAB REMORA simulation"
        ),
        "sponge_width": SPONGE_WIDTH,
        "minimum_timescale_days": TAU_MIN,
        "maximum_timescale_days": TAU_MAX,
    }
)

# Variable metadata
for var in ds.data_vars:

    ds[var].attrs["units"] = "day-1"

    ds[var].attrs["long_name"] = (
        f"{var} climatology nudging coefficient"
    )

# ============================================================
# Write NetCDF
# ============================================================

Path(OUTFILE).parent.mkdir(
    parents=True,
    exist_ok=True
)

TEMP_OUTFILE = OUTFILE + ".tmp"
ds.to_netcdf(
    TEMP_OUTFILE,
    format="NETCDF3_64BIT"
)
Path(TEMP_OUTFILE).replace(OUTFILE)

print("\n============================================")
print("Nudging coefficient file created")
print("============================================")

print(OUTFILE)

# ============================================================
# Diagnostics
# ============================================================

print("\nCoefficient dimensions:")

for var in ds.data_vars:
    print(f"  {var}: {ds[var].shape}")

print("\nWet-cell sponge statistics:")

for name, coeff, mask in [
    ("rho", coeff_rho, mask_rho),
    ("u", coeff_u, mask_u),
    ("v", coeff_v, mask_v),
]:

    n_sponge = np.count_nonzero(coeff > 0)

    print(
        f"  {name}: "
        f"{n_sponge:,} nudged points "
        f"out of {mask.sum():,} wet points"
    )

print("\nUnique rho coefficients:")

print(np.unique(coeff_rho))

ds.close()
grid.close()
