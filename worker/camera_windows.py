"""Windows: camera discovery and polite non-blocking camera sharing / yield.

Device ids are "dshow:<index>" in DirectShow enumeration order, which is the
order OpenCV's CAP_DSHOW backend uses. Friendly names come from DirectShow via
the optional pygrabber package; without it a single default camera is
assumed.

Windows does not expose per-device open handles the way /proc does on Linux.
Instead, the privacy "camera in use" indicator is backed by the
CapabilityAccessManager consent store in the registry: every app that uses the
webcam gets a subkey whose LastUsedTimeStop is 0 while it holds the camera.
Reading it never opens the device. The store is per app, not per device, so
any other app using any camera counts as busy (erring on the polite side).
"""

from __future__ import annotations

import functools
import os
import re
import sys
import time
import types
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

DEVICE_PREFIX = "dshow:"
WEBCAM_CONSENT_KEY = (
    r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\webcam"
)
_NAMES_TTL_SEC = 10.0
_names_cache: Tuple[float, Optional[List[str]]] = (-1e9, None)


def _norm_path(path: str) -> str:
    return path.replace("/", "\\").lower()


# ----------------------------------------------------------------- discovery


def _directshow_names_uncached() -> Optional[List[str]]:
    """DirectShow video input names in index order, or None if unknown."""
    try:
        from pygrabber.dshow_graph import FilterGraph
    except Exception:
        return None
    try:
        return [str(n) for n in FilterGraph().get_input_devices()]
    except Exception:
        return None


def _directshow_names() -> Optional[List[str]]:
    # The worker resolves the device on every loop iteration; enumerating COM
    # devices that often is wasteful, so cache briefly.
    global _names_cache
    stamp, names = _names_cache
    now = time.monotonic()
    if now - stamp < _NAMES_TTL_SEC:
        return names
    names = _directshow_names_uncached()
    _names_cache = (now, names)
    return names


def _parse_index(device: str) -> Optional[int]:
    m = re.fullmatch(r"(?:dshow:)?(\d{1,3})", (device or "").strip())
    return int(m.group(1)) if m else None


def list_cameras() -> List[Dict[str, str]]:
    names = _directshow_names()
    if names is None:
        return [{"device": DEVICE_PREFIX + "0", "name": "Default camera"}]
    cameras: List[Dict[str, str]] = []
    seen = set()
    for idx, name in enumerate(names):
        label = name if name not in seen else f"{name} ({idx})"
        seen.add(name)
        cameras.append({"device": f"{DEVICE_PREFIX}{idx}", "name": label})
    return cameras


def resolve_camera_device(configured: str) -> Optional[str]:
    """Resolve 'auto' or an explicit 'dshow:N' (a bare 'N' is accepted too)."""
    if configured and configured != "auto":
        idx = _parse_index(configured)
        if idx is None:
            return None
        names = _directshow_names()
        if names is not None and idx >= len(names):
            return None
        return f"{DEVICE_PREFIX}{idx}"
    cams = list_cameras()
    return cams[0]["device"] if cams else None


def open_capture(device: str) -> Any:
    import cv2

    idx = _parse_index(device)
    return cv2.VideoCapture(0 if idx is None else idx, cv2.CAP_DSHOW)


# ------------------------------------------------------- camera-in-use check


def _subkey_names(winreg: Any, key: Any) -> Iterable[str]:
    i = 0
    while True:
        try:
            yield winreg.EnumKey(key, i)
        except OSError:
            return
        i += 1


def _usage_times(winreg: Any, key: Any) -> Tuple[int, int]:
    def q(name: str) -> int:
        try:
            value = winreg.QueryValueEx(key, name)[0]
            return int(value) if isinstance(value, int) else 0
        except (OSError, ValueError):
            return 0

    return q("LastUsedTimeStart"), q("LastUsedTimeStop")


