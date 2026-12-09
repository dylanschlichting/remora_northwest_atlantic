#!/usr/bin/env python3

from calendar import monthrange
from datetime import datetime
from pathlib import Path

import argparse
import numpy as np
from netCDF4 import Dataset
from scipy.interpolate import RegularGridInterpolator

DAILY_DIR = Path("/global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/GLORYS_2012/daily")
GRID_FILE = Path("/global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/grid/grid.nc")
OUTPUT_DIR = Path("/global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/boundary_conditions")
REF_EPOCH = datetime(2000, 1, 1)

with Dataset(GRID_FILE) as grid:
    lon_rho = np.asarray(grid.variables["lon_rho"][:], dtype=np.float64)
    lat_rho = np.asarray(grid.variables["lat_rho"][:], dtype=np.float64)
    lon_u = np.asarray(grid.variables["lon_u"][:], dtype=np.float64)
    lat_u = np.asarray(grid.variables["lat_u"][:], dtype=np.float64)
    lon_v = np.asarray(grid.variables["lon_v"][:], dtype=np.float64)
    lat_v = np.asarray(grid.variables["lat_v"][:], dtype=np.float64)
    h = np.asarray(grid.variables["h"][:], dtype=np.float64)
    cs_r = np.asarray(grid.variables["Cs_r"][:], dtype=np.float64)

ny_rho, nx_rho = lon_rho.shape
ny_u, nx_u = lon_u.shape
ny_v, nx_v = lon_v.shape
nlevels = cs_r.size

SIDES = {
    "west": (np.arange(ny_rho), np.zeros(ny_rho, dtype=int), lon_rho[:, 0], lat_rho[:, 0]),
    "east": (np.arange(ny_rho), np.full(ny_rho, nx_rho - 1), lon_rho[:, -1], lat_rho[:, -1]),
    "south": (np.zeros(nx_rho, dtype=int), np.arange(nx_rho), lon_rho[0, :], lat_rho[0, :]),
    "north": (np.full(nx_rho, ny_rho - 1), np.arange(nx_rho), lon_rho[-1, :], lat_rho[-1, :]),
}


def field(values):
    return np.ma.filled(np.asarray(values, dtype=np.float64), np.nan)


def interp3d(interpolator, lon, lat, depth):
    points = np.column_stack((depth.ravel(), lat.ravel(), lon.ravel()))
    result = interpolator(points)
    return np.asarray(result, dtype=np.float32).reshape(depth.shape)


parser = argparse.ArgumentParser()
parser.add_argument("--month", type=int, choices=range(1, 13))
args = parser.parse_args()
months = [args.month] if args.month else range(1, 13)

