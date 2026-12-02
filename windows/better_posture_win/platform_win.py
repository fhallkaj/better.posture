"""Windows context sensors: screen lock, user idle, fullscreen and recording.

Everything here is read-only Win32 polling through ctypes (no extra
dependencies). Off Windows the functions return conservative fallbacks so
the app can be exercised on Linux during development:

- lock_state() is unknown (None, which keeps the camera closed) unless
  BETTER_POSTURE_DEV_UNLOCKED=1 is set;
- idle/fullscreen/recording report "not detected".
"""

from __future__ import annotations

import functools
import os
import sys
import types
from typing import Any, Optional

IS_WINDOWS = sys.platform == "win32"

# Screen recorders / streaming tools whose process alone means "capturing".
RECORDING_PROCESSES = frozenset(
    {
        "obs64.exe",
        "obs32.exe",
        "obs.exe",
        "streamlabs obs.exe",
        "streamlabs desktop.exe",
        "xsplit.core.exe",
        "bdcam.exe",
        "camrecorder.exe",
    }
)

# Shell surfaces that can be foreground and monitor-sized but aren't apps.
_SHELL_CLASSES = frozenset({"progman", "workerw", "shell_traywnd", "shell_secondarytraywnd"})

# SHQueryUserNotificationState: QUNS_BUSY (fullscreen app),
# QUNS_RUNNING_D3D_FULL_SCREEN, QUNS_PRESENTATION_MODE.
_QUNS_FULLSCREEN = frozenset({2, 3, 4})


@functools.lru_cache(maxsize=None)
def _api() -> Any:
    """Win32 DLLs with prototypes and structure types, built once.

    These sensors run every couple of seconds; ctypes caches POINTER() types
    globally, so structure classes must not be redefined per call.
    """
    import ctypes
    from ctypes import wintypes

    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

    class MONITORINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("rcMonitor", wintypes.RECT),
            ("rcWork", wintypes.RECT),
            ("dwFlags", wintypes.DWORD),
        ]

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    user32 = ctypes.WinDLL("user32")
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    shell32 = ctypes.WinDLL("shell32")

    user32.OpenInputDesktop.restype = wintypes.HANDLE
    user32.OpenInputDesktop.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    user32.GetUserObjectInformationW.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    user32.CloseDesktop.argtypes = [wintypes.HANDLE]
    user32.GetLastInputInfo.argtypes = [ctypes.POINTER(LASTINPUTINFO)]
    kernel32.GetTickCount.restype = wintypes.DWORD
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindowLongW.restype = ctypes.c_long
    user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    user32.MonitorFromWindow.restype = wintypes.HMONITOR
    user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)]
    shell32.SHQueryUserNotificationState.argtypes = [ctypes.POINTER(ctypes.c_int)]
    wtsapi32 = ctypes.WinDLL("wtsapi32")
    wtsapi32.WTSQuerySessionInformationW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.c_int,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.DWORD),
    ]
    wtsapi32.WTSFreeMemory.argtypes = [ctypes.c_void_p]
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    return types.SimpleNamespace(
        ctypes=ctypes,
        wintypes=wintypes,
        user32=user32,
        kernel32=kernel32,
        shell32=shell32,
        wtsapi32=wtsapi32,
        LASTINPUTINFO=LASTINPUTINFO,
        MONITORINFO=MONITORINFO,
        PROCESSENTRY32W=PROCESSENTRY32W,
    )


def session_active() -> Optional[bool]:
    """Whether this process's session is the active, connected one (WTSActive).

    A disconnected (e.g. Remote Desktop) session can still own a "Default"
    input desktop, so the desktop check alone is not enough.
    """
    if not IS_WINDOWS:
        return None
    try:
        api = _api()
        ctypes, wintypes = api.ctypes, api.wintypes
        buf = ctypes.c_void_p()
        size = wintypes.DWORD()
        wts_current_server, wts_current_session, wts_connect_state = None, 0xFFFFFFFF, 8
        if not api.wtsapi32.WTSQuerySessionInformationW(
            wts_current_server, wts_current_session, wts_connect_state, ctypes.byref(buf), ctypes.byref(size)
        ):
            return None
        try:
            if not buf.value or size.value < ctypes.sizeof(ctypes.c_int):
                return None
            state = ctypes.cast(buf, ctypes.POINTER(ctypes.c_int)).contents.value
        finally:
            api.wtsapi32.WTSFreeMemory(buf)
        wts_active = 0
        return state == wts_active
    except Exception:
        return None


