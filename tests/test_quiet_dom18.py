from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "quiet_dom18_fixture.cjs"


class QuietDom18Tests(unittest.TestCase):
    def test_quiet_dom_and_worker_lifecycle_in_headless_edge(self):
        node = shutil.which("node.exe") or shutil.which("node")
        if not node:
            self.skipTest("Node.js is unavailable")
        if not os.environ.get("AUTO_COMPUTER_PLAYWRIGHT_MODULE") and subprocess.run(
            [node, "-e", "require.resolve('playwright')"], cwd=ROOT, capture_output=True
        ).returncode:
            self.skipTest("Playwright module is unavailable")
        proc = subprocess.run(
            [node, str(FIXTURE)], cwd=ROOT, capture_output=True, text=True,
            encoding="utf-8", timeout=90, check=False,
        )
        self.assertEqual(0, proc.returncode, proc.stderr)
        result = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertEqual("ambiguous_target", result["dom"]["duplicate"]["reason"])
        self.assertEqual("[redacted]", result["dom"]["password"]["text"])
        self.assertNotIn("never-return", json.dumps(result))
        self.assertEqual("draft", result["dom"]["draft"]["text"])
        self.assertTrue(result["dom"]["action"]["ok"])
        self.assertTrue(result["activeFalse"])
        self.assertTrue(result["sameOrigin"])
        self.assertTrue(result["existingKept"])
        self.assertTrue(result["dirtyRetained"])
        self.assertTrue(result["sameFrame"])
        self.assertTrue(result["crossDenied"])
        self.assertTrue(result["delta"])
        self.assertTrue(result["pendingNoDuplicate"])
        self.assertEqual("draft retained", result["filled"])
        self.assertTrue(result["cleanClosed"])
        self.assertTrue(result["ticket"])
        self.assertTrue(result["wrongIdDenied"])
        self.assertTrue(result["finishedReleased"])
        self.assertTrue(result["userTakeoverBlocked"], result.get("takeoverFailure"))
        self.assertTrue(result["existingTakeover"], result.get("existingFailure"))
        self.assertTrue(result["cancelled"])
        self.assertTrue(result["denied"])


if __name__ == "__main__":
    unittest.main()
