#!/usr/bin/env python3
"""Safe status and authenticated reconnect for the user's existing browser profile."""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import getpass
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack, contextmanager
from ctypes import wintypes
from pathlib import Path
from typing import Any

from _common import configure_utf8_stdio, emit_json, find_chrome_exe, find_edge_exe as _find_edge_exe, get_auto_computer_home, get_tools_dir

CLI = Path(
    os.environ.get("AUTO_COMPUTER_PLAYWRIGHT_CLI", "").strip()
    or str(get_tools_dir() / "playwright" / "node_modules" / "@playwright" / "cli" / "playwright-cli.js")
)
SECRET_ROOT = Path(
    os.environ.get("AUTO_COMPUTER_SECRETS_DIR", "").strip()
    or str(get_auto_computer_home() / "secrets")
)
MIN_BACKGROUND_CHROME = (158, 0, 8127, 2)
MIN_BACKGROUND_EDGE = (158, 0, 0, 0)
CRYPTPROTECT_UI_FORBIDDEN = 0x1
EXTENSION_ID = "mmlmfjhmonkocbjadbfplnigmagldckm"
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{43}$")
PROFILE_RE = re.compile(r"^[A-Za-z0-9 _-]{1,64}$")
SESSION_RE = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")
_SLEEPING_TAB_MARKER_RE = re.compile(
    r"\s+[-–]\s+(?:睡眠|休眠|已丢弃|Sleeping|Discarded)(?=\s+[-–]\s+|\s+和另外\s+\d+\s+个页面|\s+以及其他\s+\d+\s+個頁面|\s+and\s+\d+\s+more\s+pages?\b|$)",
    re.IGNORECASE,
)
_EDGE_MORE_PAGES_RE = re.compile(
    r"\s+(?:和另外\s+\d+\s+个页面|以及其他\s+\d+\s+個頁面|and\s+\d+\s+more\s+pages?)(?=\s+[-–]\s+|$)",
    re.IGNORECASE,
)


def _browser_name(browser: str) -> str:
    return "msedge" if browser == "edge" else "chrome"


def _browser_exe(browser: str) -> str:
    exe = _find_edge_exe() if browser == "edge" else find_chrome_exe()
    if not exe:
        raise FileNotFoundError(f"Browser executable not found for {browser}")
    return exe


def _profile_name(profile: str) -> str:
    value = profile.strip()
    if not PROFILE_RE.fullmatch(value) or value in {".", ".."}:
        raise ValueError("profile must be a simple Chromium profile directory name")
    return value


def _profile_slug(profile: str) -> str:
    # Hex encoding is stable and avoids collisions between profile names.
    return profile.casefold().encode("utf-8").hex()


def _default_session(browser: str, profile: str) -> str:
    suffix = "default" if profile.casefold() == "default" else f"p-{_profile_slug(profile)}"
    if len(suffix) > 56:
        suffix = "h-" + _scope_key(browser, profile)[:32]
    return f"auto-computer-{browser}-{suffix}"


def _scope_key(browser: str, profile: str) -> str:
    return hashlib.sha256(f"{getpass.getuser().casefold()}|{browser.casefold()}|{profile.casefold()}".encode("utf-8")).hexdigest()


def _owner_path(browser: str, profile: str) -> Path:
    return get_auto_computer_home() / "runtime" / "browser-session-owners" / f"{_scope_key(browser, profile)}.json"


@contextmanager
def _session_scope_lock(browser: str, profile: str, timeout_ms: int = 0):
    """Serialize profile session lifecycle across independent MCP/helper processes."""
    if os.name != "nt":
        yield True
        return
    name = f"Local\\AutoComputer-Browser-{_scope_key(browser, profile)}"
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.ReleaseMutex.argtypes = (wintypes.HANDLE,)
    kernel32.ReleaseMutex.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.restype = wintypes.BOOL
    handle = kernel32.CreateMutexW(None, False, name)
    if not handle:
        raise OSError("Could not create the browser profile ownership mutex")
    try:
        deadline = time.monotonic() + max(0, int(timeout_ms)) / 1000
        result = kernel32.WaitForSingleObject(handle, max(0, int(timeout_ms)))
        if result not in (0, 0x80):
            yield False
            return
        if timeout_ms > 0 and time.monotonic() >= deadline:
            kernel32.ReleaseMutex(handle)
            yield False
            return
        try:
            yield True
        finally:
            kernel32.ReleaseMutex(handle)
    finally:
        kernel32.CloseHandle(handle)