def lock_state() -> Optional[bool]:
    """True if the session is locked (or on a secure desktop), False if
    unlocked, None if it cannot be determined (callers fail closed).

    Unlocked requires both an active, connected session (WTS) and the
    user's "Default" desktop receiving input; on the lock screen or a UAC
    prompt the input desktop cannot be opened or is named "Winlogon"/
    "Screen-saver".
    """
    if not IS_WINDOWS:
        return False if os.environ.get("BETTER_POSTURE_DEV_UNLOCKED") == "1" else None
    active = session_active()
    if active is None:
        return None
    if not active:
        return True
    try:
        api = _api()
        ctypes, wintypes, user32 = api.ctypes, api.wintypes, api.user32
        desktop_read_objects = 0x0001
        handle = user32.OpenInputDesktop(0, False, desktop_read_objects)
        if not handle:
            return True
        try:
            buf = ctypes.create_unicode_buffer(256)
            needed = wintypes.DWORD()
            uoi_name = 2
            if not user32.GetUserObjectInformationW(handle, uoi_name, buf, ctypes.sizeof(buf), ctypes.byref(needed)):
                return None
            return buf.value.lower() != "default"
        finally:
            user32.CloseDesktop(handle)
    except Exception:
        return None


def idle_seconds() -> Optional[float]:
    """Seconds since the last keyboard/mouse input, or None if unknown."""
    if not IS_WINDOWS:
        return None
    try:
        api = _api()
        info = api.LASTINPUTINFO(api.ctypes.sizeof(api.LASTINPUTINFO), 0)
        if not api.user32.GetLastInputInfo(api.ctypes.byref(info)):
            return None
        # Both are 32-bit millisecond tick counts; the difference survives wrap.
        return ((api.kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000.0
    except Exception:
        return None


def fullscreen_active() -> bool:
    """A fullscreen app, game, video or presentation is in the foreground."""
    if not IS_WINDOWS:
        return False
    try:
        api = _api()
        ctypes, wintypes, user32 = api.ctypes, api.wintypes, api.user32
        MONITORINFO = api.MONITORINFO

        state = ctypes.c_int(0)
        if api.shell32.SHQueryUserNotificationState(ctypes.byref(state)) == 0 and state.value in _QUNS_FULLSCREEN:
            return True

        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return False
        cls = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls, 256)
        if cls.value.lower() in _SHELL_CLASSES:
            return False
        ws_caption = 0x00C00000
        gwl_style = -16
        if (user32.GetWindowLongW(hwnd, gwl_style) & ws_caption) == ws_caption:
            return False  # an ordinary (possibly maximized) window with a title bar
        rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return False
        monitor_default_to_nearest = 2
        mon = user32.MonitorFromWindow(hwnd, monitor_default_to_nearest)
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        if not mon or not user32.GetMonitorInfoW(mon, ctypes.byref(info)):
            return False
        m = info.rcMonitor
        return rect.left <= m.left and rect.top <= m.top and rect.right >= m.right and rect.bottom >= m.bottom
    except Exception:
        return False


def running_process_names(only: Optional[frozenset] = None) -> Optional[frozenset]:
    """Lower-cased executable names of processes in this Windows session.

    Other users' sessions (e.g. OBS left open in a disconnected session)
    cannot capture this desktop, so they are skipped. With `only`, just
    those names are considered (the session is looked up only for them).
    """
    if not IS_WINDOWS:
        return None
    try:
        api = _api()
        ctypes, kernel32, PROCESSENTRY32W = api.ctypes, api.kernel32, api.PROCESSENTRY32W
        snap = kernel32.CreateToolhelp32Snapshot(0x00000002, 0)
        if not snap or snap == ctypes.c_void_p(-1).value:
            return None
        wintypes = api.wintypes
        own_session = wintypes.DWORD()
        if not kernel32.ProcessIdToSessionId(kernel32.GetCurrentProcessId(), ctypes.byref(own_session)):
            kernel32.CloseHandle(snap)
            return None
        names = set()
        try:
            entry = PROCESSENTRY32W()
            entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
            ok = kernel32.Process32FirstW(snap, ctypes.byref(entry))
            while ok:
                name = entry.szExeFile.lower()
                if only is None or name in only:
                    sid = wintypes.DWORD()
                    if (
                        kernel32.ProcessIdToSessionId(entry.th32ProcessID, ctypes.byref(sid))
                        and sid.value == own_session.value
                    ):
                        names.add(name)
                ok = kernel32.Process32NextW(snap, ctypes.byref(entry))
            if ctypes.get_last_error() != 18:  # ERROR_NO_MORE_FILES: walk incomplete
                return None
        finally:
            kernel32.CloseHandle(snap)
        return frozenset(names)
    except Exception:
        return None


def recording_active(names: Optional[frozenset] = None) -> Optional[bool]:
    """A known screen recorder / streaming app is running; None if unknown
    (the process scan failed).

    Windows has no API that reports "the screen is being captured", so this
    is a process-name heuristic (OBS counts while open, not only while live).
    """
    if names is None:
        names = running_process_names(RECORDING_PROCESSES)
        if names is None:
            return None
    return bool(names & RECORDING_PROCESSES)
