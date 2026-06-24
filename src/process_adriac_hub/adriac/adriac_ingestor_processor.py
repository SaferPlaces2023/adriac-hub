# -----------------------------------------------------------------------------
# License:
# Copyright (c) 2025 Gecosistema S.r.l.
#
# Name:        adriac_ingestor_processor.py
# Purpose:     PyGeoAPI processor wrapper for the ADRIAC sea level ingestor
# -----------------------------------------------------------------------------

import os
import uuid

from pygeoapi.process.base import BaseProcessor, ProcessorExecuteError

from ..cli.module_log import Logger, set_log_debug
from ..utils import filesystem
from ..utils.status_exception import StatusException

from .adriac_ingestor import _AdriacIngestor

# -----------------------------------------------------------------------------

PROCESS_METADATA = {
    'version': '0.2.0',
    'id': 'adriac-ingestor-process',
    'title': {
        'en': 'ADRIAC Sea Level Ingestor Process',
    },
    'description': {
        'en': 'Collect sea level forecast data from ADRIAC and upload daily NetCDF files to S3'
    },
    'jobControlOptions': ['sync-execute', 'async-execute'],
    'keywords': ['adriac', 'ingestor', 'sea level'],
    'inputs': {
        'token': {
            'title': 'Secret token',
            'description': 'Authentication token',
            'schema': {'type': 'string'}
        },
        'forecast_run': {
            'title': 'Forecast run',
            'description': 'ADRIAC forecast run(s) as ISO date string(s) at 00:00:00. If not provided, all available runs from the last week are used.',
            'schema': {'type': 'string'}
        },
        'strict_time_range': {
            'title': 'Strict time range',
            'description': 'If true, fail unless every requested forecast run is available. Default false.',
            'schema': {'type': 'boolean'}
        },
        'bucket_destination': {
            'title': 'Bucket destination',
            'description': 'S3 bucket destination URI where the daily NetCDF files are stored.',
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
        'collected_data': {
            'title': 'Collected data',
            'description': 'List of collected daily datasets with date and S3 URI',
            'schema': {'type': 'array'}
        }
    },
    'example': {
        "inputs": {
            "token": "ABC123XYZ666",
            "debug": True,
            "forecast_run": "2025-03-18T00:00:00",
            "bucket_destination": "s3://saferplaces.co/packages/process-adriac-hub/ingestor/"
        }
    }
}

# -----------------------------------------------------------------------------

class AdriacIngestorProcessor(BaseProcessor):
    """ADRIAC sea level ingestor process plugin"""

    name = 'AdriacIngestorProcessor'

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

        AdriacIngestor = _AdriacIngestor()
        AdriacIngestor._set_tmp_data_folder(
            os.path.join(AdriacIngestor._tmp_data_folder, str(uuid.uuid4()))
        )

        try:
            self.argument_validation(data)
            Logger.debug('Validated process parameters')

            outputs = AdriacIngestor.run(**data)

        except StatusException as err:
            outputs = {'status': err.status, 'message': str(err)}
        except Exception as err:
            outputs = {'status': StatusException.ERROR, 'message': str(err)}
            raise ProcessorExecuteError(str(err))

        finally:
            filesystem.rmdir(AdriacIngestor._tmp_data_folder)
            Logger.debug(f'Removed temporary data folder: {AdriacIngestor._tmp_data_folder}')

        return mimetype, outputs


    def __repr__(self):
        return f'<AdriacIngestorProcessor> {self.name}'
