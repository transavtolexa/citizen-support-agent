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
    _approved(auditor)
    assert coordinator.post("runs/holdout/seal", json={"role": "audit"}).status_code == 422
    assert user.get("work").status_code == 409
    assert coordinator.get("runs/holdout/export/audit.jsonl").status_code == 404
    assert "Неполный источник" in coordinator.get("runs/holdout/export/unresolved.jsonl").text


def _approved(auditor: TestClient) -> None:
    item = auditor.post("next").json()["current"]
    assert auditor.post(
        "submit",
        json=dict(
            id=item["id"], classification=True, decisions=True, evidence=True, clarification=True
        ),
    ).is_success


def test_research_control_requires_a_sealed_audit(coordinator: TestClient) -> None:
    assert coordinator.post("runs", json={"name": "holdout", "split": "control"}).is_success
    auditor = start_role(coordinator, "audit", "A", "holdout")
    user = invite(coordinator, "manual", "M", "holdout")
    for _ in range(2):
        _approved(auditor)
    assert coordinator.post("runs/holdout/assign", json={"role": "manual"}).status_code == 409
    assert user.get("work").status_code == 409
    assert coordinator.post("runs/holdout/seal", json={"role": "audit"}).json()["ready"] == [
        "audit"
    ]
    assert coordinator.post("runs/holdout/assign", json={"role": "manual"}).is_success
    assert user.post("next").json()["current"]["user"].startswith("Вопрос")
    assert coordinator.post("runs/holdout/blind", json={"modes": ["manual"]}).status_code == 409
    file = "runs/holdout/export/audit.jsonl"
    assert coordinator.get(file).is_success
    assert user.get(file).status_code == 403
    assert auditor.get(file).status_code == 403
    assert user.post("runs/holdout/assign", json={"role": "audit"}).status_code == 403
    with store.connection(write=True) as db:
        db.execute("DELETE FROM files WHERE file='audit.jsonl'")
    assert user.get("work").status_code == 409


def _complete_manual(coordinator: TestClient) -> TestClient:
    user = start_role(coordinator, "manual", "M1")
    url = "runs/sample/seal"
    assert coordinator.post(url, json={"role": "manual"}).status_code == 409
    for _ in range(2):
        item = user.post("next").json()["current"]
        assert user.post("submit", json=human_answer(item["id"])).is_success
    assert user.get("work").json() == {"total": 2, "done": 2, "current": None}
    assert coordinator.post(url, json={"role": "manual"}).json()["ready"] == ["manual"]
    assert coordinator.post(url, json={"role": "manual"}).status_code == 409
    return user


def _verdict(ticket: str) -> dict:
    match = dict(
        goal=1,
        task_id=1,
        correct=True,
        complete=True,
        handoff=True,
        classification=True,
        supported=True,
        understandable=True,
    )
    return dict(
        id=ticket,
        matches=[match],
        useful_turn=1,
        solved=True,
        specialist_seconds=None,
        disputed=False,
    )


