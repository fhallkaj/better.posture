# PyInstaller spec for the Windows app: pyinstaller windows/better-posture.spec
#
# One-folder build (fast start; the worker re-executes the same exe with
# --worker, which a one-file build would unpack again every time). The
# bundle keeps the repository layout under _internal/ so paths.py and the
# QML imports ("../../PostureModel.js", "../..") resolve as in a checkout.
# -*- mode: python -*-

import os
import re
import sys

from PyInstaller.utils.hooks import collect_dynamic_libs, copy_metadata

WIN_DIR = os.path.abspath(SPECPATH)  # noqa: F821 (provided by PyInstaller)
ROOT = os.path.dirname(WIN_DIR)
WORKER = os.path.join(ROOT, "worker")


def tree(src, dest, exts):
    """(file, dest dir) pairs for the files under src with these extensions
    (no stray local files such as backups end up in the bundle)."""
    out = []
    for base, dirs, files in os.walk(src):
        dirs[:] = [d for d in dirs if d not in ("__pycache__", "tests")]
        rel = os.path.relpath(base, src)
        for name in files:
            if not name.endswith(exts):
                continue
            out.append((os.path.join(base, name), os.path.normpath(os.path.join(dest, rel))))
    return out


datas = [
    (os.path.join(ROOT, "PostureModel.js"), "."),
    (os.path.join(ROOT, "PostureIcon.qml"), "."),
    (os.path.join(ROOT, "PlainText.qml"), "."),
    (os.path.join(ROOT, "LICENSE"), "."),
]
datas += tree(os.path.join(ROOT, "i18n"), "i18n", (".json",))
datas += [
    (os.path.join(ROOT, "models", name), "models")
    for name in ("movenet_singlepose_lightning.onnx", "MODEL_LICENSE.txt", "LICENSE-APACHE-2.0.txt")
]
datas += tree(WORKER, "worker", (".py",))
datas += tree(os.path.join(WIN_DIR, "qml"), os.path.join("windows", "qml"), (".qml", ".js"))


def notices():
    """License/notice files of every installed distribution, under licenses/<name>/.

    The bundle redistributes Qt (PySide6, LGPL), ONNX Runtime, OpenCV, NumPy
    and their dependencies; their terms ask for these texts to travel with
    the binaries. Build-only tooling (pip, setuptools, ...) isn't shipped;
    PyInstaller is listed, since its bootloader and runtime hooks are.
    """
    from importlib import metadata

    tooling = {"pip", "setuptools", "wheel", "altgraph", "pefile", "pywin32-ctypes", "macholib", "packaging"}
    out = []
    for dist in metadata.distributions():
        name = (dist.metadata["Name"] or "").strip()
        if not name or name.lower() in tooling:
            continue
        for f in dist.files or []:
            base = os.path.basename(str(f)).upper()
            if any(k in base for k in ("LICEN", "NOTICE", "COPYING")) and not base.endswith((".PY", ".PYC")):
                path = str(f.locate())
                if os.path.isfile(path):
                    rel = os.path.dirname(str(f)).replace("\\", "/")
                    out.append((path, os.path.join("licenses", name, rel)))
    return out


datas += notices()
# The worker checks the runtime's version from metadata before importing it.
datas += copy_metadata("onnxruntime")
datas += tree(os.path.join(WIN_DIR, "licenses"), "licenses", (".txt",))


def python_license():
    """The CPython runtime's own license (not an installed distribution)."""
    import sysconfig

    for path in (
        os.path.join(sys.base_prefix, "LICENSE.txt"),  # Windows installs
        os.path.join(sysconfig.get_path("stdlib"), "LICENSE.txt"),  # POSIX installs
    ):
        if os.path.isfile(path):
            return [(path, os.path.join("licenses", "Python"))]
    if sys.platform == "win32":
        raise SystemExit("CPython LICENSE.txt not found under %s" % sys.base_prefix)
    return []


datas += python_license()


def versions_notice():
    """licenses/VERSIONS.txt: exact versions in this build and where their
    corresponding sources are (Qt and Qt for Python are LGPL-3.0)."""
    from importlib import metadata

    import PySide6
    from PySide6.QtCore import qVersion

    qt = qVersion()
    pyside = PySide6.__version__
    lines = [
        "Exact third-party versions in this build of better.posture",
        "",
        "Qt %s (LGPL-3.0-only): https://download.qt.io/archive/qt/%s/%s/single/"
        % (qt, ".".join(qt.split(".")[:2]), qt),
        "Qt for Python (PySide6, shiboken6) %s (LGPL-3.0-only): "
        "https://download.qt.io/official_releases/QtForPython/pyside6/ and "
        "https://code.qt.io/cgit/pyside/pyside-setup.git/tag/?h=v%s" % (pyside, pyside),
        "",
        "Installed Python distributions:",
    ]
    for dist in sorted(metadata.distributions(), key=lambda d: (d.metadata["Name"] or "").lower()):
        name = (dist.metadata["Name"] or "").strip()
        if name:
            lic = dist.metadata.get("License-Expression") or dist.metadata.get("License") or "see licenses/"
            lines.append("  %s %s (%s)" % (name, dist.version, lic.splitlines()[0][:80]))
    path = os.path.join(workpath, "VERSIONS.txt")  # noqa: F821 (provided by PyInstaller)
    os.makedirs(workpath, exist_ok=True)  # noqa: F821
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return [(path, "licenses")]


