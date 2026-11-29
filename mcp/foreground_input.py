"""Owned, cancelable coordinate input for guarded foreground actions."""
from __future__ import annotations

from contextlib import contextmanager
import ctypes
import os
import secrets
import threading
import time
from pathlib import Path
from typing import Iterator

OWN_TAG = secrets.randbits(32) or 1
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WH_MOUSE_LL = 14
WH_KEYBOARD_LL = 13
LLMHF_INJECTED = 0x00000001
LLKHF_INJECTED = 0x00000010


def _is_own_injected_input(flags: int, extra: int, injected_flag: int) -> bool:
    """Trust only our nonzero 32-bit tag on events Windows marks as injected."""
    return bool(flags & injected_flag) and (extra & 0xFFFFFFFF) == OWN_TAG


def _event_summary(device: str, message: int, flags: int, extra: int, injected_flag: int) -> str:
    injected = bool(flags & injected_flag)
    tag_match = (extra & 0xFFFFFFFF) == OWN_TAG
    return f"{device} msg=0x{message:04x} injected={int(injected)} tag_match={int(tag_match)}"


class InputCancelled(RuntimeError):
    pass


class InputMonitor:
    """Global low-level hooks; our tagged events are ignored, all other input cancels."""
    def __init__(self) -> None:
        self.taken_over = threading.Event()
        self.last_human_event: tuple[str, int, int] | None = None
        self.last_event_summary: str | None = None
        self.external_left_down = False
        self.cancel_file: Path | None = None
        self._ready = threading.Event()
        self._error: BaseException | None = None
        self._thread: threading.Thread | None = None
        self._hooks: list[int] = []
        self._callbacks: list[object] = []
        self._thread_id = 0
        self._user32: object | None = None

    def __enter__(self) -> "InputMonitor":
        if os.name != "nt":
            raise RuntimeError("foreground input requires Windows low-level input monitoring")
        self._thread = threading.Thread(target=self._run, name="ac-input-monitor", daemon=True)
        self._thread.start()
        if not self._ready.wait(2.0):
            self.__exit__()
            raise RuntimeError("input monitor did not initialize")
        if self._error:
            self.__exit__()
            raise RuntimeError(f"input monitor initialization failed: {self._error}")
        return self

    def _run(self) -> None:
        try:
            u = ctypes.WinDLL("user32", use_last_error=True)
            k = ctypes.WinDLL("kernel32", use_last_error=True)
            u.SetWindowsHookExW.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
            u.SetWindowsHookExW.restype = ctypes.c_void_p
            u.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_size_t, ctypes.c_void_p]
            u.CallNextHookEx.restype = ctypes.c_ssize_t
            u.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
            u.GetAsyncKeyState.argtypes = [ctypes.c_int]
            u.GetAsyncKeyState.restype = ctypes.c_short
            u.GetMessageW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint]
            u.GetMessageW.restype = ctypes.c_int
            u.PeekMessageW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint, ctypes.c_uint]
            u.PostThreadMessageW.argtypes = [ctypes.c_uint, ctypes.c_uint, ctypes.c_size_t, ctypes.c_void_p]
            k.GetCurrentThreadId.restype = ctypes.c_uint
            self._user32 = u
            k.GetModuleHandleW.restype = ctypes.c_void_p
            module = k.GetModuleHandleW(None)
            if u.GetAsyncKeyState(0x01) & 0x8000:
                self.external_left_down = True
                self.taken_over.set()
            # KBDLLHOOKSTRUCT and MSLLHOOKSTRUCT share the first three DWORDs and ULONG_PTR extra.
            class _KeyEvent(ctypes.Structure):
                _fields_ = [("vk", ctypes.c_uint), ("scan", ctypes.c_uint), ("flags", ctypes.c_uint), ("time", ctypes.c_uint), ("extra", ctypes.c_size_t)]
            class _MouseEvent(ctypes.Structure):
                _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long), ("data", ctypes.c_uint), ("flags", ctypes.c_uint), ("time", ctypes.c_uint), ("extra", ctypes.c_size_t)]
            proc_t = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, ctypes.c_size_t, ctypes.c_void_p)
            def make_callback(mouse: bool):
                def callback(code: int, msg: int, ptr: int) -> int:
                    if code < 0:
                        return u.CallNextHookEx(None, code, msg, ptr)
                    try:
                        typ = _MouseEvent if mouse else _KeyEvent
                        ev = ctypes.cast(ptr, ctypes.POINTER(typ)).contents
                        injected_flag = LLMHF_INJECTED if mouse else LLKHF_INJECTED
                        if not _is_own_injected_input(ev.flags, ev.extra, injected_flag):
                            self.last_event_summary = _event_summary(
                                "mouse" if mouse else "keyboard", int(msg), int(ev.flags), int(ev.extra), injected_flag
                            )
                            if mouse and code >= 0:
                                if msg == WM_LBUTTONDOWN:
                                    self.external_left_down = True
                                elif msg == WM_LBUTTONUP:
                                    self.external_left_down = False
                                self.last_human_event = ("click" if msg in (0x0201, 0x0204, 0x0207) else "move", int(ev.x), int(ev.y))
                            self.taken_over.set()
                    except Exception:
                        self.taken_over.set()
                    return u.CallNextHookEx(None, code, msg, ptr)
                return proc_t(callback)
            callbacks = [make_callback(True), make_callback(False)]
            self._callbacks.extend(callbacks)
            self._hooks = [int(u.SetWindowsHookExW(t, cb, module, 0) or 0) for t, cb in zip((WH_MOUSE_LL, WH_KEYBOARD_LL), callbacks)]
            self._thread_id = int(k.GetCurrentThreadId())
            u.PeekMessageW(ctypes.create_string_buffer(48), None, 0, 0, 0)
            if not all(self._hooks):
                raise OSError(ctypes.get_last_error(), "SetWindowsHookExW failed")
            self._ready.set()
            msg = ctypes.create_string_buffer(48)
            while True:
                code = u.GetMessageW(msg, None, 0, 0)
                if code <= 0:
                    break
        except BaseException as exc:
            self._error = exc
            self._ready.set()
        finally:
            try:
                u = self._user32 or ctypes.WinDLL("user32", use_last_error=True)
                for hook in self._hooks:
                    if hook:
                        u.UnhookWindowsHookEx(ctypes.c_void_p(hook))
            except Exception:
                pass

    def check(self) -> None:
        if self._error:
            raise RuntimeError(f"input monitor failed: {self._error}")
        if self.cancel_file is not None and self.cancel_file.is_file():
            raise InputCancelled("Escape aborted foreground input")
        if self.taken_over.is_set():
            reason = "human input took over"
            if self.last_event_summary:
                reason += f" (last event: {self.last_event_summary})"
            raise InputCancelled(reason)

    def __exit__(self, *_: object) -> None:
        if self._user32 is not None and self._thread_id:
            self._user32.PostThreadMessageW(self._thread_id, 0x0012, 0, None)
        self.taken_over.set()
        if self._thread:
            self._thread.join(timeout=0.5)