def _owner_record(browser: str, profile: str) -> dict[str, Any] | None:
    try:
        value = json.loads(_owner_path(browser, profile).read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _write_owner(browser: str, profile: str, request_id: str, session: str, *,
                 detachable: bool = False, lease: dict[str, Any] | None = None) -> None:
    path = _owner_path(browser, profile)
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {"request_id": request_id, "session": session, "detachable": detachable}
    if lease is not None:
        record["lease"] = lease
    _atomic_write(path, json.dumps(record, separators=(",", ":")).encode("utf-8"))


def _clear_owner(browser: str, profile: str, request_id: str) -> bool:
    path = _owner_path(browser, profile)
    record = _owner_record(browser, profile)
    if not record or record.get("request_id") != request_id:
        return False
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    return True


def _normalize_token(value: str) -> str | None:
    token = value.strip()
    prefix = "PLAYWRIGHT_MCP_EXTENSION_TOKEN="
    if token.startswith(prefix):
        token = token[len(prefix):].strip()
    return token if TOKEN_RE.fullmatch(token) else None


def _secret_path(browser: str, profile: str) -> Path:
    path = (SECRET_ROOT / f"playwright-mcp-{browser}-{_profile_slug(profile)}.dpapi").resolve()
    root = SECRET_ROOT.resolve()
    if path.parent != root:
        raise ValueError("token path escaped the protected token directory")
    return path


def _entropy(browser: str, profile: str) -> bytes:
    return f"AutoComputer|PlaywrightExtension|{browser}|{profile.casefold()}".encode("utf-8")


def _dpapi_protect(value: str, browser: str, profile: str) -> bytes:
    try:
        import win32crypt
    except ImportError as exc:
        raise RuntimeError("pywin32 is required; run this command with your Auto Computer Python venv") from exc
    protected = win32crypt.CryptProtectData(
        value.encode("utf-8"),
        "AutoComputer Playwright extension token",
        _entropy(browser, profile),
        None,
        None,
        CRYPTPROTECT_UI_FORBIDDEN,
    )
    return bytes(protected)


def _dpapi_unprotect(value: bytes, browser: str, profile: str) -> str:
    try:
        import win32crypt
    except ImportError as exc:
        raise RuntimeError("pywin32 is required; run this command with your Auto Computer Python venv") from exc
    _, clear = win32crypt.CryptUnprotectData(
        value,
        _entropy(browser, profile),
        None,
        None,
        CRYPTPROTECT_UI_FORBIDDEN,
    )
    return bytes(clear).decode("utf-8")


def _token_source(browser: str, profile: str) -> tuple[str | None, str]:
    env_token = os.environ.get("PLAYWRIGHT_MCP_EXTENSION_TOKEN", "")
    if env_token:
        normalized = _normalize_token(env_token)
        return (normalized, "process_environment") if normalized else (None, "invalid_process_environment_token")
    path = _secret_path(browser, profile)
    if not path.is_file():
        return None, "missing"
    token = _normalize_token(_dpapi_unprotect(path.read_bytes(), browser, profile))
    if not token:
        return None, "invalid_protected_token"
    return token, "dpapi_file"


def _cli_env() -> dict[str, str]:
    env = os.environ.copy()
    # An inherited client setting must not close or adopt the user's tabs.
    for key in ("PLAYWRIGHT_MCP_CLOSE_TABS_ON_DISCONNECT", "PLAYWRIGHT_MCP_RESUME_SESSION"):
        env.pop(key, None)
    env["NO_UPDATE_NOTIFIER"] = "1"
    node_opts = env.get("NODE_OPTIONS", "").strip()
    if "--dns-result-order" not in node_opts:
        env["NODE_OPTIONS"] = f"{node_opts} --dns-result-order=ipv4first".strip()
    return env


def _cli_list() -> dict[str, Any]:
    if not CLI.is_file():
        raise FileNotFoundError(f"Playwright CLI not found: {CLI}")
    node = os.environ.get("AUTO_COMPUTER_NODE") or "node"
    proc = subprocess.run(
        [node, str(CLI), "--json", "list", "--all"],
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=12,
        env=_cli_env(),
    )
    if proc.returncode != 0:
        raise RuntimeError("Playwright CLI session listing failed")
    try:
        value = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError("Playwright CLI returned invalid session data") from exc
    if not isinstance(value, dict):
        raise RuntimeError("Playwright CLI returned an unexpected session result")
    return value


def _browser_version(exe: str) -> tuple[int, ...] | None:
    try:
        import win32api

        info = win32api.GetFileVersionInfo(exe, "\\")
        ms, ls = info["FileVersionMS"], info["FileVersionLS"]
        return (ms >> 16, ms & 0xFFFF, ls >> 16, ls & 0xFFFF)
    except Exception:
        return None


def _window_snapshot(browser_exe: str) -> dict[str, Any] | None:
    """Read foreground state and minimized state for matching browser windows."""
    if os.name != "nt":
        return None
    try:
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.IsWindowVisible.restype = wintypes.BOOL
        user32.IsIconic.argtypes = [wintypes.HWND]
        user32.IsIconic.restype = wintypes.BOOL
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        target_basename = os.path.basename(browser_exe).casefold()
        process_query_limited_information = 0x1000
        foreground_value = user32.GetForegroundWindow()
        foreground_hwnd = int(foreground_value or 0)

        def window_info(hwnd: int) -> tuple[bool, str, bool]:
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
            if not pid.value:
                return False, "", False
            handle = kernel32.OpenProcess(process_query_limited_information, False, pid.value)
            if not handle:
                return False, "", False
            try:
                capacity = wintypes.DWORD(32768)
                buffer = ctypes.create_unicode_buffer(capacity.value)
                if not kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(capacity)):
                    return False, "", False
                if os.path.basename(buffer.value).casefold() != target_basename or (
                    os.path.isabs(browser_exe) and os.path.normcase(buffer.value) != os.path.normcase(browser_exe)
                ):
                    return False, "", False
            finally:
                kernel32.CloseHandle(handle)
            length = user32.GetWindowTextLengthW(wintypes.HWND(hwnd))
            title = ctypes.create_unicode_buffer(max(1, int(length) + 1))
            user32.GetWindowTextW(wintypes.HWND(hwnd), title, len(title))
            minimized = bool(user32.IsIconic(wintypes.HWND(hwnd)))
            return True, title.value, minimized

        foreground_is_browser = False
        if foreground_hwnd:
            foreground_is_browser, _, _ = window_info(foreground_hwnd)

        candidates: list[tuple[int, str, bool]] = []
        callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def visit(hwnd: int, _lparam: int) -> bool:
            if user32.IsWindowVisible(wintypes.HWND(hwnd)):
                matches, caption, minimized = window_info(int(hwnd))
                if matches:
                    candidates.append((int(hwnd), caption, minimized))
            return True

        callback = callback_type(visit)
        if not user32.EnumWindows(callback, 0):
            return None
        target = next((item for item in candidates if item[0] == foreground_hwnd), None)
        if target is None and candidates:
            target = candidates[0]
        return {
            "foreground_hwnd": foreground_hwnd,
            "foreground_is_browser": foreground_is_browser,
            "target_hwnd": target[0] if target else None,
            "target_caption": target[1] if target else None,
            "browser_windows": [
                {"hwnd": hwnd, "is_minimized": minimized}
                for hwnd, _caption, minimized in candidates
            ],
        }
    except Exception:
        return None


