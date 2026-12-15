"""Short, exclusive follow-ups on a verified daily browser session."""
from __future__ import annotations

import hashlib
import json
import math
import re
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import browser_session as sessions

IDLE_SECONDS = 45


def _digest(value: Any) -> str:
    data = json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def _expired(lease: dict[str, Any]) -> bool:
    # A clock reset must not extend a lease indefinitely.
    return not 0 < lease["until"] - time.time() <= IDLE_SECONDS + 1


def _valid(lease: Any) -> bool:
    if not isinstance(lease, dict):
        return False
    until = lease.get("until")
    if not isinstance(until, (int, float)) or not math.isfinite(until):
        return False
    for key, size in (("ticket", 32), ("chain", 32), ("target", 64)):
        if not isinstance(lease.get(key), str) or not re.fullmatch(f"[a-f0-9]{{{size}}}", lease[key]):
            return False
    windows = lease.get("windows", [])
    return isinstance(windows, list) and all(
        isinstance(w, dict) and isinstance(w.get("hwnd"), int) and isinstance(w.get("is_minimized"), bool)
        for w in windows
    )


def _release(browser: str, profile: str, record: dict[str, Any]) -> bool:
    """Caller holds the existing per-profile mutex."""
    owner = record.get("request_id")
    if not isinstance(owner, str) or not sessions.SESSION_RE.fullmatch(owner):
        return False
    try:
        lease = record.get("lease") or {}
        if lease.get("owned_page") and _valid(lease):
            import browser_pages
            from browser_task import _command
            try:
                _command(sessions._default_session(browser, profile), "--raw", "run-code",
                         browser_pages.release_code(lease["chain"]), timeout=4)
            except (OSError, RuntimeError, subprocess.SubprocessError):
                pass  # Never close by URL or substitute a different target.
        result = sessions._detach(browser, profile, sessions._default_session(browser, profile),
                                  owner_request_id=owner)
    except (OSError, RuntimeError, subprocess.SubprocessError):
        return False
    if result.get("ok") and not result.get("skipped"):
        sessions._clear_owner(browser, profile, owner)
        return True
    return False


def _watch(browser: str, profile: str, chain: str) -> None:
    # The watchdog outlives a crashed stdio host. One process per open chain,
    # with no model, browser token, page text, or selectors on its command line.
    failures = 0
    while True:
        time.sleep(2)
        with sessions._session_scope_lock(browser, profile, 2000) as acquired:
            if not acquired:
                continue
            record = sessions._owner_record(browser, profile)
            lease = (record or {}).get("lease")
            if not _valid(lease) or lease["chain"] != chain:
                return
            if _expired(lease):
                if _release(browser, profile, record) or failures >= 2:
                    return
                failures += 1


def resume(args: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    browser, profile = args["browser"], args["profile"]
    record = sessions._owner_record(browser, profile)
    lease = (record or {}).get("lease")
    ticket = args.get("continuation")
    if lease is not None and not _valid(lease):
        return None, "continuation_invalid"
    if lease and (record.get("session") != sessions._default_session(browser, profile)
                  or record.get("detachable") is not True):
        return None, "continuation_owner_mismatch"
    if lease and _expired(lease):
        if not _release(browser, profile, record):
            return None, "session_cleanup_pending"
        lease = None
    if not ticket:
        return None, "profile_session_busy" if lease else None
    if not lease or ticket != lease["ticket"]:
        return None, "continuation_expired"
    if lease["target"] != _digest(args["url"]) or args["open_site"]:
        return None, "continuation_target_mismatch"
    return lease, None


def retain(args: dict[str, Any], request_id: str, baseline: dict[str, Any] | None,
           view: dict[str, Any] | None) -> str:
    browser, profile = args["browser"], args["profile"]
    previous = args.get("_lease")
    chain = args["_page_key"]
    lease = {
        "chain": chain, "ticket": uuid.uuid4().hex, "until": time.time() + IDLE_SECONDS,
        "target": _digest(args["url"]), "view": view,
        "windows": (baseline or {}).get("browser_windows", []),
        "browser_foreground": (baseline or {}).get("foreground_is_browser", False),
        "owned_page": bool(args.get("_owned_page")),
    }
    sessions._write_owner(browser, profile, request_id, sessions._default_session(browser, profile),
                          detachable=True, lease=lease)
    if not previous:
        subprocess.Popen(
            [sys.executable, "-B", str(Path(__file__).resolve()), browser, profile, chain],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    return lease["ticket"]


def project_inspect(args: dict[str, Any], result: dict[str, Any]) -> dict[str, Any] | None:
    """Keep only row digests, and only for a complete final inspection."""
    steps = result.get("steps") or []
    if not steps or steps[-1].get("op") != "inspect" or not args["actions"]:
        return None
    step = steps[-1]
    if step.get("truncated") or not isinstance(step.get("items"), list):
        return None
    scope = _digest(args["actions"][-1])
    rows = [_digest(item) for item in step["items"]]
    view = {"id": uuid.uuid4().hex[:16], "scope": scope, "rows": rows}
    prior = (args.get("_lease") or {}).get("view")
    if (isinstance(prior, dict) and args.get("delta_base") and args["delta_base"] == prior.get("id")
            and prior.get("scope") == scope and isinstance(prior.get("rows"), list)):
        old = prior["rows"]
        changes = [{"index": i, "item": step["items"][i]} for i, row in enumerate(rows)
                   if i >= len(old) or old[i] != row]
        # Consumers apply changes by zero-based index, then trim to count.
        if len(json.dumps(changes)) + 42 < len(json.dumps(step["items"])):
            step.pop("items")
            step.update(delta_base=prior["id"], changes=changes, count=len(rows))
    return view


if __name__ == "__main__":
    _watch(*sys.argv[1:])
