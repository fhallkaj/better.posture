"""Linux: V4L2 camera discovery and polite non-blocking camera sharing / yield."""

from __future__ import annotations

import glob
import os
import re
from typing import Any, Dict, List, Optional


def _sysfs_card_name(dev_name: str) -> str:
    path = f"/sys/class/video4linux/{dev_name}/name"
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return dev_name


def _sysfs_index(dev_name: str) -> Optional[int]:
    """V4L2 sub-nodes for metadata usually have index > 0 on the same USB device."""
    path = f"/sys/class/video4linux/{dev_name}/index"
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return int(fh.read().strip())
    except (OSError, ValueError):
        return None


def _video_number(device_path: str) -> int:
    m = re.search(r"video(\d+)$", device_path)
    return int(m.group(1)) if m else 999


def list_cameras() -> List[Dict[str, str]]:
    """List likely capture-capable V4L2 camera devices without opening them."""
    devices = sorted(glob.glob("/dev/video*"), key=_video_number)
    cameras: List[Dict[str, str]] = []
    seen_cards = set()

    for dev_path in devices:
        dev_name = os.path.basename(dev_path)
        idx = _sysfs_index(dev_name)
        # Skip V4L2 metadata nodes (typically index != 0) when index is exposed
        if idx is not None and idx != 0:
            continue
        card = _sysfs_card_name(dev_name)
        label = card if card not in seen_cards else f"{card} ({dev_name})"
        seen_cards.add(card)
        cameras.append({"device": dev_path, "name": label})

    # Fallback if sysfs index filtering hid everything
    if not cameras and devices:
        dev_path = devices[0]
        cameras.append({"device": dev_path, "name": _sysfs_card_name(os.path.basename(dev_path))})
    return cameras


def resolve_camera_device(configured: str) -> Optional[str]:
    """Resolve 'auto' or an explicit /dev/videoN path."""
    if configured and configured != "auto":
        return configured if os.path.exists(configured) else None
    cams = list_cameras()
    return cams[0]["device"] if cams else None


def other_process_using_device(device_path: str, self_holds: bool = False) -> Optional[str]:
    """Detect whether another process currently holds `device_path` open.

    Scans /proc/<pid>/fd without opening /dev/videoN so we never trigger the
    webcam LED while waiting for a video call or recording app to finish.
    Returns the competing process name (comm) if busy, else None.
    """
    if not device_path:
        return None

    my_pid = str(os.getpid())
    try:
        target_real = os.path.realpath(device_path)
    except OSError:
        target_real = device_path

    # Also check sibling metadata node on same card? Usually apps open video0.
    try:
        pids = os.listdir("/proc")
    except OSError:
        return None

    for entry in pids:
        if not entry.isdigit() or entry == my_pid:
            continue
        fd_dir = f"/proc/{entry}/fd"
        try:
            fds = os.listdir(fd_dir)
        except OSError:
            continue
        for fd in fds:
            try:
                link = os.readlink(f"{fd_dir}/{fd}")
            except OSError:
                continue
            if link == target_real or link == device_path:
                try:
                    with open(f"/proc/{entry}/comm", "r", encoding="utf-8") as fh:
                        return fh.read().strip() or f"pid {entry}"
                except OSError:
                    return f"pid {entry}"
    return None


def open_capture(device_path: str) -> Any:
    """Open `device_path` with the V4L2 backend (caller checks isOpened())."""
    import cv2

    return cv2.VideoCapture(device_path, cv2.CAP_V4L2)
