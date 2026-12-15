"""Optional, site-authorized Edge/Chrome bridge. No HTTP listener or browser launch."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import queue
import re
import secrets
import struct
import sys
import threading
import time
import uuid
from pathlib import Path

from _common import get_auto_computer_home
import browser_session as sessions

HOST = "com.autocomputer.quiet"
ORIGIN = "chrome-extension://pdjbdjehcepiafkdohhclcfdhpcohmlp/"
MAX_PACKET = 960 * 1024
PROTOCOL = 1


def _root(browser):
    return get_auto_computer_home() / "runtime" / "quiet-browser" / browser


def _binding(browser):
    return get_auto_computer_home() / "secrets" / f"quiet-{browser}.dpapi"


def _load(browser):
    data = sessions._dpapi_unprotect(_binding(browser).read_bytes(), browser, "QuietBridge")
    return json.loads(data)


def _pair(browser, hello):
    """Bind one explicitly selected browser profile to one extension installation."""
    install = hello.get("install")
    if not isinstance(install, str) or not re.fullmatch("[a-f0-9]{32}", install):
        raise ValueError("unknown installation")
    if _binding(browser).exists():
        existing = _load(browser)
        if not secrets.compare_digest(existing["install"], install):
            raise ValueError("already paired to a different profile")
        return existing
    pending = _root(browser) / "pending.json"
    request = json.loads(pending.read_text(encoding="utf8"))
    if hello.get("pair") is not True or not 0 < request["until"] - time.time() <= 900:
        raise ValueError("no pending user pairing")
    record = {"profile": sessions._profile_name(request["profile"]), "install": install,
              "secret": secrets.token_hex(32)}
    blob = sessions._dpapi_protect(json.dumps(record), browser, "QuietBridge")
    with _binding(browser).open("xb") as f:
        f.write(blob)
    pending.unlink(missing_ok=True)
    return record


def _pipe(record):
    key = bytes.fromhex(record["secret"])
    return r"\\.\pipe\auto-computer-quiet-" + hashlib.sha256(key).hexdigest()[:32], key


def _encode(obj):
    data = json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    if not 0 < len(data) <= MAX_PACKET:
        raise ValueError("invalid message size")
    return data


def _read(stream):
    header = stream.read(4)
    if len(header) != 4:
        raise EOFError()
    n, = struct.unpack("<I", header)
    if not 0 < n <= MAX_PACKET:
        raise ValueError("invalid message size")
    data = stream.read(n)
    if len(data) != n:
        raise EOFError()
    obj = json.loads(data)
    if not isinstance(obj, dict):
        raise ValueError("invalid message")
    return obj


def _send(stream, obj):
    payload = _encode(obj)
    stream.write(struct.pack("<I", len(payload)) + payload)
    stream.flush()


def _serve(browser):
    from multiprocessing.connection import Listener
    from multiprocessing import AuthenticationError
    import msvcrt
    for fd in (0, 1):
        msvcrt.setmode(fd, os.O_BINARY)
    src, out = sys.stdin.buffer, sys.stdout.buffer
    hello = _read(src)
    if hello.get("protocol") != PROTOCOL or hello.get("browser") != browser:
        raise ValueError("browser or protocol mismatch")
    record = _pair(browser, hello)
    address, key = _pipe(record)
    inbox = queue.Queue(maxsize=4)
    with Listener(address, family="AF_PIPE", authkey=key) as listener:
        def dispatch():
            while True:
                try:
                    with listener.accept() as conn:
                        if not conn.poll(2):
                            continue
                        message = json.loads(conn.recv_bytes(MAX_PACKET))
                        end = min(float(message["until"]), time.time()+120)
                        if end <= time.time() or message["profile"] != record["profile"]:
                            continue
                        _send(out, message)
                        answered = False
                        try:
                            while time.time() < end:
                                # A one-shot caller never sends a second frame. A
                                # readable pipe here signals disconnect/cancellation.
                                if conn.poll(0):
                                    break
                                try:
                                    answer = inbox.get(timeout=max(0.01, min(0.075, end - time.time())))
                                except queue.Empty:
                                    continue
                                if answer.get("id") == message["id"]:
                                    conn.send_bytes(_encode(answer))
                                    answered = True
                                    break
                        finally:
                            if not answered:
                                _send(out, {"cancel": message["id"]})
                except (AuthenticationError, EOFError, OSError, ValueError, KeyError, TypeError, queue.Empty):
                    continue
        _send(out, {"ready": True, "protocol": PROTOCOL})
        threading.Thread(target=dispatch, daemon=True).start()
        while True:
            inbox.put_nowait(_read(src))


def _connect(address, key):
    # Do not use Client(AF_PIPE)'s 20-second busy-pipe retry on the hot path.
    import _winapi
    from multiprocessing.connection import PipeConnection, answer_challenge, deliver_challenge
    handle = _winapi.CreateFile(address, _winapi.GENERIC_READ | _winapi.GENERIC_WRITE,
                                0, 0, _winapi.OPEN_EXISTING, _winapi.FILE_FLAG_OVERLAPPED, 0)
    conn = PipeConnection(handle)
    try:
        _winapi.SetNamedPipeHandleState(handle, _winapi.PIPE_READMODE_MESSAGE, None, None)
        answer_challenge(conn, key)
        deliver_challenge(conn, key)
        return conn
    except Exception:
        conn.close()
        raise


def try_task(args, deadline):
    """None means no command was dispatched. Never retry after a possible write."""
    browser = args["browser"]
    if not _binding(browser).is_file():
        return None
    try:
        record = _load(browser)
        if record["profile"] != args["profile"]:
            return None
        conn = _connect(*_pipe(record))
    except Exception:
        return {"ok": False, "reason": "quiet_bridge_unavailable", "action_started": False}
    action = {k:v for k,v in args.items() if not k.startswith("_")}
    rid = uuid.uuid4().hex
    sent = False
    try:
        with conn:
            budget = deadline - time.monotonic()
            if budget <= 0.1:
                return {"ok": False, "reason": "timeout", "action_started": False}
            body = _encode({"id": rid, "profile": args["profile"], "task": action,
                            "until": time.time()+budget-0.08})
            sent = True
            conn.send_bytes(body)
            if not conn.poll(max(0, deadline-time.monotonic())):
                raise TimeoutError()
            message = json.loads(conn.recv_bytes(MAX_PACKET))
            result = message["result"]
            if message["id"] != rid or not isinstance(result.get("ok"), bool):
                raise ValueError("invalid reply")
            if result.get("ok") and (result.get("verified_url") != args["url"]
                                     or result.get("target_tab_verified") is not True):
                raise ValueError("wrong page")
            # A paired profile must never silently bypass a withdrawn grant or
            # a missing host by attaching the Playwright extension.
            result.update(profile_verified=True, transport="native")
            return result
    except Exception:
        return {"ok": False, "reason": "quiet_result_unknown" if sent else "quiet_bridge_unavailable",
                "needs_readback": sent, "result_unknown": sent, "steps": []}


def prepare(browser, profile, *, register=False, remove=False):
    """Explicit opt-in only. The normal installer never edits browser registration."""
    import winreg
    home = get_auto_computer_home().resolve()
    runtime = json.loads((home / "runtime.json").read_text(encoding="utf-8-sig"))
    script = Path(runtime["skill"]) / "scripts" / "quiet_bridge.py"
    if not script.is_file() or not Path(runtime["python"]).is_file():
        raise ValueError("Install Auto Computer before enabling the bridge")
    root = _root(browser)
    manifest = root / "host.json"
    vendor = r"Microsoft\Edge" if browser == "edge" else r"Google\Chrome"
    name = "Software\\" + vendor + "\\NativeMessagingHosts\\" + HOST
    if register or remove:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, name) as key:
                current = winreg.QueryValueEx(key, "")[0]
            if Path(current).resolve() != manifest.resolve():
                raise ValueError("Existing registration belongs to another installation")
        except FileNotFoundError:
            pass
    if remove:
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, name)
        except FileNotFoundError:
            pass
        (root / "pending.json").unlink(missing_ok=True)
        _binding(browser).unlink(missing_ok=True)
        print("Disabled. Remove the extension in browser settings.")
        return
    profile = sessions._profile_name(profile)
    if _binding(browser).exists() and _load(browser)["profile"] != profile:
        raise ValueError("This browser is already paired. Disable before changing profiles.")
    root.mkdir(exist_ok=True, parents=True)
    _binding(browser).parent.mkdir(exist_ok=True, parents=True)
    cmd = root / "native.cmd"
    # Keep the launcher ASCII, even for non-ASCII account and Python paths.
    launch = root / "launch.ps1"
    launch.write_text(
        "$ErrorActionPreference='Stop'\n"
        "$env:AUTO_COMPUTER_HOME=[IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\\..\\..'))\n"
        "$config=Get-Content -LiteralPath (Join-Path $env:AUTO_COMPUTER_HOME 'runtime.json') -Raw -Encoding UTF8 | ConvertFrom-Json\n"
        "& $config.python -B -X utf8 (Join-Path $config.skill 'scripts\\quiet_bridge.py') --serve "
        + browser + " $args[0]\n", encoding="ascii")
    cmd.write_text('@echo off\npowershell.exe -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "%~dp0launch.ps1" "%~1"\n', encoding="ascii")
    manifest.write_bytes(_encode({"name":HOST,"description":"Auto Computer authorized browser host",
                                  "path":str(cmd),"type":"stdio","allowed_origins":[ORIGIN]}))
    if register:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, name) as reg:
            winreg.SetValueEx(reg, "", 0, winreg.REG_SZ, str(manifest))
        if not _binding(browser).exists():
            (root / "pending.json").write_bytes(_encode({"profile":profile, "until": time.time()+900}))
    print(script.parent / "quiet-browser")


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    for flag in ("serve","enable","disable","prepare"):
        mode.add_argument("--"+flag, choices=("edge","chrome"))
    parser.add_argument("--profile", default="Default")
    parser.add_argument("origin", nargs="?")
    args = parser.parse_args()
    if args.serve:
        if args.origin != ORIGIN:
            return 2
        try:
            _serve(args.serve)
        except (EOFError, OSError, ValueError, KeyError, queue.Full):
            return 1
    else:
        prepare(args.enable or args.disable or args.prepare, args.profile,
                register=bool(args.enable), remove=bool(args.disable))
    return 0


if __name__ == "__main__":
    sys.exit(main())