datas += versions_notice()

def check_onnxruntime():
    """Freeze only a runtime the worker's telemetry gate accepts: the package
    Python actually imports must be the single installed provider and at
    least the floor (the frozen app can only check bundled metadata)."""
    from importlib import metadata

    sys.path.insert(0, WORKER)
    import posture_worker

    providers = sorted({(d.metadata["Name"] or "").lower() for d in metadata.distributions()
                        if (d.metadata["Name"] or "").lower().startswith("onnxruntime")})
    if providers != ["onnxruntime"]:
        raise SystemExit("Need exactly the onnxruntime package, found: %s (use a clean venv)" % providers)
    actual = posture_worker._installed_onnxruntime_version()
    if actual != metadata.version("onnxruntime"):
        raise SystemExit("onnxruntime metadata (%s) doesn't match the importable package (%s)"
                         % (metadata.version("onnxruntime"), actual))
    real = sys.platform
    try:
        sys.platform = "win32"  # apply the Windows gate wherever this builds
        ok = posture_worker._onnxruntime_honours_env_opt_out()
    finally:
        sys.platform = real
    if not ok:
        raise SystemExit("onnxruntime %s is below the telemetry floor %s" % (actual, posture_worker.ORT_MIN_WINDOWS))


check_onnxruntime()

a = Analysis(  # noqa: F821
    [os.path.join(WIN_DIR, "launcher.py")],
    pathex=[WIN_DIR, WORKER],
    binaries=collect_dynamic_libs("onnxruntime"),
    datas=datas,
    # The worker is imported from worker/ at run time; listing its modules
    # makes the analysis bundle what they import (cv2, numpy, onnxruntime).
    hiddenimports=[
        "posture_worker", "camera", "camera_windows", "camera_linux", "metrics", "tilt",
        "cv2", "numpy", "onnxruntime",
    ] + (["pygrabber.dshow_graph"] if sys.platform == "win32" else []),
    excludes=["tkinter", "matplotlib", "PySide6.QtWebEngineCore", "PySide6.Qt3DCore"],
    noarchive=False,
)
# The QML hooks collect every installed QML module. The app imports only
# QtQuick, QtQuick.Layouts and QtQuick.Window; drop the rest, which includes
# GPL-only Qt modules (Virtual Keyboard, Quick Timeline, Wayland Compositor,
# Quick 3D, Charts, Graphs, ...) that must not ship under the LGPL notice.
KEEP_QUICK = {"Layouts", "Window"}
DROP_LIB = re.compile(
    r"Qt6(VirtualKeyboard|QuickTimeline|WaylandCompositor|WlShellIntegration|Quick3D|Charts|DataVisualization"
    r"|Graphs|Lottie|QuickVectorImage|QuickControls2|QuickDialogs2|QuickParticles|QuickEffects|QuickShapes"
    r"|Labs|QmlDesignSupport|QuickTest|Test|Sql|QmlLocalStorage|QmlXmlListModel|HttpServer|Grpc|Protobuf)",
    re.I,
)
GPL_NAMES = re.compile(r"virtualkeyboard|quicktimeline|waylandcompositor|quick3d|charts|datavisualization|qtgraphs",
                       re.I)


def dropped(dest):
    path = dest.replace("\\", "/")
    parts = path.split("/")
    if parts[:3] == ["PySide6", "Qt", "qml"] or parts[:2] == ["PySide6", "qml"]:  # Qt's QML modules only
        sub = parts[3:] if parts[1] == "Qt" else parts[2:]
        if sub[:1] == ["QtQuick"] and len(sub) > 2 and sub[1] not in KEEP_QUICK:
            return True
        if sub[:1] and sub[0] not in ("QtQuick", "QtQml"):
            return True  # Qt.labs, QtTest, QtWayland, ...
    if re.match(r"opencv_videoio_ffmpeg", os.path.basename(path), re.I):
        return True  # FFmpeg (LGPL) is unused: cameras open through DirectShow
    return bool(DROP_LIB.search(os.path.basename(path)) or GPL_NAMES.search(path))


a.binaries = [e for e in a.binaries if not dropped(e[0])]
a.datas = [e for e in a.datas if not dropped(e[0])]

pyz = PYZ(a.pure)  # noqa: F821

exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="better-posture",
    console=False,  # tray app; the CLI attaches to the calling terminal
    upx=False,
)
coll = COLLECT(  # noqa: F821
    exe,
    a.binaries,
    a.datas,
    name="better-posture",
    upx=False,
)
