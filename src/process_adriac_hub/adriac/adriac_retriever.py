# -----------------------------------------------------------------------------
# License:
# Copyright (c) 2025 Gecosistema S.r.l.
#
# Name:        adriac_retriever.py
# Purpose:     Core class to retrieve ADRIAC sea level data and build rasters
# -----------------------------------------------------------------------------

import os
import json
import hashlib
import datetime
import traceback

import numpy as np
import pandas as pd
import xarray as xr
import rioxarray  # noqa: F401  (registers the .rio accessor)

from . import _consts
from .adriac_ingestor import _AdriacIngestor
from ..cli.module_log import Logger
from ..utils import filesystem, module_s3
from ..utils.status_exception import StatusException


class _AdriacRetriever():
    """
    Class to retrieve ADRIAC sea level data from S3 NetCDF files and create
    multi-band GeoTIFF (and optional GeoJSON) outputs.
    """

    name = f'{_consts._DATASET_NAME}__Retriever'

    variable_name = _consts._VARIABLE_NAME

    # DOC: in lambda mode only /tmp is writable, so use a tempdir; otherwise use the current working directory
    _tmp_data_folder = filesystem.tempdir(name) if os.getenv('ADRIAC_PROCESSOR_MODE') == "lambda" else os.path.join(os.getcwd(), name)

    def __init__(self):
        """
        Initialize the ADRIAC Retriever.
        """
        if not os.path.exists(self._tmp_data_folder):
            os.makedirs(self._tmp_data_folder)


    def _set_tmp_data_folder(self, tmp_data_folder):
        """
        Set the temporary data folder.
        """
        if not os.path.exists(tmp_data_folder):
            os.makedirs(tmp_data_folder, exist_ok=True)
        self._tmp_data_folder = tmp_data_folder
        Logger.debug(f'Set temporary data folder to: {self._tmp_data_folder}')


    def argument_validation(self, **kwargs):
        """
        Validate the arguments passed to the retriever.

        Args:
            **kwargs:
                - lat_range: Latitude range [min, max]
                - long_range: Longitude range [min, max]
                - sample_points: list of [lon, lat] points
                - time_range: Time range [start, end] (ISO strings)
                - strict_time_range: bool
                - out_format: one of 'netcdf', 'json', 'dataframe'
                - t_srs: target SRS (default EPSG:4326)
                - bucket_source: S3 bucket source
                - bucket_destination: S3 bucket destination
                - out: output file path

        Returns:
            dict: Validated arguments
        """
        Logger.debug(f"Validating arguments: {kwargs}")

        lat_range = kwargs.get('lat_range', None)
        long_range = kwargs.get('long_range', None)
        sample_points = kwargs.get('sample_points', None)
        time_range = kwargs.get('time_range', None)
        time_start = time_range[0] if isinstance(time_range, (list, tuple)) else time_range
        time_end = time_range[1] if isinstance(time_range, (list, tuple)) and len(time_range) > 1 else None
        strict_time_range = kwargs.get('strict_time_range', False)
        out_format = kwargs.get('out_format', None)
        t_srs = kwargs.get('t_srs') or 'EPSG:4326'
        bucket_source = kwargs.get('bucket_source', None)
        bucket_destination = kwargs.get('bucket_destination', None)
        out = kwargs.get('out', None)

        # Validate lat_range
        if lat_range is not None:
            if not isinstance(lat_range, (list, tuple)) or len(lat_range) != 2:
                raise StatusException(StatusException.INVALID, 'lat_range must be a list or tuple with 2 elements [min, max]')
            if not all(isinstance(v, (int, float)) for v in lat_range):
                raise StatusException(StatusException.INVALID, 'lat_range values must be numbers')
            if not (-90 <= lat_range[0] < lat_range[1] <= 90):
                raise StatusException(StatusException.INVALID, 'lat_range must be in valid EPSG:4326 range [-90, 90] with min < max')

        # Validate long_range
        if long_range is not None:
            if not isinstance(long_range, (list, tuple)) or len(long_range) != 2:
                raise StatusException(StatusException.INVALID, 'long_range must be a list or tuple with 2 elements [min, max]')
            if not all(isinstance(v, (int, float)) for v in long_range):
                raise StatusException(StatusException.INVALID, 'long_range values must be numbers')
            if not (-180 <= long_range[0] < long_range[1] <= 180):
                raise StatusException(StatusException.INVALID, 'long_range must be in valid EPSG:4326 range [-180, 180] with min < max')

        # Validate sample_points
        if sample_points is not None:
            if not isinstance(sample_points, list):
                raise StatusException(StatusException.INVALID, 'sample_points must be a list of points')
            if any(len(sp) != 2 for sp in sample_points):
                raise StatusException(StatusException.INVALID, 'sample_points must be a list of [lon, lat] points')
            if any(any(not isinstance(c, (int, float)) for c in sp) for sp in sample_points):
                raise StatusException(StatusException.INVALID, 'sample_points coordinates must be numbers')
            if len(sample_points) == 0:
                sample_points = None

        # Validate time_range
        if time_start is None:
            raise StatusException(StatusException.INVALID, 'time_range is required')
        if not isinstance(time_start, str):
            raise StatusException(StatusException.INVALID, 'time_start must be a string')
        try:
            time_start = datetime.datetime.fromisoformat(time_start)
        except ValueError:
            raise StatusException(StatusException.INVALID, 'time_start must be a valid datetime ISO format string')
        if time_end is not None:
            if not isinstance(time_end, str):
                raise StatusException(StatusException.INVALID, 'time_end must be a string')
            try:
                time_end = datetime.datetime.fromisoformat(time_end)
            except ValueError:
                raise StatusException(StatusException.INVALID, 'time_end must be a valid datetime ISO format string')
            if time_start > time_end:
                raise StatusException(StatusException.INVALID, 'time_start must be less than or equal to time_end')
        else:
            time_end = time_start + datetime.timedelta(hours=1)

        # Snap to 10-minute grid (ADRIAC forecast resolution)
        time_start = time_start.replace(minute=(time_start.minute // 10) * 10, second=0, microsecond=0)
        time_end = time_end.replace(minute=(time_end.minute // 10) * 10, second=0, microsecond=0)

        if strict_time_range is None:
            strict_time_range = False
        if not isinstance(strict_time_range, bool):
            raise StatusException(StatusException.INVALID, 'strict_time_range must be a boolean')

        # Validate out_format
        if out_format is not None:
            if not isinstance(out_format, str):
                raise StatusException(StatusException.INVALID, 'out_format must be a string')
            if out_format not in ['netcdf', 'json', 'dataframe']:
                raise StatusException(StatusException.INVALID, 'out_format must be one of "netcdf", "json", "dataframe"')

        # Validate t_srs
        if not isinstance(t_srs, str) or not t_srs.startswith('EPSG:'):
            raise StatusException(StatusException.INVALID, 't_srs must start with "EPSG:"')

        # Validate buckets
        if bucket_source is not None:
            if not isinstance(bucket_source, str) or not bucket_source.startswith('s3://'):
                raise StatusException(StatusException.INVALID, 'bucket_source must start with "s3://"')
        if bucket_destination is not None:
            if not isinstance(bucket_destination, str) or not bucket_destination.startswith('s3://'):
                raise StatusException(StatusException.INVALID, 'bucket_destination must start with "s3://"')
        if bucket_source is None:
            bucket_source = bucket_destination

        # Validate out
        if out is not None:
            if not isinstance(out, str) or not out.endswith('.tif'):
                raise StatusException(StatusException.INVALID, 'out must be a string ending with ".tif"')
            dirname = os.path.dirname(out)
            if dirname and not os.path.exists(dirname):
                os.makedirs(dirname, exist_ok=True)

        return {
            'lat_range': lat_range,
            'long_range': long_range,
            'sample_points': sample_points,
            'time_start': time_start,
            'time_end': time_end,
            'strict_time_range': strict_time_range,
            'out_format': out_format,
            't_srs': t_srs,
            'bucket_source': bucket_source,
            'bucket_destination': bucket_destination,
            'out': out,
        }


    def list_available_dates(self, bucket_source):
        """
        List the dates available in the source bucket.
        """
        prefix = f'{_consts._DATASET_NAME}__{self.variable_name}'
        s3_filekeys = module_s3.s3_list(bucket_source, filename_prefix=prefix)
        s3_date_files = dict()
        for key in s3_filekeys:
            fname = filesystem.justfname(key)
            if not fname.endswith('.nc'):
                continue
            try:
                date = datetime.datetime.strptime(filesystem.juststem(fname).split('__')[2], '%Y-%m-%d').date()
            except (IndexError, ValueError):
                continue
            s3_date_files[date] = fname
        return s3_date_files


    def ping_available_datetime(self, moment, bucket_source):
        """
        Check whether data for the given moment's date is available in S3.
        """
        s3_date_files = self.list_available_dates(bucket_source)
        return moment.date() in s3_date_files


    def retrieve_adriac_data(self, time_start, time_end, bucket_source):
        """
        Download the daily NetCDF files covering the time range and concatenate them.
        """
        if bucket_source is None:
            raise StatusException(StatusException.INVALID, 'bucket_source is required to retrieve ADRIAC data')

        s3_date_files = self.list_available_dates(bucket_source)

        range_start = time_start.replace(hour=0, minute=0, second=0, microsecond=0)
        range_end = time_end.replace(hour=0, minute=0, second=0, microsecond=0)
        requested_dates = [dt.date() for dt in pd.date_range(range_start, range_end, freq='D')]

        retrieved_uris = [
            f'{bucket_source.rstrip("/")}/{s3_date_files[rd]}'
            for rd in requested_dates if rd in s3_date_files
        ]
        if len(retrieved_uris) == 0:
            raise StatusException(StatusException.SKIPPED, 'No data available for the requested time range')

        retrieved_files = []
        for ru in retrieved_uris:
            rf = os.path.join(self._tmp_data_folder, os.path.basename(ru))
            module_s3.s3_download(ru, rf)
            retrieved_files.append(rf)
            Logger.debug(f'Downloaded: {os.path.basename(rf)}')

        datasets = [xr.open_dataset(rf) for rf in retrieved_files]
        dataset = xr.concat(datasets, dim='time')
        dataset = dataset.assign_coords(
            lat=np.round(dataset.lat.values, 6),
            lon=np.round(dataset.lon.values, 6),
        )
        dataset = dataset.sortby(['time', 'lat', 'lon'])

        return dataset


    def dataset_query(self, dataset, lat_range, long_range, time_range):
        """
        Filter dataset by spatial and temporal ranges.
        """
        query_dataset = dataset.copy()

        if isinstance(lat_range, (list, tuple)) and len(lat_range) == 2:
            lat_range = np.round(lat_range, 6)
            query_dataset = query_dataset.sel(lat=slice(lat_range[0], lat_range[1]))
        elif isinstance(lat_range, (float, int)):
            query_dataset = query_dataset.sel(lat=np.round(lat_range, 6), method="nearest")

        if isinstance(long_range, (list, tuple)) and len(long_range) == 2:
            long_range = np.round(long_range, 6)
            query_dataset = query_dataset.sel(lon=slice(long_range[0], long_range[1]))
        elif isinstance(long_range, (float, int)):
            query_dataset = query_dataset.sel(lon=np.round(long_range, 6), method="nearest")

        if isinstance(time_range, (list, tuple)) and len(time_range) == 2:
            query_dataset = query_dataset.sel(time=slice(time_range[0], time_range[1]))
        elif isinstance(time_range, (str, datetime.datetime)):
            query_dataset = query_dataset.sel(time=time_range, method="nearest")

        Logger.debug(f'Dataset filtered to sizes: {query_dataset.sizes}')
        return query_dataset


    def create_timestamp_raster(self, dataset, t_srs, out):
        """
        Create a multi-band GeoTIFF raster with one band per timestamp.
        """
        timestamps = []
        for ts in dataset.time.values:
            dt = pd.to_datetime(ts)
            if dt.tz is not None:
                dt = dt.tz_convert('UTC')
            timestamps.append(dt.replace(tzinfo=None).isoformat(timespec='seconds'))

        Logger.debug(f'Creating raster with {len(timestamps)} temporal bands')

        if out is None:
            multiband_raster_filename = f'{_consts._DATASET_NAME}__{self.variable_name}__{timestamps[0]}.tif'
            multiband_raster_filepath = os.path.join(self._tmp_data_folder, multiband_raster_filename)
        else:
            multiband_raster_filename = os.path.basename(out)
            multiband_raster_filepath = out

        safe_filename = multiband_raster_filename.replace(':', '_')
        multiband_raster_filepath = multiband_raster_filepath.replace(multiband_raster_filename, safe_filename)

        os.makedirs(os.path.dirname(multiband_raster_filepath) or '.', exist_ok=True)

        data_array = dataset[self.variable_name]
        data_array = data_array.sortby('lat', ascending=False)
        if data_array.dims != ('time', 'lat', 'lon'):
            data_array = data_array.transpose('time', 'lat', 'lon')

        data_array = data_array.rename({'lat': 'y', 'lon': 'x'})
        data_array = data_array.rio.set_spatial_dims(x_dim='x', y_dim='y')
        data_array = data_array.rio.write_crs('EPSG:4326')
        data_array = data_array.rio.write_nodata(-9999.0)
        data_array = data_array.fillna(-9999.0)
        data_array = data_array.rio.reproject(t_srs)

        data_array.rio.to_raster(
            multiband_raster_filepath,
            driver='COG',
            compress='LZW',
            predictor=2,
            tags={'band_names': timestamps, 'type': 'tidal', 'um': 'm'}
        )

        Logger.info(f'Created timestamp raster: {multiband_raster_filepath}')
        return multiband_raster_filepath, safe_filename


    def create_timestamp_geojson(self, dataset, points):
        """
        Create a GeoJSON FeatureCollection with the time series at each sample point.
        """
        features = []
        for point in points:
            lon, lat = point
            sub_ds = dataset.sel(lat=lat, lon=lon, method='nearest')
            timestamps = [
                pd.to_datetime(v).replace(tzinfo=None).isoformat(timespec='seconds')
                for v in sub_ds.time.values
            ]
            values = [None if np.isnan(v) else float(v) for v in list(sub_ds[self.variable_name].values)]

            features.append({
                "id": hashlib.md5(f"{lat}_{lon}".encode()).hexdigest(),
                "type": "Feature",
                "geometry": {
                    "type": "Point",
                    "coordinates": [lon, lat]
                },
                "properties": {
                    self.variable_name: [[ts, v] for ts, v in zip(timestamps, values)]
                }
            })

        feature_collection = {
            "type": "FeatureCollection",
            "features": features,
            "metadata": {
                "field": [
                    {
                        "@name": self.variable_name,
                        "@alias": self.variable_name,
                        "@unit": "m",
                        "@type": "tidal"
                    }
                ]
            },
            "crs": {
                "type": "name",
                "properties": {
                    "name": "urn:ogc:def:crs:OGC:1.3:CRS84"
                }
            }
        }

        timestamps = [pd.to_datetime(dataset.time.values[0]).replace(tzinfo=None).isoformat(timespec='seconds')]
        geojson_filename = f'{_consts._DATASET_NAME}__{self.variable_name}__points__{timestamps[0]}.geojson'.replace(':', '_')
        geojson_filepath = os.path.join(self._tmp_data_folder, geojson_filename)

        with open(geojson_filepath, 'w') as f:
            json.dump(feature_collection, f, indent=4)

        return feature_collection, geojson_filepath, geojson_filename


    def datasets_to_out_format(self, dataset, out_format):
        """
        Convert the queried dataset to the requested output format.
        """
        if out_format is None:
            return None
        df = dataset.to_dataframe().reset_index()
        if 'time' in df.columns:
            df['time'] = df['time'].apply(lambda t: pd.to_datetime(t).replace(tzinfo=None).isoformat(timespec='seconds'))
        if out_format == 'dataframe':
            return df.to_dict(orient='list')
        if out_format == 'json':
            return df.to_dict(orient='records')
        if out_format == 'netcdf':
            nc_path = os.path.join(self._tmp_data_folder, f'{_consts._DATASET_NAME}__{self.variable_name}__query.nc')
            dataset.to_netcdf(nc_path)
            return nc_path
        return None


    def run(
        self,
        lat_range=None,
        long_range=None,
        sample_points=None,
        time_range=None,
        strict_time_range=False,
        out_format=None,
        t_srs=None,
        bucket_source=None,
        bucket_destination=None,
        out=None,
        **kwargs
    ):
        """
        Retrieve ADRIAC sea level data, build a multi-band raster (and optional
        sample-point GeoJSON), and upload them to S3.

        Returns:
            dict: {'status': 'OK', 's3_uri': ..., 'data': ...}
        """
        debug = kwargs.get('debug', False)

        try:
            validated_args = self.argument_validation(
                lat_range=lat_range,
                long_range=long_range,
                sample_points=sample_points,
                time_range=time_range,
                strict_time_range=strict_time_range,
                out_format=out_format,
                t_srs=t_srs,
                bucket_source=bucket_source,
                bucket_destination=bucket_destination,
                out=out,
            )
            lat_range = validated_args['lat_range']
            long_range = validated_args['long_range']
            sample_points = validated_args['sample_points']
            time_start = validated_args['time_start']
            time_end = validated_args['time_end']
            strict_time_range = validated_args['strict_time_range']
            out_format = validated_args['out_format']
            t_srs = validated_args['t_srs']
            bucket_source = validated_args['bucket_source']
            bucket_destination = validated_args['bucket_destination']
            out = validated_args['out']

            if strict_time_range:
                if not self.ping_available_datetime(time_end, bucket_source):
                    raise StatusException(StatusException.SKIPPED, 'No data available for the requested time range')

            adriac_dataset = self.retrieve_adriac_data(time_start, time_end, bucket_source)

            query_dataset = self.dataset_query(adriac_dataset, lat_range, long_range, [time_start, time_end])

            merged_raster_filepath, merged_raster_filename = self.create_timestamp_raster(query_dataset, t_srs, out)
            merged_raster_ref = merged_raster_filepath
            if bucket_destination is not None:
                merged_raster_ref = f'{bucket_destination.rstrip("/")}/{merged_raster_filename}'
                if not module_s3.s3_upload(merged_raster_filepath, merged_raster_ref, remove_src=False):
                    raise StatusException(StatusException.ERROR, f'Failed to upload raster to {merged_raster_ref}')
                Logger.info(f'Uploaded raster to S3: {merged_raster_ref}')

            geojson_ref = None
            if sample_points is not None:
                feature_collection, geojson_filepath, geojson_filename = self.create_timestamp_geojson(query_dataset, sample_points)
                geojson_ref = geojson_filepath
                if bucket_destination is not None:
                    geojson_ref = f'{bucket_destination.rstrip("/")}/{geojson_filename}'
                    if not module_s3.s3_upload(geojson_filepath, geojson_ref, remove_src=False):
                        raise StatusException(StatusException.ERROR, f'Failed to upload geojson to {geojson_ref}')
                    Logger.info(f'Uploaded geojson to S3: {geojson_ref}')

            out_data = dict()
            if out_format is not None:
                out_data = {'data': self.datasets_to_out_format(query_dataset, out_format)}

            outputs = {
                'status': 'OK',
                's3_uri': merged_raster_ref if geojson_ref is None else [merged_raster_ref, geojson_ref],
                **out_data
            }

            Logger.info('Successfully retrieved ADRIAC sea level data')
            return outputs

        except StatusException as e:
            Logger.error(f'StatusException during ADRIAC retriever run: {e}')
            raise
        except Exception as e:
            error_msg = f'Error during ADRIAC retriever run: {traceback.format_exc() if debug else str(e)}'
            Logger.error(error_msg)
            raise StatusException(StatusException.ERROR, error_msg)

        finally:
            try:
                filesystem.garbage_folders(self._tmp_data_folder)
                Logger.debug(f'Cleaned up temporary data folder: {self._tmp_data_folder}')
            except Exception as ex:
                Logger.warning(f'Error cleaning up temporary folder: {ex}')


    def __repr__(self):
        return f'<AdriacRetriever> {self.name}'
