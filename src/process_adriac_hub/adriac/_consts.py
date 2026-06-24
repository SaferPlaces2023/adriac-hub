# -----------------------------------------------------------------------------
# License:
# Copyright (c) 2025 Gecosistema S.r.l.
#
# Name:        _consts.py
# Purpose:     Constants for the ADRIAC sea level hub
# -----------------------------------------------------------------------------

_DATASET_NAME = 'ADRIAC'

_VARIABLE_NAME = 'sea_level'

# Public OpenData service exposing the ADRIAC forecast NetCDF files
_DATA_PROVIDER_SERVICE = 'https://dati-simc.arpae.it/opendata/adriac/'


class _GRID:
    """
    Regular EPSG:4326 grid used to reproject the curvilinear ADRIAC grid.
    """
    NUM_LAT = 752  # number of points in latitude
    NUM_LON = 272  # number of points in longitude


class _FORECAST:
    """
    Forecast run constants.
    """
    LOOKBACK_DAYS = 7                 # how many days back to scan for available runs
    HOURLY_STEPS_PER_DAY = 6 * 24     # forecast steps per day (10 min frequency)
    MAX_FORECAST_DAYS = 3             # last run keeps up to 3 days of forecast
