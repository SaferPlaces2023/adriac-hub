from process_adriac_hub import parse_event
from process_adriac_hub import run_adriac_ingestor, run_adriac_retriever


def ingestor_handler(event, context):
    """
    ingestor_handler - lambda function for the ADRIAC ingestor
    """
    kwargs = parse_event(event, run_adriac_ingestor)

    res = run_adriac_ingestor(**kwargs)

    return {
        "statusCode": 200,
        "body": {
            "result": res
        }
    }


def retriever_handler(event, context):
    """
    retriever_handler - lambda function for the ADRIAC retriever
    """
    kwargs = parse_event(event, run_adriac_retriever)

    res = run_adriac_retriever(**kwargs)

    return {
        "statusCode": 200,
        "body": {
            "result": res
        }
    }


if __name__ == "__main__":
    ingestor_event = {
        "forecast_run": "2025-03-18T00:00:00",
        "debug": "false"
    }
    print(ingestor_handler(ingestor_event, None))

    retriever_event = {
        "lat_range": "44.0,44.5",
        "long_range": "12.2,12.8",
        "time_range": "2025-01-21T08:00:00,2025-01-22T23:10:00",
        "out_format": "netcdf",
        "debug": "false"
    }
    print(retriever_handler(retriever_event, None))
