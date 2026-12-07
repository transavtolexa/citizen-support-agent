from streamlit.testing.v1 import AppTest

from citizen_support.config import ROOT
from citizen_support.storage import AppealQueue


def test_form_runs_pipeline_and_saves_operator_decision(tmp_path, monkeypatch):
    path = tmp_path / "queue.sqlite3"
    monkeypatch.setenv("CITIZEN_DB_PATH", str(path))
    monkeypatch.setenv("CITIZEN_MODEL_MODE", "baseline")
    app = AppTest.from_file(str(ROOT / "app.py")).run()
    app.text_area[0].set_value("Как подать электронное обращение в ФНС? Почта test@example.com")
    app.button[0].click().run()
    assert not app.exception
    card = AppealQueue(path).cards()[0]
    assert card.result["status"] == "draft"
    assert card.result["sources"][0]["url"].startswith("https://")
    assert "test@example.com" not in card.result["masked_text"]

    app.text_area[1].set_value("Черновик проверен оператором.")
    app.selectbox[1].set_value("accepted")
    app.button[1].click().run()
    assert not app.exception
    reviewed = AppealQueue(path).cards()[0]
    assert reviewed.decision == "accepted"
    assert reviewed.draft == "Черновик проверен оператором."
    assert reviewed.result["draft"] == card.result["draft"]
