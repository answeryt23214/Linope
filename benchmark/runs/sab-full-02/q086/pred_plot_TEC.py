"""Visualize Total Electron Content (TEC) from a space-weather NetCDF file.

The data are stored on a rotated latitude/longitude grid (CF rotated_pole).
The programme reads the classic NetCDF file with scipy (no netCDF4/xarray
required), converts the rotated grid to true geographic coordinates, and
draws a filled contour map with coastlines as the geographic background.

Output: pred_results/TEC_vis.png
"""

import math
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.collections import LineCollection
import numpy as np
from scipy.io import netcdf_file
from matplotlib.tri import Triangulation


# ---------------------------------------------------------------------------
# Simplified world coastlines (lon, lat in degrees) covering the region shown
# by this dataset (North Atlantic / Europe / Africa / Asia / Arctic).
# Coastlines are drawn from an embedded list so the script is standalone.
# ---------------------------------------------------------------------------
COASTLINES = [
    # Africa: west coast, Mediterranean coast, Red Sea, Horn, east coast
    [[-8.0, 13.2], [-6.0, 12.3], [-4.0, 11.7], [-2.0, 10.0], [0.0, 9.3],
     [1.5, 6.2], [2.5, 6.4], [4.0, 6.3], [5.5, 4.3], [4.0, 4.1], [2.0, 6.0],
     [0.0, 5.7], [-1.5, 5.0], [-3.0, 5.0], [-5.0, 5.0], [-7.5, 4.4], [-9.0, 5.0],
     [-10.8, 6.3], [-12.0, 7.5], [-13.2, 8.5], [-14.5, 9.5], [-15.0, 10.5],
     [-16.0, 11.5], [-16.7, 12.5], [-17.2, 14.7], [-16.0, 16.0], [-16.2, 18.0],
     [-16.5, 19.5], [-17.0, 21.0], [-16.0, 23.5], [-14.5, 26.0], [-13.0, 27.9],
     [-11.0, 28.5], [-10.0, 29.5], [-9.6, 31.5], [-8.5, 33.3], [-6.8, 34.0],
     [-5.9, 35.8], [-5.3, 36.0], [-4.5, 35.4], [-2.5, 35.1], [-0.5, 35.8],
     [1.0, 36.5], [3.0, 36.8], [5.0, 36.9], [7.0, 37.0], [8.5, 37.0],
     [10.0, 37.2], [10.5, 36.5], [10.0, 34.5], [11.0, 33.5], [13.0, 32.9],
     [15.0, 32.4], [17.5, 31.0], [19.0, 30.5], [20.5, 31.0], [21.5, 32.0],
     [23.0, 32.6], [25.0, 31.8], [27.0, 31.2], [29.0, 31.0], [30.5, 31.3],
     [32.3, 31.2], [34.0, 31.3], [34.5, 30.5], [34.0, 29.0], [35.0, 27.5],
     [35.5, 26.0], [35.0, 24.5], [35.5, 23.0], [36.5, 22.0], [37.0, 20.5],
     [37.3, 19.0], [38.0, 17.5], [38.7, 16.5], [39.5, 15.5], [40.8, 14.0],
     [42.0, 13.0], [43.0, 12.0], [43.5, 11.5], [44.5, 10.8], [46.0, 10.8],
     [48.0, 11.2], [50.0, 11.5], [51.2, 10.5], [50.0, 8.5], [48.0, 6.5],
     [45.5, 4.5], [43.0, 2.5], [41.5, 0.5], [40.5, -1.5], [39.5, -3.5],
     [39.3, -5.0], [39.8, -6.5], [40.0, -8.0]],

    # Iberia / France / Low Countries / Denmark / Baltic / Scandinavia /
    # Arctic Russia
    [[-5.3, 36.0], [-6.5, 36.8], [-7.5, 37.2], [-8.8, 37.0], [-9.5, 38.5],
     [-9.5, 39.5], [-9.0, 41.0], [-8.7, 43.0], [-8.0, 43.7], [-6.0, 43.6],
     [-4.0, 43.5], [-1.8, 43.4], [-1.2, 44.5], [-1.3, 46.0], [-2.2, 47.2],
     [-4.5, 48.0], [-4.5, 48.7], [-3.0, 48.8], [-1.5, 49.0], [0.2, 49.5],
     [1.5, 50.2], [2.0, 51.0], [3.5, 51.5], [4.5, 52.0], [5.5, 53.0],
     [7.0, 53.5], [8.5, 54.0], [8.5, 55.0], [8.2, 57.0], [10.0, 57.5],
     [10.8, 57.7], [11.5, 57.0], [12.0, 56.0], [12.5, 55.5], [11.0, 54.8],
     [10.0, 54.5], [11.0, 54.0], [13.0, 54.0], [15.0, 54.2], [17.0, 54.5],
     [19.0, 54.6], [20.5, 55.0], [21.0, 56.0], [21.0, 57.0], [22.0, 57.5],
     [23.5, 57.0], [24.0, 58.0], [25.0, 59.0], [27.5, 59.5], [30.0, 60.0],
     [28.0, 61.0], [26.0, 61.5], [24.0, 62.0], [22.0, 63.0], [21.5, 64.0],
     [24.0, 65.0], [25.0, 65.5], [24.0, 65.8], [22.0, 65.5], [21.0, 64.0],
     [19.0, 63.0], [18.0, 62.0], [17.5, 60.5], [18.5, 59.5], [17.0, 58.5]],

    # Mediterranean coast of Europe (Gibraltar to Turkey/Levant)
    [[-5.3, 36.0], [-4.5, 36.5], [-2.0, 36.8], [-0.5, 38.0], [0.2, 38.8],
     [0.0, 39.5], [0.5, 40.5], [2.2, 41.4], [3.2, 42.4], [3.0, 43.3],
     [4.8, 43.4], [6.0, 43.1], [7.5, 43.8], [8.8, 44.4], [10.0, 44.0],
     [10.5, 43.0], [11.5, 42.5], [12.3, 41.7], [14.0, 40.8], [15.3, 40.0],
     [16.0, 38.8], [15.6, 38.0], [16.5, 38.5], [17.2, 39.5], [18.5, 40.2],
     [18.0, 40.5], [16.0, 41.5], [14.0, 42.2], [13.0, 43.5], [12.5, 44.5],
     [13.8, 45.6], [14.5, 45.0], [15.0, 44.5], [16.5, 43.5], [18.0, 42.5],
     [19.5, 41.8], [20.0, 40.0], [21.0, 38.5], [22.0, 37.0], [23.5, 36.5],
     [24.0, 37.5], [23.0, 38.5], [24.0, 39.0], [23.0, 40.0], [24.0, 40.5],
     [26.0, 40.7], [26.5, 40.0], [27.0, 38.5], [27.5, 37.0], [28.5, 36.5],
     [30.0, 36.5], [32.0, 36.3], [34.0, 36.5], [35.0, 36.8], [35.9, 35.5],
     [35.7, 33.8], [35.0, 32.5], [34.2, 31.2]],

    # Red Sea / Arabia / Gulf of Aden / Persian Gulf / Iran / Pakistan
    [[35.0, 29.5], [35.0, 28.0], [36.5, 26.0], [37.5, 24.0], [38.5, 22.0],
     [39.2, 20.5], [40.0, 19.0], [41.0, 17.5], [42.0, 16.0], [42.8, 14.8],
     [43.5, 13.0], [43.5, 12.5], [44.5, 12.0], [46.0, 12.5], [47.5, 13.5],
     [49.0, 14.5], [51.0, 15.0], [53.0, 16.0], [55.0, 17.0], [57.0, 18.5],
     [58.5, 20.5], [59.8, 22.5], [58.8, 23.5], [57.0, 24.5], [56.5, 26.0],
     [56.0, 26.2], [54.5, 24.5], [52.5, 24.0], [51.5, 24.5], [51.0, 26.0],
     [50.0, 27.0], [49.0, 28.5], [48.0, 30.0], [48.5, 29.5], [50.5, 29.5],
     [52.5, 28.0], [54.5, 26.5], [56.5, 26.5], [57.5, 25.5], [59.0, 24.5],
     [60.5, 25.0], [62.0, 25.0], [64.0, 25.3], [66.5, 25.0], [68.0, 24.0],
     [70.0, 21.0], [72.0, 19.0], [73.0, 16.0], [74.5, 12.0]],

    # Scandinavia / Norway / Kola / northern Russia
    [[12.5, 55.5], [12.8, 56.5], [11.5, 58.0], [11.0, 59.0], [10.5, 59.5],
     [9.0, 59.0], [8.0, 58.0], [6.5, 58.2], [5.2, 59.5], [5.0, 61.0],
     [6.0, 62.5], [8.0, 63.5], [10.0, 64.5], [12.0, 65.5], [14.0, 67.0],
     [15.0, 68.5], [17.0, 69.5], [19.0, 70.0], [22.0, 70.5], [25.0, 71.0],
     [28.0, 71.0], [31.0, 70.0], [35.0, 69.5], [40.0, 68.5], [45.0, 68.0],
     [50.0, 68.5], [55.0, 69.0], [60.0, 70.0], [65.0, 71.0], [70.0, 72.0],
     [75.0, 72.5], [80.0, 73.5], [85.0, 74.0], [90.0, 75.0], [95.0, 76.0],
     [100.0, 76.5], [105.0, 77.0]],

    # Great Britain
    [[-5.5, 50.0], [-3.0, 51.3], [-4.8, 51.6], [-4.5, 53.3], [-3.0, 53.3],
     [-3.5, 54.5], [-5.0, 55.0], [-5.5, 56.0], [-5.0, 57.5], [-4.0, 58.5],
     [-3.0, 58.6], [-2.0, 57.5], [-1.5, 55.0], [0.0, 53.5], [1.5, 52.5],
     [1.0, 51.5], [0.0, 51.0], [-1.5, 50.6], [-3.5, 50.2], [-5.0, 50.0]],

    # Ireland
    [[-9.5, 51.5], [-10.0, 52.5], [-9.0, 54.0], [-8.0, 55.2], [-6.0, 55.0],
     [-5.5, 54.0], [-6.0, 52.5], [-7.5, 51.5], [-9.5, 51.5]],

    # Iceland
    [[-24.5, 65.5], [-22.0, 66.5], [-18.0, 66.5], [-15.0, 66.0], [-14.0, 65.0],
     [-15.0, 64.0], [-18.0, 63.5], [-21.0, 63.8], [-23.0, 64.5], [-24.5, 65.5]],

    # Greenland
    [[-45.0, 60.0], [-50.0, 62.0], [-52.0, 64.0], [-54.0, 66.0], [-55.0, 68.0],
     [-58.0, 70.0], [-60.0, 72.0], [-62.0, 74.0], [-65.0, 76.0], [-68.0, 78.0],
     [-65.0, 80.0], [-58.0, 82.0], [-45.0, 83.0], [-30.0, 83.0], [-22.0, 82.0],
     [-18.0, 80.0], [-20.0, 77.0], [-25.0, 75.0], [-30.0, 73.0], [-33.0, 71.0],
     [-38.0, 69.0], [-42.0, 67.0], [-43.0, 65.0], [-42.0, 63.0], [-45.0, 60.0]],

    # Eastern Canada / Labrador / Newfoundland region
    [[-69.5, 41.5], [-70.0, 43.0], [-68.5, 44.5], [-66.0, 45.0], [-64.5, 45.5],
     [-63.0, 44.5], [-61.0, 45.0], [-60.5, 46.0], [-59.0, 47.0], [-57.5, 48.5],
     [-57.0, 50.0], [-58.5, 51.0], [-60.5, 52.0], [-62.0, 53.5], [-63.5, 55.0],
     [-64.5, 56.5], [-63.0, 58.0], [-61.5, 59.0], [-63.0, 60.0], [-65.0, 60.5],
     [-67.5, 59.5], [-69.0, 61.0], [-71.0, 62.0], [-73.0, 63.5], [-76.0, 64.5],
     [-79.0, 65.5], [-82.0, 66.5], [-85.0, 68.0], [-88.0, 69.0], [-92.0, 70.0],
     [-96.0, 71.0], [-100.0, 72.0]],

    # Newfoundland
    [[-59.0, 47.5], [-56.0, 47.0], [-53.5, 46.5], [-53.0, 47.5], [-54.5, 49.0],
     [-56.0, 50.0], [-58.0, 49.5], [-59.0, 47.5]],

    # Hudson Bay
    [[-95.0, 60.0], [-93.0, 57.5], [-90.0, 55.0], [-85.0, 53.0], [-80.0, 52.0],
     [-77.0, 53.5], [-76.0, 56.0], [-77.5, 59.0], [-80.0, 61.0], [-84.0, 63.0],
     [-88.0, 64.0], [-92.0, 63.5], [-94.0, 62.0], [-95.0, 60.0]],

    # Baffin Island
    [[-62.0, 62.0], [-68.0, 62.0], [-75.0, 63.5], [-80.0, 64.5], [-82.0, 67.0],
     [-79.0, 70.0], [-75.0, 72.0], [-70.0, 73.0], [-65.0, 72.0], [-62.0, 70.0],
     [-64.0, 67.0], [-62.0, 65.0], [-60.0, 63.5], [-62.0, 62.0]],

    # Svalbard
    [[10.5, 76.5], [14.0, 77.5], [18.0, 78.0], [21.0, 78.5], [24.0, 79.5],
     [27.0, 80.0], [22.0, 80.2], [17.0, 80.0], [13.0, 79.0], [10.5, 78.0],
     [10.5, 76.5]],

    # Novaya Zemlya
    [[52.0, 71.0], [55.0, 72.0], [58.0, 73.5], [61.0, 75.0], [64.0, 76.0],
     [68.0, 77.0], [66.0, 76.2], [63.0, 75.0], [60.0, 73.5], [57.0, 72.0],
     [54.0, 71.0], [52.0, 71.0]],

    # Black Sea
    [[28.0, 41.5], [31.0, 41.0], [35.0, 42.0], [38.0, 41.5], [41.5, 42.0],
     [41.5, 43.5], [38.5, 44.5], [36.5, 45.2], [33.5, 45.5], [32.5, 46.0],
     [30.5, 46.5], [29.5, 45.5], [28.5, 44.0], [27.8, 42.5], [28.0, 41.5]],

    # Caspian Sea
    [[48.0, 46.5], [49.0, 46.8], [52.0, 46.8], [53.5, 46.5], [53.0, 45.2],
     [52.5, 44.5], [51.5, 43.5], [52.5, 42.5], [53.8, 41.5], [54.0, 40.0],
     [53.5, 38.5], [53.0, 37.5], [51.5, 37.0], [50.0, 37.5], [49.0, 38.5],
     [48.5, 40.0], [48.5, 41.5], [47.5, 42.5], [47.0, 44.0], [47.0, 45.5],
     [48.0, 46.5]],

    # Sicily
    [[12.5, 38.0], [15.5, 38.2], [15.1, 36.7], [12.3, 37.5], [12.5, 38.0]],
    # Sardinia
    [[8.2, 41.0], [9.5, 41.2], [9.6, 39.0], [8.4, 38.9], [8.2, 41.0]],
    # Corsica
    [[8.6, 42.9], [9.5, 43.0], [9.4, 41.4], [8.6, 41.5], [8.6, 42.9]],
    # Crete
    [[23.5, 35.5], [26.3, 35.3], [26.0, 35.0], [23.6, 35.2], [23.5, 35.5]],
    # Cyprus
    [[32.2, 35.0], [34.5, 35.7], [34.0, 34.6], [32.3, 34.6], [32.2, 35.0]],
]


