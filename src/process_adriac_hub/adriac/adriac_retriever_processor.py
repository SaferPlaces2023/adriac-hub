# -----------------------------------------------------------------------------
# License:
# Copyright (c) 2025 Gecosistema S.r.l.
#
# Name:        adriac_retriever_processor.py
# Purpose:     PyGeoAPI processor wrapper for the ADRIAC sea level retriever
# -----------------------------------------------------------------------------

import os
import uuid

from pygeoapi.process.base import BaseProcessor, ProcessorExecuteError

from ..cli.module_log import Logger, set_log_debug
from ..utils import filesystem
from ..utils.status_exception import StatusException

from .adriac_retriever import _AdriacRetriever

# -----------------------------------------------------------------------------

PROCESS_METADATA = {
    'version': '0.2.0',
    'id': 'adriac-retriever-process',
    'title': {
        'en': 'ADRIAC Sea Level Retriever Process',
    },
    'description': {
        'en': 'Retrieve sea level data collected from ADRIAC and build multi-band GeoTIFF outputs'
    },
    'jobControlOptions': ['sync-execute', 'async-execute'],
    'keywords': ['adriac', 'retriever', 'sea level', 'geotiff'],
    'inputs': {
        'token': {
            'title': 'Secret token',
            'description': 'Authentication token',
            'schema': {'type': 'string'}
        },
        'lat_range': {
            'title': 'Latitude range',
            'description': 'The latitude range as [lat_min, lat_max] in EPSG:4326.',
            'schema': {'type': 'array'}
        },
        'long_range': {
            'title': 'Longitude range',
            'description': 'The longitude range as [long_min, long_max] in EPSG:4326.',
            'schema': {'type': 'array'}
        },
        'sample_points': {
            'title': 'Sample points',
            'description': 'Sample points as [[lon1, lat1], ...] in EPSG:4326. If provided, a time series GeoJSON is produced.',
            'schema': {'type': 'array'}
        },
        'time_range': {
            'title': 'Time range',
            'description': 'The time range as [time_start, time_end] in ISO format.',
            'schema': {'type': 'array'}
        },
        'strict_time_range': {
            'title': 'Strict time range',
            'description': 'If true, fail unless data is available until the requested end time. Default false.',
            'schema': {'type': 'boolean'}
        },
        'out_format': {
            'title': 'Output format',
            'description': 'Return format of the time series data: "netcdf", "json" or "dataframe".',
            'schema': {'type': 'string', 'enum': ['netcdf', 'json', 'dataframe']}
        },
        't_srs': {
            'title': 'Target Spatial Reference System',
            'description': 'Target SRS for the output raster. Default EPSG:4326.',
            'schema': {'type': 'string'}
        },
        'out': {
            'title': 'Output file path',
            'description': 'Output raster file path. If not provided a temporary file is used.',
            'schema': {'type': 'string'}
        },
        'bucket_source': {
            'title': 'Bucket source',
            'description': 'S3 bucket source URI where NetCDF files are stored.',
            'schema': {'type': 'string'}
        },
        'bucket_destination': {
            'title': 'Bucket destination',
            'description': 'S3 bucket destination URI where outputs are stored.',
            'schema': {'type': 'string'}
        },
        'debug': {
            'title': 'Debug',
            'description': 'Enable debug mode',
            'schema': {'type': 'boolean', 'default': False}
        }
    },
    'outputs': {
        'status': {
            'title': 'Status',
            'description': 'Status of the process execution',
            'schema': {'type': 'string'}
        },
        's3_uri': {
            'title': 'S3 URI',
            'description': 'S3 URI of the merged multi-band raster (and optional points GeoJSON)',
            'schema': {'type': 'string'}
        },
        'data': {
            'title': 'Time series dataset',
            'description': 'Time series data in the requested out_format',
            'schema': {'type': 'object'}
        }
    },
    'example': {
        "inputs": {
            "debug": True,
            "token": "ABC123XYZ666",
            "lat_range": [44, 44.5],
            "long_range": [12.2, 12.8],
            "time_range": ["2025-01-21T08:00:00.000", "2025-01-22T23:10:00.000"],
            "out_format": "netcdf",
            "bucket_source": "s3://saferplaces.co/packages/process-adriac-hub/ingestor/",
            "bucket_destination": "s3://saferplaces.co/packages/process-adriac-hub/retriever/"
        }
    }
}

# -----------------------------------------------------------------------------

class AdriacRetrieverProcessor(BaseProcessor):
    """ADRIAC sea level retriever process plugin"""

    name = 'AdriacRetrieverProcessor'

    def __init__(self, processor_def):
        super().__init__(processor_def, PROCESS_METADATA)


    def argument_validation(self, data):
        token = data.get('token', None)
        debug = data.get('debug', False)

        if token is None or token != os.getenv("INT_API_TOKEN", "token"):
            raise StatusException(StatusException.DENIED, 'ACCESS DENIED: wrong token')

        if not isinstance(debug, bool):
            raise StatusException(StatusException.INVALID, 'debug must be a boolean')

        if debug:
            set_log_debug()


    def execute(self, data):
        mimetype = 'application/json'
        outputs = {}

        AdriacRetriever = _AdriacRetriever()
        AdriacRetriever._set_tmp_data_folder(
            os.path.join(AdriacRetriever._tmp_data_folder, str(uuid.uuid4()))
        )

        try:
            self.argument_validation(data)
            Logger.debug('Validated process parameters')

            outputs = AdriacRetriever.run(**data)

        except StatusException as err:
            outputs = {'status': err.status, 'message': str(err)}
        except Exception as err:
            outputs = {'status': StatusException.ERROR, 'message': str(err)}
            raise ProcessorExecuteError(str(err))

        finally:
            filesystem.rmdir(AdriacRetriever._tmp_data_folder)
            Logger.debug(f'Removed temporary data folder: {AdriacRetriever._tmp_data_folder}')

        return mimetype, outputs


    def __repr__(self):
        return f'<AdriacRetrieverProcessor> {self.name}'
