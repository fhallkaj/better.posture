"""Small, owner-only JSON persistence with atomic replace."""

from __future__ import annotations

import json
import math
import os
import sys
import tempfile
from typing import Any


def ensure_private_dir(path: str) -> None:
    os.makedirs(path, mode=0o700, exist_ok=True)
    if sys.platform != "win32":
        # %LOCALAPPDATA% / %APPDATA% are already per-user ACL'd on Windows.
        os.chmod(path, 0o700)


def _reject_constant(name: str) -> Any:
    # NaN/Infinity are not JSON; QML's JSON.parse would reject the combined
    # state document, so treat a file containing them as corrupt.
    raise ValueError("non-finite JSON constant: " + name)


def _finite_float(text: str) -> float:
    value = float(text)
    if math.isinf(value) or math.isnan(value):
        raise ValueError("non-finite JSON number: " + text[:20])
    return value


def _finite_int(text: str) -> int:
    value = int(text)
    if abs(value) > 1 << 1023:  # would overflow to Infinity as a JS double
        raise ValueError("JSON integer out of range")
    return value


def loads_strict(text: str) -> Any:
    """json.loads accepting only values JavaScript's JSON.parse round-trips."""
    return json.loads(text, parse_constant=_reject_constant, parse_float=_finite_float, parse_int=_finite_int)


def read_json_checked(path: str) -> "tuple[str, Any]":
    """("ok", object) | ("missing", None) | ("corrupt", None) | ("error", None).

    "error" (permissions, I/O) means the file may hold data we could not
    read, so callers must not overwrite it; "corrupt" means it exists but is
    not a JSON object.
    """
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:  # tolerate a BOM (PowerShell 5.1)
            raw = fh.read()
    except FileNotFoundError:
        return "missing", None
    except UnicodeDecodeError:
        return "corrupt", None
    except OSError:
        return "error", None
    try:
        data = loads_strict(raw)
        json.dumps(data)  # must re-serialize too (combined into one document)
    except (ValueError, RecursionError):
        return "corrupt", None
    return ("ok", data) if isinstance(data, dict) else ("corrupt", None)


def read_json(path: str, default: Any) -> Any:
    """Parsed JSON object at path, or default if missing/unreadable/not an object."""
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:  # tolerate a BOM (PowerShell 5.1)
            data = json.load(fh)
    except (OSError, ValueError):
        return default
    return data if isinstance(data, dict) else default


def write_json_atomic(path: str, text: str) -> bool:
    """Write a JSON object document atomically; refuse anything else.

    The temp file is created owner-only (mkstemp) next to the target and
    renamed over it, so readers never see a partial file.
    """
    try:
        if not isinstance(loads_strict(text), dict):
            return False
    except (TypeError, ValueError, RecursionError):
        return False
    directory = os.path.dirname(path)
    tmp = None
    try:
        ensure_private_dir(directory)
        fd, tmp = tempfile.mkstemp(prefix=os.path.basename(path) + ".tmp.", dir=directory)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
        tmp = None
        return True
    except OSError:
        return False
    finally:
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                pass