@contextmanager
def mutex_lease() -> Iterator[None]:
    """Cross-process exclusion shared with legacy foreground input routes."""
    if os.name != "nt":
        raise RuntimeError("foreground input requires Windows")
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    k.CreateMutexW.restype = ctypes.c_void_p
    k.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    k.WaitForSingleObject.restype = ctypes.c_uint
    k.ReleaseMutex.argtypes = [ctypes.c_void_p]
    k.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = k.CreateMutexW(None, False, "Global\\AutoComputerForegroundInput")
    if not handle:
        raise OSError(ctypes.get_last_error(), "cannot create system input mutex")
    acquired = False
    try:
        result = k.WaitForSingleObject(handle, 0)
        if result in (0, 0x80):
            acquired = True
        else:
            raise RuntimeError("another Auto Computer foreground input action is active")
        yield None
    finally:
        if acquired:
            k.ReleaseMutex(handle)
        k.CloseHandle(handle)


@contextmanager
def input_lease() -> Iterator[InputMonitor]:
    with mutex_lease():
        with InputMonitor() as monitor:
            yield monitor


def _send(events: list[tuple[int, int, int, int]]) -> None:
    """events are (flags, x, y, data); coordinates are absolute physical screen pixels."""
    if os.name != "nt":
        raise RuntimeError("SendInput is only available on Windows")
    class _MI(ctypes.Structure):
        _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long), ("data", ctypes.c_uint), ("flags", ctypes.c_uint), ("time", ctypes.c_uint), ("extra", ctypes.c_size_t)]
    class _KI(ctypes.Structure):
        _fields_ = [("vk", ctypes.c_ushort), ("scan", ctypes.c_ushort), ("flags", ctypes.c_uint), ("time", ctypes.c_uint), ("extra", ctypes.c_size_t)]
    class _U(ctypes.Union):
        _fields_ = [("mi", _MI), ("ki", _KI), ("pad", ctypes.c_byte * 32)]
    class _INPUT(ctypes.Structure):
        _fields_ = [("type", ctypes.c_uint), ("u", _U)]
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.GetSystemMetrics.argtypes = [ctypes.c_int]
    u.GetSystemMetrics.restype = ctypes.c_int
    left, top = u.GetSystemMetrics(76), u.GetSystemMetrics(77)
    width, height = u.GetSystemMetrics(78), u.GetSystemMetrics(79)
    if width <= 1 or height <= 1:
        raise RuntimeError("cannot determine physical screen dimensions")
    arr: list[_INPUT] = []
    for flags, x, y, data in events:
        if flags & 0x0001:
            if not left <= x < left + width or not top <= y < top + height:
                raise ValueError(f"physical coordinate ({x},{y}) is outside the virtual desktop")
            nx = max(0, min(65535, int(((x - left) + 0.5) * 65536 / width)))
            ny = max(0, min(65535, int(((y - top) + 0.5) * 65536 / height)))
        else:
            nx = ny = 0
        move_flags = (0x8000 | 0x4000) if flags & 0x0001 else 0
        arr.append(_INPUT(0, _U(mi=_MI(nx, ny, data, flags | move_flags, 0, OWN_TAG))))
    packed = (_INPUT * len(arr))(*arr)
    u.SendInput.argtypes = [ctypes.c_uint, ctypes.POINTER(_INPUT), ctypes.c_int]
    u.SendInput.restype = ctypes.c_uint
    sent = u.SendInput(len(arr), packed, ctypes.sizeof(_INPUT))
    if sent != len(arr):
        error = OSError(ctypes.get_last_error(), f"SendInput accepted {sent}/{len(arr)} events")
        error.sent_count = sent
        raise error


