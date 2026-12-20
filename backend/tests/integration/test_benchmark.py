import pytest

from citizen_support.retrieval.benchmark import compare

pytestmark = pytest.mark.integration


async def test_temporary_benchmark_respects_cached_vectors(knowledge_index, tmp_path):
    cold = await compare(cache=tmp_path)
    hot = await compare(cache=tmp_path)
    assert cold["demo"] and cold["samples"]["embedding"] == 20
    assert hot["samples"]["embedding"] == 0
    assert cold["revision"] == hot["revision"]
    assert cold["scores"]["rare"] == hot["scores"]["rare"]
    assert cold["hnsw_bytes"] > 0