def _caption_variants(caption: str) -> set[str]:
    base = {caption}
    for match in _EDGE_MORE_PAGES_RE.finditer(caption):
        base.add(caption[:match.start()] + caption[match.end():])
    variants = set(base)
    for item in base:
        for match in _SLEEPING_TAB_MARKER_RE.finditer(item):
            variants.add(item[:match.start()] + item[match.end():])
    return variants


def _captions_equivalent(before_caption: str, after_caption: str) -> bool:
    if before_caption == after_caption:
        return True
    return bool(_caption_variants(before_caption) & _caption_variants(after_caption))


def _foreground_result(before: dict[str, Any] | None, after: dict[str, Any] | None) -> tuple[str, bool | None]:
    if before is None or after is None:
        return "unavailable", None
    same_window = before.get("foreground_hwnd") == after.get("foreground_hwnd")
    before_caption = before.get("target_caption")
    after_caption = after.get("target_caption")
    # Only treat a changed foreground as focus theft when the browser is the
    # foreground after attach. Another app taking focus is a legitimate user
    # action and should not make a background attach fail.
    before_browser = before.get("foreground_is_browser", before_caption is not None)
    after_browser = after.get("foreground_is_browser", after_caption is not None)
    caption_preserved = None
    if before_browser and after_browser and before_caption is not None and after_caption is not None:
        caption_preserved = _captions_equivalent(before_caption, after_caption)
    foreground_check = "changed" if after_browser and not same_window else "preserved"
    return foreground_check, caption_preserved


def _background_window_status(before: dict[str, Any] | None, after: dict[str, Any] | None) -> str:
    """Detect foreground acquisition, visible new windows and restores."""
    if before is None or after is None:
        return "unavailable"
    before_windows = {
        int(item["hwnd"]): bool(item["is_minimized"])
        for item in before.get("browser_windows", [])
        if isinstance(item, dict) and "hwnd" in item and "is_minimized" in item
    }
    after_windows = {
        int(item["hwnd"]): bool(item["is_minimized"])
        for item in after.get("browser_windows", [])
        if isinstance(item, dict) and "hwnd" in item and "is_minimized" in item
    }
    if ("foreground_hwnd" in before and after.get("foreground_is_browser")
            and after.get("foreground_hwnd") != before["foreground_hwnd"]):
        return "changed"
    minimized_before = {hwnd for hwnd, is_minimized in before_windows.items() if is_minimized}
    if any(hwnd not in after_windows or not after_windows[hwnd] for hwnd in minimized_before):
        return "changed"
    if any(hwnd not in before_windows and not is_minimized for hwnd, is_minimized in after_windows.items()):
        return "changed"
    if not minimized_before and not (before_windows and "foreground_hwnd" in before and "foreground_hwnd" in after):
        return "unavailable"
    return "preserved"


