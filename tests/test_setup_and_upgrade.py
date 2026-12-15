import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skill" / "auto-computer" / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import setup_auth


class SetupAndUpgradeTests(unittest.TestCase):
    def test_collect_status_reports_persistence_dirs(self):
        status = setup_auth.collect_status()
        self.assertTrue(status["ok"])
        self.assertIn("persistence", status)
        self.assertTrue(status["persistence"]["adaptersDir"].endswith("adapters"))
        self.assertTrue(status["persistence"]["secretsDir"].endswith("secrets"))

    def test_pair_browser_cmd_executes_check_json(self):
        cmd_path = REPO_ROOT / "pair-browser.cmd"
        self.assertTrue(cmd_path.is_file())
        proc = subprocess.run(
            ["cmd.exe", "/d", "/c", str(cmd_path), "--check", "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        self.assertEqual(0, proc.returncode, msg=proc.stderr or proc.stdout)
        payload = json.loads(proc.stdout)
        self.assertTrue(payload["ok"])
        self.assertIn("persistence", payload)

    def test_install_ps1_preserves_persistent_machine_state_across_upgrades(self):
        with tempfile.TemporaryDirectory() as tmp:
            home_dir = Path(tmp) / "AutoComputer"
            adapter_file = home_dir / "adapters" / "custom-app.json"
            secret_file = home_dir / "secrets" / "chrome-default.dpapi"
            kept_file = home_dir / "profiles" / "edge-kept" / "marker.txt"
            local_rules = home_dir / "local-rules.md"
            for p in (adapter_file, secret_file, kept_file, local_rules):
                p.parent.mkdir(parents=True, exist_ok=True)
            adapter_bytes = b'{"app":"custom","action":"play","route":"uia"}\n'
            secret_bytes = b"DPAPI-PLACEHOLDER-SECRET-DATA"
            kept_bytes = b"kept-cookie-state"
            rules_bytes = b"# Private Local Rules\n"
            adapter_file.write_bytes(adapter_bytes)
            secret_file.write_bytes(secret_bytes)
            kept_file.write_bytes(kept_bytes)
            local_rules.write_bytes(rules_bytes)

            install_ps1 = REPO_ROOT / "install.ps1"
            tools_dir = home_dir / "tools"
            overlay_dir = os.environ.get("AUTO_COMPUTER_OVERLAY", "").strip()
            if not overlay_dir:
                candidate = setup_auth.get_tools_dir() / "python-overlays"
                if (candidate / "comtypes").is_dir():
                    overlay_dir = str(candidate)
            child_env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
            if overlay_dir:
                child_env["AUTO_COMPUTER_OVERLAY"] = overlay_dir
            cli_dir = tools_dir / "playwright" / "node_modules" / "@playwright" / "cli"
            cli_dir.mkdir(parents=True)
            (cli_dir / "package.json").write_text('{"version":"0.1.25"}', encoding="utf-8")
            (cli_dir / "playwright-cli.js").write_text("// fixture\n", encoding="utf-8")
            other_server = {"command": "example", "args": ["--example"]}
            managed_server_extras = {"command": "old-command", "args": ["old-arg"], "customField": {"keep": True}, "env": {"CUSTOM_KEEP": "yes"}}
            generic_path = home_dir / "mcp-config.json"
            generic_path.write_text(json.dumps({"mcpServers": {"unrelated": other_server, "edge-devtools": managed_server_extras}}), encoding="utf-8")
            cmd = [
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(install_ps1),
                "-Target",
                "generic",
                "-HomeDir",
                str(home_dir),
                "-PythonExe",
                sys.executable,
                "-ToolsDir",
                str(tools_dir),
                "-NoUserEnv",
            ]
            builds = []
            for run_idx in range(2):
                run_args = cmd + (["-SkipNode"] if run_idx == 0 else [])
                proc = subprocess.run(run_args, env=child_env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
                self.assertEqual(0, proc.returncode, msg=f"Run {run_idx + 1} failed:\n{proc.stdout}\n{proc.stderr}")
                runtime = json.loads((home_dir / "runtime.json").read_text(encoding="utf-8"))
                builds.append(runtime["build_id"])
                self.assertEqual("0.1.25", runtime["playwright_cli_version"])
                if run_idx:
                    self.assertIn("Reusing Playwright CLI 0.1.25", proc.stdout)

            self.assertRegex(builds[0], r"^[0-9a-f]{64}$")
            self.assertEqual(builds[0], builds[1])
            self.assertEqual(adapter_bytes, adapter_file.read_bytes())
            self.assertEqual(secret_bytes, secret_file.read_bytes())
            self.assertEqual(kept_bytes, kept_file.read_bytes())
            self.assertEqual(rules_bytes, local_rules.read_bytes())
            self.assertTrue((home_dir / "pair-browser.cmd").is_file())
            self.assertTrue((home_dir / "setup-auth.ps1").is_file())
            config = json.loads((home_dir / "mcp-config.json").read_text(encoding="utf-8"))
            self.assertEqual(other_server, config["mcpServers"]["unrelated"])
            self.assertEqual({"keep": True}, config["mcpServers"]["edge-devtools"]["customField"])
            self.assertEqual("yes", config["mcpServers"]["edge-devtools"]["env"]["CUSTOM_KEEP"])
            self.assertNotEqual("old-command", config["mcpServers"]["edge-devtools"]["command"])
            browser_env = config["mcpServers"]["edge-devtools"]["env"]
            self.assertEqual(Path(sys.executable), Path(browser_env["AUTO_COMPUTER_PYTHON"]))
            self.assertEqual(Path(cmd[cmd.index("-ToolsDir") + 1]), Path(browser_env["AUTO_COMPUTER_TOOLS_DIR"]))
            uia_env = config["mcpServers"]["windows-uia"]["env"]
            self.assertEqual(Path(cmd[cmd.index("-ToolsDir") + 1]), Path(uia_env["AUTO_COMPUTER_TOOLS_DIR"]))
            self.assertTrue((home_dir / "mcp" / "foreground_guard.py").is_file())
            self.assertTrue((home_dir / "mcp" / "foreground_input.py").is_file())
            self.assertTrue((home_dir / "mcp" / "pointer_visual.py").is_file())
            self.assertFalse((home_dir / "mcp" / "pointer_particles.py").exists())
            self.assertTrue((home_dir / "mcp" / "task_page_lifecycle.cjs").is_file())
            self.assertTrue((home_dir / "mcp" / "pointer-plane.png").is_file())
            self.assertTrue((home_dir / "enable-quiet-browser.ps1").is_file())
            self.assertTrue((home_dir / "skills/auto-computer/scripts/quiet-browser/manifest.json").is_file())
            self.assertTrue((home_dir / "mcp" / "native_cursor_preview.py").is_file())
            self.assertTrue((home_dir / "skills" / "auto-computer" / "SKILL.md").is_file())
            for server_name, expected_tool in (("edge-devtools", "daily_browser_run"), ("windows-uia", "run_actions")):
                server = config["mcpServers"][server_name]
                requests = [{"jsonrpc": "2.0", "id": 1, "method": "tools/list"}]
                if server_name == "edge-devtools":
                    requests.append({
                        "jsonrpc": "2.0", "id": 2, "method": "tools/call",
                        "params": {"name": expected_tool, "arguments": {"url": "file:///should-not-open"}},
                    })
                response = subprocess.run(
                    [server["command"], *server["args"]],
                    input="\n".join(json.dumps(request) for request in requests) + "\n",
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    env={**os.environ, **server["env"]},
                    timeout=15,
                )
                self.assertEqual(0, response.returncode, response.stderr)
                replies = [json.loads(line) for line in response.stdout.splitlines() if line.strip()]
                tools = replies[0]["result"]["tools"]
                self.assertIn(expected_tool, {tool["name"] for tool in tools})
                if server_name == "edge-devtools":
                    self.assertIn("http/https", replies[1]["result"]["structuredContent"]["error"])

            config_before_skip = (home_dir / "mcp-config.json").read_bytes()
            skip_proc = subprocess.run(
                cmd + ["-SkipNode", "-SkipMcpConfig"], env=child_env,
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
            )
            self.assertEqual(0, skip_proc.returncode, msg=f"SkipMcpConfig failed:\n{skip_proc.stdout}\n{skip_proc.stderr}")
            self.assertEqual(config_before_skip, (home_dir / "mcp-config.json").read_bytes())
            self.assertNotIn("Generic stdio MCP config:", skip_proc.stdout)
            self.assertNotIn("Codex MCP registered", skip_proc.stdout)

    def test_failed_final_check_does_not_publish_runtime_marker(self):
        with tempfile.TemporaryDirectory() as tmp:
            home_dir = Path(tmp) / "AutoComputer"
            home_dir.mkdir(parents=True)
            previous_runtime = b'{"build_id":"previous-good-build"}\n'
            (home_dir / "runtime.json").write_bytes(previous_runtime)
            sentinel_mcp = home_dir / "mcp" / "edge_mcp.cjs"
            sentinel_mcp.parent.mkdir(parents=True)
            sentinel_mcp.write_bytes(b"previous mcp runtime")
            sentinel_skill = home_dir / "skills" / "auto-computer" / "SKILL.md"
            sentinel_skill.parent.mkdir(parents=True)
            sentinel_skill.write_bytes(b"previous installed skill")
            config = home_dir / "mcp-config.json"
            config.write_bytes(b'{"mcpServers":{"preserve":{"command":"unrelated"}}}\n')
            tools_dir = home_dir / "tools"
            cli_dir = tools_dir / "playwright" / "node_modules" / "@playwright" / "cli"
            cli_dir.mkdir(parents=True)
            (cli_dir / "package.json").write_text('{"version":"0.1.25"}', encoding="utf-8")
            (cli_dir / "playwright-cli.js").write_text("// fixture\n", encoding="utf-8")
            powershell = shutil.which("powershell.exe")
            self.assertIsNotNone(powershell)
            host_profile = Path(tmp) / "user-profile"
            host_skill = host_profile / ".codex" / "skills" / "auto-computer" / "SKILL.md"
            host_skill.parent.mkdir(parents=True)
            host_skill.write_bytes(b"previous host skill")
            proc = subprocess.run(
                [
                    "powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                    "-File", str(REPO_ROOT / "install.ps1"),
                    "-Target", "generic", "-HomeDir", str(home_dir),
                    "-PythonExe", powershell, "-ToolsDir", str(tools_dir),
                    "-NoUserEnv", "-SkipNode",
                ],
                env={**os.environ, "USERPROFILE": str(host_profile)},
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
            )
            self.assertNotEqual(0, proc.returncode, msg=proc.stdout)
            self.assertEqual(previous_runtime, (home_dir / "runtime.json").read_bytes())
            self.assertEqual(b"previous mcp runtime", sentinel_mcp.read_bytes())
            self.assertEqual(b"previous installed skill", sentinel_skill.read_bytes())
            self.assertEqual(b'{"mcpServers":{"preserve":{"command":"unrelated"}}}\n', config.read_bytes())
            self.assertEqual(b"previous host skill", host_skill.read_bytes())


if __name__ == "__main__":
    unittest.main()
