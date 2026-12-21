"""Research workspace contracts using only synthetic cases and a private temporary directory."""

from collections.abc import Iterator
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from evaluation import dataset
from evaluation.experiments import protocol
from evaluation.schema import Case, Goal
from evaluation.workspace import store
from evaluation.workspace.app import app

URL = "https://testserver/api/research/"
HEADERS = {"X-Research": "1"}
LINK = "https://www.nalog.gov.ru/"
GOAL = Goal(
    intent="Учебный пример",
    category="APPEALS",
    subcategory="APPEAL",
    priority="NORMAL",
    priority_reason="Учебная срочность",
    recipient="CITIZEN_APPEALS",
    decision="ANSWER",
    facts=["Только для эксперта"],
    evidence={"letter": "Абзац"},
)


@pytest.fixture()
def coordinator(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    # The control split is also a fixture, never read the real holdout in these tests.
    monkeypatch.setattr(store, "ROOT", tmp_path / "workspace")
    monkeypatch.setattr(dataset, "ROOT", tmp_path)
    monkeypatch.setattr(protocol, "ROOT", tmp_path)
    manifest = {}
    for split in ("dev", "control"):
        file = tmp_path / f"{split}.jsonl"
        protocol.write(
            file,
            [
                Case(
                    id=f"c-{i}",
                    family="internal",
                    group="reference",
                    prompt=f"Вопрос {i}",
                    tasks=[GOAL],
                )
                for i in range(2)
            ],
        )
        manifest[split] = {"sha256": dataset.digest(file), "groups": {"reference": 2}}
    protocol.save(tmp_path / "manifest.json", manifest)
    monkeypatch.setattr(
        protocol,
        "snapshot",
        AsyncMock(
            return_value=(
                "v1",
                [
                    dict(
                        code="letter",
                        section="Учебный раздел",
                        title="Документ",
                        url=LINK,
                        curated=False,
                        excerpt="Сведения",
                    ),
                ],
            )
        ),
    )
    with TestClient(app, base_url=URL, headers=HEADERS) as client:
        pwd = (store.ROOT / "coordinator_password").read_text().strip()
        assert client.post("login", json={"password": pwd}).is_success
        assert client.post("runs", json={"name": "sample", "split": "dev"}).is_success
        yield client


def invite(coordinator: TestClient, role: str, name: str, run: str = "sample") -> TestClient:
    code = coordinator.post(f"runs/{run}/participants", json={"name": name, "role": role})
    assert code.is_success
    client = TestClient(app, base_url=URL, headers=HEADERS)
    assert client.post("login", json=code.json()).json() == {"name": name, "run": run, "role": role}
    return client


def test_research_access_and_no_account_enumeration(coordinator: TestClient) -> None:
    public = TestClient(app, base_url=URL)
    assert public.get("health").is_success
    assert public.post("login", json={"password": "bad"}).status_code == 403
    assert public.get("runs").status_code == 403
    assert public.get("session").json()["role"] is None
    assert public.get("session").headers["cache-control"] == "private, no-store"
    assert coordinator.post("runs", json={"name": "../dir", "split": "dev"}).status_code == 422
    assert coordinator.post("runs", json={"name": "sample", "split": "dev"}).status_code == 409
    assert (
        "secret"
        not in coordinator.post("login", json={"password": "secret", "unexpected": True}).text
    )
    user = invite(coordinator, "manual", "M1")
    assert user.get("runs").status_code == 403
    assert (
        user.post("runs/sample/participants", json={"name": "x", "role": "audit"}).status_code
        == 403
    )
    assert (
        coordinator.post(
            "runs/sample/participants", json={"name": "M1", "role": "review"}
        ).status_code
        == 409
    )
    assert coordinator.post("runs/sample/revoke", json={"name": "M1"}).is_success
    assert user.get("session").json()["role"] is None
    assert coordinator.post("logout").is_success
    assert coordinator.get("runs").status_code == 403


def test_research_distribution_and_tamper_checks(coordinator: TestClient) -> None:
    for name in ("M1", "M2"):
        invite(coordinator, "manual", name)
    roster = coordinator.post("runs/sample/assign", json={"role": "manual"}).json()["participants"]
    assert [r["total"] for r in roster] == [1, 1]
    assert "secret" not in str(roster)
    assert coordinator.post("runs/sample/assign", json={"role": "manual"}).status_code == 409
    (store.name_path("sample") / "manual/corpus.jsonl").write_text("changed")
    assert coordinator.get("runs").status_code == 409


def test_research_control_gate(coordinator: TestClient) -> None:
    assert coordinator.post("runs", json={"name": "holdout", "split": "control"}).is_success
    invite(coordinator, "manual", "M", "holdout")
    assert coordinator.post("runs/holdout/assign", json={"role": "manual"}).status_code == 409
    invite(coordinator, "audit", "A", "holdout")
    assert coordinator.post("runs/holdout/assign", json={"role": "audit"}).is_success


def human_answer(ticket: str) -> dict:
    return {
        "id": ticket,
        "tasks": [
            {
                "task_id": 1,
                "category": "APPEALS",
                "subcategory": "APPEAL",
                "priority": "NORMAL",
                "priority_reason": "Общий вопрос",
                "recipient": "CITIZEN_APPEALS",
                "summary": "Обращение",
                "decision": "ANSWER",
                "reply": "Самостоятельная формулировка",
                "escalation_reason": None,
                "sources": [LINK],
            }
        ],
    }


def start_role(coordinator: TestClient, role: str, name: str, run: str = "sample") -> TestClient:
    person = invite(coordinator, role, name, run)
    assert coordinator.post(f"runs/{run}/assign", json={"role": role}).is_success
    assert person.get("work").json()["current"] is None
    return person


def test_research_participant_isolation_and_turn_replay(coordinator: TestClient) -> None:
    peer = invite(coordinator, "manual", "M1")
    user = start_role(coordinator, "manual", "M2")
    current = user.post("next").json()["current"]
    assert current.keys() == {"id", "draft", "user", "turns", "active", "dispute", "paused"}
    assert "Только для эксперта" not in str(current)
    assert user.get("materials").json()["documents"][0]["url"] == LINK
    assert "json" not in user.get("materials").json()["guide"].lower()
    other = peer.post("next").json()["current"]
    assert other["user"] != current["user"]
    assert peer.post("submit", json=human_answer(current["id"])).status_code == 409
    msg = human_answer(current["id"])
    msg["tasks"][0].update(decision="CLARIFY", reply="Какой год?", sources=[])
    second = user.post("submit", json=msg).json()["current"]
    assert second["id"] != current["id"] and second["user"] == "Не знаю."
    assert "retrieved" not in second["turns"][0]["tasks"][0]
    assert user.post("submit", json=msg).status_code == 409
    completed = human_answer(second["id"])
    assert user.post("submit", json=completed).json() == {"current": None, "total": 1, "done": 1}
    assert user.post("submit", json=completed).status_code == 409
    assert user.post("next").json()["current"] is None


def test_research_timer_drafts_and_revoked_tickets(
    coordinator: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json
    from types import SimpleNamespace

    from evaluation.workspace import participant

    clock = [100]
    monkeypatch.setattr(participant, "time", SimpleNamespace(time=lambda: clock[0]))
    user = start_role(coordinator, "manual", "M2")
    ticket = user.post("next").json()["current"]["id"]
    clock[0] += 180
    state = {
        "id": ticket,
        "draft": {"reply": "Текст 123456789012", "sources": [LINK]},
        "paused": True,
    }
    assert user.post("save", json=state).json() == {"active": 20}
    assert user.post("submit", json=human_answer(ticket)).status_code == 409
    clock[0] += 500
    current = user.post("next").json()["current"]
    assert "123456789012" not in current["draft"]["reply"]
    assert current["draft"]["sources"] == [LINK]
    clock[0] += 5
    assert user.post("submit", json=human_answer(ticket)).is_success
    with store.connection() as db:
        row = db.execute("SELECT result FROM assignments WHERE ticket=?", (ticket,)).fetchone()
        turn = json.loads(row[0])[0]
        assert turn["operator_seconds"] == 25
        assert turn["seconds"] == 185
    new = user.post("next").json()["current"]
    assert user.post("save", json={**state, "id": new["id"]}).is_success
    coordinator.post("runs/sample/revoke", json={"name": "M2"})
    assert user.get("work").status_code == 403
    other = start_role(coordinator, "manual", "M3")
    current = other.post("next").json()["current"]
    assert current["draft"] is None and current["id"] != new["id"]


def test_research_audit_separate_controls(coordinator: TestClient) -> None:
    assert coordinator.post("runs", json={"name": "holdout", "split": "control"}).is_success
    user = invite(coordinator, "manual", "M", "holdout")
    assert user.get("materials").status_code == 409
    auditor = start_role(coordinator, "audit", "A", "holdout")
    item = auditor.post("next").json()["current"]
    assert item["reference"]["tasks"][0]["facts"] == ["Только для эксперта"]
    assert auditor.post("submit", json=human_answer(item["id"])).status_code == 403
    verdict = dict(
        id=item["id"], classification=True, evidence=False, decisions=True, clarification=True
    )
    assert auditor.post("submit", json=verdict).status_code == 422
    assert auditor.post("submit", json={**verdict, "notes": "Неполный источник"}).is_success
    assert coordinator.get("runs").json()[0]["invalid_audits"] == 1
