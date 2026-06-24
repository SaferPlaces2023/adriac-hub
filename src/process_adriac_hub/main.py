# -----------------------------------------------------------------------------
# License:
# Copyright (c) 2025 Gecosistema S.r.l.
#
# Name:        main.py
# Purpose:     Click CLI entry points for the ADRIAC sea level hub
# -----------------------------------------------------------------------------

import json
import click
import pprint
import traceback

from .cli.module_log import Logger
from .utils.status_exception import StatusException
from .utils.module_prologo import prologo, epilogo

from .adriac import _AdriacIngestor, _AdriacRetriever


# REGION: [ ADRIAC INGESTOR ] ========================================================================================

@click.command()
@click.option(
    '--forecast_run', '--run',
    type=str, default=None,
    help="ADRIAC forecast run(s) as ISO date string(s) at 00:00:00, comma-separated. If omitted, all available runs from the last week are used."
)
@click.option(
    '--strict_time_range', '--strict',
    is_flag=True, default=False,
    help="Fail unless every requested forecast run is available."
)
@click.option(
    '--bucket_destination', '--bucket', '--s3',
    type=str, default=None,
    help="Destination bucket URI where the daily NetCDF files are stored."
)
@click.option(
    '--backend', type=click.STRING, required=False, default=None,
    help="The backend to use for sending back progress status updates to the backend server."
)
@click.option(
    '--jid', type=click.STRING, required=False, default=None,
    help="The job ID to use for sending back progress status updates."
)
@click.option('--version', is_flag=True, required=False, default=False, help="Show the version of the package.")
@click.option('--debug', is_flag=True, required=False, default=False, help="Debug mode.")
@click.option('--verbose', is_flag=True, required=False, default=False, help="Print some words more about what is doing.")
def cli_run_adriac_ingestor(**kwargs):
    """
    CLI entry point for ADRIAC Ingestor
    """
    output = run_adriac_ingestor(**kwargs)
    Logger.debug(pprint.pformat(output))
    return output


def run_adriac_ingestor(
    # --- Specific options ---
    forecast_run=None,
    strict_time_range=False,
    bucket_destination=None,
    # --- Common options ---
    backend=None,
    jid=None,
    version=False,
    debug=False,
    verbose=False
):
    """
    Main function for ADRIAC Ingestor
    """
    try:
        t0, jid = prologo(backend, jid, version, verbose, debug)

        if forecast_run and isinstance(forecast_run, str):
            forecast_run = [x.strip() for x in forecast_run.split(',')]

        AdriacIngestor = _AdriacIngestor()
        results = AdriacIngestor.run(
            forecast_run=forecast_run,
            strict_time_range=strict_time_range,
            bucket_destination=bucket_destination,
            debug=debug
        )

        epilogo(t0, backend, jid)
        return results

    except StatusException as e:
        Logger.error(f'StatusException: {e}')
        results = {
            'status': e.status,
            'message': str(e),
            ** ({'traceback': traceback.format_exc()} if debug else {})
        }
        epilogo(t0, backend, jid)
        return results

    except Exception as e:
        error_msg = f'Error: {traceback.format_exc() if debug else str(e)}'
        Logger.error(error_msg)
        results = {
            'status': StatusException.ERROR,
            'message': error_msg,
            ** ({'traceback': traceback.format_exc()} if debug else {})
        }
        epilogo(t0, backend, jid)
        return results

# ENDREGION

# REGION: [ ADRIAC RETRIEVER ] =======================================================================================

@click.command()
@click.option('--lat_range', '--lat', type=str, default=None, help="Latitude range as [min,max]. Example: --lat_range 44.0,44.5")
@click.option('--long_range', '--lon', type=str, default=None, help="Longitude range as [min,max]. Example: --long_range 12.2,12.8")
@click.option('--sample_points', '--points', type=str, default=None, help="Sample points as JSON, e.g. [[12.5,44.1],[12.6,44.2]].")
@click.option('--time_range', '--time', type=str, default=None, help="Time range as [start,end] in ISO format, comma-separated.")
@click.option('--strict_time_range', '--strict', is_flag=True, default=False, help="Fail unless data is available until the requested end time.")
@click.option('--out_format', '--format', type=click.Choice(['netcdf', 'json', 'dataframe'], case_sensitive=True), default=None, help="Return format of the time series data.")
@click.option('--t_srs', '--srs', type=str, default=None, help="Target SRS for the output raster. Default EPSG:4326.")
@click.option('--out', '--output', type=str, default=None, help="Output raster file path.")
@click.option('--bucket_source', '--source', '--s3_source', type=str, default=None, help="Source bucket URI where NetCDF files are stored.")
@click.option('--bucket_destination', '--bucket', '--s3', type=str, default=None, help="Destination bucket URI where outputs are stored.")
@click.option('--backend', type=click.STRING, required=False, default=None, help="The backend to use for sending back progress status updates.")
@click.option('--jid', type=click.STRING, required=False, default=None, help="The job ID to use for sending back progress status updates.")
@click.option('--version', is_flag=True, required=False, default=False, help="Show the version of the package.")
@click.option('--debug', is_flag=True, required=False, default=False, help="Debug mode.")
@click.option('--verbose', is_flag=True, required=False, default=False, help="Print some words more about what is doing.")
def cli_run_adriac_retriever(**kwargs):
    """
    CLI entry point for ADRIAC Retriever
    """
    output = run_adriac_retriever(**kwargs)
    Logger.debug(pprint.pformat(output))
    return output


def run_adriac_retriever(
    # --- Specific options ---
    lat_range=None,
    long_range=None,
    sample_points=None,
    time_range=None,
    strict_time_range=False,
    out_format=None,
    t_srs=None,
    out=None,
    bucket_source=None,
    bucket_destination=None,
    # --- Common options ---
    backend=None,
    jid=None,
    version=False,
    debug=False,
    verbose=False
):
    """
    Main function for ADRIAC Retriever
    """
    try:
        t0, jid = prologo(backend, jid, version, verbose, debug)

        if lat_range and isinstance(lat_range, str):
            lat_range = [float(x.strip()) for x in lat_range.split(',')]
        if long_range and isinstance(long_range, str):
            long_range = [float(x.strip()) for x in long_range.split(',')]
        if time_range and isinstance(time_range, str):
            time_range = [x.strip() for x in time_range.split(',')]
        if sample_points and isinstance(sample_points, str):
            sample_points = json.loads(sample_points)

        AdriacRetriever = _AdriacRetriever()
        results = AdriacRetriever.run(
            lat_range=lat_range,
            long_range=long_range,
            sample_points=sample_points,
            time_range=time_range,
            strict_time_range=strict_time_range,
            out_format=out_format,
            t_srs=t_srs,
            out=out,
            bucket_source=bucket_source,
            bucket_destination=bucket_destination,
            debug=debug
        )

        epilogo(t0, backend, jid)
        return results

    except StatusException as e:
        Logger.error(f'StatusException: {e}')
        results = {
            'status': e.status,
            'message': str(e),
            ** ({'traceback': traceback.format_exc()} if debug else {})
        }
        epilogo(t0, backend, jid)
        return results

    except Exception as e:
        error_msg = f'Error: {traceback.format_exc() if debug else str(e)}'
        Logger.error(error_msg)
        results = {
            'status': StatusException.ERROR,
            'message': error_msg,
            ** ({'traceback': traceback.format_exc()} if debug else {})
        }
        epilogo(t0, backend, jid)
        return results

# ENDREGION