def test_research_blind_dispute_and_final_exports(coordinator: TestClient) -> None:
    worker = _complete_manual(coordinator)
    export = "runs/sample/export/"
    for file in ("submissions.jsonl", "timing.jsonl", "manual.jsonl"):
        assert worker.get(export + file).status_code == 403
        assert coordinator.get(export + file).is_success
    assert "retrieved" not in coordinator.get(export + "submissions.jsonl").text
    modes = {"modes": ["manual"]}
    with store.launch_lock():
        assert coordinator.post("runs/sample/blind", json=modes).status_code == 409
        assert not (store.name_path("sample") / "key.json").exists()
    assert coordinator.post("runs/sample/blind", json=modes).is_success
    assert coordinator.post("runs/sample/blind", json=modes).status_code == 409
    assert coordinator.get(export + "key.json").status_code == 404
    assert coordinator.get(export + "review/items.jsonl").status_code == 404
    assert (
        coordinator.post(
            "runs/sample/participants", json={"name": "m1", "role": "review"}
        ).status_code
        == 409
    )
    reviewer = start_role(coordinator, "review", "R1")
    item = reviewer.post("next").json()["current"]
    assert item["reference"]["tasks"][0]["facts"] == GOAL.facts
    # The opaque 24-byte ticket can contain "M1" by chance. Check its shape
    # separately and keep the disclosure check over the entire review payload.
    assert isinstance(item["id"], str) and len(item["id"]) == 32
    payload = {key: value for key, value in item.items() if key != "id"}
    assert all(
        key not in str(payload)
        for key in ("seconds", "usage", "manual", "blind_id", "retrieved", "mode", "M1")
    )
    verdict = _verdict(item["id"])
    assert reviewer.post("submit", json={**verdict, "useful_turn": 2}).status_code == 422
    assert reviewer.post("submit", json={**verdict, "disputed": True}).status_code == 422
    dispute = {**verdict, "disputed": True, "notes": "Нужна вторая оценка"}
    assert reviewer.post("submit", json=dispute).is_success
    assert coordinator.post("runs/sample/assign", json={"role": "review"}).status_code == 409
    second = reviewer.post("next").json()["current"]
    assert reviewer.post("submit", json=_verdict(second["id"])).is_success
    assert coordinator.get("runs").json()[0]["disputed"] == 1
    assert coordinator.post("runs/sample/seal", json={"role": "review"}).status_code == 409
    judge = start_role(coordinator, "review", "R2")
    disputed = judge.post("next").json()["current"]
    assert disputed["dispute"] and disputed["turns"] == item["turns"]
    assert "Нужна вторая оценка" not in str(disputed)
    assert judge.post("submit", json={**dispute, "id": disputed["id"]}).status_code == 422
    decision = _verdict(disputed["id"])
    decision["matches"][0]["complete"] = False
    assert judge.post("submit", json=decision).is_success
    assert coordinator.post("runs/sample/seal", json={"role": "review"}).is_success
    assert reviewer.get(export + "report.json").status_code == 403
    report = coordinator.get(export + "report.json").json()["metrics"]["manual"]
    assert report["all"]["accuracy"]["value"] == 1
    assert report["all"]["correct_automation"]["value"] == 0
    assert report["all"]["answer_accuracy"]["value"] == 0.5
    assert report["groups"]["reference"]["answer_completeness"]["value"] == 0.5
    assert "answer_completeness" in coordinator.get(export + "report.csv").text
    assert "50,0 %" in coordinator.get(export + "report.svg").text
    assert "Нужна вторая оценка" in coordinator.get(export + "checks.jsonl").text
    assert len(coordinator.get(export + "ratings.jsonl").text.splitlines()) == 2
    (store.name_path("sample") / "report.csv").write_text("edited")
    assert coordinator.get(export + "report.json").status_code == 409


def test_research_import_is_validated_atomic_and_immutable(coordinator: TestClient) -> None:
    import json

    _complete_manual(coordinator)
    file = "submissions.jsonl"
    rows = coordinator.get("runs/sample/export/" + file).text.splitlines()
    assert coordinator.post("runs", json={"name": "another", "split": "dev"}).is_success
    url = "runs/another/import"
    for content in ("invalid", rows[0], rows[0] + "\n" + rows[0]):
        response = coordinator.post(url, json={"file": file, "content": content})
        assert response.status_code == 422
        assert not (store.name_path("another") / file).exists()
    assert coordinator.post(url, json={"file": file, "content": "\n".join(rows)}).is_success
    assert coordinator.post(url, json={"file": file, "content": "\n".join(rows)}).status_code == 409
    assert coordinator.post("runs/another/blind", json={"modes": ["manual"]}).is_success
    packets = store.jsonl(store.name_path("another") / "review/items.jsonl")
    reviews = [
        dict(blind_id=row["blind_id"], matches=[], solved=False, useful_turn=None)
        for row in packets
    ]
    for count, status in ((1, 422), (2, 200), (2, 409)):
        data = "\n".join(json.dumps(r) for r in reviews[:count])
        assert (
            coordinator.post(url, json={"file": "ratings.jsonl", "content": data}).status_code
            == status
        )
    metrics = coordinator.get("runs/another/export/report.json").json()["metrics"]
    assert metrics["manual"]["all"]["answer_accuracy"]["value"] == 0


