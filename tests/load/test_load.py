"""Small checks that do not start a Docker stack or load application settings."""

import subprocess
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest

from tests.load import run
from tests.load.driver import PROFILES, metrics, quantiles


def test_scenarios_and_nearest_rank_percentiles() -> None:
    assert {k: rate * seconds for k, (_, rate, seconds) in PROFILES.items()} == {
        "smoke": 20,
        "nominal": 3600,
        "high": 9000,
        "stress": 9000,
        "burst": 0,
        "tune": 600,
    }
    assert PROFILES["burst"][0] == 1000
    assert quantiles([]) == {"n": 0}
    assert quantiles(list(range(100, 0, -1))) == {
        "n": 100,
        "p50": 50.5,
        "p95": 95,
        "p99": 99,
        "max": 100,
    }


def test_memory_budget_units() -> None:
    assert run.mib("2GiB") == 2048
    assert run.mib("3.25MiB") == 3.25
    assert run.mib("128KiB") == 0.125
    with pytest.raises(ValueError):
        run.mib("--")


def test_low_mac_memory_stops_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run.sys, "platform", "darwin")
    monkeypatch.setattr(run, "capture", lambda *args: "System-wide memory free percentage: 9%")
    with pytest.raises(RuntimeError, match="headroom"):
        run.host_status()


def test_stats_eof_at_compose_exit_is_benign_only_after_driver_exits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    failure = subprocess.CalledProcessError(1, ["docker", "stats"])
    monkeypatch.setattr(run, "resources", Mock(side_effect=failure))
    process = Mock()
    process.wait.return_value = 0
    assert run.sample_running(process) is None
    process.wait.assert_called_once_with(timeout=3)
    process.wait.side_effect = subprocess.TimeoutExpired("compose", 3)
    with pytest.raises(RuntimeError, match="while load was active"):
        run.sample_running(process)


@pytest.mark.asyncio
async def test_scrape_aggregates_operations_without_double_counting_buckets() -> None:
    data = """
    # TYPE cloud_request_seconds histogram
    cloud_request_seconds_count{operation="llm",outcome="ok"} 2
    cloud_request_seconds_count{operation="llm",outcome="error"} 1
    cloud_request_seconds_bucket{operation="llm",outcome="ok",le="+Inf"} 2
    cloud_request_seconds_sum{operation="llm",outcome="ok"} 3.25
    cloud_request_seconds_count{operation="embedding",outcome="ok"} 1
    load_vector_lookups_total 5
    citizen_streams 1000
    """
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda req: httpx.Response(200, text=data.strip()))
    ) as c:
        summary = await metrics(c, "worker")
    assert summary == {
        "llm_count": 3,
        "llm_sum": 3.25,
        "embedding_count": 1,
        "load_vector_lookups_total": 5,
        "citizen_streams": 1000,
    }


@pytest.mark.parametrize(
    "internal,available,network",
    [
        ("false", 16, run.PROJECT + "_default"),
        ("true", 2, run.PROJECT + "_default"),
        ("true", 16, run.PROJECT + "_default other_default"),
    ],
)
def test_preflight_refuses_nonisolated_or_small_stack(
    monkeypatch: pytest.MonkeyPatch, internal: str, available: int, network: str
) -> None:
    outputs = iter([internal, str(available * 1024**3), "api-container", network])
    monkeypatch.setattr(run, "capture", lambda *args: next(outputs))
    monkeypatch.setattr(run, "compose", lambda *args: pytest.fail("No container should be invoked"))
    with pytest.raises(RuntimeError):
        run.guard()


def test_refuse_to_reuse_an_old_output(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(run, "RESULTS", tmp_path)
    monkeypatch.setattr(run, "guard", lambda: None)
    monkeypatch.setitem(run.ENV, "LOAD_WORKERS", "12")
    monkeypatch.setattr(run, "capture", lambda *args: "12")
    monkeypatch.setattr(run, "host_status", lambda: {"free_disk_gib": 16})
    (tmp_path / "one.stats").write_text("previous")
    with pytest.raises(FileExistsError):
        run.profile("smoke", "one")
    assert (tmp_path / "one.stats").read_text() == "previous"