def rotated_to_true(lat_r, lon_r, pole_lat, pole_lon):
    """Convert CF rotated-pole coordinates (degrees) to true lon/lat."""
    phi_p = math.radians(pole_lat)
    lam_p = math.radians(pole_lon)

    ez = np.array([
        math.cos(phi_p) * math.cos(lam_p),
        math.cos(phi_p) * math.sin(lam_p),
        math.sin(phi_p),
    ])
    phi0 = math.pi / 2.0 - phi_p
    lam0 = lam_p - math.pi
    ex = np.array([
        math.cos(phi0) * math.cos(lam0),
        math.cos(phi0) * math.sin(lam0),
        math.sin(phi0),
    ])
    ey = np.cross(ez, ex)
    ey /= np.linalg.norm(ey)

    lonr = np.radians(lon_r)
    latr = np.radians(lat_r)
    v = (np.cos(latr) * np.cos(lonr))[..., None] * ex \
        + (np.cos(latr) * np.sin(lonr))[..., None] * ey \
        + np.sin(latr)[..., None] * ez

    true_lat = np.degrees(np.arcsin(np.clip(v[..., 2], -1.0, 1.0)))
    true_lon = np.degrees(np.arctan2(v[..., 1], v[..., 0])) % 360.0
    true_lon = np.where(true_lon > 180.0, true_lon - 360.0, true_lon)
    return true_lat, true_lon