def test_research_registered_three_mode_trial_and_replay(coordinator: TestClient) -> None:
    _complete_manual(coordinator)
    path = store.name_path("sample")
    with store.connection(write=True) as db:
        # Same fixture dialogue, different metadata. Neither reaches blinded judgments.
        rows = store.jsonl(path / "manual.jsonl")
        for mode in ("agent", "chat"):
            for row in rows:
                row["turns"][0]["tasks"][0]["retrieved"] = ["letter"]
                row["turns"][0]["operator_seconds"] = None
                row["usage"] = {"tokens": 7}
            protocol.write(path / f"{mode}.jsonl", rows)
            store.register(db, path, f"{mode}.jsonl")
    modes = {"modes": ["manual", "chat", "agent"]}
    assert coordinator.post("runs/sample/blind", json=modes).is_success
    assert coordinator.post("runs/sample/blind", json=modes).status_code == 409
    judge = start_role(coordinator, "review", "R1")
    turns = {}
    for _ in range(6):
        item = judge.post("next").json()["current"]
        case = item["reference"]["id"]
        assert turns.setdefault(case, item["turns"]) == item["turns"]
        assert judge.post("submit", json=_verdict(item["id"])).is_success
    final = coordinator.post("runs/sample/seal", json={"role": "review"}).json()
    assert {"report.csv", "report.json", "report.svg", "ratings.jsonl"} <= set(final["files"])
    report = coordinator.get("runs/sample/export/report.json").json()["metrics"]
    assert report.keys() == {"manual", "chat", "agent"}
    assert report["agent"]["all"]["correct_automation"]["value"] == 1
    assert report["manual"]["all"]["correct_automation"]["value"] == 0


def test_research_external_audit_is_bound_to_the_dataset(coordinator: TestClient) -> None:
    import json

    assert coordinator.post("runs", json={"name": "holdout", "split": "control"}).is_success
    audit = [
        dict(
            id=f"c-{i}",
            task_count=1,
            reviewer="Verifier",
            classification=True,
            decisions=True,
            evidence=True,
            clarification=True,
        )
        for i in range(2)
    ]
    dataset_hash = coordinator.get("runs").json()[0]["spec"]["dataset"]
    for checksum, status in (("bad", 422), (dataset_hash, 200), (dataset_hash, 409)):
        data = "\n".join(json.dumps(dict(row, dataset_sha256=checksum)) for row in audit)
        payload = {"file": "audit.jsonl", "content": data}
        assert coordinator.post("runs/holdout/import", json=payload).status_code == status
    user = start_role(coordinator, "manual", "M", "holdout")
    assert user.get("materials").is_success


def test_experiment_launch_requires_access_confirmation_and_real_setup(coordinator: TestClient):
    uri = "runs/sample/auto"
    body = dict(mode="chat", confirmed=True, limit_rub=4)
    state = coordinator.get(uri).json()
    assert not state["enabled"] and state["modes"]["chat"]["estimate_rub"] > 0
    assert coordinator.post(uri, json=body).status_code == 409
    for patch in (
        dict(confirmed=False),
        dict(confirmed="true"),
        dict(limit_rub=2.99),
        dict(limit_rub=81),
        dict(mode="manual"),
    ):
        assert coordinator.post(uri, json=body | patch).status_code == 422
    member = invite(coordinator, "manual", "M")
    assert member.post(uri, json=body).status_code == 403
    assert member.get(uri).status_code == member.get(uri + ".csv").status_code == 403
    assert coordinator.post("runs", json={"name": "closed", "split": "control"}).is_success
    assert coordinator.post("runs/closed/auto", json=body).status_code == 409


