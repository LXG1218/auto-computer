#!/usr/bin/env python3
"""Lightweight stdio MCP bridge for background Windows UIA and guarded foreground handoffs."""

from __future__ import annotations

from collections import OrderedDict
from contextlib import contextmanager, nullcontext
import atexit
import json
import os
import queue
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Iterator


def _default_home() -> Path:
    env_home = os.environ.get("AUTO_COMPUTER_HOME", "").strip()
    if env_home:
        return Path(env_home)
    local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
    return (Path(local_app_data) if local_app_data else Path.home()) / "AutoComputer"


def _resolve_uia_worker() -> Path:
    env_worker = os.environ.get("AUTO_COMPUTER_UIA_WORKER", "").strip()
    if env_worker:
        return Path(env_worker)
    for env_key in ("ANTIGRAVITY_UIA_SCRIPT", "AUTO_COMPUTER_UIA_SCRIPT"):
        val = os.environ.get(env_key, "").strip()
        if val:
            p = Path(val)
            return p if p.suffix.lower() == ".py" else p.with_name("win_uia_worker.py")
    repo_candidate = Path(__file__).resolve().parent.parent / "skill" / "auto-computer" / "scripts" / "win_uia_worker.py"
    if repo_candidate.is_file():
        return repo_candidate
    home_candidate = _default_home() / "skills" / "auto-computer" / "scripts" / "win_uia_worker.py"
    if home_candidate.is_file():
        return home_candidate
    return Path.home() / ".codex" / "skills" / "auto-computer" / "scripts" / "win_uia_worker.py"


def _resolve_winapp() -> Path | None:
    env_winapp = os.environ.get("AUTO_COMPUTER_WINAPP", "").strip()
    if env_winapp:
        return Path(env_winapp)
    tools_dir = os.environ.get("AUTO_COMPUTER_TOOLS_DIR", "").strip()
    base = Path(tools_dir) if tools_dir else _default_home() / "tools"
    candidate = base / "winapp" / "winapp.exe"
    if candidate.is_file():
        return candidate
    which = shutil.which("winapp") or shutil.which("winapp.exe")
    return Path(which) if which else None


UIA_WORKER = _resolve_uia_worker()
GUARD_SCRIPT = Path(__file__).resolve().with_name("foreground_guard.py")
if str(UIA_WORKER.resolve().parent) not in sys.path:
    sys.path.insert(0, str(UIA_WORKER.resolve().parent))
from desktop_policy import launch_registered_target
import adapter_registry
import foreground_input

MAX_ACTIONS = 20
MAX_WAIT_MS = 10_000
PROCESS_TIMEOUT_S = 30
DAEMON_BOOT_TIMEOUT_S = 15
WINAPP = _resolve_winapp()
FOREGROUND_TIMEOUT_S = 45
DAEMON_IDLE_TIMEOUT_S = float(os.environ.get("AUTO_COMPUTER_DAEMON_IDLE_S", "600"))
DEFAULT_MAX_BYTES = 12_000
NOISE_WINDOW_CLASSES = {
    "UAC_InputIndicatorOverlayWnd",
    "IME",
    "Default IME",
    "MSCTFIME UI",
    "Base_PowerMessageWindow",
    "Chrome_SystemMessageWindow",
    "DisplayICC_SystemMessageWindow",
}
_TREE_CACHE: OrderedDict[str, tuple[str, tuple[Any, ...], list[dict[str, Any]]]] = OrderedDict()
_TREE_SEQ = 0
_FOREGROUND_OBSERVATIONS: OrderedDict[str, tuple[Any, tuple[int, int, int, int], int, int, float]] = OrderedDict()
_FOREGROUND_CLICK_ID = 0
_ASYNC_POINTER_CLEANUP: set[str] = set()
_WINDOW_LIFECYCLES: dict[str, dict[str, Any]] = {}
_WINDOW_LIFECYCLE_TTL_S = 600.0
_WINDOW_LIFECYCLE_MAX = 16

TOOLS = [
    {
        "name": "launch_registered_app",
        "description": "Launch verified app minimized.",
        "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]},
    },
    {
        "name": "list_windows",
        "description": "List windows (hwnd, pid, process, className, physicalBounds).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "process": {"type": "string"},
                "include_hidden": {"type": "boolean"},
            },
        },
    },
    {
        "name": "inspect_window",
        "description": "Inspect UIA controls under hwnd (max_bytes, delta_base).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "hwnd": {"type": ["string", "integer"]},
                "max_depth": {"type": "integer"},
                "limit": {"type": "integer"},
                "name_regex": {"type": "string"},
                "automation_id": {"type": "string"},
                "control_type": {"type": "string"},
                "max_bytes": {"type": "integer"},
                "delta_base": {"type": "string"},
            },
            "required": ["hwnd"],
        },
    },
    {
        "name": "run_actions",
        "description": "Up to 20 actions per hwnd/process. UIA read key text/grid. __fg_ocr__ region/keywords/limit.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "hwnd": {"type": ["string", "integer"]},
                "process": {"type": "string"},
                "allow_foreground": {"type": "boolean"},
                "binding_app": {"type": "string"},
                "actions": {"type": "array", "items": {"type": "object"}},
            },
            "required": ["actions"],
        },
    },
    {
        "name": "foreground_desktop",
        "description": "Guarded foreground screenshot/input (glow + Esc abort).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "hwnd": {"type": ["string", "integer"]},
                "action": {"type": "string", "enum": ["screenshot", "click", "drag", "click_batch", "type", "keys", "scroll"]},
                "foreground": {"type": "boolean"},
                "expected_pid": {"type": "integer"},
                "expected_bounds": {"type": "array", "items": {"type": "integer"}},
                "expected_foreground": {"type": ["string", "integer"]},
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "to_x": {"type": "integer"},
                "to_y": {"type": "integer"},
                "button": {"type": "string"},
                "text": {"type": "string"},
                "keys": {"type": "string"},
                "selector": {"type": "string"},
                "direction": {"type": "string"},
                "wheel": {"type": "integer"},
                "points": {"type": "array", "items": {"type": "array", "items": {"type": "integer"}}},
                "screenshot_id": {"type": "string"},
                "interval_ms": {"type": "integer"},
                "region": {"type": "array", "items": {"type": "integer"}, "minItems": 4, "maxItems": 4},
            },
            "required": ["hwnd", "action", "foreground", "expected_pid", "expected_bounds"],
        },
    },
    {
        "name": "window_lifecycle",
        "description": "Restore HWND without activation, finish to re-minimize.",
        "inputSchema": {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["restore", "finish"]},
            "hwnd": {"type": ["string", "integer"]}, "pid": {"type": "integer"},
            "bounds": {"type": "array", "items": {"type": "integer"}},
            "lease_id": {"type": "string"}}, "required": ["action"]},
    },
]


class BridgeError(Exception):
    pass


class UiaOperationTimeout(BridgeError):
    """A hard UIA deadline expired, with mutation status retained for callers."""

    def __init__(self, timeout_s: float, *, needs_readback: bool) -> None:
        self.needs_readback = needs_readback
        suffix = "; an action may have taken effect, read back before retrying" if needs_readback else ""
        super().__init__(f"UIA operation timed out after {timeout_s}s{suffix}")


