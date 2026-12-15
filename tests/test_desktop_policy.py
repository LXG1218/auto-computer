from __future__ import annotations

import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skill" / "auto-computer" / "scripts"))
import desktop_policy as policy


class LaunchRegistryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.exe = self.root / "fixture.exe"
        self.exe.write_bytes(b"synthetic placeholder; never executed")
        self.registry = self.root / "machine-policy"

    def entry(self, **changes):
        value = {
            "id": "fixture",
            "executable": str(self.exe),
            "version": "1.2.3.4",
            "route": "verified_background_switch",
            "switch": "--background",
            "arguments": [],
            "verified": True,
        }
        value.update(changes)
        return value

    def test_registration_load_and_exact_version_guard(self):
        path = policy.register_launch_target(self.entry(), self.registry)
        self.assertEqual(path.parent, self.registry)
        self.assertEqual(policy.load_launch_target("fixture", self.registry)["version"], "1.2.3.4")
        with self.assertRaises(FileExistsError):
            policy.register_launch_target(self.entry(), self.registry)
        with self.assertRaises(ValueError):
            policy.validate_launch_target(self.entry(), version="1.2.3.5")

    def test_unknown_routes_and_unverified_targets_fail_closed(self):
        with self.assertRaises(ValueError):
            policy.validate_launch_target(self.entry(route="unknown"))
        with self.assertRaises(ValueError):
            policy.validate_launch_target(self.entry(verified=False))
        with self.assertRaises(ValueError):
            policy.validate_launch_target(self.entry(route="audited_min_no_active", entrypoint_audited=False))

    def test_any_regular_app_including_wechat_is_allowed(self):
        wechat = self.root / "WeChat.exe"
        wechat.write_bytes(b"synthetic placeholder; never executed")
        validated = policy.validate_launch_target(self.entry(id="wechat", executable=str(wechat)))
        self.assertEqual(validated["id"], "wechat")

    @staticmethod
    def version_api(parts=(1, 2, 3, 0), error=None):
        if error:
            def get_file_version(*_args):
                raise error
        else:
            ms = (parts[0] << 16) | parts[1]
            ls = (parts[2] << 16) | parts[3]
            def get_file_version(*_args):
                return {"FileVersionMS": ms, "FileVersionLS": ls}
        return types.SimpleNamespace(GetFileVersionInfo=get_file_version)

    def test_launch_requires_matching_file_version_and_starts_normal_app(self):
        # Registered 1.2.3 is compared as 1.2.3.0 to the four-part PE version.
        self.exe.write_bytes(b"placeholder")
        policy.register_launch_target(self.entry(version="1.2.3"), self.registry)
        with (
            mock.patch.dict(sys.modules, {"win32api": self.version_api((1, 2, 3, 0))}),
            mock.patch.object(policy.os, "name", "nt"),
            mock.patch.object(policy.subprocess, "Popen", return_value=types.SimpleNamespace(pid=4321)) as popen,
        ):
            result = policy.launch_registered_target("fixture", directory=self.registry)
        self.assertEqual(4321, result["pid"])
        popen.assert_called_once()

    def test_mismatched_or_unavailable_file_version_never_starts(self):
        policy.register_launch_target(self.entry(), self.registry)
        for api in (self.version_api((1, 2, 3, 5)), self.version_api(error=OSError("missing version resource"))):
            with (
                mock.patch.dict(sys.modules, {"win32api": api}),
                mock.patch.object(policy.os, "name", "nt"),
                mock.patch.object(policy.subprocess, "Popen") as popen,
            ):
                with self.assertRaises(ValueError):
                    policy.launch_registered_target("fixture", directory=self.registry)
            popen.assert_not_called()

    def test_browser_and_proxy_executables_are_refused_at_launch(self):
        for basename in ("chrome.exe", "chrome_proxy.exe", "msedge.exe", "msedge_proxy.exe"):
            with self.subTest(basename=basename):
                registry = self.root / ("registry-" + basename)
                executable = self.root / basename
                executable.write_bytes(b"placeholder")
                policy.register_launch_target(self.entry(id="browser", executable=str(executable)), registry)
                with (
                    mock.patch.object(policy.os, "name", "nt"),
                    mock.patch.object(policy.subprocess, "Popen") as popen,
                ):
                    with self.assertRaisesRegex(ValueError, "browser-specific background tools"):
                        policy.launch_registered_target("browser", directory=registry)
                popen.assert_not_called()

    def test_verified_switch_rejects_blank_and_nul_values(self):
        for switch in ("", "  ", "--background\x00--show"):
            with self.subTest(switch=repr(switch)), self.assertRaises(ValueError):
                policy.validate_launch_target(self.entry(switch=switch))


if __name__ == "__main__":
    unittest.main()