def test_single_metered_job_and_write_once_results(coordinator: TestClient, monkeypatch, tmp_path):
    import asyncio
    import time

    from pydantic import SecretStr

    from citizen_support.core.config import settings
    from citizen_support.integrations import budget
    from evaluation.schema import Result

    ledger = tmp_path / "ledger"
    monkeypatch.setattr(settings, "cloud_ledger_file", ledger)
    monkeypatch.setattr(settings, "llm_api_key", SecretStr("fixture"))
    monkeypatch.setattr(settings, "embedding_api_key", SecretStr("fixture"))
    assert coordinator.post("runs", json={"name": "guarded", "split": "dev"}).is_success
    uri = "runs/guarded/auto"
    body = dict(mode="agent", confirmed=True, limit_rub=3)
    calls = []

    async def fake(case, *args, **kwargs):
        calls.append(case.id)
        await asyncio.sleep(0.075)
        ticket = budget.reserve(ledger, budget.GPT)
        with pytest.raises(budget.BudgetError):
            budget.reserve(ledger, budget.GPT)
        budget.settle(ledger, ticket, 50, 5, 500)
        return Result(id=case.id, turns=[], error="TimeoutError", cost_rub=0.001)

    monkeypatch.setattr(protocol, "run_case", fake)
    assert coordinator.get(uri).json()["enabled"] and not calls
    assert coordinator.post(uri, json=body).status_code == 202
    assert coordinator.post(uri, json=body | dict(mode="chat")).status_code == 409
    for _ in range(100):
        state = coordinator.get(uri).json()["modes"]["agent"]
        if state["status"] == "done":
            break
        time.sleep(0.02)
    assert state["status"] == "done" and state["processed"] == 2
    assert state["metrics"]["errors"] == 2 and len(calls) == 2
    assert "agent,errors,2" in coordinator.get(uri + ".csv").text
    assert coordinator.post(uri, json=body).status_code == 409
    assert coordinator.post(uri, json=body | dict(mode="chat", limit_rub=80)).status_code == 409
    (store.name_path("guarded") / "agent.jsonl").write_text("")
    assert coordinator.get(uri).status_code == 409


def test_usability_sessions_need_no_model_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(store, "ROOT", tmp_path / "research")
    with TestClient(app, base_url=URL, headers=HEADERS) as client:
        pwd = (store.ROOT / "coordinator_password").read_text().strip()
        assert client.post("login", json={"password": pwd}).is_success
        assert client.get("runs").json() == []
        empty = client.get("usability").json()
        assert empty["observations"] == [] and empty["all"]["success_rate"] is None
        assert empty["all"]["mean_seconds"] is None and empty["groups"]["operator"]["n"] == 0
        row = dict(
            session="S-ADF48451",
            role="citizen",
            device="desktop",
            task="source",
            outcome="success",
            seconds=8,
            ease=4,
        )
        assert client.post("usability", json=row).is_success
        assert client.post("usability", json=row).status_code == 409
        for changes in (dict(task="ask", device="mobile"), dict(task="reply", role="operator")):
            assert client.post("usability", json=row | changes).status_code == 409
        assert client.post(
            "usability", json=row | dict(task="ask", outcome="assisted", seconds=12, ease=None)
        ).is_success
    # A service restart must keep the original measurements on the volume.
    with TestClient(app, base_url=URL, headers=HEADERS) as client:
        assert client.post("login", json={"password": pwd}).is_success
        data = client.get("usability").json()
        assert data["all"] == dict(
            n=2, sessions=1, success_rate=0.5, successes=1, mean_seconds=10, mean_ease=4, rated=1
        )
        assert data["groups"]["citizen"] == data["groups"]["desktop"] == data["all"]
        assert data["groups"]["source"]["success_rate"] == 1
        assert data["groups"]["ask"]["mean_ease"] is None


