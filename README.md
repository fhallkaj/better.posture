# better.posture

![better.posture screen-edge glow and panel](preview.png)

A local, privacy-first **Omarchy shell plugin** that watches your posture and turtle neck (forward head posture) via your webcam at low FPS, cues you gently with a non-blocking **amber → red screen-edge glow**, and guides healthy sitting and ergonomic break habits.

## Features

- **100% Local & Offline:** Bundled MoveNet SinglePose Lightning v4 FP32 ONNX model (~9 MB, ~8 ms/frame on CPU). Zero cloud calls, zero telemetry, and zero webcam frames ever written to disk.
- **5 Calibrated Posture Signals:**
  - **Turtle neck (forward head posture)** — ear/eye-to-shoulder scale ratio + vertical neck compression (works even with headphones covering ears).
  - **Slouching** — vertical head & shoulder sink below your calibrated upright baseline.
  - **Head tilt & uneven shoulders** — signed roll and shoulder slope angles.
  - **Screen proximity** — whole-torso leaning too close to the monitor.
  - **Desk presence** — detects stepping away to pause alerts and credit standing/walking breaks automatically.
- **Calm, Click-Through Screen-Edge Glow:**
  - `15s` grace period → soft **amber/orange** edge vignette → deeper pulsing **red** after `45s` → fades away smoothly within `1.5s` once you sit upright.
  - Focused monitor only; automatically suppressed in fullscreen apps (games/video) and during screen recording or screen sharing.
- **Polite Webcam Yield:** Automatically releases `/dev/video*` whenever another app opens the camera (Zoom, Meet, OBS, Monologue), when the screen locks, or when idle — then resumes seamlessly afterward.
- **Ergonomic Best Practices:**
  - **Sitting streak limit** (default 45 min max → 5 min break; auto-resets on away/standing; optional cool cyan edge pulse when overdue).
  - **20-20-20 eye strain rule** (every 20 min, 20s countdown pill).
  - **Micro-stretch / neck roll prompt** after repeated red turtle-neck episodes.
  - **Standing-desk mode** with dual **Seated** and **Standing** baselines and optional auto-detection.
  - **Hydration reminders** (default every 60 min).
- **Bar Widget, Live Coaching & 7-Day Stats:** Compact bar icon + sitting timer, interactive live skeleton calibration view, real-time coaching meters, 7-day posture trend, and CLI/Hyprland IPC.

## Installation

1. Install the Arch vision runtime packages (no TensorFlow required):
   ```bash
   omarchy pkg add python-onnxruntime-cpu python-opencv
   ```
2. Add and enable the plugin:
   ```bash
   omarchy plugin add https://github.com/fhallkaj/better.posture.git --enable
   ```
3. Click the **Posture** icon in your bar and run the 3-second **Calibrate** flow (and optionally calibrate a **Standing** baseline too).

## Removal

1. Remove the plugin from Omarchy:
   ```bash
   omarchy plugin remove better.posture
   ```
2. *(Optional)* Remove locally stored calibration baselines and 7-day posture statistics:
   ```bash
   rm -rf ~/.local/state/better.posture
   ```

## Privacy & Security

- **100% offline:** The MoveNet SinglePose Lightning v4 ONNX model is bundled in `models/` (verified by SHA-256). No runtime network requests are ever made.
- **No images saved:** Webcam frames are processed in memory and immediately discarded; even the temporary calibration preview is streamed in memory only.
- **Local state only:** Calibration baselines (plus up to 5 earlier ones per mode, so a desk or screen position you've used before is recognised without recalibrating; `omarchy-shell better.posture forgetSetups` clears them) and 7-day aggregated posture stats are stored locally in `~/.local/state/better.posture/`.
- **Camera access:** better.posture opens the camera only while it is monitoring, and releases it on screen lock, when idle, or when another app wants the webcam. It can't control what other software on your computer does with the camera; a physical shutter is the reliable way to block it (the plugin notices a closed shutter and stops judging posture).

## CLI / Hyprland Keybindings

```bash
omarchy-shell better.posture toggle              # Pause / resume monitoring
omarchy-shell better.posture snooze 15           # Snooze for 15 minutes (or "tomorrow")
omarchy-shell better.posture mode standing       # Switch to standing baseline ("seated" | "standing")
omarchy-shell better.posture calibrate seated    # Open calibration overlay for seated baseline
omarchy-shell better.posture markBreak           # Manually mark sitting break taken
omarchy-shell better.posture testGlow amber      # Preview the screen-edge glow ("amber" | "red" | "break_cyan")
omarchy-shell better.posture testEye             # Preview the 20-20-20 eye break pill & chime
omarchy-shell better.posture status              # JSON status & today's stats
omarchy-shell better.posture.panel toggle        # Toggle the bar popup panel
```

## Windows (preview)

The same detector and coaching logic also ships as a standalone Windows tray app (`windows/`): the edge glow, break reminders, recalibrate prompt and the dashboard with guided calibration all work as on Omarchy. Windows 10/11, 64-bit.

**Install from a build:** download the `better-posture-windows` artifact from a successful *Windows app* run on the `main` branch (Actions → Windows app → filter by branch `main`; artifacts of pull-request runs are unreviewed code, for testing only), or build it yourself (below). Unzip it anywhere and run `better-posture.exe`. To start it with Windows, put a shortcut to it in `shell:startup`.

**Build it yourself** (Python 3.11+):

```powershell
powershell -ExecutionPolicy Bypass -File windows\build.ps1   # -> windows\dist\better-posture\better-posture.exe
```

**Run from source:**

```powershell
py -m pip install -r windows\requirements.txt
cd windows; py -m better_posture_win
```

**Using it:** left-click the tray icon for the dashboard; right-click for pause, snooze, mode, calibration and break actions. The same exe is also the CLI for the running app (run from its folder):

```powershell
.\better-posture.exe status              # JSON status & today's stats
.\better-posture.exe toggle              # Pause / resume ("pause", "resume")
.\better-posture.exe snooze 15           # Snooze for 15 minutes (or "tomorrow")
.\better-posture.exe mode standing       # "seated" | "standing"
.\better-posture.exe calibrate seated    # Open guided calibration
.\better-posture.exe quickCalibrate      # 2-second hands-free recalibration
.\better-posture.exe testGlow red        # Preview the glow ("amber" | "red" | "break_cyan" | "stretch_green")
.\better-posture.exe help                # All commands
```

**Differences from Omarchy:** the glow and reminders appear on the primary screen; the camera pauses on lock, after the idle timeout and while another app uses the webcam; reminders are suppressed for fullscreen apps and known screen recorders (OBS, etc.).

**Data:** calibration and stats in `%LOCALAPPDATA%\better.posture`, settings in `%APPDATA%\better.posture`. Same privacy guarantees as above: no network, no images on disk (ONNX Runtime's network usage telemetry is switched off before the runtime loads: `ORT_DISABLE_TELEMETRY=1`, and the app requires onnxruntime 1.32+, which honours it). To uninstall, quit from the tray, delete the app folder and those two folders.

## Development & Verification

```bash
./scripts/verify.sh       # Manifest validation, ONNX checksum, Python & JS unit tests (+ Windows app tests)
./scripts/install-dev.sh  # Symlink-free sync into ~/.config/omarchy/plugins/better.posture
```

## License

Plugin code: MIT. Bundled MoveNet SinglePose Thunder ONNX weights: Apache-2.0 (see `models/MODEL_LICENSE.txt`).
