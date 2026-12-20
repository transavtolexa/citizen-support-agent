import pytest
from pydantic import ValidationError

from citizen_support.core.config import Settings


def test_independent_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_API_KEY", "dummy-value")
    monkeypatch.setenv("EMBEDDING_API_KEY", "")
    assert Settings().demo
    monkeypatch.setenv("EMBEDDING_API_KEY", "dummy-value")
    assert not Settings().demo
    assert "dummy-value" not in repr(Settings())
    monkeypatch.setenv("CLOUD_PARALLELISM", "19")
    with pytest.raises(ValidationError):
        Settings()
