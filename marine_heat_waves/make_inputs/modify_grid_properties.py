import numpy as np
import xarray as xr

grid_in = (
    "/pscratch/sd/d/dylan617/mab_heat_waves/"
    "inputs/netcdf3/grid.nc"
)

grid_out = (
    "/pscratch/sd/d/dylan617/mab_heat_waves/"
    "inputs/netcdf3/grid_remora.nc"
)

ds = xr.open_dataset(grid_in).load()

pm = ds["pm"].values
pn = ds["pn"].values

ny, nx = pm.shape

# --------------------------------------------------
# Rho points
# --------------------------------------------------

i_rho = np.arange(nx)[None, :]
j_rho = np.arange(ny)[:, None]

x_rho = (i_rho + 0.5) / pm
y_rho = (j_rho + 0.5) / pn

# --------------------------------------------------
# U points
# --------------------------------------------------

i_u = np.arange(nx - 1)[None, :]
j_u = np.arange(ny)[:, None]

x_u = i_u / pm[:, :-1]
y_u = (j_u + 0.5) / pn[:, :-1]

# --------------------------------------------------
# V points
# --------------------------------------------------

i_v = np.arange(nx)[None, :]
j_v = np.arange(ny - 1)[:, None]

x_v = (i_v + 0.5) / pm[:-1, :]
y_v = j_v / pn[:-1, :]

# --------------------------------------------------
# Psi points
# --------------------------------------------------

i_psi = np.arange(nx - 1)[None, :]
j_psi = np.arange(ny - 1)[:, None]

x_psi = i_psi / pm[:-1, :-1]
y_psi = j_psi / pn[:-1, :-1]

# --------------------------------------------------
# Add coordinate variables
# --------------------------------------------------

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
        raise ValueError(f"{name} contains NaN or infinite values")

    ds[name] = xr.DataArray(
        values.astype(np.float64),
        dims=dims,
        attrs={
            "units": "m",
            "long_name": f"Cartesian {name} coordinate",
        },
    )

# --------------------------------------------------
# Verify dimensions
# --------------------------------------------------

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

for name, expected in expected_shapes.items():
    actual = ds[name].shape
    if actual != expected:
        raise ValueError(
            f"{name}: expected {expected}, got {actual}"
        )

# --------------------------------------------------
# Write NetCDF file
# --------------------------------------------------

ds.to_netcdf(
    grid_out,
    format="NETCDF3_64BIT",
)

ds.close()

print(f"Wrote {grid_out}")

# --------------------------------------------------
# Report coordinate ranges
# --------------------------------------------------

for name in coords:
    values = xr.open_dataset(grid_out)[name].values
    print(
        f"{name:7s} {values.shape} "
        f"min={np.nanmin(values):12.3f} m "
        f"max={np.nanmax(values):12.3f} m"
    )