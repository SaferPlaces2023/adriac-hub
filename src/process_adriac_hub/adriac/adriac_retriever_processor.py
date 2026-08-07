# -----------------------------------------------------------------------------
# License:
# Copyright (c) 2025 Gecosistema S.r.l.
#
# Name:        adriac_retriever_processor.py
# Purpose:     PyGeoAPI processor wrapper for the ADRIAC sea level retriever
# -----------------------------------------------------------------------------

import os
import json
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
        
        # Dual-mode configuration — prefer per-processor var, fall back to shared ADRIAC_PROCESSOR_MODE
        processor_mode_raw = os.getenv('ADRIAC_RETRIEVER_PROCESSOR_MODE')
        processor_mode_fallback = os.getenv('ADRIAC_PROCESSOR_MODE')
        processor_mode_final = processor_mode_raw or processor_mode_fallback or 'local'
        self.processor_mode = processor_mode_final.lower()
        
        # Validate processor mode
        if self.processor_mode not in ['local', 'lambda']:
            Logger.debug(f'Invalid processor mode: {self.processor_mode}. Defaulting to local.')
            self.processor_mode = 'local'
        
        Logger.debug(f'ADRIAC Retriever: ADRIAC_RETRIEVER_PROCESSOR_MODE={processor_mode_raw}, ADRIAC_PROCESSOR_MODE={processor_mode_fallback}, resolved={self.processor_mode}')
        
        # Lambda configuration (only loaded if mode is lambda)
        self._lambda_client = None
        self._lambda_function_name = None
        self._lambda_region = None
        if self.processor_mode == 'lambda':
            self._lambda_function_name = os.getenv('ADRIAC_RETRIEVER_LAMBDA_FUNCTION_NAME')
            self._lambda_region = os.getenv('AWS_REGION') or os.getenv('AWS_DEFAULT_REGION') or 'us-east-1'
            Logger.debug(f'ADRIAC Retriever Lambda Config: function_name={self._lambda_function_name}, region={self._lambda_region}')
            if not self._lambda_function_name:
                raise StatusException(
                    StatusException.INVALID,
                    'ADRIAC_RETRIEVER_LAMBDA_FUNCTION_NAME environment variable is required when ADRIAC_RETRIEVER_PROCESSOR_MODE=lambda'
                )


    def argument_validation(self, data):
        token = data.get('token', None)
        debug = data.get('debug', False)

        if token is None or token != os.getenv("INT_API_TOKEN", "token"):
            raise StatusException(StatusException.DENIED, 'ACCESS DENIED: wrong token')

        if not isinstance(debug, bool):
            raise StatusException(StatusException.INVALID, 'debug must be a boolean')

        if debug:
            set_log_debug()

    def _get_lambda_client(self):
        """
        Get or create boto3 Lambda client (lazy initialization).
        """
        if self._lambda_client is None:
            try:
                import boto3
            except ImportError:
                raise StatusException(
                    StatusException.ERROR,
                    'boto3 is required for Lambda mode. Install it with: pip install boto3'
                )
            self._lambda_client = boto3.client('lambda', region_name=self._lambda_region)
        return self._lambda_client

    def _invoke_lambda(self, data):
        """
        Invoke Lambda function synchronously and return normalized response.
        """
        client = self._get_lambda_client()
        
        try:
            # Prepare payload
            payload = json.dumps(data)
            Logger.debug(f'[ADRIAC RETRIEVER] Invoking Lambda function: {self._lambda_function_name} in region {self._lambda_region}')
            
            # Invoke synchronously
            response = client.invoke(
                FunctionName=self._lambda_function_name,
                InvocationType='RequestResponse',
                Payload=payload
            )
            
            Logger.debug(f'[ADRIAC RETRIEVER] Lambda response status code: {response["StatusCode"]}')
            
            # Parse response
            if response['StatusCode'] != 200:
                raise StatusException(
                    StatusException.ERROR,
                    f'Lambda returned status code {response["StatusCode"]}'
                )
            
            # Extract FunctionResult
            result_payload = json.load(response['Payload'])
            Logger.debug(f'Lambda response: {result_payload}')
            
            # Handle Lambda response format: {statusCode, body: {result: ...}}
            if isinstance(result_payload, dict):
                if 'body' in result_payload and isinstance(result_payload['body'], dict):
                    return result_payload['body'].get('result', result_payload)
                elif 'result' in result_payload:
                    return result_payload['result']
                else:
                    return result_payload
            else:
                return result_payload
                
        except Exception as err:
            if isinstance(err, StatusException):
                raise
            raise StatusException(
                StatusException.ERROR,
                f'Lambda invocation failed: {str(err)}'
            )


    def execute(self, data):
        mimetype = 'application/json'
        outputs = {}
        cleanup_needed = False

        try:
            self.argument_validation(data)
            Logger.debug('Validated process parameters')

            # Execute based on processor mode
            if self.processor_mode == 'lambda':
                # Lambda mode: invoke external Lambda function
                Logger.debug(f'[ADRIAC RETRIEVER] Executing in LAMBDA mode (function={self._lambda_function_name})')
                outputs = self._invoke_lambda(data)
            else:
                # Local mode: run retriever locally (default, backward compatible)
                Logger.debug(f'[ADRIAC RETRIEVER] Executing in LOCAL mode')
                cleanup_needed = True
                
                AdriacRetriever = _AdriacRetriever()
                AdriacRetriever._set_tmp_data_folder(
                    os.path.join(AdriacRetriever._tmp_data_folder, str(uuid.uuid4()))
                )
                
                outputs = AdriacRetriever.run(**data)

        except StatusException as err:
            outputs = {'status': err.status, 'message': str(err)}
        except Exception as err:
            outputs = {'status': StatusException.ERROR, 'message': str(err)}
            raise ProcessorExecuteError(str(err))

        finally:
            # Clean up temporary data folder only in local mode
            if cleanup_needed:
                filesystem.rmdir(AdriacRetriever._tmp_data_folder)
                Logger.debug(f'Removed temporary data folder: {AdriacRetriever._tmp_data_folder}')

        return mimetype, outputs


    def __repr__(self):
        return f'<AdriacRetrieverProcessor> {self.name}'
