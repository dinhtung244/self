import pytest
from app import pronunciation

@pytest.fixture(autouse=True)
def isolate_dictionary_cache():
    with pronunciation._CACHE_LOCK:
        pronunciation._CACHE.clear()
    yield
    with pronunciation._CACHE_LOCK:
        pronunciation._CACHE.clear()
