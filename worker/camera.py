"""Camera discovery and polite camera sharing, dispatched per platform.

Every backend exposes the same four functions:

- list_cameras() -> [{"device": str, "name": str}] without opening any device
- resolve_camera_device(configured) -> device id or None ("auto" = first camera)
- other_process_using_device(device) -> competing app name or None, again
  without opening the device (so the webcam LED never blinks while waiting)
- open_capture(device) -> cv2.VideoCapture (caller checks isOpened())
"""

from __future__ import annotations

import sys

if sys.platform == "win32":
    from camera_windows import (  # noqa: F401
        list_cameras,
        open_capture,
        other_process_using_device,
        resolve_camera_device,
    )
else:
    from camera_linux import (  # noqa: F401
        list_cameras,
        open_capture,
        other_process_using_device,
        resolve_camera_device,
    )