def click(x: int, y: int, monitor: InputMonitor, button: str = "left") -> None:
    monitor.check()
    down, up = (0x0008, 0x0010) if button == "right" else (0x0002, 0x0004)
    try:
        _send([(0x0001, x, y, 0), (down, x, y, 0), (up, x, y, 0)])
    except Exception as exc:
        # If SendInput reports a partial failure, attempt to release only the button we pressed.
        if getattr(exc, "sent_count", 0) >= 2:
            try:
                _send([(up, x, y, 0)])
            except Exception:
                pass
        raise


def drag(
    x: int,
    y: int,
    tx: int,
    ty: int,
    monitor: InputMonitor,
    duration_ms: int = 250,
    validate: object | None = None,
    position_observer: object | None = None,
    started_observer: object | None = None,
) -> None:
    monitor.check()
    _send([(0x0001, x, y, 0), (0x0002, x, y, 0)])
    held = True
    if callable(started_observer):
        try:
            started_observer()
        except Exception:
            pass
    try:
        steps = max(1, min(60, round(duration_ms * 60 / 1000)))
        for i in range(1, steps + 1):
            monitor.check()
            if callable(validate):
                validate()
            monitor.check()
            px, py = round(x + (tx - x) * i / steps), round(y + (ty - y) * i / steps)
            _send([(0x0001, px, py, 0)])
            if callable(position_observer):
                try:
                    position_observer(px, py)
                except Exception:
                    pass
            if duration_ms:
                time.sleep(duration_ms / steps / 1000)
        monitor.check()
    finally:
        if held and not monitor.external_left_down:
            # Release only the button this action pressed; never synthesize blanket releases.
            _send([(0x0004, 0, 0, 0)])
