"""Incremental local versioning system for subsecond-cua.

Stores content-addressed incremental delta snapshots under .versions/:
  - .versions/manifest.json         Ordered ledger of versions, parent links, hashes, metrics & deltas
  - .versions/objects/<sha256>      Deduplicated compressed blobs (only changed files stored once!)
  - .versions/snapshots/<ver>/      Snapshot metadata JSON + unified patch diff vs parent version

Updates VERSION, pyproject.toml, CHANGELOG.md, and optionally creates a git commit + annotated tag.

CLI usage:
  python -m src.versioning status
  python -m src.versioning bump --part minor --message "Add S1-S6 testbed" [--metrics results/live/summary.json] [--commit --tag]
  python -m src.versioning log
  python -m src.versioning diff [vA] [vB]
  python -m src.versioning rollback <version> [--force]
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import re
import subprocess
import sys
import zlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

TRACKED_GLOBS = [
    "src/**/*.py",
    "benchmark/**/*.py",
    "benchmark/testbed/**/*",
    "demo/**/*.py",
    "tests/**/*.py",
    "Makefile",
    "pyproject.toml",
    ".env.example",
    "README.md",
]

EXCLUDED_PARTS = {"__pycache__", ".venv", ".git", ".versions", ".pytest_cache", "frames", "replay_audio"}


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _parse_semver(ver: str) -> tuple[int, int, int]:
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", ver.strip())
    if not m:
        raise ValueError(f"Invalid semantic version: {ver!r}")
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def _bump_semver(ver: str, part: str) -> str:
    major, minor, patch = _parse_semver(ver)
    if part == "major":
        return f"{major + 1}.0.0"
    if part == "minor":
        return f"{major}.{minor + 1}.0"
    if part == "patch":
        return f"{major}.{minor}.{patch + 1}"
    if part == "init":
        return f"{major}.{minor}.{patch}"
    raise ValueError(f"Unknown bump part {part!r}; expected major|minor|patch|init")


class LocalVersionStore:
    """Content-addressed incremental versioning engine with metric delta tracking."""

    def __init__(self, root: Path | str | None = None) -> None:
        self.root = Path(root).resolve() if root else Path(__file__).resolve().parent.parent
        self.version_file = self.root / "VERSION"
        self.changelog_file = self.root / "CHANGELOG.md"
        self.pyproject_file = self.root / "pyproject.toml"
        self.store_dir = self.root / ".versions"
        self.objects_dir = self.store_dir / "objects"
        self.snapshots_dir = self.store_dir / "snapshots"
        self.manifest_path = self.store_dir / "manifest.json"

    def _ensure_dirs(self) -> None:
        self.objects_dir.mkdir(parents=True, exist_ok=True)
        self.snapshots_dir.mkdir(parents=True, exist_ok=True)

    def load_manifest(self) -> dict[str, Any]:
        if not self.manifest_path.exists():
            return {"schema": 1, "head": None, "versions": []}
        return json.loads(self.manifest_path.read_text(encoding="utf-8"))

    def save_manifest(self, manifest: dict[str, Any]) -> None:
        self._ensure_dirs()
        self.manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    def current_version(self) -> str:
        if self.version_file.exists():
            return self.version_file.read_text(encoding="utf-8").strip()
        manifest = self.load_manifest()
        return manifest.get("head") or "0.0.0"

    def collect_tracked_files(self) -> dict[str, str]:
        """Return {relative_posix_path: sha256} for all tracked source files."""
        files: dict[str, str] = {}
        for pattern in TRACKED_GLOBS:
            for p in self.root.glob(pattern):
                if not p.is_file():
                    continue
                rel = p.relative_to(self.root)
                if any(part in EXCLUDED_PARTS for part in rel.parts):
                    continue
                if p.suffix in {".pyc", ".pyo", ".png", ".jpg", ".mp4", ".wav"}:
                    continue
                data = p.read_bytes()
                files[rel.as_posix()] = _sha256_bytes(data)
        return dict(sorted(files.items()))

    def _store_object(self, data: bytes) -> tuple[str, bool]:
        digest = _sha256_bytes(data)
        obj_path = self.objects_dir / digest[:2] / digest
        if obj_path.exists():
            return digest, False
        obj_path.parent.mkdir(parents=True, exist_ok=True)
        obj_path.write_bytes(zlib.compress(data, level=6))
        return digest, True

    def _read_object(self, digest: str) -> bytes:
        obj_path = self.objects_dir / digest[:2] / digest
        if not obj_path.exists():
            raise FileNotFoundError(f"Missing version object: {digest}")
        return zlib.decompress(obj_path.read_bytes())

    def _find_snapshot(self, version: str) -> dict[str, Any]:
        ver = version.lstrip("v")
        snap_path = self.snapshots_dir / ver / "snapshot.json"
        if not snap_path.exists():
            raise KeyError(f"Version snapshot not found: {ver}")
        return json.loads(snap_path.read_text(encoding="utf-8"))

    def compute_file_delta(self, old_files: dict[str, str], new_files: dict[str, str]) -> dict[str, list[str]]:
        added = sorted(k for k in new_files if k not in old_files)
        removed = sorted(k for k in old_files if k not in new_files)
        modified = sorted(k for k in new_files if k in old_files and old_files[k] != new_files[k])
        return {"added": added, "modified": modified, "removed": removed}

    def _build_unified_diff(self, old_files: dict[str, str], new_files: dict[str, str], label_old: str, label_new: str) -> str:
        delta = self.compute_file_delta(old_files, new_files)
        chunks: list[str] = []
        for path in sorted(set(delta["added"]) | set(delta["modified"]) | set(delta["removed"])):
            old_bytes = self._read_object(old_files[path]) if path in old_files else b""
            new_bytes = self._read_object(new_files[path]) if path in new_files else b""
            try:
                old_lines = old_bytes.decode("utf-8").splitlines(keepends=True)
                new_lines = new_bytes.decode("utf-8").splitlines(keepends=True)
            except UnicodeDecodeError:
                chunks.append(f"Binary files a/{path} and b/{path} differ\n")
                continue
            ud = list(
                difflib.unified_diff(
                    old_lines,
                    new_lines,
                    fromfile=f"{label_old}/{path}",
                    tofile=f"{label_new}/{path}",
                    n=3,
                )
            )
            chunks.extend(ud)
        return "".join(chunks)

    def _extract_key_metrics(self, metrics_path: Path | None) -> dict[str, Any]:
        if not metrics_path or not metrics_path.exists():
            return {}
        raw = json.loads(metrics_path.read_text(encoding="utf-8"))
        out: dict[str, Any] = {}
        # Support summary.json shape produced by benchmark/analyze.py OR flat metric dicts
        if "headline" in raw and isinstance(raw["headline"], dict):
            h = raw["headline"]
            for k in (
                "r0_p50_ms",
                "r7_p50_ms",
                "r7_p95_ms",
                "r7_voice_p50_ms",
                "speedup_x",
                "latency_reduction_pct",
                "s1_click_accuracy_pct",
                "s3_stale_rejection_pct",
                "s4_bargein_cancel_p50_ms",
                "s4_orphan_clicks",
                "s5_idle_calls",
                "s5_idle_cost_per_hr",
            ):
                if k in h:
                    out[k] = h[k]
            return out
        for k, v in raw.items():
            if isinstance(v, (int, float, str, bool)):
                out[k] = v
        return out

    def _compute_metric_deltas(self, prev: dict[str, Any], curr: dict[str, Any]) -> dict[str, float]:
        deltas: dict[str, float] = {}
        for k, v in curr.items():
            if isinstance(v, (int, float)) and isinstance(prev.get(k), (int, float)):
                deltas[k] = round(float(v) - float(prev[k]), 3)
        return deltas

    def _update_pyproject_version(self, new_ver: str) -> None:
        if not self.pyproject_file.exists():
            return
        text = self.pyproject_file.read_text(encoding="utf-8")
        updated = re.sub(
            r'^version\s*=\s*"[^"]+"',
            f'version = "{new_ver}"',
            text,
            count=1,
            flags=re.MULTILINE,
        )
        self.pyproject_file.write_text(updated, encoding="utf-8")

    def _append_changelog(
        self,
        version: str,
        parent: str | None,
        timestamp: str,
        message: str,
        delta: dict[str, list[str]],
        metrics: dict[str, Any],
        metric_deltas: dict[str, float],
    ) -> None:
        header = "# Changelog\n\nAll incremental local versions tracked by `src/versioning.py`.\n\n"
        if not self.changelog_file.exists():
            body = ""
        else:
            existing = self.changelog_file.read_text(encoding="utf-8")
            body = re.sub(r"^# Changelog\s*\n+(?:All incremental local versions[^\n]*\n+)?", "", existing)

        lines = [f"## v{version} ({timestamp[:10]})"]
        if parent:
            lines.append(f"- **Parent:** `v{parent}`")
        lines.append(f"- **Summary:** {message}")
        lines.append(
            f"- **Delta:** +{len(delta['added'])} added, ~{len(delta['modified'])} modified, -{len(delta['removed'])} removed"
        )
        if metrics:
            m_str = ", ".join(f"`{k}={v}`" for k, v in metrics.items())
            lines.append(f"- **Metrics:** {m_str}")
        if metric_deltas:
            d_str = ", ".join(f"`{k}={v:+g}`" for k, v in metric_deltas.items())
            lines.append(f"- **Metric Δ vs prev:** {d_str}")
        entry = "\n".join(lines) + "\n\n"
        self.changelog_file.write_text(header + entry + body, encoding="utf-8")

    def status(self) -> dict[str, Any]:
        manifest = self.load_manifest()
        head = manifest.get("head")
        curr_files = self.collect_tracked_files()
        if head:
            parent_snap = self._find_snapshot(head)
            delta = self.compute_file_delta(parent_snap["files"], curr_files)
        else:
            delta = {"added": sorted(curr_files.keys()), "modified": [], "removed": []}
        return {
            "version": self.current_version(),
            "head_snapshot": head,
            "total_snapshots": len(manifest.get("versions", [])),
            "tracked_file_count": len(curr_files),
            "pending_changes": delta,
            "dirty": bool(delta["added"] or delta["modified"] or delta["removed"]),
        }

    def create_snapshot(
        self,
        part: str = "patch",
        message: str = "incremental update",
        metrics_path: Path | str | None = None,
        explicit_version: str | None = None,
        git_commit: bool = False,
        git_tag: bool = False,
    ) -> dict[str, Any]:
        self._ensure_dirs()
        manifest = self.load_manifest()
        parent = manifest.get("head")
        base_ver = parent or self.current_version()
        if explicit_version:
            new_ver = explicit_version.lstrip("v")
            _parse_semver(new_ver)
        elif parent is None and part == "init":
            new_ver = base_ver if base_ver != "0.0.0" else "0.1.0"
        else:
            new_ver = _bump_semver(base_ver, part)

        if any(v["version"] == new_ver for v in manifest["versions"]):
            raise ValueError(f"Version {new_ver} already exists in local store")

        # Persist VERSION & pyproject before collecting so snapshot includes them
        self.version_file.write_text(new_ver + "\n", encoding="utf-8")
        self._update_pyproject_version(new_ver)

        curr_files = self.collect_tracked_files()
        new_objects = 0
        for rel in curr_files:
            data = (self.root / rel).read_bytes()
            _, created = self._store_object(data)
            if created:
                new_objects += 1

        old_files = self._find_snapshot(parent)["files"] if parent else {}
        prev_metrics = manifest["versions"][-1].get("metrics", {}) if manifest["versions"] else {}
        delta = self.compute_file_delta(old_files, curr_files)
        metrics = self._extract_key_metrics(Path(metrics_path) if metrics_path else None)
        metric_deltas = self._compute_metric_deltas(prev_metrics, metrics)
        ts = datetime.now(timezone.utc).isoformat(timespec="seconds")

        # Write unified diff patch vs parent
        snap_dir = self.snapshots_dir / new_ver
        snap_dir.mkdir(parents=True, exist_ok=True)
        diff_text = self._build_unified_diff(old_files, curr_files, f"v{parent or '0.0.0'}", f"v{new_ver}")
        (snap_dir / "delta.patch").write_text(diff_text, encoding="utf-8")

        git_sha = ""
        snapshot_meta = {
            "version": new_ver,
            "parent": parent,
            "timestamp": ts,
            "message": message,
            "delta": delta,
            "new_objects_stored": new_objects,
            "total_files": len(curr_files),
            "metrics": metrics,
            "metric_deltas": metric_deltas,
            "files": curr_files,
            "git_sha": git_sha,
        }
        (snap_dir / "snapshot.json").write_text(json.dumps(snapshot_meta, indent=2) + "\n", encoding="utf-8")

        self._append_changelog(new_ver, parent, ts, message, delta, metrics, metric_deltas)

        ledger_entry = {
            "version": new_ver,
            "parent": parent,
            "timestamp": ts,
            "message": message,
            "added": len(delta["added"]),
            "modified": len(delta["modified"]),
            "removed": len(delta["removed"]),
            "new_objects": new_objects,
            "metrics": metrics,
            "metric_deltas": metric_deltas,
            "git_sha": git_sha,
        }
        manifest["head"] = new_ver
        manifest["versions"].append(ledger_entry)
        self.save_manifest(manifest)

        if git_commit:
            subprocess.run(["git", "add", "-A"], cwd=self.root, check=True)
            commit_msg = f"v{new_ver}: {message}"
            subprocess.run(["git", "commit", "-m", commit_msg], cwd=self.root, check=False)
            sha = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=self.root, text=True).strip()
            snapshot_meta["git_sha"] = sha
            ledger_entry["git_sha"] = sha
            (snap_dir / "snapshot.json").write_text(json.dumps(snapshot_meta, indent=2) + "\n", encoding="utf-8")
            self.save_manifest(manifest)
            if git_tag:
                subprocess.run(["git", "tag", "-fa", f"v{new_ver}", "-m", commit_msg], cwd=self.root, check=True)

        return snapshot_meta

    def diff(self, ver_a: str | None = None, ver_b: str | None = None) -> str:
        manifest = self.load_manifest()
        if not manifest["versions"]:
            return "No snapshots recorded yet.\n"
        if ver_a and ver_b:
            fa = self._find_snapshot(ver_a)["files"]
            fb = self._find_snapshot(ver_b)["files"]
            return self._build_unified_diff(fa, fb, f"v{ver_a.lstrip('v')}", f"v{ver_b.lstrip('v')}")
        if ver_a and not ver_b:
            snap = self._find_snapshot(ver_a)
            patch = self.snapshots_dir / snap["version"] / "delta.patch"
            return patch.read_text(encoding="utf-8") if patch.exists() else ""
        # Compare HEAD snapshot vs working tree
        head = manifest["head"]
        fa = self._find_snapshot(head)["files"]
        curr_files = self.collect_tracked_files()
        delta = self.compute_file_delta(fa, curr_files)
        chunks: list[str] = []
        for path in sorted(set(delta["added"]) | set(delta["modified"]) | set(delta["removed"])):
            old_bytes = self._read_object(fa[path]) if path in fa else b""
            new_bytes = (self.root / path).read_bytes() if path in curr_files else b""
            try:
                old_lines = old_bytes.decode("utf-8").splitlines(keepends=True)
                new_lines = new_bytes.decode("utf-8").splitlines(keepends=True)
            except UnicodeDecodeError:
                chunks.append(f"Binary files differ: {path}\n")
                continue
            chunks.extend(difflib.unified_diff(old_lines, new_lines, fromfile=f"v{head}/{path}", tofile=f"worktree/{path}"))
        return "".join(chunks)

    def rollback(self, target_version: str, force: bool = False) -> dict[str, Any]:
        """Restore tracked files to the exact snapshot of target_version."""
        st = self.status()
        if st["dirty"] and not force:
            raise RuntimeError("Working tree has uncommitted local changes; pass --force to overwrite.")
        snap = self._find_snapshot(target_version)
        curr_files = self.collect_tracked_files()

        # Remove files added after target_version
        removed = []
        for rel in curr_files:
            if rel not in snap["files"]:
                (self.root / rel).unlink(missing_ok=True)
                removed.append(rel)

        # Restore all files in snapshot
        restored = []
        for rel, digest in snap["files"].items():
            dest = self.root / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            data = self._read_object(digest)
            if not dest.exists() or _sha256_bytes(dest.read_bytes()) != digest:
                dest.write_bytes(data)
                restored.append(rel)

        self.version_file.write_text(snap["version"] + "\n", encoding="utf-8")
        self._update_pyproject_version(snap["version"])
        return {"rolled_back_to": snap["version"], "restored": restored, "removed": removed}

    def log(self) -> list[dict[str, Any]]:
        return self.load_manifest().get("versions", [])


def _main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Incremental local versioning system for subsecond-cua")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="Show current version and pending file deltas")

    p_bump = sub.add_parser("bump", help="Create an incremental local version snapshot")
    p_bump.add_argument("--part", choices=["major", "minor", "patch", "init"], default="patch")
    p_bump.add_argument("--version", dest="explicit_version", default=None)
    p_bump.add_argument("--message", "-m", required=True)
    p_bump.add_argument("--metrics", default=None, help="Optional JSON metrics file to attach & diff")
    p_bump.add_argument("--commit", action="store_true")
    p_bump.add_argument("--tag", action="store_true")

    sub.add_parser("log", help="List all recorded incremental versions and metric deltas")

    p_diff = sub.add_parser("diff", help="Show unified diff between versions or worktree")
    p_diff.add_argument("ver_a", nargs="?")
    p_diff.add_argument("ver_b", nargs="?")

    p_rb = sub.add_parser("rollback", help="Restore tracked files to a previous snapshot")
    p_rb.add_argument("version")
    p_rb.add_argument("--force", action="store_true")

    args = parser.parse_args(argv)
    store = LocalVersionStore()

    if args.cmd == "status":
        print(json.dumps(store.status(), indent=2))
    elif args.cmd == "bump":
        snap = store.create_snapshot(
            part=args.part,
            message=args.message,
            metrics_path=args.metrics,
            explicit_version=args.explicit_version,
            git_commit=args.commit,
            git_tag=args.tag,
        )
        print(
            f"Snapshot v{snap['version']} created "
            f"(+{len(snap['delta']['added'])} ~{len(snap['delta']['modified'])} -{len(snap['delta']['removed'])}, "
            f"{snap['new_objects_stored']} new blobs stored)"
        )
    elif args.cmd == "log":
        for entry in store.log():
            metrics_s = ""
            if entry.get("metrics"):
                metrics_s = " | " + ", ".join(f"{k}={v}" for k, v in list(entry["metrics"].items())[:4])
            sha_s = f" [{entry['git_sha']}]" if entry.get("git_sha") else ""
            print(
                f"v{entry['version']:7s} {entry['timestamp']}{sha_s}  "
                f"(+{entry['added']} ~{entry['modified']} -{entry['removed']})  {entry['message']}{metrics_s}"
            )
    elif args.cmd == "diff":
        print(store.diff(args.ver_a, args.ver_b), end="")
    elif args.cmd == "rollback":
        res = store.rollback(args.version, force=args.force)
        print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(_main())
