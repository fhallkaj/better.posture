"""Filesystem locations for the Windows app (dev checkout or frozen build).

The frozen build keeps the repository layout (PostureModel.js, i18n/,
models/, worker/, windows/qml/) under its resource root, so QML can import
the shared PostureModel.js by the same relative path in both cases.
"""

from __future__ import annotations

import os
import sys

APP_ID = "better.posture"
PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def resource_root() -> str:
    if is_frozen():
        return getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    return os.path.normpath(os.path.join(PACKAGE_DIR, "..", ".."))


def worker_dir() -> str:
    return os.path.join(resource_root(), "worker")


def worker_script() -> str:
    return os.path.join(worker_dir(), "posture_worker.py")


def model_path() -> str:
    return os.path.join(resource_root(), "models", "movenet_singlepose_lightning.onnx")


def qml_dir() -> str:
    return os.path.join(resource_root(), "windows", "qml")


def i18n_dir() -> str:
    return os.path.join(resource_root(), "i18n")


def _home() -> str:
    return os.path.expanduser("~")


def state_dir() -> str:
    """Baselines, stats and logs (per user, local to this machine)."""
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.join(_home(), "AppData", "Local")
        return os.path.join(base, APP_ID)
    # Running the Windows app on Linux is for development only; keep its state
    # apart from the Omarchy plugin's ~/.local/state/better.posture.
    base = os.environ.get("XDG_STATE_HOME") or os.path.join(_home(), ".local", "state")
    return os.path.join(base, APP_ID + "-win-dev")


def config_dir() -> str:
    """User settings (roam with the Windows profile)."""
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.path.join(_home(), "AppData", "Roaming")
        return os.path.join(base, APP_ID)
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(_home(), ".config")
    return os.path.join(base, APP_ID + "-win-dev")
