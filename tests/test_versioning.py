"""Unit tests for the incremental local versioning system."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.versioning import LocalVersionStore


def _seed_repo(tmp_path: Path) -> Path:
    (tmp_path / "src").mkdir(parents=True)
    (tmp_path / "VERSION").write_text("0.1.0\n", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "demo"\nversion = "0.1.0"\n', encoding="utf-8")
    (tmp_path / "src" / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    return tmp_path


def test_incremental_snapshots_deduplicate_and_diff(tmp_path: Path) -> None:
    repo = _seed_repo(tmp_path)
    store = LocalVersionStore(repo)

    m1 = repo / "m1.json"
    m1.write_text(json.dumps({"r7_p50_ms": 920.0, "s1_click_accuracy_pct": 95.0}), encoding="utf-8")
    s1 = store.create_snapshot(part="init", message="initial scaffold", metrics_path=m1)
    assert s1["version"] == "0.1.0"
    assert s1["new_objects_stored"] == 2  # pyproject.toml + src/app.py

    # Modify only app.py -> pyproject.toml is deduplicated (0 extra blob for it!)
    (repo / "src" / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
    m2 = repo / "m2.json"
    m2.write_text(json.dumps({"r7_p50_ms": 610.0, "s1_click_accuracy_pct": 100.0}), encoding="utf-8")
    s2 = store.create_snapshot(part="minor", message="optimize pipeline", metrics_path=m2)
    assert s2["version"] == "0.2.0"
    assert s2["parent"] == "0.1.0"
    assert s2["delta"]["modified"] == ["pyproject.toml", "src/app.py"]
    assert s2["metric_deltas"]["r7_p50_ms"] == -310.0
    assert s2["metric_deltas"]["s1_click_accuracy_pct"] == 5.0

    # Unified diff contains the exact change
    diff = store.diff("0.1.0", "0.2.0")
    assert "-VALUE = 1" in diff
    assert "+VALUE = 2" in diff


def test_rollback_restores_exact_state(tmp_path: Path) -> None:
    repo = _seed_repo(tmp_path)
    store = LocalVersionStore(repo)
    store.create_snapshot(part="init", message="v0.1.0")

    (repo / "src" / "app.py").write_text("VALUE = 99\n", encoding="utf-8")
    (repo / "src" / "extra.py").write_text("EXTRA = True\n", encoding="utf-8")
    store.create_snapshot(part="patch", message="v0.1.1")

    res = store.rollback("0.1.0")
    assert res["rolled_back_to"] == "0.1.0"
    assert (repo / "src" / "app.py").read_text(encoding="utf-8") == "VALUE = 1\n"
    assert not (repo / "src" / "extra.py").exists()
    assert (repo / "VERSION").read_text(encoding="utf-8").strip() == "0.1.0"


def test_rollback_refuses_dirty_tree_without_force(tmp_path: Path) -> None:
    repo = _seed_repo(tmp_path)
    store = LocalVersionStore(repo)
    store.create_snapshot(part="init", message="v0.1.0")
    (repo / "src" / "app.py").write_text("DIRTY = True\n", encoding="utf-8")
    with pytest.raises(RuntimeError):
        store.rollback("0.1.0")
    store.rollback("0.1.0", force=True)
    assert (repo / "src" / "app.py").read_text(encoding="utf-8") == "VALUE = 1\n"