def webcam_consumers(winreg: Any = None) -> List[Tuple[str, bool, int, int]]:
    """All webcam consumers in the consent store.

    Returns (app_id, packaged, last_start, last_stop). For non-packaged apps
    app_id is the executable path; for packaged (Store/MSIX) apps it is the
    package family name.
    """
    if winreg is None:
        import winreg  # type: ignore[no-redef]

    out: List[Tuple[str, bool, int, int]] = []
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            root = winreg.OpenKey(hive, WEBCAM_CONSENT_KEY)
        except OSError:
            continue
        try:
            for name in list(_subkey_names(winreg, root)):
                try:
                    sub = winreg.OpenKey(root, name)
                except OSError:
                    continue
                try:
                    if name == "NonPackaged":
                        for exe in list(_subkey_names(winreg, sub)):
                            try:
                                k = winreg.OpenKey(sub, exe)
                            except OSError:
                                continue
                            try:
                                start, stop = _usage_times(winreg, k)
                            finally:
                                winreg.CloseKey(k)
                            out.append((exe.replace("#", "\\"), False, start, stop))
                    else:
                        start, stop = _usage_times(winreg, sub)
                        out.append((name, True, start, stop))
                finally:
                    winreg.CloseKey(sub)
        finally:
            winreg.CloseKey(root)
    return out


class ProcessSnapshot:
    """Running processes, for telling live consent entries of desktop apps
    from stale ones.

    The process list comes from a Toolhelp snapshot, which names every
    process without opening it, so "no process has this executable name" is
    reliable. A full path needs a process handle; when it cannot be read the
    process counts as a possible match (unknown is never treated as "exited",
    so the worker errs on yielding the camera).
    """

    def __init__(self, procs: List[Tuple[int, str]], resolve_path: Callable[[int], Optional[str]]) -> None:
        self.procs = [(pid, name.lower()) for pid, name in procs]
        self._resolve_path = resolve_path
        self._paths: Dict[int, Optional[str]] = {}

    def _path(self, pid: int) -> Optional[str]:
        if pid not in self._paths:
            p = self._resolve_path(pid)
            self._paths[pid] = _norm_path(p) if p else None
        return self._paths[pid]

    def exe_running(self, exe_path: str) -> bool:
        target = _norm_path(exe_path)
        base = target.rsplit("\\", 1)[-1]
        for pid, name in self.procs:
            if name != base:
                continue
            path = self._path(pid)
            if path is None or path == target:
                return True
        return False


@functools.lru_cache(maxsize=None)
def _toolhelp_api() -> Any:
    """kernel32 with Toolhelp/process prototypes and PROCESSENTRY32W, built once.

    ctypes caches POINTER() types globally, so structure classes must not be
    redefined on every poll.
    """
    import ctypes
    from ctypes import wintypes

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

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    return types.SimpleNamespace(ctypes=ctypes, wintypes=wintypes, kernel32=kernel32, entry_type=PROCESSENTRY32W)


def host_chain(parents: Dict[int, int], own: int, host: Optional[int], max_hops: int = 3) -> Set[int]:
    """Pids from our parent up to and including `host` when it is one of our
    ancestors within max_hops (a venv's pythonw.exe redirector sits between
    the tray and the worker); empty when it is not, so a stale or forged
    host pid never excludes an unrelated process.
    """
    if not host:
        return set()
    chain: Set[int] = set()
    pid = own
    for _ in range(max_hops):
        pid = parents.get(pid, 0)
        if not pid or pid in chain or pid == own:
            return set()
        chain.add(pid)
        if pid == host:
            return chain
    return set()


def _announced_host_pid() -> Optional[int]:
    """Pid of the better.posture tray app that started us (it never opens
    the camera itself but may run the same executable)."""
    host = os.environ.get("BETTER_POSTURE_HOST_PID", "")
    return int(host) if host.isdigit() else None


