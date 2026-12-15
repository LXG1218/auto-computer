import json
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_all_sites_permission_flow():
    result = subprocess.run(
        ["node", str(ROOT / "tests" / "all_sites_fixture.cjs")],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=12,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_popup_has_all_sites_controls_and_no_install_escalation():
    html = (ROOT / "skill/auto-computer/scripts/quiet-browser/permission.html").read_text(encoding="utf-8")
    manifest = json.loads((ROOT / "skill/auto-computer/scripts/quiet-browser/manifest.json").read_text(encoding="utf-8"))
    assert 'id="allowAll"' in html
    assert 'id="revokeAll"' in html
    assert 'id="allow"' in html
    assert "permissions.request" not in html
    assert not manifest.get("host_permissions")
    assert set(manifest["optional_host_permissions"]) == {"http://*/*", "https://*/*"}