def _write_message(obj: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def _hwnd(value: Any) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise BridgeError("hwnd must be a decimal integer or 0x-prefixed hexadecimal string")
    raw = str(value).strip()
    try:
        n = int(raw, 16) if raw.lower().startswith("0x") else int(raw, 10)
    except ValueError as exc:
        raise BridgeError("invalid hwnd") from exc
    if n <= 0 or n > 0x7FFFFFFFFFFFFFFF:
        raise BridgeError("hwnd is outside the supported positive handle range")
    return str(n)


def _int_arg(args: dict[str, Any], key: str, default: int, low: int, high: int) -> int:
    value = args.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise BridgeError(f"{key} must be an integer from {low} to {high}")
    return value


def _clean_sensitive(obj: Any) -> Any:
    """The source UIA script does not expose IsPassword; never pass contents through."""
    if isinstance(obj, dict):
        return {k: _clean_sensitive(v) for k, v in obj.items() if k.lower() not in {"value", "text"}}
    if isinstance(obj, list):
        return [_clean_sensitive(v) for v in obj]
    return obj


def _compact_control(rec: Any) -> dict[str, Any]:
    if not isinstance(rec, dict):
        return {}
    out: dict[str, Any] = {}
    for k, v in rec.items():
        if v is None or v == "" or v == [] or v == {}:
            continue
        if k == "isEnabled" and v is True:
            continue
        if k == "isOffscreen" and v is False:
            continue
        if (
            k == "bounds"
            and isinstance(v, dict)
            and all(isinstance(v.get(p), int) and not isinstance(v.get(p), bool) for p in ("x", "y", "width", "height"))
        ):
            out["bounds"] = [v["x"], v["y"], v["width"], v["height"]]
            continue
        out[k] = v
    return out


def _control_sig(ctrl: dict[str, Any]) -> tuple[Any, ...]:
    return (
        ctrl.get("controlType", ""),
        ctrl.get("automationId", ""),
        ctrl.get("className", ""),
        ctrl.get("name", ""),
        ctrl.get("depth"),
    )


def _control_key(ctrl: dict[str, Any], idx: int) -> tuple[Any, ...]:
    return (
        ctrl.get("controlType", ""),
        ctrl.get("automationId", ""),
        ctrl.get("className", ""),
        ctrl.get("depth"),
        idx,
    )


def _cache_inspect(tree_id: str, hwnd: str, view: tuple[Any, ...], controls: list[dict[str, Any]]) -> None:
    _TREE_CACHE[tree_id] = (hwnd, view, controls)
    while len(_TREE_CACHE) > 16:
        _TREE_CACHE.popitem(last=False)


def _apply_inspect_budget(
    result: dict[str, Any],
    hwnd: str,
    *,
    max_bytes: int = DEFAULT_MAX_BYTES,
    delta_base: str | None = None,
    view: tuple[Any, ...] = (),
) -> dict[str, Any]:
    global _TREE_SEQ
    if not result.get("ok") or not isinstance(result.get("controls"), list):
        return result

    compact = [_compact_control(c) for c in result["controls"]]
    _TREE_SEQ += 1
    new_id = f"t{_TREE_SEQ}"
    out = dict(result)
    out["tree_id"] = new_id
    out["controls"] = compact

    if delta_base and out.get("truncated"):
        out["delta_fallback"] = "incomplete_view"
    elif delta_base:
        cached = _TREE_CACHE.get(delta_base)
        if not cached:
            out["delta_fallback"] = "baseline_not_found"
        elif cached[0] != hwnd:
            out["delta_fallback"] = "hwnd_mismatch"
        elif cached[1] != view:
            out["delta_fallback"] = "view_mismatch"
        else:
            prev_controls = cached[2]
            prev_by_key: dict[tuple[Any, ...], dict[str, Any]] = {}
            seen_prev: dict[tuple[Any, ...], int] = {}
            for c in prev_controls:
                base_k = (c.get("controlType", ""), c.get("automationId", ""), c.get("className", ""), c.get("depth"))
                idx = seen_prev.get(base_k, 0)
                seen_prev[base_k] = idx + 1
                prev_by_key[_control_key(c, idx)] = c

            curr_by_key: dict[tuple[Any, ...], dict[str, Any]] = {}
            seen_curr: dict[tuple[Any, ...], int] = {}
            for c in compact:
                base_k = (c.get("controlType", ""), c.get("automationId", ""), c.get("className", ""), c.get("depth"))
                idx = seen_curr.get(base_k, 0)
                seen_curr[base_k] = idx + 1
                curr_by_key[_control_key(c, idx)] = c

            added = [c for k, c in curr_by_key.items() if k not in prev_by_key]
            removed = [c for k, c in prev_by_key.items() if k not in curr_by_key]
            changed = []
            for k, curr_c in curr_by_key.items():
                prev_c = prev_by_key.get(k)
                if prev_c is not None and curr_c != prev_c:
                    changed.append(curr_c)

            denom = max(1, len(prev_controls) + len(compact))
            if (len(added) + len(removed) + len(changed)) / denom <= 0.5:
                delta_out: dict[str, Any] = {
                    "ok": True,
                    "delta": True,
                    "tree_id": new_id,
                    "delta_base": delta_base,
                    "added": added,
                    "removed": removed,
                    "changed": changed,
                }
                if len(json.dumps(delta_out, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) <= max_bytes:
                    _cache_inspect(new_id, hwnd, view, compact)
                    return delta_out
                out["delta_fallback"] = "delta_exceeds_max_bytes"
            else:
                out["delta_fallback"] = "change_ratio_exceeded"

    encoded = json.dumps(out, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(encoded) > max_bytes:
        def candidate(end: int) -> dict[str, Any]:
            return {**out, "controls": compact[:end], "count": end,
                    "truncated": True, "truncatedByBytes": True}

        low, high = 0, len(compact)
        while low < high:
            mid = (low + high + 1) // 2
            size = len(json.dumps(candidate(mid), ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
            if size <= max_bytes:
                low = mid
            else:
                high = mid - 1
        out = candidate(low)
        final_size = len(json.dumps(out, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        if final_size > max_bytes:
            raise BridgeError("inspect metadata exceeds max_bytes; no complete truncation envelope fits")
    elif not out.get("truncated"):
        # A delta baseline must describe controls the caller actually received.
        _cache_inspect(new_id, hwnd, view, compact)
    return out


def _selector_present(action: dict[str, Any]) -> bool:
    return any(action.get(k) not in (None, "") for k in ("automationId", "name", "nameRegex", "controlType", "className"))


def _validate_actions(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_ACTIONS:
        raise BridgeError(f"actions must be an array containing 1 to {MAX_ACTIONS} actions")
    allowed = {"set_value", "invoke", "toggle", "select", "expand", "collapse", "read", "assert", "wait"}
    selectors = {"automationId", "name", "nameRegex", "controlType", "className", "index"}
    clean: list[dict[str, Any]] = []
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            raise BridgeError(f"actions[{i}] must be an object")
        action = dict(item)
        op = action.pop("op", None)
        if op is None:
            op = action.pop("action", None)
        if op is None:
            op = action.pop("type", None)
        if not isinstance(op, str) or op.lower() not in allowed:
            raise BridgeError(f"actions[{i}].op must be one of: {', '.join(sorted(allowed))}")
        op = op.lower()
        action["op"] = op
        if op == "wait":
            if "ms" in action:
                _int_arg(action, "ms", 0, 0, MAX_WAIT_MS)
            else:
                if not _selector_present(action):
                    raise BridgeError(f"actions[{i}] wait needs ms or a selector")
                _int_arg(action, "timeout_ms", 5000, 1, MAX_WAIT_MS)
        elif not _selector_present(action):
            raise BridgeError(f"actions[{i}] requires an explicit UIA selector")
        if op == "assert" and action.get("field", "name") in {"value", "text"}:
            raise BridgeError("assert on value/text is disabled because the underlying UIA script cannot identify password controls")
        if op == "read" and "key" in action and action["key"] not in {"name", "automationId", "controlType", "className", "isEnabled", "isOffscreen", "bounds", "patterns", "toggleState", "isSelected", "text", "grid"}:
            raise BridgeError(f"actions[{i}] read key is not supported")
        if op == "set_value" and not isinstance(action.get("value"), str):
            raise BridgeError(f"actions[{i}] set_value requires a string value")
        if action.get("automationId") == "__fg_ocr__" and op == "read":
            if "region" in action:
                region = action["region"]
                if not isinstance(region, (list, tuple)) or len(region) != 4 or any(isinstance(v, bool) or not isinstance(v, int) for v in region):
                    raise BridgeError(f"actions[{i}] __fg_ocr__ region must be four integers")
                x, y, width, height = region
                if x < 0 or y < 0 or width <= 0 or height <= 0:
                    raise BridgeError(f"actions[{i}] __fg_ocr__ region must have nonnegative origin and positive size")
                action["region"] = list(region)
            if "keywords" in action and (not isinstance(action["keywords"], list) or len(action["keywords"]) > 32 or any(not isinstance(v, str) or not v.strip() for v in action["keywords"])):
                raise BridgeError(f"actions[{i}] __fg_ocr__ keywords must be up to 32 nonempty strings")
            if "limit" in action:
                _int_arg(action, "limit", 100, 1, 500)
        if op == "toggle" and action.get("state") is not None and str(action["state"]).lower() not in {"on", "off", "true", "false", "1", "0", "checked", "unchecked"}:
            raise BridgeError(f"actions[{i}] toggle state must be on or off")
        if op == "assert" and action.get("field", "name") not in {"name", "toggleState", "isSelected", "automationId", "controlType", "className", "isEnabled", "isOffscreen"}:
            raise BridgeError(f"actions[{i}] assert field is not supported by the privacy-safe bridge")
        if "index" in action:
            _int_arg(action, "index", 0, 0, 100)
        if "submit" in action and not isinstance(action["submit"], bool):
            raise BridgeError(f"actions[{i}] submit must be a boolean")
        extra = {"region", "keywords", "limit"} if op == "read" and action.get("automationId") == "__fg_ocr__" else set()
        unknown_selector_keys = set(action) - selectors - {"op", "action", "value", "state", "key", "field", "equals", "contains", "ms", "timeout_ms", "submit"} - extra
        if unknown_selector_keys:
            raise BridgeError(f"actions[{i}] has unsupported fields: {', '.join(sorted(unknown_selector_keys))}")
        clean.append(action)
    return clean


def _resolve_action_bindings(hwnd: str, raw_actions: Any, binding_app: Any,
                             binding_cache: dict[str, dict[str, Any]] | None = None) -> tuple[list[dict[str, Any]], int | None]:
    actions = raw_actions
    if not isinstance(actions, list) or not any(isinstance(a, dict) and "binding" in a for a in actions):
        if binding_app is not None:
            raise BridgeError("binding_app requires at least one action with binding")
        return _validate_actions(actions), None
    if not isinstance(binding_app, str) or not binding_app.strip() or len(binding_app) > 128:
        raise BridgeError("binding_app is required when actions use binding")
    if len(actions) > MAX_ACTIONS:
        raise BridgeError(f"actions must be an array with at most {MAX_ACTIONS} entries")
    if not UIA_WORKER.is_file():
        raise BridgeError("verified bindings require the background UIA worker")
    if os.name != "nt":
        raise BridgeError("verified background bindings require Windows HWND owner verification")
    try:
        pid, app = adapter_registry.window_owner(int(hwnd))
    except Exception as exc:
        raise BridgeError("could not verify target HWND owner; select a current window") from exc
    if app.casefold() != binding_app.strip().casefold():
        raise BridgeError(f"binding_app mismatch: HWND owner is {app or 'unknown'}; use targeted inspect")
    if pid <= 0:
        raise BridgeError("target HWND PID could not be verified; use targeted inspect")
    translated = []
    bound_indexes = []
    for i, original in enumerate(actions):
        if not isinstance(original, dict):
            translated.append(original)
            continue
        action = dict(original)
        if "binding" in action:
            key = action.pop("binding")
            bound_indexes.append(i)
            if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", key):
                raise BridgeError(f"actions[{i}].binding must be a valid binding key")
            try:
                item = (binding_cache or {}).get(key)
                if item is None:
                    item = adapter_registry.get_binding(app, key)
            except (ValueError, OSError) as exc:
                raise BridgeError(f"binding {key!r} is invalid: {exc}; use targeted inspect") from exc
            if not item or item.get("verification") != "tested_background" or item.get("route") != "uia":
                raise BridgeError(f"binding {key!r} is missing or not tested_background UIA; use targeted inspect")
            if str(item.get("app", "")).casefold() != app.casefold() or str(item.get("action", "")).casefold() != key.casefold():
                raise BridgeError(f"binding {key!r} identity does not match its registry key; use targeted inspect")
            if any(action.get(k) not in (None, "") for k in ("automationId", "name", "nameRegex", "controlType", "className", "index")):
                raise BridgeError(f"actions[{i}] cannot combine binding with an explicit selector; use targeted inspect")
            selector = item.get("selector")
            if not isinstance(selector, dict) or set(selector) - {"name", "automation_id", "control_type", "expect_control_type"}:
                raise BridgeError(f"binding {key!r} has an unsupported selector; use targeted inspect")
            if any(not isinstance(value, str) for value in selector.values()) or selector.get("automation_id", "").startswith("__"):
                raise BridgeError(f"binding {key!r} refers to a reserved selector; use targeted inspect")
            if selector.get("automation_id"):
                action["automationId"] = selector["automation_id"]
            if selector.get("name"):
                action["name"] = selector["name"]
            control_type = selector.get("expect_control_type") or selector.get("control_type")
            if control_type:
                action["controlType"] = control_type
            if not any(action.get(k) for k in ("automationId", "name")):
                raise BridgeError(f"binding {key!r} lacks an exact name or automation_id; use targeted inspect")
        translated.append(action)
    validated = _validate_actions(translated)
    for index in bound_indexes:
        validated[index]["_requireUnique"] = True
    return validated, pid


@contextmanager
def _foreground_guard(enabled: bool, pointer_state: Path | None = None) -> Iterator[Path | None]:
    if not enabled or os.name != "nt" or not GUARD_SCRIPT.is_file():
        yield None
        return
    fd, name = tempfile.mkstemp(prefix="ac-abort-", suffix=".flag")
    os.close(fd)
    abort_path = Path(name)
    abort_path.unlink(missing_ok=True)
    proc: subprocess.Popen[bytes] | None = None

    def cleanup_paths() -> None:
        for item in (abort_path, pointer_state, pointer_state.with_suffix(pointer_state.suffix + ".tmp") if pointer_state else None):
            if item is not None:
                try:
                    item.unlink(missing_ok=True)
                except OSError:
                    pass

    def reap_guard(child: subprocess.Popen[bytes]) -> None:
        try:
            try:
                child.wait(timeout=0.65)
            except subprocess.TimeoutExpired:
                child.terminate()
                try:
                    child.wait(timeout=1.0)
                except Exception:
                    child.kill()
        finally:
            cleanup_paths()
            if pointer_state is not None:
                _ASYNC_POINTER_CLEANUP.discard(str(pointer_state))
    try:
        guard_args = [sys.executable, "-X", "utf8", str(GUARD_SCRIPT), "--abort-file", str(abort_path), "--parent-pid", str(os.getpid())]
        if pointer_state is not None:
            guard_args += ["--pointer-state", str(pointer_state)]
        proc = subprocess.Popen(
            guard_args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError:
        proc = None
    try:
        yield abort_path
    finally:
        deferred_cleanup = False
        if proc is not None and proc.poll() is None:
            if pointer_state is not None:
                deferred_cleanup = True
                _ASYNC_POINTER_CLEANUP.add(str(pointer_state))
                threading.Thread(target=reap_guard, args=(proc,), name="ac-foreground-render-reaper", daemon=True).start()
            else:
                if abort_path.is_file():
                    try:
                        proc.wait(timeout=0.45)
                    except Exception:
                        pass
                if proc.poll() is None:
                    try:
                        proc.terminate()
                        proc.wait(timeout=1.0)
                    except Exception:
                        try:
                            proc.kill()
                        except Exception:
                            pass
        if not deferred_cleanup:
            cleanup_paths()


def _kill_process_tree(proc: subprocess.Popen[Any]) -> None:
    if os.name == "nt" and proc.pid:
        try:
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                timeout=3.0,
                check=False,
            )
        except Exception:
            pass
    if proc.poll() is None:
        try:
            proc.kill()
        except Exception:
            pass


def _release_stuck_inputs() -> None:
    """Release any physically held modifier keys or mouse buttons after an abrupt abort."""
    if os.name != "nt":
        return
    import ctypes
    from ctypes import wintypes

    class _MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", wintypes.LONG),
            ("dy", wintypes.LONG),
            ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.c_size_t),
        ]

    class _KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.c_size_t),
        ]

    class _HARDWAREINPUT(ctypes.Structure):
        _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]

    class _INPUT_UNION(ctypes.Union):
        _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT), ("hi", _HARDWAREINPUT)]

    class _INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("union", _INPUT_UNION)]

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    user32.GetAsyncKeyState.restype = ctypes.c_short
    user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int]
    user32.SendInput.restype = wintypes.UINT

    KEYEVENTF_EXTENDEDKEY = 0x0001
    KEYEVENTF_KEYUP = 0x0002
    MOUSEEVENTF_LEFTUP = 0x0004
    MOUSEEVENTF_RIGHTUP = 0x0010

    items: list[_INPUT] = []
    for vk, ext in (
        (0x11, False), (0xA2, False), (0xA3, True),
        (0x10, False), (0xA0, False), (0xA1, True),
        (0x12, False), (0xA4, False), (0xA5, True),
        (0x5B, True), (0x5C, True),
    ):
        if user32.GetAsyncKeyState(vk) & 0x8000:
            flags = KEYEVENTF_KEYUP | (KEYEVENTF_EXTENDEDKEY if ext else 0)
            items.append(_INPUT(type=1, union=_INPUT_UNION(ki=_KEYBDINPUT(wVk=vk, wScan=0, dwFlags=flags, time=0, dwExtraInfo=0))))
    if user32.GetAsyncKeyState(0x01) & 0x8000:
        items.append(_INPUT(type=0, union=_INPUT_UNION(mi=_MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=MOUSEEVENTF_LEFTUP, time=0, dwExtraInfo=0))))
    if user32.GetAsyncKeyState(0x02) & 0x8000:
        items.append(_INPUT(type=0, union=_INPUT_UNION(mi=_MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=MOUSEEVENTF_RIGHTUP, time=0, dwExtraInfo=0))))
    if items:
        arr = (_INPUT * len(items))(*items)
        user32.SendInput(len(items), arr, ctypes.sizeof(_INPUT))