def test_usability_authorization_and_input_contract(coordinator: TestClient) -> None:
    member = invite(coordinator, "manual", "M")
    row = dict(
        session="S-70AD7FAB",
        role="operator",
        device="mobile",
        task="verify",
        outcome="failed",
        seconds=20.5,
        ease=None,
    )
    assert member.get("usability").status_code == 403
    assert member.get("usability.csv").status_code == 403
    assert member.post("usability", json=row).status_code == 403
    assert member.post("usability/import", json={"content": "bad"}).status_code == 403
    for changes in (
        dict(session="Name"),
        dict(task="call"),
        dict(notes="secret"),
        dict(ease=0),
        dict(ease=6),
        dict(seconds=0),
        dict(seconds=True),
        dict(seconds=86401),
    ):
        response = coordinator.post("usability", json=row | changes)
        assert response.status_code == 422 and "secret" not in response.text
    data = coordinator.post("usability", json=row).json()
    assert data["groups"]["mobile"]["success_rate"] == 0
    assert data["groups"]["operator"]["mean_seconds"] == 20.5


def test_usability_csv_validates_the_whole_batch(coordinator: TestClient) -> None:
    url = "usability/import"
    header = coordinator.get("usability.csv").content.decode("utf-8-sig")
    assert header == "session,role,device,task,outcome,seconds,ease\r\n"
    first = "S-123ABCDE,operator,desktop,keyboard,success,11.5,4\r\n"
    second = "S-FEEDABBA,citizen,mobile,history,failed,21.5,\r\n"
    for content, code in (
        (header, 422),
        (header + first + first, 409),
        (header + first + second.replace("21.5", "nan"), 422),
        (header + first + second.replace("history", "=SUM(1)"), 422),
        (header + first + second.replace("failed", "failed,x"), 422),
    ):
        assert coordinator.post(url, json={"content": content}).status_code == code
        assert coordinator.get("usability").json()["observations"] == []
    content = "\ufeff" + header + first + second
    data = coordinator.post(url, json={"content": content}).json()
    assert data["all"]["sessions"] == data["all"]["n"] == 2
    assert coordinator.get("usability.csv").content.decode("utf-8") == content
    assert coordinator.post(url, json={"content": content}).status_code == 409


def _legacy_ratings(path: Path) -> dict[str, str]:
    import json

    rows = []
    for item in store.jsonl(path / "review/items.jsonl"):
        match = dict(goal=1, task_id=1, correct=True, supported=True, understandable=True)
        if rows:  # Exactly one missing judgment in a packet of otherwise valid ratings.
            match["complete"] = True
        rows.append(
            json.dumps(dict(blind_id=item["blind_id"], matches=[match], solved=True, useful_turn=1))
        )
    return {"file": "ratings.jsonl", "content": "\n".join(rows)}


def test_legacy_dev_rating_does_not_inflate_accuracy_or_automation(coordinator: TestClient) -> None:
    import csv

    _complete_manual(coordinator)
    path = store.name_path("sample")
    with store.connection(write=True) as db:
        protocol.write(path / "agent.jsonl", store.jsonl(path / "manual.jsonl"))
        store.register(db, path, "agent.jsonl")
    base = "runs/sample/"
    assert coordinator.post(base + "blind", json={"modes": ["agent"]}).is_success
    assert coordinator.post(base + "import", json=_legacy_ratings(path)).is_success
    url = base + "export/report."
    metrics = coordinator.get(url + "json").json()["metrics"]["agent"]
    for group in (metrics["all"], metrics["groups"]["reference"]):
        assert group["accuracy"]["value"] == group["automation"]["value"] == 1
        assert group["answer_completeness"] is group["correct_automation_in_scope"] is None
        for field in ("answer_accuracy", "correct_automation"):
            assert group[field] is group["intervals_95"][field] is None
    rows = csv.DictReader(coordinator.get(url + "csv").text.splitlines())
    uncertain = [row for row in rows if row["metric"] == "correct_automation"]
    assert len(uncertain) == 2 and all(row["value"] == row["high_95"] == "" for row in uncertain)
    assert "—" in coordinator.get(url + "svg").text


