import os
import sys

WINDOWS_DIR = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
if WINDOWS_DIR not in sys.path:
    sys.path.insert(0, WINDOWS_DIR)

# Qt tests skip only when PySide6 is not installed at all; a broken install
# (missing native libraries, ...) must fail loudly instead.
try:
    import PySide6.QtQml  # noqa: F401

    HAVE_QT = True
except ModuleNotFoundError as exc:
    if exc.name != "PySide6":
        raise
    HAVE_QT = False


def qt_app():
    """The one QGuiApplication for all Qt test suites (offscreen)."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtGui import QGuiApplication

    return QGuiApplication.instance() or QGuiApplication([])