def _run_watched(
    command: list[str],
    *,
    timeout_s: float,
    abort_file: Path | None,
    label: str,
    env: dict[str, str] | None = None,
) -> tuple[int, str, str]:
    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startupinfo.wShowWindow = subprocess.SW_HIDE
    proc = subprocess.Popen(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        startupinfo=startupinfo,
        encoding="utf-8",
        errors="replace",
    )
    out_chunks: list[str] = []
    err_chunks: list[str] = []

    def _drain(stream: Any, bucket: list[str]) -> None:
        if stream is None:
            return
        try:
            bucket.append(stream.read() or "")
        except Exception:
            pass
        finally:
            try:
                stream.close()
            except Exception:
                pass

    t_out = threading.Thread(target=_drain, args=(proc.stdout, out_chunks), daemon=True)
    t_err = threading.Thread(target=_drain, args=(proc.stderr, err_chunks), daemon=True)
    t_out.start()
    t_err.start()

    deadline = time.monotonic() + timeout_s
    while True:
        if abort_file is not None and abort_file.is_file():
            _release_stuck_inputs()
            _kill_process_tree(proc)
            t_out.join(timeout=0.5)
            t_err.join(timeout=0.5)
            raise BridgeError("Aborted by user (Esc)")
        ret = proc.poll()
        if ret is not None:
            t_out.join(timeout=2.0)
            t_err.join(timeout=2.0)
            return ret, "".join(out_chunks), "".join(err_chunks)
        if time.monotonic() >= deadline:
            _kill_process_tree(proc)
            t_out.join(timeout=0.5)
            t_err.join(timeout=0.5)
            raise BridgeError(f"{label} timed out after {timeout_s}s")
        time.sleep(0.01)


