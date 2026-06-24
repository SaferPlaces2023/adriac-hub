# -----------------------------------------------------------------------------
# License:
# Copyright (c) 2025 Gecosistema S.r.l.
#
# Name:        adriac_ingestor.py
# Purpose:     Core class to ingest ADRIAC sea level forecast data
# -----------------------------------------------------------------------------

import os
import gzip
import pickle
import datetime
import traceback

import requests
import numpy as np
import pandas as pd
import xarray as xr

from scipy.spatial import Delaunay
from scipy.interpolate import LinearNDInterpolator

from . import _consts
from ..cli.module_log import Logger
from ..utils import filesystem, module_s3
from ..utils.status_exception import StatusException


_REF_COORDS_DIR = os.path.join(os.path.dirname(__file__), 'adriac_ref_coords')


class _AdriacIngestor():
    """
    Class to ingest ADRIAC sea level forecast data from the ARPAE OpenData service.
    """

    name = f'{_consts._DATASET_NAME}__Ingestor'

    # DOC: in lambda mode only /tmp is writable, so use a tempdir; otherwise use the current working directory
    _tmp_data_folder = filesystem.tempdir(name) if os.getenv('ADRIAC_PROCESSOR_MODE') == "lambda" else os.path.join(os.getcwd(), name)

    def __init__(self):
        """
        Initialize the ADRIAC Ingestor.
        """
        if not os.path.exists(self._tmp_data_folder):
            os.makedirs(self._tmp_data_folder)

        self._data_provider_service = _consts._DATA_PROVIDER_SERVICE

        self.load_adriac_ref_coords()


    def _set_tmp_data_folder(self, tmp_data_folder):
        """
        Set the temporary data folder.
        """
        if not os.path.exists(tmp_data_folder):
            os.makedirs(tmp_data_folder, exist_ok=True)
        self._tmp_data_folder = tmp_data_folder
        Logger.debug(f'Set temporary data folder to: {self._tmp_data_folder}')


    def load_adriac_ref_coords(self):
        """
        Load the reference latitude/longitude grids bundled with the package.
        """
        with open(os.path.join(_REF_COORDS_DIR, 'adriac_lat_rho_epgs4326.pickle'), 'rb') as fn:
            lat_rho = pickle.load(fn)
        with open(os.path.join(_REF_COORDS_DIR, 'adriac_lon_rho_epgs4326.pickle'), 'rb') as fn:
            lon_rho = pickle.load(fn)
        self.adriac_ref_coords = (lat_rho, lon_rho)


    def argument_validation(self, **kwargs):
        """
        Validate the arguments passed to the ingestor.

        Args:
            **kwargs:
                - forecast_run: ISO date string or list of ISO date strings at 00:00:00
                - strict_time_range: bool
                - bucket_destination: S3 bucket destination URI

        Returns:
            dict: Validated arguments
        """
        Logger.debug(f"Validating arguments: {kwargs}")

        forecast_run = kwargs.get('forecast_run', None)
        strict_time_range = kwargs.get('strict_time_range', False)
        bucket_destination = kwargs.get('bucket_destination', None)

        if strict_time_range is None:
            strict_time_range = False
        if not isinstance(strict_time_range, bool):
            raise StatusException(StatusException.INVALID, 'strict_time_range must be a boolean')

        if forecast_run is not None:
            if not isinstance(forecast_run, (str, list)):
                raise StatusException(StatusException.INVALID, 'forecast_run must be a string or a list of strings')
            if isinstance(forecast_run, str):
                forecast_run = [forecast_run]
            parsed_runs = []
            for fr in forecast_run:
                try:
                    fr_dt = datetime.datetime.fromisoformat(fr) if isinstance(fr, str) else fr
                except Exception:
                    raise StatusException(StatusException.INVALID, f'Invalid forecast run "{fr}". Must be a valid ISO format date string')
                if fr_dt.hour != 0 or fr_dt.minute != 0 or fr_dt.second != 0 or fr_dt.microsecond != 0:
                    raise StatusException(StatusException.INVALID, f'Invalid forecast run "{fr_dt.isoformat()}". Must be at 00:00:00')
                parsed_runs.append(fr_dt)
            forecast_run = parsed_runs

        if bucket_destination is not None:
            if not isinstance(bucket_destination, str):
                raise StatusException(StatusException.INVALID, 'bucket_destination must be a string')
            if not bucket_destination.startswith('s3://'):
                raise StatusException(StatusException.INVALID, 'bucket_destination must start with "s3://"')

        return {
            'forecast_run': forecast_run,
            'strict_time_range': strict_time_range,
            'bucket_destination': bucket_destination,
        }


    def get_adriac_data_filenames(self, forecast_datetime_runs):
        """
        Build the remote filenames for the requested forecast runs.
        """
        request_files = []
        for fdr in forecast_datetime_runs:
            datetime_run_file = f'{fdr.year}{fdr.month:02d}{fdr.day:02d}_adriac_1km_qck_sl_fc.nc.gz'
            request_files.append(datetime_run_file)
        return request_files


    def get_available_forecast_runs(self):
        """
        Scan the last LOOKBACK_DAYS days for available forecast runs.
        """
        run_date = datetime.datetime.today().replace(hour=0, minute=0, second=0, microsecond=0)
        runs = [run_date]
        for _ in range(_consts._FORECAST.LOOKBACK_DAYS):
            run_date -= datetime.timedelta(days=1)
            runs.append(run_date)
        runs = runs[::-1]
        request_file_names = self.get_adriac_data_filenames(runs)
        runs = [
            run for run, rf in zip(runs, request_file_names)
            if requests.head(f'{self._data_provider_service}/{rf}').status_code == 200
        ]
        return runs


    def ping_available_runs(self, forecast_datetime_runs):
        """
        Check whether every requested forecast run is available on the remote service.
        """
        request_file_names = self.get_adriac_data_filenames(forecast_datetime_runs)
        for rf in request_file_names:
            response = requests.head(f'{self._data_provider_service}/{rf}')
            if response.status_code != 200:
                return False
        return True


    def download_and_extract_adriac_data(self, forecast_datetime_runs):
        """
        Download the gzipped NetCDF files and extract them locally.
        """
        request_file_names = self.get_adriac_data_filenames(forecast_datetime_runs)
        Logger.debug(f'Downloading and extracting files: {request_file_names}')

        adriac_file_paths = []
        for rf in request_file_names:
            response = requests.get(f'{self._data_provider_service}/{rf}', stream=True)
            if response.status_code == 200:
                rf_filename = os.path.join(self._tmp_data_folder, rf)
                with open(rf_filename, "wb") as gz_file:
                    for chunk in response.iter_content(chunk_size=8192):
                        gz_file.write(chunk)
                adriac_file_paths.append(rf_filename)
                Logger.debug(f'Downloaded file "{rf}"')
            else:
                Logger.warning(f'Request error {response.status_code} with file "{rf}"')

        adriac_extracted_file_paths = [afp_gz.replace('.gz', '') for afp_gz in adriac_file_paths]
        for afp_gz, afp_nc in zip(adriac_file_paths, adriac_extracted_file_paths):
            with gzip.open(afp_gz, 'rb') as f_in:
                with open(afp_nc, 'wb') as f_out:
                    f_out.write(f_in.read())
            Logger.debug(f'Extracted file "{afp_nc}"')

        return adriac_extracted_file_paths


    def adriac_time_concat(self, adriac_extracted_file_paths):
        """
        Concatenate the daily forecast datasets along the time dimension.

        For all but the last run keep only the first 24h (6 steps/hour), the last run
        keeps the full forecast horizon (up to MAX_FORECAST_DAYS days).
        """
        Logger.debug(f'Concatenating time series from files: {adriac_extracted_file_paths}')
        datasets = []
        for ids, afp in enumerate(adriac_extracted_file_paths):
            n = (
                _consts._FORECAST.HOURLY_STEPS_PER_DAY
                if ids < len(adriac_extracted_file_paths) - 1
                else _consts._FORECAST.HOURLY_STEPS_PER_DAY * _consts._FORECAST.MAX_FORECAST_DAYS
            )
            ds = xr.open_dataset(afp)
            Logger.debug(f'Opened {afp} sizes={ds.sizes}')
            ds = ds.isel(ocean_time=slice(0, n))
            datasets.append(ds)

        timeserie_dataset = xr.concat(datasets, dim="ocean_time")
        timeserie_dataset = timeserie_dataset.sortby("ocean_time")
        Logger.debug(f'Concatenated dataset sizes={timeserie_dataset.sizes}')
        return timeserie_dataset


    def adriac_transform_to_epgs4326(self, timeserie_dataset):
        """
        Reproject the curvilinear ADRIAC grid onto a regular EPSG:4326 grid.
        """
        Logger.debug('Reprojecting dataset to EPSG:4326 and regular grid')

        lat_rho, lon_rho = self.adriac_ref_coords

        lat_min, lat_max = lat_rho.min(), lat_rho.max()
        lon_min, lon_max = lon_rho.min(), lon_rho.max()

        num_lat = _consts._GRID.NUM_LAT
        num_lon = _consts._GRID.NUM_LON

        lat_reg = np.linspace(lat_min, lat_max, num_lat)
        lon_reg = np.linspace(lon_min, lon_max, num_lon)
        lon_reg_mesh, lat_reg_mesh = np.meshgrid(lon_reg, lat_reg)

        original_data = timeserie_dataset.sea_level.to_numpy()

        points = np.column_stack((lat_rho.ravel(), lon_rho.ravel()))
        dest_points = np.column_stack((lat_reg_mesh.ravel(), lon_reg_mesh.ravel()))
        triangulation = Delaunay(points)

        cube_values = original_data.reshape(original_data.shape[0], -1)

        interpolators = LinearNDInterpolator(triangulation, cube_values.T)
        interpolated_cube = interpolators(dest_points)
        interpolated_cube = interpolated_cube.T.reshape(original_data.shape[0], *lat_reg_mesh.shape)

        interpolated_dataset = xr.Dataset(
            {
                _consts._VARIABLE_NAME: (("time", "lat", "lon"), interpolated_cube)
            },
            coords={
                "time": timeserie_dataset.ocean_time.values,
                "lat": lat_reg,
                "lon": lon_reg
            }
        )
        interpolated_dataset = interpolated_dataset.assign_coords(
            lat=np.round(interpolated_dataset.lat.values, 6),
            lon=np.round(interpolated_dataset.lon.values, 6),
        )
        interpolated_dataset = interpolated_dataset.sortby(['time', 'lat', 'lon'])

        Logger.debug(f'Dataset sizes after reprojection: {interpolated_dataset.sizes}')
        return interpolated_dataset


    def upload_single_date_datasets(self, dataset, bucket_destination):
        """
        Split the dataset by date and upload each daily NetCDF to S3.
        """
        Logger.debug('Splitting dataset by date and uploading to S3 bucket')

        dates = sorted(list(set(dataset.time.dt.date.values)))
        date_datasets = []
        for date in dates:
            subset = dataset.sel(time=dataset.time.dt.date == date)
            date_datasets.append((date, subset))
            Logger.debug(f'Created subset for date {date} with sizes {subset.sizes}')

        date_dataset_uris = []
        for dt, ds in date_datasets:
            fn = f'{_consts._DATASET_NAME}__{_consts._VARIABLE_NAME}__{dt}.nc'
            fp = os.path.join(self._tmp_data_folder, fn)
            ds.to_netcdf(fp)
            if bucket_destination is not None:
                uri = f'{bucket_destination.rstrip("/")}/{fn}'
                upload_status = module_s3.s3_upload(fp, uri, remove_src=False)
                if not upload_status:
                    raise StatusException(StatusException.ERROR, f'Failed to upload data to bucket {uri}')
                date_dataset_uris.append((dt, uri))
                Logger.debug(f'Uploaded dataset for date {dt} to S3 URI {uri}')
            else:
                date_dataset_uris.append((dt, fp))

        return date_dataset_uris


    def run(
        self,
        forecast_run=None,
        strict_time_range=False,
        bucket_destination=None,
        **kwargs
    ):
        """
        Ingest ADRIAC sea level forecast data and upload daily NetCDF files to S3.

        Returns:
            dict: {'status': 'OK', 'collected_data': [{'date': ..., 's3_uri': ...}, ...]}
        """
        debug = kwargs.get('debug', False)

        try:
            validated_args = self.argument_validation(
                forecast_run=forecast_run,
                strict_time_range=strict_time_range,
                bucket_destination=bucket_destination,
            )
            forecast_run = validated_args['forecast_run']
            strict_time_range = validated_args['strict_time_range']
            bucket_destination = validated_args['bucket_destination']

            if forecast_run is None:
                forecast_datetime_runs = self.get_available_forecast_runs()
            else:
                forecast_datetime_runs = forecast_run

            Logger.debug(f'strict_time_range={strict_time_range}, forecast_datetime_runs={forecast_datetime_runs}')

            if strict_time_range:
                if not self.ping_available_runs(forecast_datetime_runs):
                    raise StatusException(StatusException.SKIPPED, 'No data available for the requested forecast runs')
            else:
                forecast_datetime_runs = [fdr for fdr in forecast_datetime_runs if self.ping_available_runs([fdr])]

            if len(forecast_datetime_runs) == 0:
                raise StatusException(StatusException.SKIPPED, 'No data available for the requested forecast runs')

            adriac_file_paths = self.download_and_extract_adriac_data(forecast_datetime_runs)

            timeserie_dataset = self.adriac_time_concat(adriac_file_paths)

            timeserie_dataset = self.adriac_transform_to_epgs4326(timeserie_dataset)

            date_dataset_uris = self.upload_single_date_datasets(timeserie_dataset, bucket_destination)

            collected_data_info = [
                {
                    'date': dt.isoformat(),
                    's3_uri': uri
                }
                for dt, uri in date_dataset_uris
            ]

            Logger.info(f'Collected {len(collected_data_info)} daily dataset(s)')

            return {
                'status': 'OK',
                'collected_data': collected_data_info
            }

        except StatusException as e:
            Logger.error(f'StatusException during ADRIAC ingestor run: {e}')
            raise
        except Exception as e:
            error_msg = f'Error during ADRIAC ingestor run: {traceback.format_exc() if debug else str(e)}'
            Logger.error(error_msg)
            raise StatusException(StatusException.ERROR, error_msg)

        finally:
            try:
                filesystem.garbage_folders(self._tmp_data_folder)
                Logger.debug(f'Cleaned up temporary data folder: {self._tmp_data_folder}')
            except Exception as ex:
                Logger.warning(f'Error cleaning up temporary folder: {ex}')


    def __repr__(self):
        return f'<AdriacIngestor> {self.name}'
