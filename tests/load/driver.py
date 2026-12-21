"""Fixed-rate HTTP submissions with real per-user SSE inside the isolated network."""

import asyncio
import json
import math
import os
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median
from typing import Any
from uuid import uuid4

import asyncpg  # type: ignore[import-untyped]
import httpx
from prometheus_client.parser import text_string_to_metric_families

API = "http://frontend/api/v1"
ROOT = Path("/results")
PROFILES = {
    "smoke": (50, 2, 10),
    "nominal": (1000, 2, 1800),
    "high": (3000, 10, 900),
    "stress": (5000, 30, 300),
    "burst": (1000, 0, 0),
    "tune": (1000, 10, 60),
}
QUESTIONS = [
    ("guide", "Как узнать ИНН?"),
    ("guide", "Как войти в личный кабинет?"),
    ("rag", "Куда обратиться за регистрационной картой для входа в личный кабинет ФНС?"),
    ("guide", "Как заплатить налог онлайн?"),
    ("guide", "Как подать 3-НДФЛ онлайн?"),
    ("compound", "Как узнать свой ИНН? Как войти в личный кабинет?"),
    ("rag", "Как отправить заявление на постановку на налоговый учёт по почте?"),
    ("guide", "Как записаться на приём в налоговую?"),
    ("guide", "Как получить вычет за обучение ребёнка в 2025 году?"),
    ("rag", "В какой валюте выплачивается переплата с ЕНС?"),
]
CLOCK = time.monotonic


def quantiles(data: list[float]) -> dict[str, Any]:
    if not data:
        return {"n": 0}
    ordered = sorted(data)
    return {
        "n": len(ordered),
        "p50": round(median(ordered), 2),
        "p95": round(ordered[math.ceil(0.95 * len(ordered)) - 1], 2),
        "p99": round(ordered[math.ceil(0.99 * len(ordered)) - 1], 2),
        "max": round(ordered[-1], 2),
    }


async def metrics(client: httpx.AsyncClient, service: str) -> dict[str, float]:
    response = await client.get(f"http://{service}/metrics")
    response.raise_for_status()
    counts: dict[str, float] = defaultdict(float)
    for family in text_string_to_metric_families(response.text):
        for sample in family.samples:
            if sample.name == "citizen_streams" or sample.name == "load_vector_lookups_total":
                counts[sample.name] += sample.value
            if sample.name in {"cloud_request_seconds_count", "cloud_request_seconds_sum"}:
                counts[sample.labels["operation"] + "_" + sample.name.rsplit("_", 1)[1]] += (
                    sample.value
                )
    return counts


