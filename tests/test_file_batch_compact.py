from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skill" / "auto-computer" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import run_task  # noqa: E402
import table_ops  # noqa: E402


class FileBatchCompactTests(unittest.TestCase):
    def test_truncated_contains_reports_prefix_scope_without_changing_full_text_contract(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "note.txt"
            path.write_text("A" * 32 + "SKU-77", encoding="utf-8")
            result = run_task._run_batch([{
                "op": "read-text", "file": str(path), "contains": "SKU-77", "max_bytes": 16,
            }])
        step = result["steps"][0]
        self.assertTrue(step["truncated"])
        self.assertEqual("prefix", step["match_scope"])
        self.assertFalse(step["matched"])
        self.assertFalse(step["ok"])
        self.assertIn("remainder was not checked", step["error"])

    def test_compact_reconcile_keeps_artifact_and_reference_results(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            left, right = root / "left.csv", root / "right.csv"
            left.write_text("id,value\n" + "".join(f"{i},left-{i}\n" for i in range(8)), encoding="utf-8")
            right.write_text("id,value\n" + "".join(f"{i},right-{i}\n" for i in range(8)), encoding="utf-8")
            report = root / "full-report.json"
            legacy_tmp = report.with_suffix(report.suffix + ".tmp")
            legacy_tmp.write_text("keep this file", encoding="utf-8")
            steps = [
                {"op": "table-reconcile", "left": str(left), "right": str(right), "key": "id",
                 "columns": "value", "out_json": str(report)},
                {"op": "read-text", "file": "$step[0].out_json", "contains": '"field_diffs"'},
            ]

            full = run_task._run_batch(steps)
            artifact = json.loads(report.read_text(encoding="utf-8"))
            report.unlink()
            compact = run_task._run_batch(steps, result_mode="compact")
            legacy_tmp_value = legacy_tmp.read_text(encoding="utf-8")

        self.assertEqual(full["steps"][0]["field_diffs"], artifact["field_diffs"])
        self.assertEqual(8, compact["steps"][0]["field_diffs_count"])
        self.assertNotIn("field_diffs", compact["steps"][0])
        self.assertEqual(3, len(compact["steps"][0]["detail_samples"]["field_diffs"]))
        self.assertTrue(compact["steps"][0]["details_truncated"])
        self.assertEqual([str(report.resolve())], compact["steps"][0]["report_artifacts"])
        self.assertTrue(compact["steps"][1]["matched"])
        self.assertEqual("keep this file", legacy_tmp_value)

    def test_no_replace_publication_preserves_target_that_appears_at_publish_time(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            destination = root / "report.json"
            temporary = root / ".report.json.unique.tmp"
            temporary.write_text("new report", encoding="utf-8")
            destination.write_text("concurrent writer", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                table_ops._publish_no_replace(temporary, destination)
            self.assertEqual("concurrent writer", destination.read_text(encoding="utf-8"))
            self.assertTrue(temporary.exists())

    def test_direct_table_ops_keeps_overwrite_compatibility(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            left, right, report = root / "left.csv", root / "right.csv", root / "report.json"
            left.write_text("id,value\n1,a\n", encoding="utf-8")
            right.write_text("id,value\n1,b\n", encoding="utf-8")
            report.write_text("old", encoding="utf-8")
            table_ops.reconcile_tables(str(left), str(right), "id", columns_spec="value", out_json=str(report))
            self.assertIn('"field_diffs"', report.read_text(encoding="utf-8"))

    def test_compact_never_publishes_a_report_that_failed_readback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            left, right, report = root / "left.csv", root / "right.csv", root / "report.json"
            left.write_text("id,value\n1,a\n", encoding="utf-8")
            right.write_text("id,value\n1,b\n", encoding="utf-8")
            original = Path.read_bytes
            with mock.patch.object(Path, "read_bytes", lambda p: b"{}" if p.suffix == ".tmp" else original(p)):
                result = run_task._run_batch([{
                    "op": "table-reconcile", "left": str(left), "right": str(right), "key": "id",
                    "columns": "value", "out_json": str(report),
                }], result_mode="compact")
            self.assertFalse(result["ok"])
            self.assertIn("verification failed", str(result))
            self.assertFalse(report.exists())

    def test_batch_failure_keeps_already_published_report_pointer(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            left, right = root / "left.csv", root / "right.csv"
            out_csv, out_json = root / "report.csv", root / "report.json"
            left.write_text("id,value\n1,a\n", encoding="utf-8")
            right.write_text("id,value\n1,b\n", encoding="utf-8")
            publish = table_ops._publish_no_replace

            def race_on_json(temporary: Path, destination: Path) -> None:
                if destination == out_json:
                    destination.write_text("concurrent writer", encoding="utf-8")
                publish(temporary, destination)

            with mock.patch.object(table_ops, "_publish_no_replace", side_effect=race_on_json):
                result = run_task._run_batch([{
                    "op": "table-reconcile", "left": str(left), "right": str(right), "key": "id",
                    "columns": "value", "out_csv": str(out_csv), "out_json": str(out_json),
                }], result_mode="compact")

            failed = result["steps"][0]
            self.assertFalse(result["ok"])
            self.assertTrue(out_csv.is_file())
            self.assertEqual(str(out_csv.resolve()), failed["out_csv"])
            self.assertEqual([str(out_csv.resolve())], failed["report_artifacts"])
            self.assertEqual("concurrent writer", out_json.read_text(encoding="utf-8"))

    def test_compact_does_not_drop_full_results_without_requested_artifact(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            left, right = root / "left.csv", root / "right.csv"
            left.write_text("id,value\n1,left\n", encoding="utf-8")
            right.write_text("id,value\n1,right\n", encoding="utf-8")
            result = run_task._run_batch([{
                "op": "table-reconcile", "left": str(left), "right": str(right),
                "key": "id", "columns": "value",
            }], result_mode="compact")
        self.assertEqual("left", result["steps"][0]["field_diffs"][0]["diffs"][0]["left"])
        self.assertNotIn("details_truncated", result["steps"][0])

    def test_compact_failure_preserves_completed_receipt_and_resume_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "note.txt"
            path.write_text("done", encoding="utf-8")
            result = run_task._run_batch([
                {"op": "read-text", "file": str(path)},
                {"op": "read-text", "file": "$prev.unknown"},
            ], result_mode="compact")
        self.assertFalse(result["ok"])
        self.assertEqual(1, result["failed_index"])
        self.assertEqual(1, result["completed_count"])
        self.assertEqual(1, result["resume_from"])
        self.assertEqual("done", result["steps"][0]["text"])
        self.assertFalse(result["steps"][1]["ok"])


if __name__ == "__main__":
    unittest.main()
