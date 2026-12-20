from pathlib import Path

import pytest

from evaluation.dataset import ROOT, Audit, dataset, digest, inspect_splits, validate_audit


def test_frozen_corpus() -> None:
    control = dataset("control")
    dev = dataset("dev")
    assert len(control) == 300 and len(dev) == 36
    inspect_splits(dev, control)
    with pytest.raises(ValueError, match="both sides"):
        inspect_splits(dev, control + dev[:1])


def test_audit_covers_every_appeal_in_exact_edition(tmp_path: Path) -> None:
    audit = tmp_path / "audit.jsonl"
    sha = digest(ROOT / "dev.jsonl")
    rows = [
        Audit(
            id=c.id,
            dataset_sha256=sha,
            task_count=len(c.tasks),
            reviewer="test",
            classification=True,
            decisions=True,
            evidence=True,
            clarification=True,
        )
        for c in dataset("dev")
    ]
    audit.write_text("\n".join(r.model_dump_json() for r in rows))
    validate_audit("dev", audit)
    rows[0].evidence = False
    audit.write_text("\n".join(r.model_dump_json() for r in rows))
    with pytest.raises(ValueError, match="Unresolved"):
        validate_audit("dev", audit)
