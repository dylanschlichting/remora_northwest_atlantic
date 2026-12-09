#!/usr/bin/env python3

from pathlib import Path
import geopandas as gpd
import numpy as np
import regionmask
import xarray as xr
from pyproj import Geod
from roms_tools import Grid
from roms_tools.setup.grid import _add_velocity_masks
from roms_tools.setup.mask import _fill_enclosed_basins
from roms_tools.setup.utils import handle_boundaries

# Directories
grid_dir = Path(
    "/pscratch/sd/d/dylan617/mab_heat_waves/grid"
)

input_dir = Path(
    "/pscratch/sd/d/dylan617/mab_heat_waves/inputs/netcdf3"
)

grid_dir.mkdir(parents=True, exist_ok=True)
input_dir.mkdir(parents=True, exist_ok=True)

# Topography
topo = {
    "name": "SRTM15",
    "path": (
        "/pscratch/sd/d/dylan617/mab_heat_waves/"
        "SRTM15_MAB_filled.nc"
    ),
}

# GSHHG coastline
mask_shapefile = (
    "/pscratch/sd/d/dylan617/mab_heat_waves/"
    "GSHHS_shp/f/GSHHS_f_L1.shp"
)

# Output files
grid_out = (
    grid_dir
    / "parent_hgrid_2km_SRTM15_bathy_gshhg_mask_v2.nc"
)

remora_grid_out = input_dir / "grid_remora.nc"


# Remove existing grid files
for path in (grid_out, remora_grid_out):
    if path.exists():
        print(f"Deleting existing file: {path}")
        path.unlink()

# ============================================================
# 1. Generate ROMS-Tools Grid
# ============================================================

print("\n" + "=" * 60)
print("1. GENERATING ROMS-TOOLS GRID")
print("=" * 60)

print("Initializing 2 km parent grid...")

parent = Grid(
    nx=1246,
    ny=800,
    size_x=2500,
    size_y=1600,
    center_lon=-65.5,
    center_lat=39.5,
    rot=50,
    topography_source=topo,
    N=45,
    theta_s=5.0,
    theta_b=1.0,
    hc=100.0,
    verbose=True,
)

print("Grid initialization complete.")
print(f"Grid dimensions: {parent.ds.sizes}")


# ============================================================
# 2. Apply GSHHG Coastline Mask
# ============================================================

print("\n" + "=" * 60)
print("2. APPLYING GSHHG COASTLINE MASK")
print("=" * 60)

print(f"Reading coastline shapefile: {mask_shapefile}")

gdf = gpd.read_file(mask_shapefile)
gdf = gdf.cx[-86:-35, 24:64]

print(f"Retained {len(gdf)} coastline geometries.")

# Preserve original mask
mask_old = parent.ds.mask_rho.copy()

# Convert longitudes from 0-360 to -180-180
lon_rho = ((parent.ds.lon_rho + 180) % 360) - 180

print("Generating land mask from GSHHG polygons...")

land_mask = regionmask.mask_geopandas(
    gdf,
    lon_rho,
    parent.ds.lat_rho,
    wrap_lon=None,
    overlap=False,
)

# ROMS convention: 1 = water, 0 = land
mask = land_mask.isnull().values.astype(np.int32)

print("Applying ROMS-Tools mask postprocessing...")

mask = _fill_enclosed_basins(mask)
mask = handle_boundaries(mask)

# Replace rho-point mask
parent.ds["mask_rho"] = xr.DataArray(
    mask.astype(np.int32),
    dims=("eta_rho", "xi_rho"),
    attrs={
        "long_name": "Mask at rho-points",
        "units": "land/water (0/1)",
    },
)

# Regenerate velocity masks
print("Regenerating velocity-point masks...")

parent.ds = _add_velocity_masks(parent.ds)

# Regenerate coarsened grid variables
print("Regenerating coarsened grid variables...")

parent._coarsen()

# Report mask statistics
water_points = int((parent.ds.mask_rho == 1).sum())
land_points = int((parent.ds.mask_rho == 0).sum())
total_points = water_points + land_points

print("\nMask statistics:")
print(f"  Total points: {total_points:,}")
print(f"  Water points: {water_points:,}")
print(f"  Land points:  {land_points:,}")
print(f"  Water fraction: {water_points / total_points:.3%}")


# ============================================================
# 3. Validate Horizontal Grid Spacing
# ============================================================

print("\n" + "=" * 60)
print("3. VALIDATING HORIZONTAL GRID SPACING")
print("=" * 60)

geod = Geod(ellps="WGS84")


def print_grid_spacing_geodesic(grid, name):
    """Calculate geodesic distances between adjacent rho points."""

    lon = grid.ds["lon_rho"].values
    lat = grid.ds["lat_rho"].values

    # Xi-direction spacing
    _, _, dist_x = geod.inv(
        lon[:, :-1],
        lat[:, :-1],
        lon[:, 1:],
        lat[:, 1:],
    )

    # Eta-direction spacing
    _, _, dist_y = geod.inv(
        lon[:-1, :],
        lat[:-1, :],
        lon[1:, :],
        lat[1:, :],
    )

    dist_x /= 1000.0
    dist_y /= 1000.0

    def stats(dist):
        return {
            "mean": np.nanmean(dist),
            "std": np.nanstd(dist),
            "min": np.nanmin(dist),
            "p05": np.nanpercentile(dist, 5),
            "median": np.nanmedian(dist),
            "p95": np.nanpercentile(dist, 95),
            "max": np.nanmax(dist),
        }

    sx = stats(dist_x)
    sy = stats(dist_y)

    print(f"\n{name} — geodesic spacing (km)")
    print(f"{'Statistic':>10} {'Xi':>12} {'Eta':>12}")

    for key in ["mean", "std", "min", "p05", "median", "p95", "max"]:
        print(
            f"{key:>10} "
            f"{sx[key]:12.4f} "
            f"{sy[key]:12.4f}"
        )


