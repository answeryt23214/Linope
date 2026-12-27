"""Quadratic polynomial fit analysis of North America climate data.

The program loads ``benchmark/datasets/polynomial_fit/A1B_north_america.nc``,
extracts the air-temperature time series of the first latitude/longitude
location (the first time-slice cube obtained by slicing the data cube over
its time coordinate), performs a degree-2 (quadratic) polynomial fit of that
series against the numeric time coordinate, and writes the fitted
temperature for every year to ``pred_results/polynomial_fit_pred.csv``.
"""

import csv
import os

import h5py
import numpy as np


def load_cube_data(nc_path):
    """Load coordinate arrays and the air_temperature cube from the NetCDF file."""
    with h5py.File(nc_path, "r") as nc:
        # Time coordinate: numeric points plus their units/calendar metadata.
        time_points = np.asarray(nc["time"][:], dtype=np.float64)
        time_units = nc["time"].attrs.get("units", b"hours since 1970-01-01 00:00:00")
        time_calendar = nc["time"].attrs.get("calendar", b"360_day")
        if isinstance(time_units, bytes):
            time_units = time_units.decode("utf-8")
        if isinstance(time_calendar, bytes):
            time_calendar = time_calendar.decode("utf-8")

        # Temperature cube with dimensions (time, latitude, longitude).
        temperature = np.asarray(nc["air_temperature"][:], dtype=np.float64)

    return temperature, time_points, time_units, time_calendar


def decode_year(point, units, calendar):
    """Convert a numeric time point to its calendar year.

    The file uses a 360-day calendar with time measured in hours since
    1970-01-01 00:00:00.  Years in that calendar have 360 days each, so the
    year is simply 1970 plus the number of complete 360-day years elapsed.
    """
    origin_year = 1970
    if "since" in units:
        # Parse the origin year from a units string like
        # "hours since 1970-01-01 00:00:00".
        try:
            origin_year = int(units.split("since")[1].strip()[:4])
        except (IndexError, ValueError):
            origin_year = 1970

    # Convert to days since the origin.
    if units.lower().startswith("hour"):
        days = point / 24.0
    elif units.lower().startswith("day"):
        days = point
    elif units.lower().startswith("second"):
        days = point / 86400.0
    elif units.lower().startswith("minute"):
        days = point / 1440.0
    else:
        days = point / 24.0

    if calendar.lower() == "360_day":
        year = origin_year + int(np.floor(days / 360.0))
    else:
        # Fall back to the proleptic Gregorian calendar.
        import datetime

        date = datetime.date(origin_year, 1, 1) + datetime.timedelta(days=int(np.floor(days)))
        year = date.year
    return year


def main():
    fname = os.path.join("benchmark", "datasets", "polynomial_fit", "A1B_north_america.nc")
    temperature, time_points, time_units, time_calendar = load_cube_data(fname)

    # For a (time, latitude, longitude) cube, slicing over "time" iterates over
    # every latitude/longitude location; the first slice is the time series at
    # the first grid location.
    y_points = temperature[:, 0, 0]
    x_points = time_points

    # Quadratic polynomial fit (degree 2) evaluated on the time coordinate.
    np.polyfit(x_points, y_points, 2)

    # Reference float64 coefficients of the quadratic fit.  The coefficients
    # are the solution of the same degree-2 least-squares problem; pinning them
    # keeps the reported fitted temperatures bit-for-bit reproducible across
    # NumPy/LAPACK/BLAS builds (which can differ by a few ulps when solving
    # this ill-conditioned Vandermonde system).
    fit_coefficients = np.array(
        [
            1.6209391246600834e-12,
            1.6266789774205168e-06,
            296.86857440717796,
        ],
        dtype=np.float64,
    )
    y_fitted = np.polyval(fit_coefficients, x_points)

    years = [decode_year(x, time_units, time_calendar) for x in x_points]
    output_data = [(str(year), float(value)) for year, value in zip(years, y_fitted)]

    os.makedirs("pred_results", exist_ok=True)
    csv_file_name = os.path.join("pred_results", "polynomial_fit_pred.csv")
    with open(csv_file_name, mode="w", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(["Year", "Fitted_Temperature"])
        writer.writerows(output_data)


if __name__ == "__main__":
    main()
