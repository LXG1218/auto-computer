from __future__ import annotations

import sys
import tempfile
import gc
import hashlib
import importlib.util
import json
import statistics
import subprocess
import time
import tracemalloc
import unittest
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "skill" / "auto-computer" / "scripts"))

import table_ops


def _write_minimal_xlsx(path: Path) -> None:
    entries = {
        "xl/workbook.xml": '''<?xml version="1.0" encoding="UTF-8"?>
<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
  <sheets><sheet name="Data" sheetId="1" r:id="rId1"/></sheets>
</workbook>''',
        "xl/_rels/workbook.xml.rels": '''<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Target="worksheets/sheet1.xml" Type="worksheet"/>
</Relationships>''',
        "xl/sharedStrings.xml": '''<?xml version="1.0" encoding="UTF-8"?>
<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
  <si><t>id</t></si><si><t>label</t></si><si><t>flag</t></si>
  <si><r><t>Rich </t></r><r><t>text</t></r><rPh sb="0" eb="1"><t>ignored</t></rPh></si>
  <si><t>0007</t></si>
</sst>''',
        "xl/worksheets/sheet1.xml": '''<?xml version="1.0" encoding="UTF-8"?>
<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
 <sheetData>
  <row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c><c r="C1" t="s"><v>2</v></c></row>
  <row r="3"><c r="A3" t="s"><v>4</v></c><c r="B3" t="inlineStr"><is><r><t>Inline </t></r><r><t>rich</t></r></is></c><c r="C3" t="b"><v>1</v></c><c r="E3"><v>42</v></c></row>
 </sheetData></worksheet>''',
    }
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in entries.items():
            archive.writestr(name, content.encode("utf-8"))


def _write_benchmark_xlsx(path: Path, rows: int = 5000) -> None:
    strings = ["id", "value", *(f"row-{i:05d}" for i in range(rows)), *(f"value-{i:05d}" for i in range(rows))]
    shared = "".join(f"<si><t>{value}</t></si>" for value in strings)
    sheet_rows = ['<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row>']
    for row in range(2, rows + 2):
        idx = row - 2
        sheet_rows.append(
            f'<row r="{row}"><c r="A{row}" t="s"><v>{idx + 2}</v></c>'
            f'<c r="B{row}" t="s"><v>{rows + idx + 2}</v></c></row>'
        )
    entries = {
        "xl/workbook.xml": '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Data" sheetId="1" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Target="worksheets/sheet1.xml" Type="worksheet"/></Relationships>',
        "xl/sharedStrings.xml": f'<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">{shared}</sst>',
        "xl/worksheets/sheet1.xml": '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>' + "".join(sheet_rows) + '</sheetData></worksheet>',
    }
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in entries.items():
            archive.writestr(name, content.encode("utf-8"))


def run_5000_row_benchmark(repetitions: int = 5) -> dict[str, object]:
    """Compare this checkout with git baseline 870e884, function-level only."""
    import table_ops as current

    with tempfile.TemporaryDirectory(prefix="table-xlsx-bench-") as tmp:
        root = Path(tmp)
        xlsx = root / "5000-rows.xlsx"
        _write_benchmark_xlsx(xlsx)
        baseline_file = root / "table_ops_baseline.py"
        source = subprocess.run(
            ["git", "show", "870e884:skill/auto-computer/scripts/table_ops.py"],
            cwd=REPO_ROOT, check=True, capture_output=True,
        )
        baseline_file.write_bytes(source.stdout)
        spec = importlib.util.spec_from_file_location("table_ops_baseline", baseline_file)
        baseline = importlib.util.module_from_spec(spec)
        assert spec and spec.loader
        sys.modules[spec.name] = baseline
        spec.loader.exec_module(baseline)

        results: dict[str, object] = {}
        for label, module in (("old", baseline), ("new", current)):
            times: list[float] = []
            peaks: list[int] = []
            last = None
            for _ in range(repetitions):
                gc.collect()
                started = time.perf_counter()
                last = module.load_table(str(xlsx))
                times.append((time.perf_counter() - started) * 1000)

                gc.collect()
                tracemalloc.start()
                peak_result = module.load_table(str(xlsx))
                _current, peak = tracemalloc.get_traced_memory()
                tracemalloc.stop()
                peaks.append(peak)
                assert len(peak_result["rows"]) == 5000
            assert last and len(last["rows"]) == 5000
            results[label] = {
                "median_ms": round(statistics.median(times), 3),
                "peak_tracemalloc_bytes_median": int(statistics.median(peaks)),
                "rows": len(last["rows"]),
                "rows_sha256": hashlib.sha256(json.dumps(last["rows"], ensure_ascii=False,
                                                        sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest(),
                "first": last["rows"][0],
                "last": last["rows"][-1],
            }
        assert results["old"]["rows_sha256"] == results["new"]["rows_sha256"]
        results["fixture"] = {"rows": 5000, "xlsx_bytes": xlsx.stat().st_size, "repetitions": repetitions}
        return results


class XlsxFinalTests(unittest.TestCase):
    def test_multiline_csv_field_and_excel_column_limit(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "multiline.csv"
            path.write_bytes(b'id,notes\r\n1,"alpha\r\nbeta"\r\n2,ok\r\n')
            self.assertEqual([{"id":"1","notes":"alpha\r\nbeta"},{"id":"2","notes":"ok"}],
                             table_ops.load_table(str(path))["rows"])
        self.assertEqual(16383, table_ops._split_cell_ref("XFD1"))
        with self.assertRaises(ValueError):
            table_ops._split_cell_ref("XFE1")

    def test_streamed_xlsx_keeps_sparse_rows_rich_text_booleans_and_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "minimal.xlsx"
            _write_minimal_xlsx(path)
            sheets, rows, active_sheet = table_ops._read_xlsx(path)
            self.assertEqual(["Data"], sheets)
            self.assertEqual("Data", active_sheet)
            self.assertEqual([1, 3], [row_num for row_num, _ in rows])
            self.assertEqual(["id", "label", "flag"], rows[0][1][:3])
            self.assertEqual(["0007", "Inline rich", "TRUE", "", "42"], rows[1][1])
            loaded = table_ops.load_table(str(path))
            self.assertEqual([{"id": "0007", "label": "Inline rich", "flag": "TRUE", "col_4": "", "col_5": "42"}], loaded["rows"])

    def test_duplicate_headers_never_overwrite_another_column(self):
        cases = (
            ("A,A,A_2", {"A": "left", "A_2": "middle", "A_2_2": "right"}),
            ("A,A_2,A", {"A": "left", "A_2": "middle", "A_3": "right"}),
        )
        with tempfile.TemporaryDirectory() as tmp:
            for idx, (header, expected) in enumerate(cases):
                path = Path(tmp) / f"duplicate-{idx}.csv"
                path.write_text(f"{header}\nleft,middle,right\n", encoding="utf-8")
                result = table_ops.load_table(str(path))
                self.assertEqual(list(expected), result["headers"])
                self.assertEqual(expected, result["rows"][0])


if __name__ == "__main__":
    if "--benchmark" in sys.argv:
        import json
        print(json.dumps(run_5000_row_benchmark(), ensure_ascii=False, indent=2))
    else:
        unittest.main()