@contextmanager
def _window_events():
    """Catch transient restores and focus changes between the endpoint checks."""
    if os.name != "nt":
        yield lambda *_: False
        return
    import win32gui

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    callback_type = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND,
                                      wintypes.LONG, wintypes.LONG, wintypes.DWORD, wintypes.DWORD)
    user32.SetWinEventHook.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE,
                                       callback_type, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD]
    user32.SetWinEventHook.restype = wintypes.HANDLE
    user32.UnhookWinEvent.argtypes = [wintypes.HANDLE]
    activated, restored = set(), set()

    @callback_type
    def callback(_hook, event, hwnd, obj, child, _thread, _tick):
        if hwnd and not obj and not child:
            (activated if event == 3 else restored).add(int(hwnd))

    def changed(before, after):
        # OUTOFCONTEXT callbacks run on the installing thread when it pumps messages.
        win32gui.PumpWaitingMessages()
        if not before:
            return False
        initial = before.get("browser_windows", [])
        targets = {item["hwnd"] for item in initial + (after or {}).get("browser_windows", [])}
        minimized = {item["hwnd"] for item in initial if item["is_minimized"]}
        return bool((activated & (targets - {before.get("foreground_hwnd")})) or restored & minimized)

    # EVENT_SYSTEM_FOREGROUND and EVENT_SYSTEM_MINIMIZEEND. Never move a window back.
    hooks = [user32.SetWinEventHook(event, event, None, callback, 0, 0, 0) for event in (3, 23)]
    try:
        yield changed
    finally:
        for hook in hooks:
            if hook:
                user32.UnhookWinEvent(hook)


def _profile_window_ids(browser: str, profile: str, snapshot: dict[str, Any]) -> set[int]:
    """Match ordinary Windows Chromium windows, not startup boost, PWAs or another profile."""
    from win32com.propsys import propsys, pscon
    import win32gui

    app_id = "Chrome" if browser == "chrome" else "MSEdge"
    if profile.casefold() != "default":
        # Chromium's Windows app id suffix is the sanitized data and profile directories.
        app_id += ".UserData." + re.sub("[^a-zA-Z0-9]", "", profile)
    matches = set()
    for window in snapshot.get("browser_windows", []):
        hwnd = window["hwnd"]
        try:
            if win32gui.GetClassName(hwnd) != "Chrome_WidgetWin_1":
                continue
            props = propsys.SHGetPropertyStoreForWindow(hwnd, propsys.IID_IPropertyStore)
            actual = props.GetValue(pscon.PKEY_AppUserModel_ID).GetValue()
            if actual and actual.casefold() == app_id.casefold():
                matches.add(hwnd)
        except Exception:
            continue  # A disappearing or unidentified window is not a safe launch target.
    return matches


def _background_attach_blocker(browser: str, profile: str, snapshot: dict[str, Any] | None) -> str | None:
    if not snapshot or not snapshot.get("browser_windows"):
        return "no_existing_browser_window"
    try:
        matches = _profile_window_ids(browser, profile, snapshot)
    except (ImportError, OSError):
        matches = set()
    if not matches:
        return "no_verified_profile_window"
    # Edge 159 has restored minimized windows even with --open-in-background.
    # A live extension connection can still be used without launching the browser.
    if browser == "edge" and matches != {snapshot.get("foreground_hwnd")}:
        return "edge_background_attach_may_activate_window"
    return None


def _profile_root(browser: str, profile: str) -> Path:
    local_value = os.environ.get("LOCALAPPDATA", "")
    if not local_value:
        raise RuntimeError("LOCALAPPDATA is unavailable")
    local = Path(local_value)
    product = Path("Google") / "Chrome" if browser == "chrome" else Path("Microsoft") / "Edge"
    return local / product / "User Data" / profile


def _read_extension_manifest(directory: Path) -> str | None:
    try:
        manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if manifest.get("name") == "Playwright Extension" and isinstance(manifest.get("version"), str):
        return manifest["version"]
    return None