class _UiaDaemonClient:
    """Keeps a single STA Python UIA worker alive across background MCP calls."""

    def __init__(self, worker_path: Path, idle_timeout_s: float = DAEMON_IDLE_TIMEOUT_S) -> None:
        self.worker_path = worker_path
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._stderr_lines: list[str] = []
        self._seq = 0
        self._warming = False
        self._idle_timeout_s = max(0.0, float(idle_timeout_s))
        self._idle_timer: threading.Timer | None = None
        self._busy = False

    def _reader_loop(self, stdout: Any, target_queue: queue.Queue[str | None]) -> None:
        try:
            for line in stdout:
                target_queue.put(line)
        except Exception:
            pass
        finally:
            target_queue.put(None)

    def _stderr_loop(self, stderr: Any, bucket: list[str]) -> None:
        try:
            for line in stderr:
                bucket.append(line)
                if len(bucket) > 50:
                    del bucket[:-50]
        except Exception:
            pass

    def _drain_stderr(self) -> str:
        return "".join(self._stderr_lines).strip()

    def _ensure_started_locked(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            return
        self._close_locked()
        if not self.worker_path.is_file():
            raise BridgeError(f"UIA worker unavailable: {self.worker_path}")
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = subprocess.SW_HIDE
        env = os.environ.copy()
        env["WIN_UIA_SCRIPT_DIR"] = str(self.worker_path.resolve().parent)
        self._queue = queue.Queue()
        self._stderr_lines = []
        self._proc = subprocess.Popen(
            [sys.executable, "-X", "utf8", str(self.worker_path), "--daemon"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            startupinfo=startupinfo,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        assert self._proc.stdout is not None
        threading.Thread(
            target=self._reader_loop,
            args=(self._proc.stdout, self._queue),
            daemon=True,
        ).start()
        if self._proc.stderr is not None:
            threading.Thread(
                target=self._stderr_loop,
                args=(self._proc.stderr, self._stderr_lines),
                daemon=True,
            ).start()
        deadline = time.monotonic() + DAEMON_BOOT_TIMEOUT_S
        while True:
            rem = deadline - time.monotonic()
            if rem <= 0:
                self._close_locked()
                raise BridgeError("UIA worker timed out during COM/UIA startup")
            try:
                line = self._queue.get(timeout=rem)
            except queue.Empty:
                self._close_locked()
                raise BridgeError("UIA worker timed out during COM/UIA startup")
            if line is None:
                err = self._drain_stderr()
                self._close_locked()
                raise BridgeError(err or "UIA worker exited before reporting ready")
            text = line.strip()
            if not text:
                continue
            try:
                msg = json.loads(text)
            except json.JSONDecodeError as exc:
                self._close_locked()
                raise BridgeError(f"Invalid UIA worker startup line: {text[:400]}") from exc
            if msg.get("ready") is True:
                return
            self._close_locked()
            raise BridgeError(msg.get("error") or "UIA worker failed initialization")

    def _cancel_idle_timer_locked(self) -> None:
        timer = self._idle_timer
        self._idle_timer = None
        if timer is not None:
            timer.cancel()

    def _on_idle_timeout(self) -> None:
        with self._lock:
            if self._busy:
                return
            self._close_locked()

    def _schedule_idle_timer_locked(self) -> None:
        self._cancel_idle_timer_locked()
        if self._idle_timeout_s <= 0 or self._proc is None or self._proc.poll() is not None:
            return
        timer = threading.Timer(self._idle_timeout_s, self._on_idle_timeout)
        timer.daemon = True
        self._idle_timer = timer
        timer.start()

    def _close_locked(self) -> None:
        self._cancel_idle_timer_locked()
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
        except Exception:
            pass
        if proc.poll() is None:
            try:
                proc.wait(timeout=1.5)
            except Exception:
                try:
                    proc.terminate()
                    proc.wait(timeout=1.0)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
        for pipe in (proc.stdout, proc.stderr):
            if pipe is not None:
                try:
                    pipe.close()
                except Exception:
                    pass

    def warm_async(self) -> None:
        if not self.worker_path.is_file() or self._warming:
            return
        self._warming = True

        def _warm() -> None:
            try:
                with self._lock:
                    self._ensure_started_locked()
            except Exception:
                pass
            finally:
                self._warming = False

        threading.Thread(target=_warm, daemon=True).start()

    def close(self) -> None:
        with self._lock:
            self._close_locked()

    def request(self, payload: dict[str, Any], timeout_s: float = PROCESS_TIMEOUT_S) -> dict[str, Any]:
        with self._lock:
            self._busy = True
            self._cancel_idle_timer_locked()
            try:
                self._ensure_started_locked()
                assert self._proc is not None and self._proc.stdin is not None
                self._seq += 1
                req_id = self._seq
                line = json.dumps({"id": req_id, "args": payload}, ensure_ascii=False, separators=(",", ":")) + "\n"
                try:
                    self._proc.stdin.write(line)
                    self._proc.stdin.flush()
                except OSError as exc:
                    self._close_locked()
                    raise BridgeError(f"Failed writing request to UIA worker: {exc}") from exc

                deadline = time.monotonic() + timeout_s
                needs_readback = payload.get("mode") == "batch" and any(
                    isinstance(action, dict)
                    and str(action.get("op", "")).lower() in {"set_value", "invoke", "toggle", "select", "expand", "collapse"}
                    for action in payload.get("actions", [])
                )
                while True:
                    rem = deadline - time.monotonic()
                    if rem <= 0:
                        self._close_locked()
                        raise UiaOperationTimeout(timeout_s, needs_readback=needs_readback)
                    try:
                        raw_line = self._queue.get(timeout=rem)
                    except queue.Empty:
                        self._close_locked()
                        raise UiaOperationTimeout(timeout_s, needs_readback=needs_readback)
                    if raw_line is None:
                        err = self._drain_stderr()
                        self._close_locked()
                        raise BridgeError(err or "UIA worker terminated unexpectedly")
                    text = raw_line.strip()
                    if not text:
                        continue
                    try:
                        resp = json.loads(text)
                    except json.JSONDecodeError as exc:
                        self._close_locked()
                        raise BridgeError(f"Invalid UIA worker JSON line: {text[:400]}") from exc
                    if resp.get("id") != req_id:
                        continue
                    res = resp.get("result")
                    if not isinstance(res, dict):
                        raise BridgeError("UIA worker returned an unexpected result shape")
                    return res
            finally:
                self._busy = False
                if self._proc is not None and self._proc.poll() is None:
                    self._schedule_idle_timer_locked()


_UIA_DAEMON = _UiaDaemonClient(UIA_WORKER)
atexit.register(_UIA_DAEMON.close)


def _run_uia_oneshot(payload: dict[str, Any], allow_foreground: bool = False) -> dict[str, Any]:
    tmp_path: Path | None = None
    try:
        actions = payload.get("actions")
        args_payload = dict(payload)
        if isinstance(actions, list):
            fd, name = tempfile.mkstemp(prefix="codex-uia-", suffix=".json")
            tmp_path = Path(name)
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
                json.dump({"actions": actions}, f, ensure_ascii=False, separators=(",", ":"))
            args_payload.pop("actions", None)
            args_payload["actionsFile"] = str(tmp_path)

        if not UIA_WORKER.is_file():
            raise BridgeError(f"UIA worker unavailable: {UIA_WORKER}")
        env = os.environ.copy()
        env["WIN_UIA_SCRIPT_DIR"] = str(UIA_WORKER.resolve().parent)
        env["WIN_UIA_ARGS"] = json.dumps(args_payload, ensure_ascii=False, separators=(",", ":"))
        command = [sys.executable, "-X", "utf8", str(UIA_WORKER)]
        label = "UIA worker"

        with foreground_input.mutex_lease() if allow_foreground else nullcontext():
            with _foreground_guard(allow_foreground) as abort_file:
                returncode, raw_stdout, raw_stderr = _run_watched(command, timeout_s=PROCESS_TIMEOUT_S, abort_file=abort_file, label=label, env=env)
        stdout = raw_stdout.strip()
        if not stdout:
            detail = raw_stderr.strip() or f"{label} exited with code {returncode} without JSON output"
            raise BridgeError(detail)
        try:
            result = json.loads(stdout.splitlines()[-1])
        except json.JSONDecodeError as exc:
            raise BridgeError(f"invalid UIA JSON output (exit {returncode}): {stdout[-1200:]}") from exc
        if not isinstance(result, dict):
            raise BridgeError("UIA returned an unexpected result shape")
        result = _clean_sensitive(result)
        if returncode != 0 and result.get("ok") is not False:
            raise BridgeError(result.get("error") or f"{label} exited with code {returncode}")
        return result
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


def _run_uia(payload: dict[str, Any], allow_foreground: bool = False) -> dict[str, Any]:
    if not allow_foreground and UIA_WORKER.is_file():
        result = _UIA_DAEMON.request(payload, timeout_s=PROCESS_TIMEOUT_S)
        return _clean_sensitive(result)
    return _run_uia_oneshot(payload, allow_foreground=allow_foreground)


def _action_requires_foreground(action: dict[str, Any]) -> bool:
    aid = str(action.get("automationId", ""))
    if not aid.startswith("__fg_"):
        return False
    op = str(action.get("op", "")).lower()
    return not (op == "read" and aid == "__fg_ocr__")


def _enum_windows_fast(proc_name: str = "", include_hidden: bool = False) -> list[dict[str, Any]] | None:
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        enum_proc_t = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        user32.EnumWindows.argtypes = [enum_proc_t, wintypes.LPARAM]
        user32.EnumWindows.restype = wintypes.BOOL
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetClassNameW.restype = ctypes.c_int
        user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        user32.GetWindowRect.restype = wintypes.BOOL

        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        ]
        kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL

        target = proc_name.strip()
        if target.casefold().endswith(".exe"):
            target = target[:-4]
        target_cf = target.casefold()

        pid_stem_cache: dict[int, str] = {}
        cls_buf = ctypes.create_unicode_buffer(256)
        exe_buf = ctypes.create_unicode_buffer(512)
        windows: list[dict[str, Any]] = []

        def _proc_stem(pid_val: int) -> str:
            if pid_val in pid_stem_cache:
                return pid_stem_cache[pid_val]
            stem = ""
            handle = kernel32.OpenProcess(0x1000, False, pid_val)  # PROCESS_QUERY_LIMITED_INFORMATION
            if handle:
                try:
                    size = wintypes.DWORD(len(exe_buf))
                    if kernel32.QueryFullProcessImageNameW(handle, 0, exe_buf, ctypes.byref(size)):
                        stem = Path(exe_buf.value).stem
                finally:
                    kernel32.CloseHandle(handle)
            pid_stem_cache[pid_val] = stem
            return stem

        @enum_proc_t
        def _cb(hwnd_val: int, _lparam: int) -> bool:
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd_val, ctypes.byref(pid))
            pid_val = int(pid.value)
            if pid_val <= 0:
                return True
            stem = _proc_stem(pid_val)
            if target_cf and (not stem or stem.casefold() != target_cf):
                return True
            cls_len = user32.GetClassNameW(hwnd_val, cls_buf, len(cls_buf))
            cls = cls_buf.value[:cls_len] if cls_len > 0 else ""
            if cls.startswith(("ACGlow_", "ACBanner_")):
                return True
            if not include_hidden and cls in NOISE_WINDOW_CLASSES:
                return True
            rect = wintypes.RECT()
            rect_ok = bool(user32.GetWindowRect(hwnd_val, ctypes.byref(rect)))
            if not rect_ok and not include_hidden:
                return True
            item: dict[str, Any] = {
                "hwnd": f"0x{int(hwnd_val):X}",
                "pid": pid_val,
                "process": stem,
                "className": cls,
            }
            if rect_ok:
                width = int(rect.right - rect.left)
                height = int(rect.bottom - rect.top)
                if not include_hidden and (width <= 0 or height <= 0):
                    return True
                item["physicalBounds"] = [int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)]
            windows.append(item)
            return True

        user32.EnumWindows(_cb, 0)
        return windows
    except Exception:
        return None


def _enum_process_windows_fast(proc_name: str) -> list[dict[str, Any]] | None:
    return _enum_windows_fast(proc_name, include_hidden=False)


def _resolve_hwnd_for_process(process_name: Any) -> str:
    if not isinstance(process_name, str) or not process_name.strip() or len(process_name) > 128 or re.search(r"[\r\n\x00]", process_name):
        raise BridgeError("process must be a non-empty string")
    proc = process_name.strip()
    wins = _enum_process_windows_fast(proc)
    if wins is None:
        listed = _call("list_windows", {"process": proc})
        wins = listed.get("windows") or []
    if not wins:
        raise BridgeError(f"No active window found for process {proc!r}")
    if len(wins) == 1:
        return str(wins[0]["hwnd"])
    profile_rec = adapter_registry.get_profile(proc, "app")
    main_class = (profile_rec or {}).get("profile", {}).get("main_class")
    candidates = wins
    if isinstance(main_class, str) and main_class:
        cls_hits = [w for w in wins if w.get("className") == main_class]
        if len(cls_hits) == 1:
            return str(cls_hits[0]["hwnd"])
        if cls_hits:
            candidates = cls_hits
    primary = [w for w in candidates if not any(tok in str(w.get("className") or "") for tok in ("ToolSaveBits", "TrayIcon"))]
    if len(primary) == 1:
        return str(primary[0]["hwnd"])
    raise BridgeError(
        f"Multiple windows matched process {proc!r}; specify hwnd explicitly: {[(w.get('hwnd'), w.get('className')) for w in wins]}"
    )


