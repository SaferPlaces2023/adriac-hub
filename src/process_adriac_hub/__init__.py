from dotenv import load_dotenv
load_dotenv()

from .adriac import _AdriacIngestor, _AdriacRetriever
import importlib.util
if importlib.util.find_spec('pygeoapi') is not None:
    from .adriac import AdriacIngestorProcessor, AdriacRetrieverProcessor

from .main import run_adriac_ingestor, run_adriac_retriever
from .utils.strings import parse_event
