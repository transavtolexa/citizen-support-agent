"""Run manually on a disposable Compose project. No production config or model calls."""

import os
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx

ROOT = Path(__file__).resolve().parents[2]
PROJECT = "citizen-recovery-" + uuid4().hex[:12]
ENV = {
    **os.environ,
    "LLM_API_KEY": "",
    "EMBEDDING_API_KEY": "",
    "COMPOSE_PROJECT_NAME": PROJECT,
    "COMPOSE_PROFILES": "",
}
COMPOSE = [
    "docker",
    "compose",
    "--env-file",
    os.devnull,
    "--project-name",
    PROJECT,
    "-f",
    "compose.yaml",
    "-f",
    "tests/e2e/recovery.compose.yaml",
]
PSQL = ["exec", "-T", "db", "psql", "-XAtq", "-v", "ON_ERROR_STOP=1", "-U", "citizen"]
QUESTION = {"text": "Как узнать свой ИНН?"}


def compose(*args: str) -> str:
    result = subprocess.run(
        [*COMPOSE, *args],
        cwd=ROOT,
        env=ENV,
        check=True,
        text=True,
        stdout=subprocess.PIPE,
        timeout=300 if args[0] == "build" else 90,
    )
    return result.stdout.strip()


def sql(query: str) -> str:
    return compose(*PSQL, "-c", query)


def wait(check: Callable[[], bool], description: str, timeout: int = 45) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if check():
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.35)
    raise TimeoutError(description)


def ready(client: httpx.Client) -> bool:
    session = client.get("session").raise_for_status().json()
    assert session["simulation_only"] is True
    return bool(session["knowledge"]["state"] == "ready")


def post(client: httpx.Client, path: str, body: dict[str, str] | None = None, key: str = "") -> Any:
    headers = {"Idempotency-Key": key or str(uuid4())}
    return client.post(path, headers=headers, json=body or {}).raise_for_status().json()


def thread(client: httpx.Client, cid: int) -> dict[str, Any]:
    return client.get(f"conversations/{cid}/messages").raise_for_status().json()


def direct_handoff(client: httpx.Client) -> None:
    cid = post(client, "conversations")["id"]
    key = str(uuid4())
    for _ in range(2):
        post(client, f"conversations/{cid}/handoff", key=key)
    chat = thread(client, cid)
    assert chat["conversation"]["status"] == "waiting"
    assert [m["role"] for m in chat["items"]] == ["citizen", "system"]
    assert sql("SELECT count(*) FROM jobs") == "0"
    path = f"operator/appeals/{chat['conversation']['appeal_id']}"
    password = compose("exec", "-T", "api", "cat", "/run/citizen/operator_password")
    with httpx.Client(base_url=client.base_url, trust_env=False, timeout=10) as staff:
        post(staff, "operator/login", {"name": "Анна", "password": password})
        post(staff, path + "/claim")
        post(staff, path + "/messages", {"text": "Проверка прямого подключения."})
        post(staff, path + "/resolve")
    closed = thread(client, cid)
    assert closed["conversation"]["status"] == "closed"
    assert [m["role"] for m in closed["items"]].count("operator") == 1
    print("PASS direct handoff, claim and reply with no worker")


def verify_delivery(client: httpx.Client, cid: int, key: str) -> None:
    wait(lambda: thread(client, cid)["conversation"]["stage"] is None, "answer")
    post(client, f"conversations/{cid}/messages", QUESTION, key)
    items = thread(client, cid)["items"]
    assert [m["role"] for m in items] == ["citizen", "agent"]
    assert items[1]["sources"][0]["url"] == "https://service.nalog.ru/inn.do"
    assert sql(f"SELECT count(*) FROM appeals WHERE conversation_id={cid}") == "1"
    assert sql("SELECT count(*) FROM jobs") == "0"


def crash_during_publication(client: httpx.Client) -> int:
    cid = int(post(client, "conversations")["id"])
    key = str(uuid4())
    post(client, f"conversations/{cid}/messages", QUESTION, key)
    # Block the final transaction, not the queue. Killing the worker while it
    # holds a lease is deterministic even when a demo answer takes milliseconds.
    locks = "SELECT count(*) FROM pg_locks WHERE relation='tasks'::regclass"
    with subprocess.Popen(
        [*COMPOSE, *PSQL], cwd=ROOT, env=ENV, text=True, stdin=subprocess.PIPE
    ) as gate:
        assert gate.stdin
        try:
            gate.stdin.write("BEGIN; LOCK TABLE tasks IN ACCESS EXCLUSIVE MODE;\n")
            gate.stdin.flush()
            wait(lambda: sql(locks + " AND granted") == "1", "lock on tasks", 10)
            compose("up", "-d", "--no-deps", "--no-build", "--pull", "never", "worker")
            wait(lambda: sql(locks + " AND NOT granted") != "0", "worker at publication", 10)
            compose("kill", "-s", "SIGKILL", "worker")
        finally:
            gate.stdin.close()  # Roll back and release the lock.
    assert sql("SELECT attempt FROM jobs WHERE lease_until>now()") == "1"
    assert len(thread(client, cid)["items"]) == 1
    compose("start", "worker")
    verify_delivery(client, cid, key)
    print("PASS worker killed after claim, one reply after lease recovery")
    return cid


def database_outage(client: httpx.Client, previous: int) -> None:
    before = thread(client, previous)
    cid = int(post(client, "conversations")["id"])
    path = f"conversations/{cid}/messages"
    key = str(uuid4())
    compose("stop", "db")
    rejected = client.post(path, headers={"Idempotency-Key": key}, json=QUESTION)
    assert rejected.status_code == 503 and "detail" in rejected.json()
    compose("start", "db")
    wait(lambda: ready(client), "database recovery")
    assert thread(client, previous) == before
    assert not thread(client, cid)["items"]
    post(client, path, QUESTION, key)
    verify_delivery(client, cid, key)
    print("PASS PostgreSQL stop, HTTP 503, retained history, one reply after retry")


def main() -> None:
    if not __debug__:
        raise RuntimeError("Run without -O so that all assertions are enabled")
    print("Disposable project", PROJECT, flush=True)
    try:
        compose("build", "api", "frontend")
        compose("up", "-d", "--no-build", "--pull", "never", "frontend", "index")
        with httpx.Client(
            base_url="http://127.0.0.1:18089/api/v1/", trust_env=False, timeout=10
        ) as client:
            wait(lambda: ready(client), "demo index")
            direct_handoff(client)
            cid = crash_during_publication(client)
            database_outage(client, cid)
    finally:
        # A fresh random project name is mandatory. Never take a name from the caller.
        compose("down", "--volumes", "--rmi", "local")


if __name__ == "__main__":
    main()