def _call(name: str, args: Any) -> dict[str, Any]:
    if not isinstance(args, dict):
        raise BridgeError("tool arguments must be an object")
    if name == "list_windows":
        process = args.get("process", "")
        if not isinstance(process, str):
            raise BridgeError("process must be a string")
        include_hidden = args.get("include_hidden", False)
        if not isinstance(include_hidden, bool):
            raise BridgeError("include_hidden must be a boolean")
        payload: dict[str, Any] = {"mode": "windows", "includeUntitled": True}
        if process.strip():
            if len(process) > 128 or re.search(r"[\r\n\x00]", process):
                raise BridgeError("invalid process name")
            payload["process"] = process.strip()
        fast_wins = _enum_windows_fast(process.strip(), include_hidden=include_hidden)
        if fast_wins is not None:
            return {"ok": True, "windows": fast_wins}
        result = _run_uia(payload)
        if result.get("ok") is not True:
            result.pop("windows", None)
            return result
        safe_windows = []
        for window in result.get("windows", []):
            cls = window.get("className")
            if isinstance(cls, str) and (cls.startswith("ACGlow_") or cls.startswith("ACBanner_")):
                continue
            bounds = window.get("bounds") or {}
            has_bounds = all(isinstance(bounds.get(k), int) and not isinstance(bounds.get(k), bool) for k in ("x", "y", "width", "height"))
            if not include_hidden:
                if cls in NOISE_WINDOW_CLASSES:
                    continue
                if has_bounds and bounds["width"] == 0 and bounds["height"] == 0:
                    continue
            item = {k: window.get(k) for k in ("hwnd", "pid", "process", "className")}
            if has_bounds:
                item["physicalBounds"] = [bounds["x"], bounds["y"], bounds["x"] + bounds["width"], bounds["y"] + bounds["height"]]
            safe_windows.append(item)
        return {"ok": True, "windows": safe_windows}
    if name == "launch_registered_app":
        app_id = args.get("id")
        if not isinstance(app_id, str):
            raise BridgeError("id must be a string")
        try:
            return launch_registered_target(app_id)
        except (OSError, ValueError) as exc:
            raise BridgeError(str(exc)) from exc
    if name == "window_lifecycle":
        return _window_lifecycle(args)
    if name == "inspect_window":
        hwnd = _hwnd(args.get("hwnd"))
        depth = _int_arg(args, "max_depth", 5, 1, 8)
        limit = _int_arg(args, "limit", 50, 1, 100)
        max_bytes = _int_arg(args, "max_bytes", DEFAULT_MAX_BYTES, 2000, 65536)
        delta_base = args.get("delta_base")
        if delta_base is not None and (not isinstance(delta_base, str) or len(delta_base) > 64):
            raise BridgeError("delta_base must be a string of at most 64 characters")
        payload = {"mode": "inspect", "hwnd": hwnd, "maxDepth": depth, "limit": limit}
        for key, dst_key in (("name_regex", "name"), ("automation_id", "automationId"), ("control_type", "controlType")):
            val = args.get(key)
            if val is not None:
                if not isinstance(val, str) or len(val) > 256 or re.search(r"[\r\n\x00]", val):
                    raise BridgeError(f"{key} must be a string of at most 256 characters")
                if val:
                    payload[dst_key] = val
        result = _run_uia(payload)
        result.pop("autoSetFocus", None)
        result.pop("totalScanned", None)
        result.pop("scanned", None)
        if result.get("deepQueryUsed") is False:
            result.pop("deepQueryUsed", None)
        win_info = result.get("window")
        if isinstance(win_info, dict):
            win_info.pop("title", None)
            if win_info.get("visible") is True:
                win_info.pop("visible", None)
            if win_info.get("minimized") is False:
                win_info.pop("minimized", None)
            b = win_info.pop("bounds", None)
            if isinstance(b, dict) and all(isinstance(b.get(k), int) and not isinstance(b.get(k), bool) for k in ("x", "y", "width", "height")):
                win_info["physicalBounds"] = [b["x"], b["y"], b["x"] + b["width"], b["y"] + b["height"]]
        owner_pid = win_info.get("pid") if isinstance(win_info, dict) else None
        view = (owner_pid, depth, limit, payload.get("name"), payload.get("automationId"), payload.get("controlType"))
        return _apply_inspect_budget(result, hwnd, max_bytes=max_bytes, delta_base=delta_base, view=view)
    if name == "run_actions":
        resolved_hwnd = None
        if args.get("hwnd") is not None:
            hwnd = _hwnd(args.get("hwnd"))
        elif args.get("process") is not None:
            hwnd = _resolve_hwnd_for_process(args["process"])
            resolved_hwnd = hwnd
        else:
            raise BridgeError("run_actions requires either hwnd or process")
        binding_cache: dict[str, dict[str, Any]] = {}
        routed = _execute_non_uia_binding(hwnd, args.get("actions"), args.get("binding_app"), binding_cache)
        if routed is not None:
            return routed
        allow_foreground = args.get("allow_foreground", False)
        if not isinstance(allow_foreground, bool):
            raise BridgeError("allow_foreground must be a boolean")
        if allow_foreground and args.get("binding_app") is not None:
            raise BridgeError("verified bindings are for background actions")
        actions, expected_pid = _resolve_action_bindings(hwnd, args.get("actions"), args.get("binding_app"), binding_cache)
        has_fg_action = any(_action_requires_foreground(a) for a in actions)
        if has_fg_action and not allow_foreground:
            raise BridgeError("Foreground self-drawn actions (__fg_*) require explicit allow_foreground=true")
        payload = {"mode": "batch", "hwnd": hwnd, "actions": actions, "allowForeground": allow_foreground}
        if expected_pid is not None:
            payload["expectedPid"] = expected_pid
        try:
            result = _run_uia(payload, allow_foreground=allow_foreground)
        except UiaOperationTimeout as exc:
            if exc.needs_readback:
                return {"ok": False, "error": str(exc), "needs_readback": True,
                        "actionsMayHaveTakenEffect": True}
            raise
        if resolved_hwnd is not None:
            result["resolvedHwnd"] = resolved_hwnd
        result.pop("autoSetFocus", None)
        if isinstance(result.get("results"), list):
            compact_steps = []
            for step in result["results"]:
                if not isinstance(step, dict):
                    continue
                s = dict(step)
                if "error" not in s:
                    s.pop("target", None)
                if isinstance(s.get("info"), dict):
                    s["info"] = _compact_control(s["info"])
                compact_steps.append(s)
            result["results"] = compact_steps
        if result.get("ok") and not allow_foreground and result.get("foregroundBefore") == result.get("foregroundAfter"):
            result.pop("foregroundBefore", None)
            result.pop("foregroundAfter", None)
            result.pop("pointerBefore", None)
            result.pop("pointerAfter", None)
            result["foregroundPreserved"] = True
        return result
    if name == "foreground_desktop":
        return _foreground_desktop(args)
    raise BridgeError(f"unknown tool: {name}")


def _run_window_helper(command: str, hwnd: int, pid: int) -> dict[str, Any]:
    helper = UIA_WORKER.resolve().parent / "win_background.py"
    if not helper.is_file():
        raise BridgeError("no-activate Win32 helper is unavailable")
    argv = [sys.executable, "-X", "utf8", str(helper), command, "--hwnd", str(hwnd), "--pid", str(pid)]
    code, stdout, stderr = _run_watched(argv, timeout_s=5, abort_file=None, label="window helper")
    try:
        value = json.loads(stdout.strip())
    except json.JSONDecodeError as exc:
        raise BridgeError(f"window helper returned invalid JSON: {stderr[-400:] or stdout[-400:]}") from exc
    if not isinstance(value, dict):
        raise BridgeError("window helper returned an invalid result")
    return value


def _window_lifecycle(args: dict[str, Any]) -> dict[str, Any]:
    action = args.get("action")
    if action == "restore":
        hwnd = int(_hwnd(args.get("hwnd")))
        pid = _int_arg(args, "pid", 0, 1, 0x7FFFFFFF)
        bounds = args.get("bounds")
        if (not isinstance(bounds, list) or len(bounds) != 4 or
                any(isinstance(x, bool) or not isinstance(x, int) for x in bounds)):
            raise BridgeError("bounds must be the current physical bounds for the explicit HWND")
        if os.name != "nt":
            raise BridgeError("window lifecycle is available only on Windows")
        try:
            owner_pid, _app = adapter_registry.window_owner(hwnd)
        except Exception as exc:
            raise BridgeError("could not verify HWND owner") from exc
        before = _window_state(hwnd)
        if owner_pid != pid or before["pid"] != pid or before["bounds"] != bounds:
            raise BridgeError("stale HWND/PID/bounds; inspect the target again")
        now = time.monotonic()
        for old_lease, entry in list(_WINDOW_LIFECYCLES.items()):
            if entry["expiresAt"] <= now:
                _WINDOW_LIFECYCLES.pop(old_lease, None)
        if any(entry["hwnd"] == hwnd for entry in _WINDOW_LIFECYCLES.values()):
            raise BridgeError("this HWND already has an active lifecycle lease")
        if len(_WINDOW_LIFECYCLES) >= _WINDOW_LIFECYCLE_MAX:
            raise BridgeError("too many active window lifecycle leases")
        if not before["visible"] and not before["minimized"]:
            raise BridgeError("hidden windows cannot be restored by this lifecycle")
        lease = uuid.uuid4().hex
        input_tick = _last_input_tick()
        if before["minimized"]:
            restored = _run_window_helper("show-noactivate", hwnd, pid)
            after = _window_state(hwnd)
            if not restored.get("ok") or after["pid"] != pid or after["minimized"] or not after["visible"]:
                return {"ok": False, "reason": "no-activate restore was not verified", "helper": restored, "stateAfter": after}
        else:
            after = before
        _WINDOW_LIFECYCLES[lease] = {"hwnd": hwnd, "pid": pid, "bounds": list(bounds),
                                     "wasMinimized": bool(before["minimized"]),
                                     "foreground": before["foregroundHwnd"],
                                     "inputTick": input_tick,
                                     "restoredBounds": list(after["bounds"]),
                                     "threadId": before.get("threadId"),
                                     "expiresAt": time.monotonic() + _WINDOW_LIFECYCLE_TTL_S}
        return {"ok": True, "lease_id": lease, "targetBefore": before, "targetAfter": after,
                "restored": bool(before["minimized"]), "activated": False}
    if action == "finish":
        lease = args.get("lease_id")
        if not isinstance(lease, str) or not lease:
            raise BridgeError("finish requires lease_id returned by restore")
        record = _WINDOW_LIFECYCLES.pop(lease, None)
        if record is None:
            raise BridgeError("unknown or already-finished lifecycle lease")
        if os.name != "nt":
            raise BridgeError("window lifecycle is available only on Windows")
        if record["expiresAt"] <= time.monotonic():
            return {"ok": False, "minimized": False, "reason": "lifecycle lease expired; preserving user state"}
        hwnd, pid = record["hwnd"], record["pid"]
        current = _window_state(hwnd)
        try:
            owner_pid, _app = adapter_registry.window_owner(hwnd)
        except Exception:
            owner_pid = 0
        if (owner_pid != pid or current["pid"] != pid or current["bounds"] != record["restoredBounds"] or
                (record["threadId"] is not None and current.get("threadId") != record["threadId"])):
            return {"ok": False, "minimized": False, "reason": "target identity or geometry changed; lease released", "targetAfter": current}
        if not record["wasMinimized"]:
            return {"ok": True, "minimized": False, "reason": "target was not originally minimized", "targetAfter": current}
        if (current["foregroundHwnd"] != record["foreground"] or current["foregroundHwnd"] == hwnd or
                _last_input_tick() != record["inputTick"]):
            return {"ok": True, "minimized": False, "reason": "foreground changed; preserving user state", "targetAfter": current}
        minimized = _run_window_helper("minimize-noactivate", hwnd, pid)
        after = _window_state(hwnd)
        return {"ok": bool(minimized.get("ok") and after["pid"] == pid and after["minimized"]),
                "minimized": bool(after.get("minimized")), "helper": minimized, "targetAfter": after}
    raise BridgeError("window_lifecycle action must be restore or finish")


