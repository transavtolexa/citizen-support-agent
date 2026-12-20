import json
from pathlib import Path

from citizen_support.api.main import app


def test_published_contract_matches_fastapi() -> None:
    assert app.openapi() == json.loads(Path("contracts/openapi.json").read_text())