def _process_snapshot(exclude_pids: Set[int], host_pid: Optional[int] = None) -> Optional[ProcessSnapshot]:
    """Snapshot of running processes other than exclude_pids (and our verified
    host chain, see host_chain), or None."""
    try:
        api = _toolhelp_api()
    except Exception:
        return None
    ctypes, wintypes, kernel32 = api.ctypes, api.wintypes, api.kernel32
    try:
        th32cs_snapprocess = 0x00000002
        error_no_more_files = 18
        snap = kernel32.CreateToolhelp32Snapshot(th32cs_snapprocess, 0)
        if not snap or snap == ctypes.c_void_p(-1).value:
            return None
        all_procs: List[Tuple[int, str]] = []
        parents: Dict[int, int] = {}
        try:
            entry = api.entry_type()
            entry.dwSize = ctypes.sizeof(api.entry_type)
            ok = kernel32.Process32FirstW(snap, ctypes.byref(entry))
            while ok:
                pid = int(entry.th32ProcessID)
                if pid:
                    parents[pid] = int(entry.th32ParentProcessID)
                    all_procs.append((pid, entry.szExeFile))
                ok = kernel32.Process32NextW(snap, ctypes.byref(entry))
            # Only a walk that reached the end is complete; a partial list
            # could hide the camera owner, so fall back to the registry.
            if ctypes.get_last_error() != error_no_more_files:
                return None
        finally:
            kernel32.CloseHandle(snap)
        exclude = set(exclude_pids) | host_chain(parents, os.getpid(), host_pid)
        procs = [p for p in all_procs if p[0] not in exclude]

        process_query_limited_information = 0x1000

        def resolve_path(pid: int) -> Optional[str]:
            handle = kernel32.OpenProcess(process_query_limited_information, False, pid)
            if not handle:
                return None
            try:
                buf = ctypes.create_unicode_buffer(32768)
                length = wintypes.DWORD(len(buf))
                if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(length)):
                    return buf.value
                return None
            finally:
                kernel32.CloseHandle(handle)

        return ProcessSnapshot(procs, resolve_path)
    except Exception:
        return None


def _own_image_paths() -> Set[str]:
    own = {sys.executable, getattr(sys, "_base_executable", "")}
    return {_norm_path(p) for p in own if p}


def _friendly_name(app_id: str, packaged: bool) -> str:
    if packaged:
        name = app_id.rpartition("_")[0] or app_id
        return name.rsplit(".", 1)[-1] or app_id
    base = re.split(r"[\\/]", app_id)[-1]
    return re.sub(r"\.exe$", "", base, flags=re.IGNORECASE) or app_id


def other_process_using_device(
    device_path: str,
    self_holds: bool = False,
    consumers: Optional[List[Tuple[str, bool, int, int]]] = None,
    snapshot: Optional[ProcessSnapshot] = None,
    own: Optional[Set[str]] = None,
) -> Optional[str]:
    """Return another app's name if it currently uses a webcam, else None.

    An active consent entry (LastUsedTimeStop == 0) means busy, with two
    refinements for desktop apps, whose entries name their executable:

    - our own interpreter's entry is ignored only while this worker holds the
      camera (self_holds); before opening, it means another process with the
      same executable has it;
    - an entry left behind by a crashed app is stale once no process runs
      that executable (processes are only listed when such an entry exists).

    Store (packaged) apps are always trusted: their process identity cannot
    be established reliably from here. A crashed one leaves the camera
    "busy" until the app is next opened and closed. consumers, snapshot and
    own exist for tests.
    """
    if not device_path:
        return None
    try:
        if consumers is None:
            consumers = webcam_consumers()
    except Exception:
        return None
    if own is None:
        own = _own_image_paths()

    desktop: List[str] = []
    for app_id, packaged, start, stop in consumers:
        if start <= 0 or (stop != 0 and stop >= start):
            continue
        if packaged:
            return _friendly_name(app_id, True)
        if self_holds and _norm_path(app_id) in own:
            continue
        desktop.append(app_id)
    if not desktop:
        return None

    if snapshot is None:
        exclude = {os.getpid()}
        if getattr(sys, "frozen", False):
            # Frozen build: the parent is our own tray app (same executable).
            exclude.add(os.getppid())
        snapshot = _process_snapshot(exclude, _announced_host_pid())
    for app_id in desktop:
        if snapshot is None or snapshot.exe_running(app_id):
            return _friendly_name(app_id, False)
    return None