def _extension_version(browser: str, profile: str) -> str | None:
    profile_dir = _profile_root(browser, profile)
    base = profile_dir / "Extensions" / EXTENSION_ID
    try:
        versions = sorted((p for p in base.iterdir() if p.is_dir()), reverse=True)
    except OSError:
        versions = []
    for directory in versions:
        ver = _read_extension_manifest(directory)
        if ver:
            return ver

    # Fall back to unpacked/sideloaded extension paths in Chrome/Edge preferences.
    for pref_name in ("Secure Preferences", "Preferences"):
        pref_path = profile_dir / pref_name
        try:
            prefs = json.loads(pref_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        rec = prefs.get("extensions", {}).get("settings", {}).get(EXTENSION_ID)
        if not isinstance(rec, dict) or rec.get("disable_reasons") or rec.get("state") == 0:
            continue
        raw_path = rec.get("path")
        if isinstance(raw_path, str) and raw_path.strip():
            candidate = Path(raw_path)
            candidates = [candidate] if candidate.is_absolute() else [profile_dir / "Extensions" / candidate, profile_dir / candidate]
            for ext_dir in candidates:
                ver = _read_extension_manifest(ext_dir)
                if ver:
                    return ver
        manifest = rec.get("manifest")
        if isinstance(manifest, dict) and manifest.get("name") == "Playwright Extension" and isinstance(manifest.get("version"), str):
            return manifest["version"]
    return None


def _version_at_least(value: str | None, minimum: tuple[int, ...]) -> bool:
    if not value:
        return False
    try:
        parts = tuple(int(part) for part in value.split("."))
    except ValueError:
        return False
    parts = (parts + (0,) * len(minimum))[:len(minimum)]
    return parts >= minimum


def _version_text(version: tuple[int, ...] | None) -> str | None:
    return ".".join(map(str, version)) if version else None


def _is_running(exe_name: str) -> bool:
    if os.name != "nt":
        return False
    try:
        proc = subprocess.run(
            ["tasklist", "/FI", f"IMAGENAME eq {exe_name}", "/NH"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
        )
        return exe_name.casefold() in (proc.stdout or "").casefold()
    except (OSError, subprocess.SubprocessError):
        return False


def _session_profile(item: dict[str, Any]) -> str | None:
    """Read profile identity when reported by the CLI without trusting display titles."""
    for key in ("profile", "profileName", "profileDirName", "profileDirectory", "userDataDir"):
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return Path(value.strip().rstrip("/\\")).name
    target = item.get("target")
    if isinstance(target, str):
        match = re.search(r"(?:^|[/\\])(?:profile|user-data-dir)[=/\\]([^/\\?#]+)", target, re.I)
        if match:
            return match.group(1)
        match = re.search(r"extension://(?:chrome|msedge|edge)/([^/?#]+)", target, re.I)
        if match:
            return match.group(1)
    return None


def _find_session(data: dict[str, Any], name: str, browser: str, profile: str | None = None) -> dict[str, Any] | None:
    expected = _browser_name(browser)
    sessions = data.get("browsers", [])
    if not isinstance(sessions, list):
        return None
    for item in sessions:
        if not isinstance(item, dict) or item.get("name") != name:
            continue
        browser_type = str(item.get("browserType", "")).casefold()
        browser_matches = (expected == "chrome" and browser_type in {"chrome", "chromium"}) or (
            expected == "msedge" and browser_type in {"msedge", "edge"}
        )
        profile_marker = _session_profile(item)
        # Default session names encode the requested profile. Custom names need
        # explicit profile metadata before they may be reused.
        profile_matches = profile is None or (
            profile_marker is not None and profile_marker.casefold() == profile.casefold()
        ) or (
            profile_marker is None and name == _default_session(browser, profile)
        )
        if browser_matches and profile_matches and item.get("status") == "open":
            return item
        conflict = {"name": name, "conflict": True}
        if not browser_matches:
            conflict["conflict_reason"] = "browser_mismatch"
        elif not profile_matches:
            conflict["conflict_reason"] = "profile_mismatch_or_unverified"
        else:
            conflict["conflict_reason"] = "session_not_open"
        return conflict
    return None


def _open_browser_sessions(data: dict[str, Any], browser: str) -> list[dict[str, Any]]:
    """List open Playwright Extension sessions for the selected browser family."""
    expected = _browser_name(browser)
    sessions = data.get("browsers", [])
    if not isinstance(sessions, list):
        return []
    found: list[dict[str, Any]] = []
    for item in sessions:
        if not isinstance(item, dict) or item.get("status") != "open":
            continue
        browser_type = str(item.get("browserType", "")).casefold()
        matches = (expected == "chrome" and browser_type in {"chrome", "chromium"}) or (
            expected == "msedge" and browser_type in {"msedge", "edge"}
        )
        if not matches:
            continue
        found.append({
            "name": item.get("name"),
            "attached": bool(item.get("attached")),
            "compatible": bool(item.get("compatible")),
            "profile": _session_profile(item),
        })
    return found


def _status(browser: str, profile: str, session: str) -> dict[str, Any]:
    exe = _browser_exe(browser)
    data = _cli_list()
    version = _browser_version(exe)
    snapshot = _window_snapshot(exe)
    running = bool(snapshot and snapshot.get("browser_windows"))
    token, token_source = _token_source(browser, profile)
    extension_version = _extension_version(browser, profile)
    existing = _find_session(data, session, browser, profile)
    conflict = bool(existing and existing.get("conflict"))
    attached = bool(existing and existing.get("attached") and not conflict)
    supports_native_background = bool(
        version is not None
        and ((browser == "chrome" and version >= MIN_BACKGROUND_CHROME) or (browser == "edge" and version >= MIN_BACKGROUND_EDGE))
    )
    extension_installed = extension_version is not None
    extension_background_supported = _version_at_least(extension_version, (0, 5, 0))
    already_reusable = attached and bool(existing.get("compatible"))
    window_blocker = None if already_reusable else _background_attach_blocker(browser, profile, snapshot)
    can_reconnect = bool(token and not window_blocker and supports_native_background
                         and extension_background_supported and not conflict)
    blockers: list[str] = []
    if conflict:
        blockers.append(
            "session_name_profile_mismatch_or_unverified"
            if existing.get("conflict_reason") == "profile_mismatch_or_unverified"
            else "session_name_in_use_by_another_browser"
        )
    if window_blocker:
        blockers.append(window_blocker)
    if not supports_native_background and not already_reusable:
        blockers.append("unsupported_browser_version_for_background_attach")
    if not extension_installed:
        blockers.append("playwright_extension_not_detected")
    elif not extension_background_supported:
        blockers.append("playwright_extension_0_5_0_or_later_required_for_background_mode")
    if not token and not already_reusable:
        blockers.append("no_authorized_extension_token")
    return {
        "ok": True,
        "browser": browser,
        "profile": profile,
        "session": session,
        "browser_running": running,
        "browser_version": _version_text(version),
        "supports_native_background_flag": supports_native_background,
        "extension_installed": extension_installed,
        "extension_version": extension_version,
        "token_source": token_source,
        "session_reusable": already_reusable,
        "session_route_status": "reusable" if already_reusable else ("conflict" if conflict else "absent"),
        "session_conflict_reason": existing.get("conflict_reason") if conflict else None,
        "open_browser_sessions": _open_browser_sessions(data, browser),
        "can_reconnect_in_background": can_reconnect,
        "blockers": blockers,
    }


def _save_token(browser: str, profile: str) -> dict[str, Any]:
    if not sys.stdin.isatty():
        raise RuntimeError("save-token requires an interactive terminal; no token was read or saved")
    print(
        "Open the Playwright Extension Manage clients page in the selected browser profile, copy its profile token, then paste it here.",
        file=sys.stderr,
    )
    token = _normalize_token(getpass.getpass("Paste the copied token assignment (input hidden): "))
    if not token:
        raise ValueError("token was empty or invalid; nothing was saved")
    protected = _dpapi_protect(token, browser, profile)
    path = _secret_path(browser, profile)
    path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write(path, protected)
    return {"ok": True, "browser": browser, "profile": profile, "saved": True, "storage": "Windows DPAPI CurrentUser"}


def _atomic_write(path: Path, content: bytes) -> None:
    fd, temp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_path, path)
    finally:
        temp_path.unlink(missing_ok=True)


def _reconnect(
    browser: str,
    profile: str,
    session: str,
    *,
    strict_foreground: bool = False,
    status: dict[str, Any] | None = None,
) -> dict[str, Any]:
    status = status if status is not None else _status(browser, profile, session)
    if status["session_reusable"]:
        return {**status, "ok": True, "reused_existing_session": True}
    if not status["can_reconnect_in_background"]:
        return {**status, "ok": False, "reused_existing_session": False}

    token, _ = _token_source(browser, profile)
    if not token:
        return {**status, "ok": False, "blockers": ["no_authorized_extension_token"]}
    browser_exe = _browser_exe(browser)
    before = _window_snapshot(browser_exe)
    env = _cli_env()
    env["PLAYWRIGHT_MCP_EXTENSION_TOKEN"] = token
    env["PLAYWRIGHT_MCP_BACKGROUND"] = "1"
    env["PLAYWRIGHT_MCP_PROFILE_DIR_NAME"] = profile
    if profile.casefold() == "default":
        target = f"--extension={_browser_name(browser)}"
    else:
        target = f"--cdp=extension://{_browser_name(browser)}/{profile}"
    node = os.environ.get("AUTO_COMPUTER_NODE") or "node"
    attach_diag = ""
    attached = None
    proc = None
    try:
        for attempt in range(2):
            current = _window_snapshot(browser_exe) if attempt else before
            blocker = _background_attach_blocker(browser, profile, current)
            if blocker or (attempt and _background_window_status(before, current) != "preserved"):
                return {**status, "ok": False, "can_reconnect_in_background": False,
                        "blockers": [blocker or "browser_window_changed_before_retry"],
                        "background_window_status": _background_window_status(before, current)}
            proc = subprocess.run(
                [node, str(CLI), "attach", target, f"--session={session}", "--no-tab-group"],
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=40,
                env=env,
            )
            raw_out = "\n".join(
                ln.strip() for ln in ((proc.stderr or "") + "\n" + (proc.stdout or "")).splitlines()
                if ln.strip() and "TOKEN" not in ln.upper() and token not in ln
            )
            attach_diag = raw_out[-240:] if raw_out else ""
            try:
                attached = _find_session(_cli_list(), session, browser, profile)
            except Exception:
                attached = None
                break  # An unknown registry state is not proof that a retry is safe.
            # Retry only a failed attach with no registered session. Never retry
            # when attach succeeded or may already have attached the profile.
            if proc.returncode == 0 or attached or attempt == 1:
                break
    except subprocess.TimeoutExpired:
        after = _window_snapshot(browser_exe)
        foreground_check, caption_preserved = _foreground_result(before, after)
        background_window_status = _background_window_status(before, after)
        return {
            **status,
            "ok": False,
            "error": "Playwright CLI attach timed out; output was suppressed",
            "foreground_check": foreground_check,
            "browser_active_caption_preserved": caption_preserved,
            "background_window_status": background_window_status,
        }
    after = _window_snapshot(browser_exe)
    foreground_check, caption_preserved = _foreground_result(before, after)
    background_window_status = _background_window_status(before, after)
    session_verified = bool(
        proc is not None
        and proc.returncode == 0
        and attached
        and not attached.get("conflict")
        and attached.get("status") == "open"
        and attached.get("attached")
        and attached.get("compatible")
    )
    error = None
    fg_ok = (not strict_foreground) or (foreground_check != "changed" and foreground_check != "unavailable" and caption_preserved is not False)
    window_ok = (not strict_foreground) or background_window_status != "changed"
    if proc.returncode != 0:
        error = f"Playwright CLI attach failed: {attach_diag}" if attach_diag else "Playwright CLI attach failed; output was suppressed"
    elif not session_verified:
        error = "Attach was not verified in the session registry; no retry was attempted"
    elif strict_foreground and foreground_check == "changed":
        error = "Foreground window changed during attach"
    elif strict_foreground and caption_preserved is False:
        error = "Browser active window caption changed during attach"
    elif strict_foreground and foreground_check == "unavailable":
        error = "Foreground preservation could not be verified"
    elif strict_foreground and background_window_status == "changed":
        error = "Minimized browser window state changed during attach"
    return {
        "ok": bool(session_verified and fg_ok and window_ok),
        "reused_existing_session": False,
        "attach_return_code": proc.returncode,
        "session_verified": session_verified,
        "background_mode": True,
        "foreground_check": foreground_check,
        "browser_active_caption_preserved": caption_preserved,
        "background_window_status": background_window_status,
        "browser": browser,
        "profile": profile,
        "session": session,
        "output_suppressed": True,
        "attach_attempts": attempt + 1,
        **({"error": error} if error else {}),
    }


_CLOSE_BLANK_TABS_CODE = (
    "async page => { const pages = page.context().pages(); let closed = 0; "
    "for (const p of pages) { try { if (p.url() === 'about:blank' && !p.isClosed()) { "
    "await p.close(); closed++; } } catch {} } return { closed }; }"
)


def _close_blank_extension_tabs(name: str, node: str, env: dict[str, str]) -> int:
    try:
        proc = subprocess.run(
            [node, str(CLI), f"-s={name}", "--raw", "run-code", _CLOSE_BLANK_TABS_CODE],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            env=env,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            payload = json.loads(proc.stdout.strip())
            if isinstance(payload, dict) and isinstance(payload.get("closed"), int):
                return payload["closed"]
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return 0


def _detach(
    browser: str,
    profile: str,
    session: str,
    *,
    detach_all: bool = False,
    close_blank_tabs: bool = False,
    owner_request_id: str | None = None,
) -> dict[str, Any]:
    if owner_request_id is not None:
        record = _owner_record(browser, profile)
        if (not record or record.get("request_id") != owner_request_id
                or record.get("session") != session or record.get("detachable") is not True):
            return {"ok": True, "skipped": True, "skip_reason": "session_owner_changed", "detached": []}
    data = _cli_list()
    open_sessions = _open_browser_sessions(data, browser)
    if owner_request_id is not None:
        match = _find_session(data, session, browser, profile)
        if match and (match.get("conflict") or not match.get("attached")):
            return {"ok": False, "skipped": True, "error": "session_identity_changed", "detached": []}
    if detach_all:
        targets = [str(item["name"]) for item in open_sessions if item.get("name")]
    else:
        open_names = {str(item["name"]) for item in open_sessions if item.get("name")}
        targets = [session] if session in open_names else []

    if not targets:
        return {
            "ok": True,
            "browser": browser,
            "profile": profile,
            "already_detached": True,
            "detached": [],
            "remaining": open_sessions,
            "closed_blank_tabs": 0,
        }

    node = os.environ.get("AUTO_COMPUTER_NODE") or "node"
    env = _cli_env()
    detached: list[str] = []
    detach_errors: dict[str, str] = {}
    closed_blank_tabs = 0
    for name in targets:
        if close_blank_tabs and name.startswith("auto-computer-"):
            closed_blank_tabs += _close_blank_extension_tabs(name, node, env)
        proc = subprocess.run(
            [node, str(CLI), f"-s={name}", "detach"],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            env=env,
        )
        if proc.returncode == 0:
            detached.append(name)
        else:
            detach_errors[name] = f"{name}: {(proc.stderr or proc.stdout).strip() or f'exit {proc.returncode}'}"

    after_sessions = _open_browser_sessions(_cli_list(), browser)
    after_names = {str(item["name"]) for item in after_sessions if item.get("name")}
    errors: list[str] = []
    for name, err_msg in detach_errors.items():
        if name in after_names:
            errors.append(err_msg)
        elif name not in detached:
            detached.append(name)
    still_open = [name for name in targets if name in after_names]
    ok = not still_open and not errors
    return {
        "ok": ok,
        "browser": browser,
        "profile": profile,
        "already_detached": False,
        "detached": detached,
        "remaining": after_sessions,
        "closed_blank_tabs": closed_blank_tabs,
        **({"error": "; ".join(errors) if errors else f"sessions still open: {', '.join(still_open)}"} if not ok else {}),
    }


def main() -> None:
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("status", "save-token", "reconnect", "detach"):
        cmd = sub.add_parser(name)
        cmd.add_argument("--browser", choices=("chrome", "edge"), default="chrome")
        cmd.add_argument("--profile", default="Default")
        if name != "save-token":
            cmd.add_argument("--session", default=None)
        if name == "detach":
            cmd.add_argument("--owner-request-id", default=None)
        if name == "reconnect":
            cmd.add_argument("--strict-foreground", action="store_true")
        if name == "detach":
            cmd.add_argument("--all", action="store_true", dest="detach_all")

    args = parser.parse_args()
    started = time.perf_counter()
    try:
        args.profile = _profile_name(args.profile)
        if args.command == "save-token":
            result = _save_token(args.browser, args.profile)
        else:
            args.session = args.session or _default_session(args.browser, args.profile)
            if not SESSION_RE.fullmatch(args.session):
                raise ValueError("session must use letters, numbers, dot, underscore, or hyphen")
            if args.command == "status":
                result = _status(args.browser, args.profile, args.session)
            elif args.command == "reconnect":
                with _session_scope_lock(args.browser, args.profile, 6000) as acquired:
                    result = (
                        _reconnect(args.browser, args.profile, args.session, strict_foreground=bool(args.strict_foreground))
                        if acquired else {"ok": False, "error": "profile_session_busy"}
                    )
            else:
                if args.owner_request_id:
                    if not SESSION_RE.fullmatch(args.owner_request_id):
                        raise ValueError("owner request identifier is invalid")
                    with _session_scope_lock(args.browser, args.profile, 6000) as acquired:
                        if not acquired:
                            result = {"ok": False, "skipped": True, "skip_reason": "profile_session_busy", "detached": []}
                        else:
                            result = _detach(
                                args.browser, args.profile, args.session,
                                detach_all=False, owner_request_id=args.owner_request_id,
                            )
                            _clear_owner(args.browser, args.profile, args.owner_request_id)
                else:
                    if args.detach_all:
                        open_for_browser = _open_browser_sessions(_cli_list(), args.browser)
                        profile_values = {item.get("profile") for item in open_for_browser}
                        if any(not isinstance(item, str) for item in profile_values):
                            result = {"ok": False, "error": "profile_scope_unverified; no sessions were detached"}
                        else:
                            profiles = sorted(profile_values)
                            deadline = time.monotonic() + 6
                            with ExitStack() as locks:
                                acquired = True
                                for scoped_profile in profiles:
                                    remaining = max(0, int((deadline - time.monotonic()) * 1000))
                                    if not locks.enter_context(_session_scope_lock(args.browser, scoped_profile, remaining)):
                                        acquired = False
                                        break
                                result = (
                                    _detach(args.browser, args.profile, args.session, detach_all=True)
                                    if acquired else {"ok": False, "error": "profile_session_busy; no sessions were detached"}
                                )
                    else:
                        with _session_scope_lock(args.browser, args.profile, 6000) as acquired:
                            result = (
                                _detach(args.browser, args.profile, args.session, detach_all=False)
                                if acquired else {"ok": False, "error": "profile_session_busy"}
                            )
        result["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 2)
        emit_json(result, 0 if result.get("ok") else 1)
    except Exception as exc:
        # Never echo command-line secret material or tool output.
        emit_json({"ok": False, "error": str(exc), "elapsed_ms": round((time.perf_counter() - started) * 1000, 2)}, 1)


if __name__ == "__main__":
    main()