for month in months:
    source_files = sorted((DAILY_DIR).glob(f"GLORYS_daily_2012-{month:02d}-*.nc"))
    if not source_files:
        raise RuntimeError(f"Missing GLORYS 2012-{month:02d} daily files")

    ntimes = len(source_files)
    bry_time = np.empty(ntimes, dtype=np.float64)
    side_temp = {side: np.empty((ntimes, nlevels, len(lon)), dtype=np.float32) for side, (_, _, lon, _) in SIDES.items()}
    side_salt = {side: np.empty((ntimes, nlevels, len(lon)), dtype=np.float32) for side, (_, _, lon, _) in SIDES.items()}
    side_zeta = {side: np.empty((ntimes, len(lon)), dtype=np.float32) for side, (_, _, lon, _) in SIDES.items()}

    # U and V use their own C-grid coordinates.
    u_sides = {
        "west": (np.arange(ny_u), np.zeros(ny_u, dtype=int), lon_u[:, 0], lat_u[:, 0]),
        "east": (np.arange(ny_u), np.full(ny_u, nx_u - 1), lon_u[:, -1], lat_u[:, -1]),
        "south": (np.zeros(nx_u, dtype=int), np.arange(nx_u), lon_u[0, :], lat_u[0, :]),
        "north": (np.full(nx_u, ny_u - 1), np.arange(nx_u), lon_u[-1, :], lat_u[-1, :]),
    }
    v_sides = {
        "west": (np.arange(ny_v), np.zeros(ny_v, dtype=int), lon_v[:, 0], lat_v[:, 0]),
        "east": (np.arange(ny_v), np.full(ny_v, nx_v - 1), lon_v[:, -1], lat_v[:, -1]),
        "south": (np.zeros(nx_v, dtype=int), np.arange(nx_v), lon_v[0, :], lat_v[0, :]),
        "north": (np.full(nx_v, ny_v - 1), np.arange(nx_v), lon_v[-1, :], lat_v[-1, :]),
    }

    side_u = {side: np.empty((ntimes, nlevels, len(lon)), dtype=np.float32) for side, (_, _, lon, _) in u_sides.items()}
    side_v = {side: np.empty((ntimes, nlevels, len(lon)), dtype=np.float32) for side, (_, _, lon, _) in v_sides.items()}

    for itime, source_file in enumerate(source_files):
        date = datetime.strptime(source_file.stem[-10:], "%Y-%m-%d")
        bry_time[itime] = (date - REF_EPOCH).days

        with Dataset(source_file) as src:
            source_lon = np.asarray(src.variables["longitude"][:], dtype=np.float64)
            source_lat = np.asarray(src.variables["latitude"][:], dtype=np.float64)
            source_depth = np.asarray(src.variables["depth"][:], dtype=np.float64)

            theta = field(src.variables["thetao"][0])
            salt = field(src.variables["so"][0])
            uvel = field(src.variables["uo"][0])
            vvel = field(src.variables["vo"][0])
            zeta = field(src.variables["zos"][0])

        theta_interp = RegularGridInterpolator((source_depth, source_lat, source_lon), theta,
                                               bounds_error=False, fill_value=np.nan)
        salt_interp = RegularGridInterpolator((source_depth, source_lat, source_lon), salt,
                                              bounds_error=False, fill_value=np.nan)
        u_interp = RegularGridInterpolator((source_depth, source_lat, source_lon), uvel,
                                           bounds_error=False, fill_value=np.nan)
        v_interp = RegularGridInterpolator((source_depth, source_lat, source_lon), vvel,
                                           bounds_error=False, fill_value=np.nan)
        zeta_interp = RegularGridInterpolator((source_lat, source_lon), zeta,
                                              bounds_error=False, fill_value=np.nan)

        for side, (j, i, lon, lat) in SIDES.items():
            h_side = h[j, i]
            zeta_side = zeta_interp((lat, lon))
            depth = -(zeta_side[None, :] + (zeta_side[None, :] + h_side[None, :]) * cs_r[:, None])
            lon3 = np.broadcast_to(lon[None, :], depth.shape)
            lat3 = np.broadcast_to(lat[None, :], depth.shape)

            side_temp[side][itime] = interp3d(theta_interp, lon3, lat3, depth)
            side_salt[side][itime] = interp3d(salt_interp, lon3, lat3, depth)
            side_zeta[side][itime] = zeta_side

        for side, (j, i, lon, lat) in u_sides.items():
            h_side = h[j, i]
            zeta_side = zeta_interp((lat, lon))
            depth = -(zeta_side[None, :] + (zeta_side[None, :] + h_side[None, :]) * cs_r[:, None])
            lon3 = np.broadcast_to(lon[None, :], depth.shape)
            lat3 = np.broadcast_to(lat[None, :], depth.shape)
            side_u[side][itime] = interp3d(u_interp, lon3, lat3, depth)

        for side, (j, i, lon, lat) in v_sides.items():
            h_side = h[j, i]
            zeta_side = zeta_interp((lat, lon))
            depth = -(zeta_side[None, :] + (zeta_side[None, :] + h_side[None, :]) * cs_r[:, None])
            lon3 = np.broadcast_to(lon[None, :], depth.shape)
            lat3 = np.broadcast_to(lat[None, :], depth.shape)
            side_v[side][itime] = interp3d(v_interp, lon3, lat3, depth)

    year_month = f"2012{month:02d}"
    output_file = OUTPUT_DIR / f"bry_{year_month}.nc"
    temporary_file = output_file.with_suffix(".tmp.nc")

    with Dataset(temporary_file, "w", format="NETCDF3_64BIT") as dst:
        dst.createDimension("bry_time", ntimes)
        dst.createDimension("s_rho", nlevels)
        dst.createDimension("eta_rho", ny_rho)
        dst.createDimension("xi_rho", nx_rho)
        dst.createDimension("xi_u", nx_u)
        dst.createDimension("eta_v", ny_v)

        time_var = dst.createVariable("bry_time", "f8", ("bry_time",))
        time_var[:] = bry_time
        time_var.units = "days since 2000-01-01 00:00:00"
        time_var.calendar = "proleptic_gregorian"

        for side in ("west", "east", "south", "north"):
            eta_dim = "eta_rho" if side in ("west", "east") else "xi_rho"
            shape = ("bry_time", "s_rho", eta_dim)

            temp = dst.createVariable(f"temp_{side}", "f4", shape)
            salt = dst.createVariable(f"salt_{side}", "f4", shape)
            zeta_shape = ("bry_time", eta_dim)
            zeta_var = dst.createVariable(f"zeta_{side}", "f4", zeta_shape)

            if side in ("west", "east"):
                temp[:] = side_temp[side][:, :, :, None] if False else side_temp[side]
                salt[:] = side_salt[side]
                zeta_var[:] = side_zeta[side]
            else:
                temp[:] = side_temp[side]
                salt[:] = side_salt[side]
                zeta_var[:] = side_zeta[side]

            u_source = side_u[side]
            v_source = side_v[side]
            u_dim = "eta_rho" if side in ("west", "east") else "xi_u"
            v_dim = "eta_v" if side in ("west", "east") else "xi_rho"
            u_var = dst.createVariable(f"u_{side}", "f4", ("bry_time", "s_rho", u_dim))
            v_var = dst.createVariable(f"v_{side}", "f4", ("bry_time", "s_rho", v_dim))
            u_var[:] = u_source
            v_var[:] = v_source

            ubar = dst.createVariable(f"ubar_{side}", "f4", ("bry_time", u_dim))
            vbar = dst.createVariable(f"vbar_{side}", "f4", ("bry_time", v_dim))
            ubar[:] = np.nanmean(u_source, axis=1)
            vbar[:] = np.nanmean(v_source, axis=1)

    temporary_file.replace(output_file)
    print(f"Saved {output_file}: {ntimes} daily records")
