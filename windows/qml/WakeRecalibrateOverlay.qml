import QtQuick

// Placeholder until the on-top recalibrate prompt lands with the UI port: the
// prompt and a capture's outcome (which Service.qml reports through
// showResult while "opened") go to tray notifications; captures run headless.
QtObject {
  required property var service

  property bool opened: false
  property string stage: "prompt"   // prompt | capturing | saved | error
  property string statusMessage: ""

  // Wake/drift prompt: no overlay window yet, so ask via the tray.
  function showPrompt(why) {
    host.notify(true, why === "drift"
      ? "You seem to sit somewhere different from your calibration — sit upright and choose “Calibrate now…” in the tray to refresh your baseline"
      : "Welcome back — hold your usual upright posture and choose “Calibrate now…” in the tray to refresh your baseline")
  }

  function startQuickCapture(mode) {
    if (!service) return
    var m = mode === "standing" || mode === "seated" ? mode : service.postureMode
    // A synchronous rejection is returned to the caller; only a started
    // capture reports its asynchronous outcome here.
    if (service.quickCalibrate(m) === "") {
      stage = "capturing"
      opened = true
      service.noteCalibrationResult("capturing", m, "")
    }
  }

  function showResult(ok, msg) {
    stage = ok ? "saved" : "error"
    statusMessage = String(msg || "")
    opened = false
    if (service) service.noteCalibrationResult(ok ? "saved" : "failed", service.calibrationMode, statusMessage)
    host.notify(!!ok, statusMessage)
  }

  function dismiss() {
    opened = false
  }
}