def _last_input_tick() -> int:
    if os.name != "nt":
        raise BridgeError("window lifecycle is available only on Windows")
    import ctypes
    from ctypes import wintypes

    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

    info = LASTINPUTINFO(ctypes.sizeof(LASTINPUTINFO), 0)
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    if not user32.GetLastInputInfo(ctypes.byref(info)):
        raise BridgeError("could not verify user input state")
    return int(info.dwTime)


def _run_json_script(script_name: str, args: list[str], *, allow_nonzero: bool = False) -> dict[str, Any]:
    script = UIA_WORKER.resolve().parent / script_name
    if not script.is_file():
        raise BridgeError(f"desktop helper is unavailable: {script_name}")
    code, stdout, stderr = _run_watched([sys.executable, "-X", "utf8", str(script), *args],
                                        timeout_s=10, abort_file=None, label=script_name)
    try:
        result = json.loads(stdout.strip())
    except json.JSONDecodeError as exc:
        raise BridgeError(f"{script_name} returned invalid JSON: {stderr[-400:] or stdout[-400:]}") from exc
    if not isinstance(result, dict):
        raise BridgeError(f"{script_name} returned an invalid result")
    if code and not allow_nonzero:
        raise BridgeError(result.get("error") or f"{script_name} failed")
    return result


def _execute_non_uia_binding(hwnd: str, actions: Any, binding_app: Any,
                             binding_cache: dict[str, dict[str, Any]] | None = None) -> dict[str, Any] | None:
    if not isinstance(actions, list) or not any(isinstance(a, dict) and "binding" in a for a in actions):
        return None
    if not isinstance(binding_app, str) or not binding_app.strip() or len(binding_app) > 128:
        raise BridgeError("binding_app is required when actions use binding")
    if os.name != "nt":
        raise BridgeError("verified bindings require Windows HWND owner verification")
    loaded: list[tuple[int, str, dict[str, Any]]] = []
    for index, raw in enumerate(actions):
        if not isinstance(raw, dict) or "binding" not in raw:
            continue
        key = raw["binding"]
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", key):
            raise BridgeError("binding must be a valid registry key")
        try:
            item = adapter_registry.get_binding(binding_app.strip(), key)
        except (ValueError, OSError) as exc:
            raise BridgeError(f"binding {key!r} is invalid: {exc}") from exc
        if not item or str(item.get("app", "")).casefold() != binding_app.strip().casefold() or str(item.get("action", "")).casefold() != key.casefold():
            raise BridgeError(f"binding {key!r} identity does not match its registry key")
        loaded.append((index, key, item))
    if loaded and all(item.get("route") == "uia" for _, _, item in loaded):
        if binding_cache is not None:
            binding_cache.update({key: item for _, key, item in loaded})
        return None
    if len(actions) != 1 or len(loaded) != 1 or loaded[0][0] != 0:
        raise BridgeError("MSAA/Win32 bindings currently require a single isolated action; split the batch before execution")
    action = dict(actions[0])
    key = action.pop("binding")
    item = loaded[0][2]
    route, selector = item.get("route"), item.get("selector")
    try:
        pid, app = adapter_registry.window_owner(int(hwnd))
    except Exception as exc:
        raise BridgeError("could not verify target HWND owner; select a current window") from exc
    if app.casefold() != binding_app.strip().casefold() or pid <= 0:
        raise BridgeError(f"binding_app mismatch or unverified HWND owner: {app or 'unknown'}")
    if route not in {"msaa", "win32"} or not isinstance(selector, dict):
        raise BridgeError("unsupported desktop binding route or selector")
    if route == "msaa":
        if action.get("op", action.get("action", action.get("type"))) != "read":
            raise BridgeError("MSAA bindings are read-only exact locators")
        if set(selector) - {"name", "role", "expect_class"} or bool(selector.get("name")) == bool(selector.get("role")):
            raise BridgeError("MSAA binding requires exactly one exact name or role selector")
        argv = ["--hwnd", hwnd, "--pid", str(pid)]
        argv += ["--name", selector["name"]] if selector.get("name") else ["--role", selector["role"]]
        if selector.get("expect_class"):
            argv += ["--expect-class", selector["expect_class"]]
        result = _run_json_script("msaa_background.py", argv, allow_nonzero=True)
        matches = result.get("matches")
        if result.get("truncated"):
            raise BridgeError("MSAA scan was truncated; uniqueness cannot be established")
        if not isinstance(matches, list) or len(matches) != 1:
            raise BridgeError(f"MSAA binding matched {len(matches) if isinstance(matches, list) else 0} elements; exactly one is required")
        return {"ok": True, "route": "msaa", "results": [{"op": "read", "match": matches[0]}], "scan": {"visited": result.get("visited"), "truncated": False}}
    if action.get("op", action.get("action", action.get("type"))) != "set_value" or not isinstance(action.get("value"), str):
        raise BridgeError("Win32 native edit binding supports set_value with a string value only")
    if item.get("verification") not in {"tested_readback", "tested_background"}:
        raise BridgeError("Win32 set_value requires a readback-tested binding")
    if set(selector) - {"class_name", "control_id", "message"} or not isinstance(selector.get("class_name"), str):
        raise BridgeError("Win32 binding requires an exact class_name and control_id")
    if not selector.get("control_id") or selector.get("message") not in (None, "WM_SETTEXT"):
        raise BridgeError("Win32 binding only allows control_id resolved to WM_SETTEXT")
    try:
        control_id = int(str(selector["control_id"]), 0)
    except ValueError as exc:
        raise BridgeError("Win32 control_id must be a decimal or 0x-prefixed integer") from exc
    if not 0 <= control_id <= 0xFFFF:
        raise BridgeError("Win32 control_id must be between 0 and 65535")
    result = _run_json_script("win_background.py", ["set-native-edit", "--hwnd", hwnd,
        "--pid", str(pid), "--control-id", str(control_id), "--expected-class", selector["class_name"],
        "--text", action["value"]], allow_nonzero=True)
    return {"ok": result.get("ok") is True, "route": "win32", "results": [result],
            "effectVerified": result.get("readback_matches") is True}


