"""Orchestrate bounded local tests. No host ports, model credentials or external route."""

import argparse
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

PROJECT = "citizen-perf-21"
ROOT = Path(__file__).resolve().parents[2]
RESULTS = ROOT / "tmp_docs/checks/load"
COMPOSE = [
    "docker",
    "compose",
    "--env-file",
    "/dev/null",
    "-p",
    PROJECT,
    "-f",
    "compose.yaml",
    "-f",
    "tests/load/compose.yaml",
    "--profile",
    "monitoring",
]
ENV = {**os.environ, "LLM_API_KEY": "", "EMBEDDING_API_KEY": ""}
ENV.pop("COMPOSE_PROFILES", None)


def capture(*args: str) -> str:
    return subprocess.check_output(args, cwd=ROOT, env=ENV, text=True, timeout=30).strip()


def compose(*args: str) -> None:
    subprocess.run([*COMPOSE, *args], cwd=ROOT, env=ENV, check=True, timeout=600)


def guard() -> None:
    if (
        capture("docker", "network", "inspect", PROJECT + "_default", "--format", "{{.Internal}}")
        != "true"
    ):
        raise RuntimeError("Missing internal network")
    if int(capture("docker", "info", "--format", "{{.MemTotal}}")) < 6 * 1024**3:
        raise RuntimeError("Docker needs 6 GiB or more")
    for service in ("api", "worker"):
        network = capture(
            "docker",
            "inspect",
            "--format",
            "{{range $k, $_ := .NetworkSettings.Networks}}{{$k}} {{end}}",
            capture(*COMPOSE, "ps", "-q", service),
        )
        if network != PROJECT + "_default":
            raise RuntimeError("External networks are forbidden")
        compose(
            "exec",
            "-T",
            service,
            "python",
            "-c",
            "from citizen_support.core.config import settings as s; "
            "raise SystemExit(int(bool(s.llm_api_key or s.embedding_api_key) "
            "or s.cloud_base_url!='http://127.0.0.1:1'))",
        )


def mib(raw: str) -> float:
    match = re.fullmatch(r"([0-9.]+)([KMGT]?i?B)", raw.strip())
    if not match:
        raise ValueError("Unexpected Docker memory units")
    size, unit = match.groups()
    scale = {"B": -2, "KB": -1, "MB": 0, "GB": 1, "TB": 2}
    return round(float(size) * 1024 ** scale[unit.replace("i", "")], 3)


def resources() -> dict[str, dict[str, float]]:
    ids = capture(
        "docker", "ps", "--filter", "label=com.docker.compose.project=" + PROJECT, "-q"
    ).split()
    if not ids:
        raise RuntimeError("Empty test project")
    lines = capture(
        "docker", "stats", "--format", "{{.Name}} {{.CPUPerc}} {{.MemUsage}}", "--no-stream", *ids
    )
    data = {}
    for line in lines.splitlines():
        name, cpu, memory, _, cap = line.split()
        name = name.removeprefix(PROJECT + "-").split("-")[0]
        if cpu == "--":
            continue
        data[name] = {"cpu": float(cpu.rstrip("%")), "mib": mib(memory), "limit_mib": mib(cap)}
    return data


def host_status() -> dict[str, float]:
    host = {
        "free_disk_gib": round(shutil.disk_usage(ROOT).free / 1024**3, 1),
        "load_1m": round(os.getloadavg()[0], 2),
    }
    if sys.platform == "darwin":
        pressure = capture("memory_pressure", "-Q")
        pct = int(pressure.rsplit(" ", 1)[-1].rstrip("%"))
        if pct < 10:
            raise RuntimeError("Low macOS memory headroom")
        host["memory_pressure_free_pct"] = pct
    return host


def sample_running(process: subprocess.Popen[str]) -> dict[str, dict[str, float]] | None:
    try:
        return resources()
    except subprocess.CalledProcessError:
        # Compose removes its one-shot driver just before the CLI itself exits.
        # Docker stats can report EOF for that container during this interval.
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("Docker stats failed while load was active") from exc
        return None


