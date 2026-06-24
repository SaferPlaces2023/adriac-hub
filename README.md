# process-adriac-hub

Ingest and retrieve ADRIAC sea level forecast data.

This repository packages two AWS Lambda container functions:

- `adriac-ingestor` — collects sea level forecast data from the ARPAE ADRIAC
  OpenData service, reprojects it onto a regular EPSG:4326 grid and uploads daily
  NetCDF files to S3.
- `adriac-retriever` — reads the ingested NetCDF files from S3, builds a
  multi-band GeoTIFF (one band per timestamp) and an optional sample-point
  GeoJSON time series.

## Structure

```
src/process_adriac_hub/
  adriac/        # core ingestor/retriever classes + pygeoapi processors
  cli/           # logging helpers
  utils/         # filesystem, S3, status helpers
  main.py        # Click CLI entry points
lambda/          # AWS Lambda handlers
tests/           # offline wiring tests
```

## CLI

```bash
adriac-ingestor --forecast_run 2025-03-18T00:00:00 --bucket_destination s3://bucket/adriac/ingestor/
adriac-retriever --lat_range 44.0,44.5 --long_range 12.2,12.8 \
  --time_range 2025-01-21T08:00:00,2025-01-22T23:10:00 \
  --bucket_source s3://bucket/adriac/ingestor/ --bucket_destination s3://bucket/adriac/retriever/
```

## Processor mode

`ADRIAC_PROCESSOR_MODE` selects the writable working directory:

- `local` (default) — writes to the current working directory.
- `lambda` — writes only to the Lambda-writable `/tmp` filesystem.
