"""PyInstaller entry point (the package itself uses relative imports)."""

import sys

from better_posture_win.app import main

if __name__ == "__main__":
    sys.exit(main())