def profile(name: str, label: str) -> None:
    guard()
    version = capture("git", "rev-parse", "HEAD")
    worker_limit = capture(
        *COMPOSE,
        "exec",
        "-T",
        "worker",
        "python",
        "-c",
        "from citizen_support.core.config import settings; print(settings.worker_parallelism)",
    )
    if int(worker_limit) != int(ENV["LOAD_WORKERS"]):
        raise RuntimeError("Run resize before changing parallelism")
    if host_status()["free_disk_gib"] < 10:
        raise RuntimeError("At least 10 GiB of free space required")
    with (
        (RESULTS / f"{label}.stats").open("x") as stats,
        (RESULTS / f"{label}.log").open("x") as output,
    ):
        metadata = {
            "git": version,
            "worker_parallelism": int(worker_limit),
            "images": {
                name: capture(
                    "docker",
                    "inspect",
                    "--format",
                    "{{.Image}}",
                    capture(*COMPOSE, "ps", "-q", name),
                )
                for name in ("api", "frontend", "worker", "db")
            },
            "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        (RESULTS / f"{label}.metadata.json").write_text(json.dumps(metadata))
        start = time.monotonic()
        print("started", name, label, time.strftime("%Y-%m-%d %H:%M:%S"), flush=True)
        cmd = [
            *COMPOSE,
            "run",
            "--name",
            PROJECT + "-driver-" + label,
            "--rm",
            "--no-deps",
            "-T",
            "driver",
            "python",
            "/load/driver.py",
            name,
            label,
        ]
        with subprocess.Popen(
            cmd, env=ENV, cwd=ROOT, text=True, stdout=output, stderr=subprocess.STDOUT
        ) as process:
            try:
                while process.poll() is None:
                    try:
                        process.wait(timeout=4)
                    except subprocess.TimeoutExpired:
                        sample = sample_running(process)
                        if sample is None:
                            break
                        host = host_status()
                        print(
                            json.dumps(
                                {"at": time.monotonic() - start, "resources": sample, "host": host}
                            ),
                            file=stats,
                            flush=True,
                        )
                        if (
                            host["free_disk_gib"] < 8
                            or any(s["mib"] > 0.90 * s["limit_mib"] for s in sample.values())
                            or time.monotonic() - start > 2100
                        ):
                            raise RuntimeError(
                                "Resource or time safety threshold reached"
                            ) from None
                if process.returncode:
                    raise RuntimeError("Load failed. Inspect the local per-run log.")
            except BaseException:
                if process.poll() is None:
                    subprocess.run(
                        ["docker", "stop", PROJECT + "-driver-" + label],
                        env=ENV,
                        timeout=30,
                        check=False,
                    )
                raise
    report = json.loads((RESULTS / f"{label}.json").read_text())
    print(report["name"], report["counts"], report["timings"].get("reply"), flush=True)
    accepted = report["counts"].get("200", 0)
    if (
        accepted != report["sql"]["citizens"]
        or report["duplicate_leases"]
        or report["timings"]["queue"]["n"] != accepted
        or report["sql"]["agents"] != report["counts"].get("ok", 0)
        or report["sql"]["appeals"] != accepted
    ):
        raise RuntimeError("Unexpected persisted message or lease count")


def main() -> None:
    RESULTS.mkdir(parents=True, exist_ok=True)
    with (RESULTS / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        run()


def run() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "profiles",
        nargs="+",
        choices=["up", "resize", "down", "smoke", "tune", "nominal", "high", "stress", "burst"],
    )
    parser.add_argument("--workers", type=int, choices=[12, 18], default=12)
    parser.add_argument("--prefix", required=True)
    args = parser.parse_args()
    if not re.fullmatch("[a-z][a-z0-9]{0,20}", args.prefix):
        parser.error("Use a new short alphanumeric prefix")
    ENV["LOAD_WORKERS"] = str(args.workers)
    for name in args.profiles:
        if name == "up":
            compose("build", "api", "frontend")
            compose(
                "up",
                "--no-build",
                "-d",
                "frontend",
                "index",
                "worker",
                "prometheus",
                "grafana",
            )
            for _ in range(60):
                status = capture(
                    "docker",
                    "inspect",
                    "--format",
                    "{{.State.Status}} {{.State.ExitCode}}",
                    capture(*COMPOSE, "ps", "-qa", "index"),
                )
                if status == "exited 0":
                    break
                time.sleep(2)
            else:
                raise RuntimeError("Offline index did not complete successfully")
        elif name == "resize":
            guard()
            compose("up", "--no-deps", "--no-build", "-d", "--wait", "worker")
        elif name == "down":
            compose("down", "--volumes")
        else:
            profile(name, args.prefix + "-" + name)


if __name__ == "__main__":
    main()
