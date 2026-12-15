import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "skill" / "auto-computer" / "scripts"))
import browser_bindings


class BrowserBindingsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.registry_patch = patch.object(browser_bindings.adapter_registry, "REGISTRY_DIR", self.root)
        self.registry_patch.start()
        self.addCleanup(self.registry_patch.stop)
        self.args = {
            "browser": "edge", "profile": "Work", "url": "https://shop.example:8443/orders?tab=open#recent",
            "actions": [{"op": "read_list", "selector": "[data-testid=\"order-row\"]", "remember_as": "order_rows", "limit": 5}],
        }

    def _verified_result(self, **changes):
        value = {
            "ok": True, "verified_url": self.args["url"], "target_tab_verified": True,
            "profile_verified": True, "page_changed": False,
            "steps": [{"op": "read_list", "count": 1, "items": [{"text": "order"}]}],
        }
        value.update(changes)
        return value

    def test_saves_verified_alias_without_raw_url_or_page_data(self):
        saved = browser_bindings.save_verified(self.args, self._verified_result())
        self.assertEqual(["order_rows"], saved)
        files = list((self.root / "site-bindings").glob("*.json"))
        self.assertEqual(1, len(files))
        raw = files[0].read_text(encoding="utf-8")
        record = json.loads(raw)
        self.assertNotIn(self.args["url"], raw)
        self.assertNotIn("private page content", raw)
        self.assertEqual(hashlib.sha256(self.args["url"].encode()).hexdigest(), record["url_hash"])
        prepared = browser_bindings.prepare({**self.args, "actions": [{"op": "read_list", "binding": "order_rows"}]})
        self.assertEqual("[data-testid=\"order-row\"]", prepared["actions"][0]["selector"])
        self.assertNotIn("remember_as", prepared["actions"][0])

    def test_scope_is_exact_url_browser_and_profile(self):
        browser_bindings.save_verified(self.args, self._verified_result())
        for change in ({"url": "https://shop.example:8443/orders?tab=closed#recent"}, {"profile": "Personal"}, {"browser": "chrome"}):
            args = {**self.args, **change, "actions": [{"op": "read", "binding": "order_rows"}]}
            with self.assertRaises(ValueError):
                browser_bindings.prepare(args)

    def test_unknown_corrupt_or_write_use_fails_closed(self):
        with self.assertRaises(ValueError):
            browser_bindings.prepare({**self.args, "actions": [{"op": "read", "binding": "missing"}]})
        browser_bindings.save_verified(self.args, self._verified_result())
        with self.assertRaises(ValueError):
            browser_bindings.prepare({**self.args, "actions": [{"op": "click", "binding": "order_rows"}]})
        path = next((self.root / "site-bindings").glob("*.json"))
        path.write_text("{broken", encoding="utf-8")
        with self.assertRaises(ValueError):
            browser_bindings.prepare({**self.args, "actions": [{"op": "read", "binding": "order_rows"}]})

    def test_rejects_failed_redirected_or_unverified_tasks(self):
        for result in (
            self._verified_result(ok=False),
            self._verified_result(verified_url="https://other.example/"),
            self._verified_result(target_tab_verified=False),
            self._verified_result(profile_verified=False),
            self._verified_result(page_changed=True),
            self._verified_result(steps=[{"op": "read_list", "ok": False, "error": "failed"}]),
        ):
            self.assertEqual([], browser_bindings.save_verified(self.args, result))
        self.assertFalse((self.root / "site-bindings").exists())

    def test_rejects_unsafe_locators_and_sensitive_alias_content(self):
        self.args["actions"][0]["selector"] = "button:has-text('Delete')"
        self.assertEqual([], browser_bindings.save_verified(self.args, self._verified_result()))
        self.args["actions"][0].update(selector="[name=\"email@example.com\"]")
        self.assertEqual([], browser_bindings.save_verified(self.args, self._verified_result()))


if __name__ == "__main__":
    unittest.main()
