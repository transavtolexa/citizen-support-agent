"""Blinding and semantic adjudication are separated from inference and timing."""

import json
import secrets
import shutil
from pathlib import Path
from typing import Any

from evaluation.dataset import dataset, digest, read_rows
from evaluation.experiments.protocol import check_control, manifest, save, write
from evaluation.metrics.scoring import score
from evaluation.schema import Mode, Result, Review


def read_results(path: Path, mode: Mode, ids: set[str]) -> dict[str, Result]:
    rows = read_rows(path / f"{mode}.jsonl", Result)
    by_id = {row.id: row for row in rows}
    if len(by_id) != len(rows) or not by_id.keys() <= ids:
        raise ValueError(f"{mode}: duplicate or unknown case")
    return by_id


def blind(path: Path, modes: list[Mode]) -> None:
    spec = manifest(path)
    check_control(path, spec, modes=modes)
    cases = {c.id: c for c in dataset(spec["split"])}
    assignments = {}
    packet = []
    hashes = {}
    for mode in modes:
        rows = read_results(path, mode, set(cases))
        hashes[mode] = digest(path / f"{mode}.jsonl")
        for row in rows.values():
            if not row.turns:
                continue
            key = secrets.token_hex(12)
            assignments[key] = [mode, row.id]
            # No modes, exceptions, database identifiers, retrieval ranks, token counts or timings.
            turns = [
                {
                    "user": turn.user,
                    "tasks": [p.model_dump(exclude={"retrieved"}) for p in turn.tasks],
                }
                for turn in row.turns
            ]
            packet.append(
                {"blind_id": key, "reference": cases[row.id].model_dump(), "turns": turns}
            )
    secrets.SystemRandom().shuffle(packet)
    corpus = path / "manual" / "corpus.jsonl"
    if digest(corpus) != spec["corpus"]:
        raise ValueError("Reference corpus changed")
    view = path / "review"
    view.mkdir()
    shutil.copyfile(corpus, view / "corpus.jsonl")
    save(path / "key.json", {"files": hashes, "assignments": assignments})
    write(view / "items.jsonl", packet)
    save(view / "schema.json", Review.model_json_schema())


def report(path: Path, ratings: Path) -> dict[str, Any]:
    spec = manifest(path)
    key = json.loads((path / "key.json").read_text())
    check_control(path, spec, modes=list(key["files"]))
    cases = dataset(spec["split"])
    by_id = {c.id: c for c in cases}
    assignments = key["assignments"]
    reviews: dict[Mode, dict[str, Review]] = {mode: {} for mode in key["files"]}
    ratings_list = read_rows(ratings, Review)
    if {r.blind_id for r in ratings_list} != assignments.keys() or len(ratings_list) != len(
        assignments
    ):
        raise ValueError("Provide one review for every blinded item")
    for item in ratings_list:
        if spec["split"] == "control" and any(m.complete is None for m in item.matches):
            raise ValueError("Control requires an explicit completeness judgment for each match")
        mode, case_id = assignments[item.blind_id]
        reviews[mode][case_id] = item
    metrics: dict[str, dict[str, Any]] = {}
    for mode, judgments in reviews.items():
        if digest(path / f"{mode}.jsonl") != key["files"][mode]:
            raise ValueError("Results changed since blinding")
        rows = read_results(path, mode, set(by_id))
        groups = {
            name: score([c for c in cases if c.group == name], rows, judgments, mode)
            for name in sorted({c.group for c in cases})
        }
        metrics[mode] = {"all": score(cases, rows, judgments, mode), "groups": groups}
    human = metrics.get("manual", {}).get("all", {}).get("operator_minutes")
    for mode, aggregate in metrics.items():
        if mode == "manual":
            continue
        current = aggregate["all"]["operator_minutes"]
        aggregate["all"]["minutes_saved_per_appeal"] = (
            human["value"] - current["value"] if human and current else None
        )
    return {"protocol": spec, "review_sha256": digest(ratings), "metrics": metrics}
