"""Repeatable, synthetic function-level comparison for v1.6.1 and this checkout.

Run in a Git checkout with: python -B tests/benchmark_final.py
Optional: --baseline <git-commit> --iterations 100 --warmups 30
All generated sources, CSVs, reports, and JSON results live in TemporaryDirectory.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
DEFAULT_BASELINE = "870e884"
FILES = (
    "mcp/desktop_mcp.py",
    "mcp/foreground_input.py",
    "skill/auto-computer/scripts/desktop_policy.py",
    "skill/auto-computer/scripts/run_task.py",
    "skill/auto-computer/scripts/table_ops.py",
    "skill/auto-computer/scripts/_common.py",
    "skill/auto-computer/scripts/adapter_registry.py",
)


def _baseline_tree(commit: str, destination: Path) -> None:
    for relative in FILES:
        proc = subprocess.run(
            ["git", "show", f"{commit}:{relative}"], cwd=REPO,
            capture_output=True, check=True,
        )
        path = destination / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(proc.stdout)


def _synthetic_controls() -> list[dict[str, Any]]:
    return [{
        "name": f"Synthetic control {i:04d}", "automationId": f"control_{i:04d}",
        "controlType": "Text" if i % 3 else "Button", "className": "SyntheticClass",
        "isEnabled": True, "isOffscreen": False,
        "bounds": {"x": i % 1400, "y": i % 900, "width": 100, "height": 24},
        "depth": 2, "patterns": ["Invoke"] if i % 3 == 0 else [],
    } for i in range(100)]  # The worker returns at most 100 controls per inspection.


def _write_csvs(root: Path) -> tuple[Path, Path, Path]:
    left, right, report = root / "left.csv", root / "right.csv", root / "verified-report.json"
    with left.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.writer(stream); writer.writerow(["id", "value"])
        writer.writerows((f"row-{i:04d}", f"old-{i:04d}") for i in range(600))
    with right.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.writer(stream); writer.writerow(["id", "value"])
        writer.writerows((f"row-{i:04d}", f"new-{i:04d}") for i in range(600))
    return left, right, report


def _stats(values: list[float]) -> dict[str, float]:
    ordered = sorted(values)
    p95_index = max(0, min(len(ordered) - 1, int(0.95 * len(ordered) + 0.999999) - 1))
    return {"p50_ms": round(statistics.median(ordered), 3), "p95_ms": round(ordered[p95_index], 3)}


def _worker(source: Path, root: Path, warmups: int, iterations: int) -> dict[str, Any]:
    scripts = source / "skill" / "auto-computer" / "scripts"
    mcp = source / "mcp"
    sys.path[:0] = [str(scripts), str(mcp)]
    import desktop_mcp
    import run_task

    controls = _synthetic_controls()
    desktop_payload = {"ok": True, "controls": controls, "count": len(controls)}
    def desktop_once() -> tuple[float, bytes, dict[str, Any]]:
        start = time.perf_counter()
        result = desktop_mcp._apply_inspect_budget(desktop_payload, "0x1234")
        elapsed = (time.perf_counter() - start) * 1000
        encoded = json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        return elapsed, encoded, result

    left, right, report_path = _write_csvs(root)
    reconcile_step = {
        "op": "table-reconcile", "left": str(left), "right": str(right), "key": "id",
        "columns": "value", "out_json": str(report_path),
    }
    try:
        run_task._run_batch([reconcile_step], result_mode="compact")
        compact_supported = True
    except TypeError:
        compact_supported = False

    reconcile_seq = 0
    def reconcile_once() -> tuple[float, bytes, dict[str, Any]]:
        nonlocal reconcile_seq, report_path
        reconcile_seq += 1
        report_path = root / f"verified-report-{reconcile_seq:04d}.json"
        step = {**reconcile_step, "out_json": str(report_path)}
        start = time.perf_counter()
        if compact_supported:
            result = run_task._run_batch([step], result_mode="compact")
        else:
            result = run_task._run_batch([step])
        elapsed = (time.perf_counter() - start) * 1000
        encoded = json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        return elapsed, encoded, result

    desktop_times: list[float] = []
    reconcile_times: list[float] = []
    for i in range(warmups + iterations):
        elapsed, encoded, desktop_result = desktop_once()
        if i >= warmups:
            desktop_times.append(elapsed)
        elapsed, encoded, reconcile_result = reconcile_once()
        if i >= warmups:
            reconcile_times.append(elapsed)

    report_data = json.loads(report_path.read_text(encoding="utf-8-sig"))
    compact_step = reconcile_result["steps"][0]
    rows = report_data.get("field_diffs", [])
    total_diffs = sum(len(row.get("diffs", [])) for row in rows)
    if total_diffs != 600 or compact_step.get("field_diffs_count") != 600:
        raise AssertionError(f"expected 600 verified differences, got report={total_diffs}, compact={compact_step.get('field_diffs_count')}")
    if compact_supported and ("field_diffs" in compact_step or not compact_step.get("report_artifacts")):
        raise AssertionError("compact result did not point to its full report artifact")
    report_bytes = report_path.stat().st_size
    report_diff_hash = hashlib.sha256(json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    desktop_json = json.dumps(desktop_result, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    reconcile_json = json.dumps(reconcile_result, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    (root / "reconciliation-response.json").write_bytes(reconcile_json)
    controls_hash = hashlib.sha256(json.dumps(desktop_result.get("controls", []), ensure_ascii=False,
                                             sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    return {
        "desktop": {"timing": _stats(desktop_times), "model_json_bytes": len(desktop_json),
                    "controls_returned": len(desktop_result.get("controls", [])),
                    "truncated": desktop_result.get("truncated", False),
                    "controls_sha256": controls_hash},
        "reconciliation": {"timing": _stats(reconcile_times), "model_json_bytes": len(reconcile_json),
                           "verified_report_bytes": report_bytes, "verified_differences": total_diffs,
                           "verified_report_diffs_sha256": report_diff_hash,
                           "compact_supported": compact_supported,
                           "returned_diff_samples": len(compact_step.get("detail_samples", {}).get("field_diffs", []))},
    }


def _run_worker(source: Path, root: Path, warmups: int, iterations: int) -> dict[str, Any]:
    output = root / f"result-{source.name or 'current'}.json"
    command = [sys.executable, "-B", str(Path(__file__).resolve()), "--worker",
               "--source", str(source), "--scratch", str(root / f"scratch-{source.name or 'current'}"),
               "--warmups", str(warmups), "--iterations", str(iterations)]
    proc = subprocess.run(command, cwd=REPO, capture_output=True, text=True, encoding="utf-8")
    if proc.returncode:
        raise RuntimeError(f"benchmark worker failed ({source}): {proc.stderr or proc.stdout}")
    output.write_text(proc.stdout, encoding="utf-8")
    return json.loads(proc.stdout)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", default=DEFAULT_BASELINE, help="git commit for the old version, default 870e884")
    parser.add_argument("--warmups", type=int, default=30)
    parser.add_argument("--iterations", type=int, default=100)
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--source", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--scratch", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        assert args.source and args.scratch
        args.scratch.mkdir(parents=True, exist_ok=True)
        print(json.dumps(_worker(args.source.resolve(), args.scratch.resolve(), args.warmups, args.iterations), ensure_ascii=False))
        return
    if args.warmups < 30 or args.iterations < 20:
        parser.error("use at least 30 warmups and 20 measured iterations")
    with tempfile.TemporaryDirectory(prefix="ac-final-bench-") as tmp:
        temp = Path(tmp)
        old_source = temp / "baseline"
        _baseline_tree(args.baseline, old_source)
        old = _run_worker(old_source, temp, args.warmups, args.iterations)
        new = _run_worker(REPO, temp, args.warmups, args.iterations)
        if old["desktop"]["controls_sha256"] != new["desktop"]["controls_sha256"]:
            raise AssertionError("old/new desktop compact control payloads differ")
        if old["reconciliation"]["verified_report_diffs_sha256"] != new["reconciliation"]["verified_report_diffs_sha256"]:
            raise AssertionError("old/new verified reconciliation report differences differ")
        print(json.dumps({"baseline": args.baseline, "workspace": str(REPO),
                          "warmups": args.warmups, "iterations": args.iterations,
                          "synthetic_data": {"controls": 100, "reconciliation_differences": 600},
                          "old": old, "new": new}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