class Driver:
    def __init__(self, client: httpx.AsyncClient, db: asyncpg.Connection):
        self.client = client
        self.db = db
        self.counters: Counter[str] = Counter()
        self.timings: dict[str, list[float]] = defaultdict(list)
        self.samples: list[dict[str, Any]] = []
        self.entries: list[tuple[str, int, asyncio.StreamReader, asyncio.StreamWriter]] = []

    async def request(
        self, method: str, path: str, cookie: str = "", **kwargs: Any
    ) -> httpx.Response:
        headers = {"Cookie": cookie} if cookie else {}
        if method == "POST":
            headers["Idempotency-Key"] = str(uuid4())
        # Fresh Request bypasses the shared client's cookie jar.
        return await self.client.send(httpx.Request(method, API + path, headers=headers, **kwargs))

    async def user(self) -> None:
        async with asyncio.timeout(15):
            guest = await self.request("GET", "/session")
            if not guest.json()["simulation_only"] or guest.json()["knowledge"]["state"] != "ready":
                raise RuntimeError("Demo index required")
            cookie = "citizen_guest=" + guest.cookies["citizen_guest"]
            created = await self.request("POST", "/conversations", cookie)
            created.raise_for_status()
            reader, writer = await asyncio.open_connection("frontend", 80)
            writer.write(
                (
                    "GET /api/v1/events HTTP/1.0\r\nHost: frontend\r\n"
                    f"Cookie: {cookie}\r\nAccept: text/event-stream\r\n\r\n"
                ).encode()
            )
            await writer.drain()
            header = await reader.readuntil(b"\r\n\r\n")
            if b" 200 " not in header.splitlines()[0] or b"text/event-stream" not in header:
                raise RuntimeError("SSE unavailable")
            await reader.readuntil(b"retry: 2000\n\n")
            self.entries.append((cookie, created.json()["id"], reader, writer))

    async def submit(self, i: int, target: float) -> None:
        cookie, cid, reader, _ = self.entries[i % len(self.entries)]
        kind, question = QUESTIONS[i % len(QUESTIONS)]
        path = f"/conversations/{cid}/messages"
        start = CLOCK()
        self.timings["launch_lag"].append(1000 * (start - target))
        self.counters["sent"] += 1
        try:
            async with asyncio.timeout(90):
                saved = await self.request("POST", path, cookie, json={"text": question})
                self.counters[str(saved.status_code)] += 1
                if saved.status_code != 200:
                    return
                self.timings["accepted"].append(1000 * (CLOCK() - start))
                while True:
                    line = await reader.readline()
                    if not line:
                        raise ConnectionError
                    if not line.startswith(b"data: "):
                        continue
                    event = json.loads(line[6:])
                    if event["conversation_id"] != cid:
                        raise RuntimeError("Wrong conversation")
                    if event["type"] == "message.failed":
                        self.counters["failed"] += 1
                        return
                    if event["type"] == "message.completed":
                        break
                before = CLOCK()
                history = await self.request("GET", path + "?limit=2", cookie)
                history.raise_for_status()
                result = history.json()
                now = CLOCK()
                self.timings["history"].append(1000 * (now - before))
                rows = result["items"]
                if (
                    len(rows) != 2
                    or rows[0]["text"] != question
                    or rows[1]["role"] != "agent"
                    or not rows[1]["sources"]
                ):
                    self.counters["unexpected"] += 1
                    return
                self.timings["reply"].append(1000 * (now - start))
                self.timings[kind].append(1000 * (now - start))
                self.counters["ok"] += 1
        except Exception as exc:
            self.counters[type(exc).__name__] += 1

    async def sample(self, start: float) -> int:
        row = await self.db.fetchrow("""
            SELECT (SELECT count(*) FROM jobs) AS jobs,
                (SELECT count(*) FROM jobs WHERE lease_until IS NULL) AS pending,
                (SELECT count(*) FROM cloud_slots WHERE expires>now()) AS slots,
                (SELECT count(*) FROM pg_stat_activity WHERE datname=current_database()) AS connections
        """)
        streams = (await metrics(self.client, "api:8000"))["citizen_streams"]
        self.samples.append(
            dict(row)
            | {
                "streams": streams,
                "at": round(CLOCK() - start, 3),
                "sent": self.counters["sent"],
                "ok": self.counters["ok"],
            }
        )
        if streams != len(self.entries):
            raise RuntimeError("SSE lost")
        return row["jobs"]

    async def database(self) -> dict[str, Any]:
        return dict(
            await self.db.fetchrow("""
            SELECT sum(calls)::bigint calls, sum(total_exec_time) ms,
                (SELECT count(*) FROM messages WHERE role='citizen') citizens,
                (SELECT count(*) FROM messages WHERE role='agent') agents,
                (SELECT count(*) FROM appeals) appeals
            FROM pg_stat_statements WHERE dbid=(SELECT oid FROM pg_database WHERE datname=current_database())
        """)
        )

    async def check_monitoring(self) -> dict[str, Any]:
        status = await self.client.get(
            "http://prometheus:9090/api/v1/query", params={"query": "up"}
        )
        targets = {s["metric"]["job"]: int(s["value"][1]) for s in status.json()["data"]["result"]}
        panel = await self.client.get("http://grafana:3000/api/dashboards/uid/citizen-service")
        panel.raise_for_status()
        result = {"targets": targets, "panels": len(panel.json()["dashboard"]["panels"])}
        if not result["panels"] or targets.get("api") != 1 or targets.get("worker") != 1:
            raise RuntimeError("Monitoring not ready")
        return result

    async def run(self, profile: str) -> dict[str, Any]:
        users, rps, duration = PROFILES[profile]
        planned = rps * duration if rps else users
        if await self.db.fetchval("SELECT count(*) FROM jobs"):
            raise RuntimeError("Queue not empty")
        for i in range(0, users, 20):
            await asyncio.gather(*(self.user() for _ in range(min(users - i, 20))))
            await asyncio.sleep(0.05)
        print("streams ready", len(self.entries), flush=True)
        for _ in range(10):
            try:
                monitoring = await self.check_monitoring()
                break
            except (RuntimeError, httpx.HTTPError):
                await asyncio.sleep(4)
        else:
            raise RuntimeError("Prometheus or Grafana not ready")
        await self.db.execute("CREATE EXTENSION IF NOT EXISTS pg_stat_statements")
        index = await self.db.fetchval(
            "SELECT count(*) FROM kb_chunk JOIN kb_document USING(version) WHERE active"
        )
        revision = await self.db.fetchval("SELECT revision FROM kb_status")
        initial = await self.database()
        base = await metrics(self.client, "worker:9100")
        waits = ROOT / "worker.tsv"
        offset = waits.stat().st_size
        start = CLOCK()
        next_sample = start + 2.0
        tasks = []
        await self.sample(start)
        for i in range(planned):
            if CLOCK() >= next_sample:
                await self.sample(start)
                next_sample = CLOCK() + 2
            target = start + (i / rps if rps else 0)
            if rps:
                await asyncio.sleep(max(0, target - CLOCK()))
                if CLOCK() - target > 1 / rps:
                    self.counters["dropped"] += 1
                    continue
            tasks.append(asyncio.create_task(self.submit(i, target)))
        schedule_end = CLOCK()
        if duration:
            await asyncio.sleep(max(0, start + duration - CLOCK()))
        batch = asyncio.gather(*tasks)
        drained = None
        while True:
            if not await self.sample(start):
                if drained is None:
                    drained = CLOCK()
                if batch.done():
                    break
            else:
                drained = None
            if CLOCK() - schedule_end > 120:
                raise TimeoutError("Queue not drained after 120s")
            await asyncio.sleep(0.25)
        await batch
        end = CLOCK()
        done = await self.database()
        snapshot = await metrics(self.client, "worker:9100")
        counters = {k: v - base.get(k, 0) for k, v in snapshot.items()}
        with waits.open() as f:
            f.seek(offset)
            wait_rows = [r.split() for r in f]
        self.timings["queue"] = [float(r[1]) * 1000 for r in wait_rows]
        delta = {k: done[k] - initial[k] for k in initial}
        counts = self.counters
        return dict(
            name=profile,
            users=users,
            rps=rps,
            duration=duration,
            planned=planned,
            index=index,
            revision=revision,
            elapsed=round(end - start, 3),
            launch_seconds=round(schedule_end - start, 3),
            accepted_per_s=round(counts["200"] / max(duration, schedule_end - start), 3)
            if rps
            else None,
            useful_per_s=round(counts["ok"] / (end - start), 3),
            recovery_s=round(drained - start, 3)
            if not rps
            else round(drained - start - duration, 3),
            errors_pct=round(100 * (1 - counts["ok"] / max(1, counts["sent"])), 3),
            timings={key: quantiles(series) for key, series in self.timings.items()},
            counts=counts,
            sql=delta,
            sql_mean_ms=round(delta["ms"] / delta["calls"], 4),
            duplicate_leases=len(wait_rows) - len({r[0] for r in wait_rows}),
            provider=counters,
            cache_hits=counters["load_vector_lookups_total"] - counters.get("embedding_count", 0),
            monitoring=monitoring,
            samples=self.samples,
        )


async def main(profile: str, label: str) -> None:
    if os.getenv("CLOUD_BASE_URL") != "http://127.0.0.1:1" or any(
        os.getenv(k) for k in ("LLM_API_KEY", "EMBEDDING_API_KEY")
    ):
        raise RuntimeError("This runner requires the offline stack")
    db = await asyncpg.connect("postgresql://citizen:citizen@db:5432/citizen")
    try:
        limits = httpx.Limits(max_connections=1050, max_keepalive_connections=40)
        async with httpx.AsyncClient(limits=limits, trust_env=False, timeout=20) as client:
            driver = Driver(client, db)
            try:
                result = await driver.run(profile)
                with (ROOT / f"{label}.json").open("x") as f:
                    json.dump(result, f)
                print(json.dumps({k: v for k, v in result.items() if k != "samples"}))
            finally:
                for *_, writer in driver.entries:
                    writer.close()
    finally:
        await db.close()


if __name__ == "__main__":
    asyncio.run(main(*sys.argv[1:]))