def test_control_metrics_stay_hidden_until_independent_review(coordinator: TestClient) -> None:
    from evaluation.experiments import review

    base = "runs/holdout/"
    assert coordinator.post("runs", json={"name": "holdout", "split": "control"}).is_success
    path = store.name_path("holdout")
    with pytest.raises(FileNotFoundError, match="audit"):
        review.blind(path, ["manual"])
    with pytest.raises(FileNotFoundError, match="audit"):
        protocol.import_human(path, path / "input", preview=True)
    auditor = start_role(coordinator, "audit", "A", "holdout")
    for _ in range(2):
        _approved(auditor)
    assert coordinator.post(base + "seal", json={"role": "audit"}).is_success
    worker = start_role(coordinator, "manual", "M", "holdout")
    for _ in range(2):
        item = worker.post("next").json()["current"]
        assert worker.post("submit", json=human_answer(item["id"])).is_success
    assert coordinator.post(base + "seal", json={"role": "manual"}).is_success
    with pytest.raises(ValueError, match="all three"):
        review.blind(path, ["manual"])
    assert not (path / "review").exists()
    # Synthetic copies check publication boundaries, no model calls or real holdout.
    for mode in ("agent", "chat"):
        file = f"{mode}.jsonl"
        with store.connection(write=True) as db:
            protocol.write(path / file, store.jsonl(path / "manual.jsonl"))
            store.register(db, path, file)
        status = coordinator.get(base + "auto").json()["modes"][mode]
        assert status["status"] == "done" and status["metrics"] is None
        assert coordinator.get(base + "auto.csv").status_code == 409
        assert file not in coordinator.get("runs").json()[0]["files"]
        assert coordinator.get(base + "export/" + file).status_code == 404
    assert coordinator.post(base + "blind", json={"modes": ["manual", "chat", "agent"]}).is_success
    assert coordinator.get(base + "auto.csv").status_code == 409
    assert coordinator.post(base + "import", json=_legacy_ratings(path)).status_code == 422
    assert coordinator.get(base + "auto.csv").status_code == 409
    assert not (path / "ratings.jsonl").exists() and not (path / "report.json").exists()
    judge = start_role(coordinator, "review", "R", "holdout")
    for _ in range(6):
        item = judge.post("next").json()["current"]
        assert judge.post("submit", json=_verdict(item["id"])).is_success
    assert coordinator.post(base + "seal", json={"role": "review"}).is_success
    assert coordinator.get(base + "auto").json()["modes"]["chat"]["metrics"]["n"] == 2
    assert coordinator.get(base + "auto.csv").is_success
    assert coordinator.get(base + "export/chat.jsonl").is_success