print_grid_spacing_geodesic(parent, "Parent grid")


# ============================================================
# 4. Save ROMS-Tools Grid
# ============================================================

print("\n" + "=" * 60)
print("4. SAVING ROMS-TOOLS GRID")
print("=" * 60)

print(f"Writing grid to: {grid_out}")

parent.ds.to_netcdf(grid_out)

print("ROMS-Tools grid saved successfully.")


# ============================================================
# 5. Generate REMORA Cartesian Coordinates
# ============================================================

print("\n" + "=" * 60)
print("5. GENERATING REMORA COORDINATES")
print("=" * 60)

print(f"Loading grid: {grid_out}")

with xr.open_dataset(grid_out) as source:
    ds = source.load()

pm = ds["pm"].values
pn = ds["pn"].values

ny, nx = pm.shape

print(f"Grid dimensions: ny={ny}, nx={nx}")

# ------------------------------------------------------------
# Rho points
# ------------------------------------------------------------

i_rho = np.arange(nx)[None, :]
j_rho = np.arange(ny)[:, None]

x_rho = (i_rho + 0.5) / pm
y_rho = (j_rho + 0.5) / pn

# ------------------------------------------------------------
# U points
# ------------------------------------------------------------

i_u = np.arange(nx - 1)[None, :]
j_u = np.arange(ny)[:, None]

x_u = i_u / pm[:, :-1]
y_u = (j_u + 0.5) / pn[:, :-1]

# ------------------------------------------------------------
# V points
# ------------------------------------------------------------

i_v = np.arange(nx)[None, :]
j_v = np.arange(ny - 1)[:, None]

x_v = (i_v + 0.5) / pm[:-1, :]
y_v = j_v / pn[:-1, :]

# ------------------------------------------------------------
# Psi points
# ------------------------------------------------------------

i_psi = np.arange(nx - 1)[None, :]
j_psi = np.arange(ny - 1)[:, None]

x_psi = i_psi / pm[:-1, :-1]
y_psi = j_psi / pn[:-1, :-1]


# ============================================================
# 6. Add and Validate Coordinates
# ============================================================

print("Adding Cartesian coordinate variables...")

coords = {
    "x_rho": (("eta_rho", "xi_rho"), x_rho),
    "y_rho": (("eta_rho", "xi_rho"), y_rho),
    "x_u": (("eta_rho", "xi_u"), x_u),
    "y_u": (("eta_rho", "xi_u"), y_u),
    "x_v": (("eta_v", "xi_rho"), x_v),
    "y_v": (("eta_v", "xi_rho"), y_v),
    "x_psi": (("eta_v", "xi_u"), x_psi),
    "y_psi": (("eta_v", "xi_u"), y_psi),
}

for name, (dims, values) in coords.items():

    if not np.all(np.isfinite(values)):
        raise ValueError(
            f"{name} contains NaN or infinite values."
        )

    ds[name] = xr.DataArray(
        values.astype(np.float64),
        dims=dims,
        attrs={
            "units": "m",
            "long_name": f"Cartesian {name} coordinate",
        },
    )

print("All coordinate values are finite.")

# ------------------------------------------------------------
# Verify dimensions
# ------------------------------------------------------------

expected_shapes = {
    "x_rho": (ny, nx),
    "y_rho": (ny, nx),
    "x_u": (ny, nx - 1),
    "y_u": (ny, nx - 1),
    "x_v": (ny - 1, nx),
    "y_v": (ny - 1, nx),
    "x_psi": (ny - 1, nx - 1),
    "y_psi": (ny - 1, nx - 1),
}

print("Validating coordinate dimensions...")

for name, expected in expected_shapes.items():

    actual = ds[name].shape

    if actual != expected:
        raise ValueError(
            f"{name}: expected {expected}, got {actual}"
        )

    print(f"  {name:7s}: {actual} OK")


# ============================================================
# 7. Write REMORA NetCDF3 Grid
# ============================================================

print("\n" + "=" * 60)
print("7. WRITING REMORA NETCDF3 GRID")
print("=" * 60)

print(f"Writing NetCDF3 64-bit offset file: {remora_grid_out}")

ds.to_netcdf(
    remora_grid_out,
    format="NETCDF3_64BIT",
)

print("REMORA grid saved successfully.")

ds.close()


# ============================================================
# 8. Report Coordinate Ranges
# ============================================================

print("\n" + "=" * 60)
print("8. REMORA GRID SUMMARY")
print("=" * 60)

with xr.open_dataset(remora_grid_out) as remora_ds:

    for name in coords:

        values = remora_ds[name].values

        print(
            f"{name:7s} "
            f"shape={str(values.shape):16s} "
            f"min={np.nanmin(values):12.3f} m "
            f"max={np.nanmax(values):12.3f} m"
        )

    print("\nOutput dimensions:")
    for dim, size in remora_ds.sizes.items():
        print(f"  {dim:12s}: {size:,}")

print("\n" + "=" * 60)
print("GRID GENERATION COMPLETE")
print("=" * 60)
print(f"ROMS-Tools grid: {grid_out}")
print(f"REMORA grid:     {remora_grid_out}")
