Third-party components in the Windows build of better.posture
================================================================

The packaged app (windows/better-posture.spec) redistributes these, each
under its own license. Texts shipped with the upstream packages are copied
into licenses/<package>/ in the build.

- Qt 6 and Qt for Python (PySide6, shiboken6): LGPL-3.0-only (see
  LGPL-3.0-only.txt and GPL-3.0-only.txt here). The build is a folder of
  separate Qt DLLs, so they can be replaced with compatible builds. The
  exact versions in a build, with links to their corresponding sources,
  are in licenses/VERSIONS.txt.
- ONNX Runtime: MIT (licenses/onnxruntime/, including ThirdPartyNotices.txt).
- OpenCV (opencv-python-headless): Apache-2.0, with bundled third-party
  licenses (licenses/opencv-python-headless/).
- NumPy: BSD-3-Clause, with bundled third-party licenses (licenses/numpy/).
- pygrabber: MIT.
- Python runtime: PSF License (licenses/Python/LICENSE.txt).
- PyInstaller bootloader and runtime hooks: GPL-2.0-or-later with the
  bootloader exception, and Apache-2.0 for runtime hooks
  (licenses/pyinstaller/).
- MoveNet SinglePose Lightning v4 model: Apache-2.0 (models/MODEL_LICENSE.txt,
  models/LICENSE-APACHE-2.0.txt).

better.posture itself: MIT (LICENSE).