def _window_state(hwnd: int) -> dict[str, Any]:
    """Read the exact target's PID, visibility, foreground state, and physical bounds."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
    user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindow.restype = wintypes.BOOL
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    handle = wintypes.HWND(hwnd)
    if not user32.IsWindow(handle):
        raise BridgeError("target HWND is no longer a window")
    pid = wintypes.DWORD()
    thread_id = user32.GetWindowThreadProcessId(handle, ctypes.byref(pid))
    rect = wintypes.RECT()
    if not user32.GetWindowRect(handle, ctypes.byref(rect)):
        raise BridgeError("could not read target window bounds")
    bounds = [int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)]
    if bounds[2] <= bounds[0] or bounds[3] <= bounds[1]:
        raise BridgeError("target window has empty bounds")
    return {
        "hwnd": hwnd,
        "pid": int(pid.value),
        "threadId": int(thread_id),
        "visible": bool(user32.IsWindowVisible(handle)),
        "minimized": bool(user32.IsIconic(handle)),
        "foregroundHwnd": int(user32.GetForegroundWindow() or 0),
        "bounds": bounds,
    }


def _crop_screenshot(image: Any, region: Any) -> tuple[Any, list[int]]:
    width, height = image.size
    if region is None:
        return image, [0, 0]
    if (not isinstance(region, list) or len(region) != 4 or
            any(isinstance(v, bool) or not isinstance(v, int) for v in region)):
        raise BridgeError("region must be [x,y,width,height] in window-relative physical pixels")
    x, y, crop_width, crop_height = region
    if crop_width <= 0 or crop_height <= 0 or x < 0 or y < 0 or x + crop_width > width or y + crop_height > height:
        raise BridgeError("region must be non-empty and fully inside the target screenshot")
    return image.crop((x, y, x + crop_width, y + crop_height)), [x, y]


def _check_point_not_covered(hwnd: int, expected_pid: int, x: int, y: int) -> None:
    if os.name != "nt":
        return
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
    user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
    user32.WindowFromPoint.argtypes = [wintypes.POINT]
    user32.WindowFromPoint.restype = wintypes.HWND
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetAncestor.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD

    hit = user32.WindowFromPoint(wintypes.POINT(x, y))
    if not hit:
        return
    root = int(user32.GetAncestor(hit, 2) or hit)  # GA_ROOT = 2
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(wintypes.HWND(root), ctypes.byref(pid))
    hit_pid = int(pid.value)
    if root != hwnd and hit_pid != expected_pid:
        raise BridgeError(f"POINT_COVERED: target point ({x},{y}) is obscured by window 0x{root:X} (pid={hit_pid})")


def _winapp_run(argv: list[str], *, abort_file: Path | None = None) -> str:
    winapp = WINAPP or _resolve_winapp()
    if not winapp or not winapp.is_file():
        raise BridgeError("WinApp CLI unavailable; set AUTO_COMPUTER_WINAPP or install winapp.exe into %LOCALAPPDATA%\\AutoComputer\\tools\\winapp")
    returncode, out, err = _run_watched([str(winapp), *argv], timeout_s=FOREGROUND_TIMEOUT_S, abort_file=abort_file, label="WinApp")
    detail = (out + "\n" + err).strip()
    if returncode:
        raise BridgeError(f"WinApp exited {returncode}: {detail[-1200:]}")
    return detail[-2000:]


def _capture_target_image(hwnd: int, expected_pid: int, expected_bounds: list[int]):
    from PIL import ImageGrab
    state = _window_state(hwnd)
    if state["pid"] != expected_pid or state["bounds"] != expected_bounds or state["foregroundHwnd"] != hwnd:
        raise BridgeError("target PID, bounds, or foreground changed; re-observe before input")
    left, top, right, bottom = expected_bounds
    image = ImageGrab.grab(bbox=(left, top, right, bottom), all_screens=True)
    if image.size != (right - left, bottom - top):
        raise BridgeError("target screenshot geometry changed; re-observe before input")
    after = _window_state(hwnd)
    if after["pid"] != expected_pid or after["bounds"] != expected_bounds or after["foregroundHwnd"] != hwnd:
        raise BridgeError("target changed during screenshot; discard capture and re-observe")
    return image


def _target_patch_matches(reference: Any, current: Any, bounds: list[int], x: int, y: int) -> bool:
    """Compare a 41x41 local target patch; any material change rejects the click."""
    from PIL import ImageChops
    left, top, right, bottom = bounds
    local_x, local_y = x - left, y - top
    box = (max(0, local_x - 20), max(0, local_y - 20), min(right - left, local_x + 21), min(bottom - top, local_y + 21))
    before = reference.crop(box).convert("RGB")
    after = current.crop(box).convert("RGB")
    diff = ImageChops.difference(before, after)
    hist = diff.histogram()
    pixels = before.width * before.height
    changed = sum(hist[i] for i in range(9, 256)) + sum(hist[256 + i] for i in range(9, 256)) + sum(hist[512 + i] for i in range(9, 256))
    # Histogram counts channels, so normalize by three; allow small capture noise only.
    changed_pixels = changed / 3
    mean = sum(i * hist[i] for i in range(256)) + sum(i * hist[256 + i] for i in range(256)) + sum(i * hist[512 + i] for i in range(256))
    return changed_pixels / pixels <= 0.02 and mean / (pixels * 3) <= 2.0


def _write_pointer_state(path: Path, state: dict[str, Any]) -> None:
    try:
        temp = path.with_suffix(path.suffix + ".tmp")
        temp.write_text(json.dumps(state, separators=(",", ":")), encoding="utf-8")
        os.replace(temp, path)
    except OSError:
        pass


def _foreground_coordinate_input(
    hwnd: int,
    expected_pid: int,
    before: dict[str, Any],
    points: list[tuple[int, int]],
    action: str,
    args: dict[str, Any],
    observation: tuple[Any, tuple[int, int, int, int], int, int, float] | None = None,
    interval_ms: int = 0,
    button: str = "left",
    drag_to: tuple[int, int] | None = None,
) -> dict[str, Any]:
    global _FOREGROUND_CLICK_ID
    bounds = before["bounds"]
    pointer_fd, pointer_name = tempfile.mkstemp(prefix="ac-pointer-", suffix=".json")
    os.close(pointer_fd)
    pointer_state = Path(pointer_name)
    clicked: list[list[int]] = []
    click_events: list[list[int | float]] = []
    reason: str | None = None
    human: dict[str, Any] | None = None
    drag_started = False
    initial = observation[0] if observation else None

    def publish_pointer_state(state: dict[str, Any]) -> None:
        # Keep the full supported batch so the asynchronous guard can render
        # every committed click at its own coordinates.
        state["click_events"] = list(click_events[-50:])
        _write_pointer_state(pointer_state, state)

    try:
        publish_pointer_state({"active": None, "click": None, "click_id": _FOREGROUND_CLICK_ID, "finished": False})
        with foreground_input.input_lease() as monitor:
            try:
                with _foreground_guard(True, pointer_state) as abort_file:
                    monitor.cancel_file = abort_file
                    monitor.check()
                    if action == "click_batch":
                        for index, (x, y) in enumerate(points):
                            fresh = _capture_target_image(hwnd, expected_pid, bounds)
                            if not _target_patch_matches(initial, fresh, bounds, x, y):
                                reason = f"target visuals changed near point {index}; batch stopped before input"
                                break
                            _check_point_not_covered(hwnd, expected_pid, x, y)
                            state = {"active": [x, y], "click": None, "click_id": _FOREGROUND_CLICK_ID, "finished": False}
                            publish_pointer_state(state)
                            fresh_state = _window_state(hwnd)
                            if fresh_state["pid"] != expected_pid or fresh_state["bounds"] != bounds or fresh_state["foregroundHwnd"] != hwnd:
                                reason = f"target changed before point {index}; batch stopped"
                                break
                            monitor.check()
                            foreground_input.click(x, y, monitor, button)
                            clicked.append([x, y])
                            _FOREGROUND_CLICK_ID += 1
                            click_events.append([_FOREGROUND_CLICK_ID, x, y, time.monotonic()])
                            del click_events[:-50]
                            state.update({"active": [x, y], "click": [x, y], "click_id": _FOREGROUND_CLICK_ID})
                            publish_pointer_state(state)
                            end = time.monotonic() + interval_ms / 1000
                            while index + 1 < len(points) and time.monotonic() < end:
                                monitor.check()
                                remaining = max(0.0, end - time.monotonic())
                                if remaining:
                                    time.sleep(min(0.01, remaining))
                    elif action == "click":
                        x, y = points[0]
                        publish_pointer_state({"active": [x, y], "click": None, "click_id": _FOREGROUND_CLICK_ID, "finished": False})
                        fresh_state = _window_state(hwnd)
                        if fresh_state["pid"] != expected_pid or fresh_state["bounds"] != bounds or fresh_state["foregroundHwnd"] != hwnd:
                            raise foreground_input.InputCancelled("target changed before click")
                        _check_point_not_covered(hwnd, expected_pid, x, y)
                        monitor.check()
                        foreground_input.click(x, y, monitor, button)
                        clicked.append([x, y])
                        _FOREGROUND_CLICK_ID += 1
                        click_events.append([_FOREGROUND_CLICK_ID, x, y, time.monotonic()])
                        del click_events[:-50]
                        publish_pointer_state({"active": [x, y], "click": [x, y], "click_id": _FOREGROUND_CLICK_ID, "finished": False})
                        if button == "double":
                            fresh_state = _window_state(hwnd)
                            if fresh_state["pid"] != expected_pid or fresh_state["bounds"] != bounds or fresh_state["foregroundHwnd"] != hwnd:
                                raise foreground_input.InputCancelled("target changed before second click")
                            _check_point_not_covered(hwnd, expected_pid, x, y)
                            monitor.check()
                            foreground_input.click(x, y, monitor, "left")
                            clicked.append([x, y])
                            _FOREGROUND_CLICK_ID += 1
                            click_events.append([_FOREGROUND_CLICK_ID, x, y, time.monotonic()])
                            del click_events[:-50]
                            publish_pointer_state({"active": [x, y], "click": [x, y], "click_id": _FOREGROUND_CLICK_ID, "finished": False})
                    else:
                        x, y = points[0]
                        if drag_to is None:
                            raise BridgeError("drag destination is missing")
                        publish_pointer_state({"active": [x, y], "click": None, "click_id": _FOREGROUND_CLICK_ID, "finished": False})
                        def validate_drag_target() -> None:
                            state = _window_state(hwnd)
                            if state["pid"] != expected_pid or state["bounds"] != bounds or state["foregroundHwnd"] != hwnd:
                                raise foreground_input.InputCancelled("target changed during drag")
                        validate_drag_target()
                        _check_point_not_covered(hwnd, expected_pid, x, y)
                        _check_point_not_covered(hwnd, expected_pid, drag_to[0], drag_to[1])
                        monitor.check()
                        def mark_drag_started() -> None:
                            nonlocal drag_started
                            drag_started = True
                        def render_drag_position(px: int, py: int) -> None:
                            publish_pointer_state({"active": [px, py], "click": None, "click_id": _FOREGROUND_CLICK_ID, "finished": False})
                        foreground_input.drag(x, y, drag_to[0], drag_to[1], monitor, validate=validate_drag_target, position_observer=render_drag_position, started_observer=mark_drag_started)
            except foreground_input.InputCancelled as exc:
                reason = str(exc)
            finally:
                if monitor.last_human_event:
                    kind, hx, hy = monitor.last_human_event
                    human = {"kind": kind, "point": [hx, hy]}
                final_active = list(drag_to) if action == "drag" and drag_started and drag_to else None
                final = {"active": final_active, "click": clicked[-1] if clicked else None, "click_id": _FOREGROUND_CLICK_ID, "finished": True}
                if human:
                    final["human"] = human
                publish_pointer_state(final)
    except Exception as exc:
        reason = reason or f"{type(exc).__name__}: {exc}"
    finally:
        if str(pointer_state) not in _ASYNC_POINTER_CLEANUP:
            pointer_state.unlink(missing_ok=True)
            pointer_state.with_suffix(pointer_state.suffix + ".tmp").unlink(missing_ok=True)
    try:
        after = _window_state(hwnd)
    except Exception as exc:
        after = {"unavailable": f"{type(exc).__name__}: {exc}"}
        reason = reason or "input result collected but target state could not be read afterward"
    result = {"ok": reason is None, "action": action, "clicked": clicked, "dragStarted": drag_started if action == "drag" else None, "failedIndex": len(clicked) if reason else None, "reason": reason, "targetBefore": before, "targetAfter": after, "injectionAccepted": bool(clicked) or drag_started, "effectVerified": False}
    return result


def _foreground_desktop(args: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(args.get("hwnd"), (str, int)) or isinstance(args.get("hwnd"), bool):
        raise BridgeError("hwnd must be an explicit decimal or hexadecimal window handle")
    hwnd = int(_hwnd(args["hwnd"]))
    action = args.get("action")
    if args.get("foreground") is not True:
        raise BridgeError("foreground must be the explicit boolean true")
    expected_pid = _int_arg(args, "expected_pid", 0, 1, 0x7FFFFFFF)
    expected_bounds = args.get("expected_bounds")
    if not isinstance(expected_bounds, list) or len(expected_bounds) != 4 or any(isinstance(v, bool) or not isinstance(v, int) for v in expected_bounds):
        raise BridgeError("expected_bounds must be the four integer physical bounds from a recent observation")
    if action not in {"screenshot", "click", "drag", "click_batch", "type", "keys", "scroll"}:
        raise BridgeError("unsupported foreground action")
    before = _window_state(hwnd)
    if before["pid"] != expected_pid or before["bounds"] != expected_bounds:
        raise BridgeError(f"stale target observation; expected pid/bounds {expected_pid}/{expected_bounds}, current {before['pid']}/{before['bounds']}")
    if not before["visible"] or before["minimized"]:
        raise BridgeError("target must be visible and not minimized; inspect or restore it first")
    expected_foreground = args.get("expected_foreground")
    if action != "screenshot":
        if expected_foreground is None or _hwnd(expected_foreground) != str(hwnd):
            raise BridgeError("input requires expected_foreground equal to hwnd from the latest observation")
        if before["foregroundHwnd"] != hwnd:
            raise BridgeError("foreground changed since observation; re-observe before input")
    left, top, right, bottom = before["bounds"]

    def point(xkey: str, ykey: str) -> tuple[int, int]:
        x = _int_arg(args, xkey, -2_000_001, -2_000_000, 2_000_000)
        y = _int_arg(args, ykey, -2_000_001, -2_000_000, 2_000_000)
        if not (left <= x < right and top <= y < bottom):
            raise BridgeError(f"{xkey}/{ykey} must lie within target bounds {before['bounds']}")
        return x, y

    root = ["ui"]
    target = ["-w", str(hwnd)]
    image_data = None
    if action == "screenshot":
        try:
            from PIL import ImageGrab
            from io import BytesIO
            observation_image = ImageGrab.grab(bbox=(left, top, right, bottom), all_screens=True)
            width, height = observation_image.size
        except Exception as exc:
            raise BridgeError(f"in-process screenshot capture failed: {type(exc).__name__}: {exc}") from exc
        after = _window_state(hwnd)
        expected_size = [right - left, bottom - top]
        if after["pid"] != before["pid"] or after["bounds"] != before["bounds"] or after["foregroundHwnd"] != hwnd:
            raise BridgeError("target PID, geometry, or foreground changed during screenshot; discard this capture and re-observe")
        if [width, height] != expected_size:
            raise BridgeError(f"screen crop dimensions {width}x{height} do not match target bounds {expected_size[0]}x{expected_size[1]}; coordinates are unavailable")
        full_observation = observation_image.copy()
        observation_image, crop_offset = _crop_screenshot(observation_image, args.get("region"))
        width, height = observation_image.size
        if observation_image.getbbox() is None or all(lo == hi for lo, hi in observation_image.getextrema()):
            raise BridgeError("screenshot appears blank; re-observe the target before visual identification")
        output = BytesIO()
        observation_image.save(output, format="PNG")
        image_data = output.getvalue()
        screenshot_id = uuid.uuid4().hex
        _FOREGROUND_OBSERVATIONS[screenshot_id] = (full_observation, tuple(before["bounds"]), before["pid"], hwnd, time.monotonic() + 30.0)
        while len(_FOREGROUND_OBSERVATIONS) > 8:
            _FOREGROUND_OBSERVATIONS.popitem(last=False)
        return {"ok": True, "action": action, "target": after, "screenBounds": after["bounds"], "screenshotId": screenshot_id, "cropOffset": crop_offset, "png": image_data, "width": width, "height": height, "effectVerified": False}

    if action == "click":
        px, py = point("x", "y")
        _check_point_not_covered(hwnd, expected_pid, px, py)
        button = args.get("button", "left")
        if button not in {"left", "right", "double"}:
            raise BridgeError("button must be left, right, or double")
        return _foreground_coordinate_input(hwnd, expected_pid, before, [(px, py)], action, args, button=button)
    elif action == "drag":
        px, py = point("x", "y")
        tx, ty = point("to_x", "to_y")
        _check_point_not_covered(hwnd, expected_pid, px, py)
        _check_point_not_covered(hwnd, expected_pid, tx, ty)
        return _foreground_coordinate_input(hwnd, expected_pid, before, [(px, py)], action, args, button="left", drag_to=(tx, ty))
    elif action == "click_batch":
        raw_points = args.get("points")
        if not isinstance(raw_points, list) or not 1 <= len(raw_points) <= 50:
            raise BridgeError("click_batch points must contain 1 to 50 [x,y] coordinate pairs")
        points: list[tuple[int, int]] = []
        for i, pair in enumerate(raw_points):
            if not isinstance(pair, list) or len(pair) != 2 or any(isinstance(v, bool) or not isinstance(v, int) for v in pair):
                raise BridgeError(f"points[{i}] must be an integer [x,y] pair")
            x, y = pair
            if not (left <= x < right and top <= y < bottom):
                raise BridgeError(f"points[{i}] lies outside target bounds {before['bounds']}")
            points.append((x, y))
        screenshot_id = args.get("screenshot_id")
        observation = _FOREGROUND_OBSERVATIONS.get(screenshot_id) if isinstance(screenshot_id, str) else None
        if observation is None:
            raise BridgeError("click_batch requires a recent screenshotId from foreground_desktop screenshot")
        if observation[4] < time.monotonic():
            _FOREGROUND_OBSERVATIONS.pop(screenshot_id, None)
            raise BridgeError("screenshotId expired; take a fresh screenshot")
        if observation[1:4] != (tuple(before["bounds"]), before["pid"], hwnd):
            raise BridgeError("screenshotId belongs to a different HWND, PID, or geometry")
        _FOREGROUND_OBSERVATIONS.pop(screenshot_id, None)
        interval_ms = _int_arg(args, "interval_ms", 0, 0, 500)
        button = args.get("button", "left")
        if button not in {"left", "right"}:
            raise BridgeError("click_batch button must be left or right")
        return _foreground_coordinate_input(hwnd, expected_pid, before, points, action, args, observation=observation, interval_ms=interval_ms, button=button)
    elif action == "type":
        value = args.get("text")
        if not isinstance(value, str) or not value or len(value) > 4000:
            raise BridgeError("type requires non-empty text of at most 4000 characters")
        cmd = root + ["send-keys", value, *target, "--verbatim", "--via", "send-input"]
    elif action == "keys":
        value = args.get("keys")
        if not isinstance(value, str) or not value or len(value) > 128 or re.search(r"[\r\n\x00]", value):
            raise BridgeError("keys requires a shortcut of at most 128 characters")
        cmd = root + ["send-keys", value, *target, "--via", "send-input"]
    else:
        selector = args.get("selector")
        if not isinstance(selector, str) or not selector or len(selector) > 256 or re.search(r"[\r\n\x00]", selector):
            raise BridgeError("scroll requires an explicit UIA selector inside the target window")
        cmd = root + ["scroll", selector, *target]
        if "wheel" in args:
            amount = _int_arg(args, "wheel", 0, -20, 20)
            if amount == 0:
                raise BridgeError("wheel must be non-zero")
            cmd += ["--wheel", str(amount)]
        else:
            direction = args.get("direction")
            if direction not in {"up", "down", "left", "right"}:
                raise BridgeError("scroll needs direction up/down/left/right or a non-zero wheel value")
            cmd += ["--direction", direction]

    with foreground_input.mutex_lease():
        with _foreground_guard(True) as abort_file:
            output = _winapp_run(cmd, abort_file=abort_file)
    after = _window_state(hwnd)
    if after["pid"] != before["pid"]:
        raise BridgeError("target HWND changed process during action")
    return {"ok": True, "action": action, "targetBefore": before, "targetAfter": after, "winappOutput": output, "injectionAccepted": True, "effectVerified": False}


def _tool_result(value: Any, is_error: bool = False) -> dict[str, Any]:
    if isinstance(value, dict) and isinstance(value.get("png"), bytes):
        image = value.pop("png")
        metadata = {k: v for k, v in value.items() if k != "png"}
        return {"content": [{"type": "text", "text": json.dumps(metadata, ensure_ascii=False, separators=(",", ":"))}, {"type": "image", "data": __import__("base64").b64encode(image).decode("ascii"), "mimeType": "image/png"}], "structuredContent": metadata, "isError": is_error}
    content = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return {"content": [{"type": "text", "text": content}], "structuredContent": value, "isError": is_error}


def _handle(req: dict[str, Any]) -> dict[str, Any] | None:
    method = req.get("method")
    ident = req.get("id")
    if method == "notifications/initialized" or (isinstance(method, str) and method.startswith("notifications/")):
        return None
    if method == "initialize":
        params = req.get("params") if isinstance(req.get("params"), dict) else {}
        version = params.get("protocolVersion", "2024-11-05")
        return {"jsonrpc": "2.0", "id": ident, "result": {"protocolVersion": version, "capabilities": {"tools": {"listChanged": False}}, "serverInfo": {"name": "antigravity-desktop-bridge", "version": "1.8.0"}}}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": ident, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": ident, "result": {"tools": TOOLS}}
    if method == "tools/call":
        params = req.get("params") if isinstance(req.get("params"), dict) else {}
        try:
            result = _call(params.get("name", ""), params.get("arguments", {}))
            return {"jsonrpc": "2.0", "id": ident, "result": _tool_result(result, is_error=result.get("ok") is False)}
        except BridgeError as exc:
            return {"jsonrpc": "2.0", "id": ident, "result": _tool_result({"ok": False, "error": str(exc)}, is_error=True)}
        except Exception as exc:
            return {"jsonrpc": "2.0", "id": ident, "result": _tool_result({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, is_error=True)}
    if ident is None:
        return None
    return {"jsonrpc": "2.0", "id": ident, "error": {"code": -32601, "message": f"Method not found: {method}"}}


def main() -> int:
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8", errors="strict")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="strict")
    try:
        for line in sys.stdin:
            if not line.strip():
                continue
            try:
                req = json.loads(line)
                if not isinstance(req, dict) or req.get("jsonrpc") != "2.0":
                    raise ValueError("request must be a JSON-RPC 2.0 object")
                response = _handle(req)
            except Exception as exc:
                response = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(exc)}}
            if response is not None:
                _write_message(response)
        return 0
    finally:
        _UIA_DAEMON.close()


if __name__ == "__main__":
    raise SystemExit(main())