async def test_cli_control_audit_and_per_mode_budget(
    coordinator: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sys

    from citizen_support.core.config import settings
    from citizen_support.integrations import budget
    from evaluation import __main__ as cli

    # The coordinator fixture redirects all references to two temporary cases.
    assert coordinator.get("runs").json()[0]["total"] == 2
    path = protocol.directory("holdout")
    args = ["evaluation", "prepare", "holdout", "--split", "control"]
    monkeypatch.setattr(sys, "argv", args)
    with pytest.raises(ValueError, match="--audit"):
        await cli.main()
    assert not path.exists()
    audit = tmp_path / "audit.jsonl"
    checksum = dataset.digest(tmp_path / "control.jsonl")
    protocol.write(
        audit,
        [
            dict(
                id=f"c-{i}",
                task_count=1,
                reviewer="Verifier",
                classification=True,
                decisions=True,
                evidence=True,
                clarification=True,
                dataset_sha256=checksum,
            )
            for i in range(2)
        ],
    )
    monkeypatch.setattr(settings, "cloud_ledger_file", tmp_path / "ledger")
    monkeypatch.setattr(sys, "argv", args + ["--audit", str(audit)])
    await cli.main()
    dataset.validate_audit("control", path / "audit.jsonl")
    assert protocol.manifest(path)["prices"] == list(budget.TARIFFS)
    args = ["evaluation", "auto", "holdout", "chat", "--confirm-control"]
    monkeypatch.setattr(sys, "argv", args)
    with pytest.raises(ValueError, match="--limit-rub"):
        await cli.main()
    for limit in (None, float("nan"), 3, 81):
        with pytest.raises(ValueError, match="бюджет"):
            protocol.check_control_budget(path, "chat", limit)
    protocol.check_control_budget(path, "chat", 3.12)
    # Enough for chat alone, insufficient for both outstanding modes.
    monkeypatch.setattr(budget, "held", lambda _: budget.LIMIT - 3_150_000_000)
    with pytest.raises(ValueError, match="бюджет"):
        protocol.check_control_budget(path, "chat", 3.12)
    assert not (path / "chat.partial").exists()
    (path / "agent.partial").touch()
    with pytest.raises(ValueError, match="прерван"):
        protocol.check_control_budget(path, "chat", 3.12)


def _interrupted_provider(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, list[str]]:
    from pydantic import SecretStr

    from citizen_support.core.config import settings
    from citizen_support.integrations import budget
    from evaluation.schema import Result

    ledger = tmp_path / "test-ledger.sqlite"
    monkeypatch.setattr(settings, "cloud_ledger_file", ledger)
    monkeypatch.setattr(settings, "llm_api_key", SecretStr("fixture"))
    monkeypatch.setattr(settings, "embedding_api_key", SecretStr("fixture"))
    monkeypatch.setattr(settings, "llm_model", budget.GPT)
    monkeypatch.setattr(settings, "embedding_model", budget.QWEN)
    calls = []

    async def fake(case, *args, **kwargs):
        calls.append(case.id)
        ticket = budget.reserve(ledger, budget.GPT)
        if len(calls) == 1:
            # Unknown usage: reserve the whole ticket, never settle it to zero.
            return Result(id=case.id, turns=[], error="CloudError", usage={"llm_calls": 1})
        budget.settle(ledger, ticket, 50, 5, 500)
        return Result(id=case.id, turns=[], error="TimeoutError", cost_rub=0.001)

    monkeypatch.setattr(protocol, "run_case", fake)
    return ledger, calls


def test_browser_resume_requires_fresh_consent_for_the_verified_prefix(
    coordinator: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import time

    from citizen_support.integrations import budget

    ledger, calls = _interrupted_provider(tmp_path, monkeypatch)
    assert coordinator.post("runs", json={"name": "paused", "split": "dev"}).is_success
    url = "runs/paused/auto"

    def settled():
        for _ in range(100):
            row = coordinator.get(url).json()["modes"]["chat"]
            if row["status"] != "running":
                return row
            time.sleep(0.02)
        pytest.fail("fixture job did not stop")

    launch = dict(mode="chat", confirmed=True, limit_rub=4)
    assert coordinator.post(url, json=launch).status_code == 202
    status = settled()
    assert status["status"] == "incomplete" and status["resumable"] and status["processed"] == 1
    assert status["estimate_rub"] == 0.06 and status["metrics"] is None
    assert coordinator.get("runs/paused/export/chat.jsonl").status_code == 404
    held = budget.held(ledger)
    assert held > 0 and calls == ["c-0"]
    for change in (
        {},
        {"resume": True},
        {"resume": True, "processed": 2},
        {"resume": True, "processed": 1, "limit_rub": 80},
    ):
        assert coordinator.post(url, json=launch | change).status_code == 409
    resume = launch | dict(resume=True, processed=1)
    assert coordinator.post(url, json=resume | dict(confirmed=False)).status_code == 422
    assert coordinator.post(url, json=resume).status_code == 202
    result = settled()
    assert result["status"] == "done" and result["processed"] == 2
    assert result["metrics"]["errors"] == 2 and result["metrics"]["cost_rub"] is None
    assert coordinator.post(url, json=resume).status_code == 409
    assert calls == ["c-0", "c-1"] and budget.held(ledger) > held
    records = store.jsonl(store.name_path("paused") / "chat.jsonl")
    assert [r["error"] for r in records] == ["CloudError", "TimeoutError"]


async def test_cli_resume_rejects_modified_partial_order_or_reservations(
    coordinator: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sqlite3
    import sys
    from contextlib import closing

    from citizen_support.core.config import settings
    from citizen_support.integrations import budget
    from evaluation import __main__ as cli

    ledger, calls = _interrupted_provider(tmp_path, monkeypatch)
    monkeypatch.setattr(sys, "argv", ["evaluation", "prepare", "interrupted"])
    await cli.main()
    path = protocol.directory("interrupted")
    args = ["evaluation", "auto", "interrupted", "chat"]
    monkeypatch.setattr(sys, "argv", args)
    with pytest.raises(ValueError, match="reservation"):
        await cli.main()
    with pytest.raises(FileExistsError):
        await cli.main()
    monkeypatch.setattr(sys, "argv", args + ["--resume"])
    with pytest.raises(ValueError, match="limit-rub"):
        await cli.main()
    monkeypatch.setattr(sys, "argv", args + ["--resume", "--limit-rub", "5"])
    pending = path / "chat.partial"
    saved = pending.read_bytes()
    for data in (saved[:-1], saved + saved, saved.replace(b"CloudError", b"WrongError")):
        pending.write_bytes(data)
        with pytest.raises(ValueError, match="checkpoint"):
            await cli.main()
    pending.write_bytes(saved)
    with monkeypatch.context() as patch:
        items = dataset.dataset("dev")
        patch.setattr(protocol, "dataset", lambda _: items[::-1])
        with pytest.raises(ValueError, match="order"):
            await cli.main()
    for rev in ("changed", "v1"):
        with monkeypatch.context() as patch:
            patch.setattr(protocol, "snapshot", AsyncMock(return_value=(rev, [])))
            with pytest.raises(ValueError, match="revision"):
                await cli.main()
    with monkeypatch.context() as patch:
        patch.setattr(budget, "TARIFFS", (1.0, 2.0, 3.0))
        with pytest.raises(ValueError, match="Rates"):
            await cli.main()
    with monkeypatch.context() as patch:
        patch.setattr(settings, "cloud_ledger_file", tmp_path / "other.sqlite")
        with pytest.raises(ValueError, match="checkpoint"):
            await cli.main()
    with monkeypatch.context() as patch:
        patch.setattr(protocol, "fingerprint", lambda: "new")
        with pytest.raises(ValueError, match="configuration"):
            await cli.main()
    with closing(sqlite3.connect(ledger)) as db:
        with db:
            db.execute("UPDATE charges SET reserved=reserved-1")
        with pytest.raises(ValueError, match="checkpoint"):
            await cli.main()
        with db:
            db.execute("UPDATE charges SET reserved=reserved+1")
    assert calls == ["c-0"] and not (path / "chat.jsonl").exists()
    await cli.main()
    assert calls == ["c-0", "c-1"] and (path / "chat.jsonl").read_bytes().startswith(saved)


async def test_resume_never_replays_an_inflight_attempt_or_control_run(
    coordinator: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    _interrupted_provider(tmp_path, monkeypatch)
    assert coordinator.post("runs", json={"name": "busy", "split": "dev"}).is_success
    assert coordinator.post("runs", json={"name": "closed", "split": "control"}).is_success
    path = store.name_path("busy")
    entered = asyncio.Event()
    calls = []

    async def wait(case, *args, **kwargs):
        calls.append(case.id)
        entered.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(protocol, "run_case", wait)
    job = asyncio.create_task(protocol.automatic(path, "chat"))
    await asyncio.wait_for(entered.wait(), timeout=3)
    with pytest.raises(BlockingIOError):
        await protocol.automatic(path, "chat", resume=True, limit_rub=4)
    job.cancel()
    with pytest.raises(asyncio.CancelledError):
        await job
    with pytest.raises(ValueError, match="checkpoint"):
        await protocol.automatic(path, "chat", resume=True, limit_rub=4)
    with pytest.raises(ValueError, match="dev"):
        await protocol.automatic(store.name_path("closed"), "chat", resume=True, limit_rub=4)
    assert calls == ["c-0"] and not (path / "chat.jsonl").exists()
