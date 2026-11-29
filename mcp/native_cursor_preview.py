#!/usr/bin/env python3
"""Temporarily install the aurora cursor for the normal Windows arrow only."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import sys

import numpy as np

try:
    from .pointer_visual import render_pointer_bgra
except ImportError:
    from pointer_visual import render_pointer_bgra

OCR_NORMAL = 32512
SPI_SETCURSORS = 0x0057
SPIF_SENDCHANGE = 0x0002
WAIT_OBJECT_0 = 0
WAIT_ABANDONED = 0x0080


def _tight_cursor_body(frame: np.ndarray, hotspot: tuple[int, int], padding: int = 2) -> tuple[np.ndarray, tuple[int, int]]:
    visible_y, visible_x = np.nonzero(frame[..., 3])
    if not len(visible_x):
        raise ValueError("Rendered cursor body is empty")
    left = max(0, int(visible_x.min()) - padding)
    top = max(0, int(visible_y.min()) - padding)
    right = min(frame.shape[1], int(visible_x.max()) + padding + 1)
    bottom = min(frame.shape[0], int(visible_y.max()) + padding + 1)
    cropped = np.ascontiguousarray(frame[top:bottom, left:right])
    return cropped, (int(hotspot[0]) - left, int(hotspot[1]) - top)


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD),
    ]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", _BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 1)]


class _ICONINFO(ctypes.Structure):
    _fields_ = [
        ("fIcon", wintypes.BOOL), ("xHotspot", wintypes.DWORD), ("yHotspot", wintypes.DWORD),
        ("hbmMask", wintypes.HANDLE), ("hbmColor", wintypes.HANDLE),
    ]


def _create_cursor(frame: np.ndarray, hotspot: tuple[int, int]) -> int:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    user32.GetDC.argtypes = [wintypes.HWND]
    user32.GetDC.restype = wintypes.HDC
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    user32.ReleaseDC.restype = ctypes.c_int
    user32.CreateIconIndirect.argtypes = [ctypes.POINTER(_ICONINFO)]
    user32.CreateIconIndirect.restype = wintypes.HANDLE
    gdi32.CreateDIBSection.argtypes = [
        wintypes.HDC, ctypes.POINTER(_BITMAPINFO), wintypes.UINT, ctypes.POINTER(ctypes.c_void_p),
        wintypes.HANDLE, wintypes.DWORD,
    ]
    gdi32.CreateDIBSection.restype = wintypes.HANDLE
    gdi32.CreateBitmap.argtypes = [ctypes.c_int, ctypes.c_int, wintypes.UINT, wintypes.UINT, wintypes.LPVOID]
    gdi32.CreateBitmap.restype = wintypes.HANDLE
    gdi32.DeleteObject.argtypes = [wintypes.HANDLE]
    gdi32.DeleteObject.restype = wintypes.BOOL
    height, width = frame.shape[:2]
    screen_dc = user32.GetDC(None)
    bitmap = _BITMAPINFO()
    bitmap.bmiHeader = _BITMAPINFOHEADER(
        ctypes.sizeof(_BITMAPINFOHEADER), width, -height, 1, 32, 0,
        width * height * 4, 0, 0, 0, 0,
    )
    bits = ctypes.c_void_p()
    color = gdi32.CreateDIBSection(
        screen_dc, ctypes.byref(bitmap), 0, ctypes.byref(bits), None, 0,
    )
    if not color or not bits:
        if screen_dc:
            user32.ReleaseDC(None, screen_dc)
        raise OSError(ctypes.get_last_error(), "CreateDIBSection failed")
    mask = gdi32.CreateBitmap(width, height, 1, 1, None)
    try:
        ctypes.memmove(bits, np.ascontiguousarray(frame, dtype=np.uint8).ctypes.data, width * height * 4)
        info = _ICONINFO(False, int(hotspot[0]), int(hotspot[1]), mask, color)
        cursor = user32.CreateIconIndirect(ctypes.byref(info))
        if not cursor:
            raise OSError(ctypes.get_last_error(), "CreateIconIndirect failed")
        return int(cursor)
    finally:
        if mask:
            gdi32.DeleteObject(mask)
        gdi32.DeleteObject(color)
        user32.ReleaseDC(None, screen_dc)


def _serve() -> int:
    if sys.platform != "win32":
        return 1
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    if hasattr(user32, "SetProcessDpiAwarenessContext"):
        user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user32.SetProcessDpiAwarenessContext.restype = wintypes.BOOL
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    user32.LoadCursorW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR]
    user32.LoadCursorW.restype = wintypes.HANDLE
    user32.CopyIcon.argtypes = [wintypes.HANDLE]
    user32.CopyIcon.restype = wintypes.HANDLE
    user32.SetSystemCursor.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    user32.SetSystemCursor.restype = wintypes.BOOL
    user32.DestroyCursor.argtypes = [wintypes.HANDLE]
    user32.DestroyCursor.restype = wintypes.BOOL
    user32.SystemParametersInfoW.argtypes = [wintypes.UINT, wintypes.UINT, wintypes.LPVOID, wintypes.UINT]
    user32.SystemParametersInfoW.restype = wintypes.BOOL
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.ReleaseMutex.argtypes = [wintypes.HANDLE]
    kernel32.ReleaseMutex.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    mutex = kernel32.CreateMutexW(None, False, "Local\\AutoComputerAuroraCursorPreview")
    if not mutex:
        return 1
    wait_result = kernel32.WaitForSingleObject(mutex, 0)
    if wait_result not in (WAIT_OBJECT_0, WAIT_ABANDONED):
        kernel32.CloseHandle(mutex)
        return 1

    try:
        shared_arrow = user32.LoadCursorW(None, ctypes.cast(OCR_NORMAL, wintypes.LPCWSTR))
        backup = user32.CopyIcon(shared_arrow) if shared_arrow else None
        if not backup:
            return 1
        custom = None
        installed = False
        try:
            frame, hotspot = render_pointer_bgra(32, body_only=True)
            frame, hotspot = _tight_cursor_body(frame, hotspot)
            custom = _create_cursor(frame, hotspot)
            installed = bool(user32.SetSystemCursor(custom, OCR_NORMAL))
            if installed:
                custom = None  # SetSystemCursor consumes the supplied private cursor.
                print("ready", flush=True)
                sys.stdin.buffer.read(1)  # EOF means the renderer exited; restore even after a crash.
        finally:
            if custom:
                user32.DestroyCursor(custom)
            if installed:
                restore = user32.CopyIcon(backup)
                if not (restore and user32.SetSystemCursor(restore, OCR_NORMAL)):
                    if restore:
                        user32.DestroyCursor(restore)
                    user32.SystemParametersInfoW(SPI_SETCURSORS, 0, None, SPIF_SENDCHANGE)
            if backup:
                user32.DestroyCursor(backup)
        return 0 if installed else 1
    finally:
        kernel32.ReleaseMutex(mutex)
        kernel32.CloseHandle(mutex)


if __name__ == "__main__":
    raise SystemExit(_serve())