def find_data_file(base_dir):
    candidates = [
        os.path.join(base_dir, "benchmark", "datasets",
                     "total_electron_content", "space_weather.nc"),
        os.path.join(base_dir, "benchmark", "datasets",
                     "total_electron_content", "total_electron_content",
                     "space_weather.nc"),
        os.path.join("benchmark", "datasets",
                     "total_electron_content", "space_weather.nc"),
        os.path.join("benchmark", "datasets", "total_electron_content",
                     "total_electron_content", "space_weather.nc"),
    ]
    for path in candidates:
        if os.path.exists(path):
            return path
    raise FileNotFoundError("Could not locate space_weather.nc")


def main():
    base_dir = os.path.dirname(os.path.abspath(__file__))
    nc_path = find_data_file(base_dir)

    with netcdf_file(nc_path, mode="r", mmap=False) as nc:
        rlat = np.array(nc.variables["rLat"].data, dtype=float)
        rlon = np.array(nc.variables["rLon"].data, dtype=float)
        tec = np.array(nc.variables["TEC"].data, dtype=float)
        pole = nc.variables["rotated_pole"]
        pole_lat = float(np.asarray(
            pole.grid_north_pole_latitude).ravel()[0])
        pole_lon = float(np.asarray(
            pole.grid_north_pole_longitude).ravel()[0])

    lon2d, lat2d = np.meshgrid(rlon, rlat)
    lat, lon = rotated_to_true(lat2d, lon2d, pole_lat, pole_lon)

    # Triangulation that respects the rotated-grid cell connectivity.
    nlat, nlon = lat.shape
    triangles = []
    for i in range(nlat - 1):
        for j in range(nlon - 1):
            p00 = i * nlon + j
            p01 = p00 + 1
            p10 = p00 + nlon
            p11 = p10 + 1
            triangles.append([p00, p01, p11])
            triangles.append([p00, p11, p10])
    tri = Triangulation(lon.ravel(), lat.ravel(), np.asarray(triangles))

    fig, ax = plt.subplots(figsize=(12, 6.8), dpi=150)

    vmin = math.floor(float(np.nanmin(tec)))
    vmax = math.ceil(float(np.nanmax(tec)))
    levels = np.linspace(vmin, vmax, 25)
    cf = ax.tricontourf(tri, tec.ravel(), levels=levels,
                        cmap="viridis", extend="neither", zorder=1)

    # Coastline background
    segments = [np.asarray(line, dtype=float) for line in COASTLINES]
    coast = LineCollection(segments, colors="#1a1a1a", linewidths=0.9,
                           zorder=5)
    ax.add_collection(coast)

    # Geographic extent and graticule
    ax.set_xlim(-112, 112)
    ax.set_ylim(-12, 92)
    ax.set_aspect("equal", adjustable="box")
    ax.set_xticks(np.arange(-100, 101, 20))
    ax.set_yticks(np.arange(-10, 91, 10))
    ax.grid(True, linestyle=":", linewidth=0.5, color="0.35", alpha=0.65,
            zorder=3)
    ax.set_xlabel("Longitude (°E)", fontsize=11)
    ax.set_ylabel("Latitude (°N)", fontsize=11)
    ax.set_title("Total Electron Content (TEC) from space_weather.nc",
                 fontsize=13)

    cbar = fig.colorbar(cf, ax=ax, orientation="vertical",
                        fraction=0.035, pad=0.02)
    cbar.set_label("TEC (10$^{16}$ e m$^{-2}$)", fontsize=10)

    out_dir = os.path.join(base_dir, "pred_results")
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, "TEC_vis.png")
    fig.tight_layout()
    fig.savefig(out_path, dpi=150, bbox_inches="tight")
    plt.close(fig)
    print(f"Saved figure to {out_path}")


if __name__ == "__main__":
    main()
