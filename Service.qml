import QtQuick
import Quickshell
import Quickshell.Hyprland
import Quickshell.Io
import Quickshell.Wayland
import qs.Commons
import qs.Commons as Commons
import "PostureModel.js" as Model
import "PostureBus.js" as Bus

// Long-lived background service for better.posture.
// Owns the local Python ONNX worker, posture escalation state machine,
// ergonomic timers, context suppression (lock/idle/fullscreen/recording),
// screen-edge glow overlay, calm break pills, local state persistence, and IPC.
Item {
  id: root
  visible: false

  // Injected by omarchy-shell service loader
  property var shell: null
  property var manifest: null
  property string omarchyPath: ""

  Commons.Translations {
    id: strings
    directory: Qt.resolvedUrl("i18n")
  }

  readonly property string home: Quickshell.env("HOME") || ""
  readonly property string stateDir: (Quickshell.env("XDG_STATE_HOME") || home + "/.local/state") + "/better.posture"
  readonly property string baselinesPath: stateDir + "/baselines.json"
  readonly property string statsPath: stateDir + "/stats.json"
  readonly property string pluginDir: {
    var url = String(Qt.resolvedUrl("."))
    if (url.indexOf("file://") === 0) url = url.slice(7)
    return url.replace(/\/$/, "")
  }
  readonly property string workerScript: pluginDir + "/worker/posture_worker.py"
  readonly property string modelPath: pluginDir + "/models/movenet_singlepose_lightning.onnx"

  // Settings (synced from Panel.qml's shell.json entry + runtime edits)
  property var settings: Model.defaultSettings()

  // Worker & runtime status
  property bool depsMissing: false
  property var missingPackages: []
  property string workerStatus: "starting"   // starting | running | paused | camera_busy | error
  // The worker reports black frames (closed privacy shutter / kill switch).
  property bool cameraBlocked: false
  property real distanceCm: 0                 // live eye-to-camera estimate, 0 = unknown
  property var cameraTiltDeg: null            // lid tilt since the active baseline; null = unknown
  property string workerDetail: ""
  property string activeDevice: ""
  property var availableCameras: []
  property var baselines: ({})
  // Earlier calibrations, newest first per mode (see PostureModel.pushSetupHistory).
  property var setupHistory: ({ seated: [], standing: [] })
  property bool _baselinesLoaded: false   // the stored file was read and parsed
  property bool _savedSetupMatching: false
  property real _savedMatchSinceMs: 0

  // Worker restart policy: capped exponential backoff, then a terminal
  // "workerStopped" state until the user explicitly retries.
  readonly property int workerMaxFailures: 6
  readonly property int workerBackoffBaseMs: 2000
  readonly property int workerBackoffMaxMs: 60000
  readonly property int workerStableMs: 120000
  property int workerFailureCount: 0
  property bool workerGaveUp: false
  property bool _workerStopRequested: false
  property string _workerLastError: ""
  property bool workerReady: false   // true between the worker's "ready" and its exit

  // Manual / context pause controls
  property bool manualPaused: false
  property double snoozeUntilMs: 0
  property bool isLocked: false
  property bool isUserIdle: false
  property bool isFullscreen: false
  property bool isRecording: false

  // Context probe health. Fails closed: until a probe has succeeded recently,
  // the camera is paused, so a hung/failed probe can never leave capture
  // running while the screen is locked.
  readonly property int contextProbeDeadlineMs: 6000
  readonly property int contextStaleMs: 12000
  readonly property int contextMaxResultAgeMs: 3000
  property bool contextHealthy: false
  property double lastContextOkMs: 0
  property bool _contextProbeGotResult: false
  // Results of the probe in flight. Nothing that grants capture is applied
  // until the whole probe has exited successfully (see contextProbe.onExited).
  property var _pendingLock: null       // { locked, observedMs }

  // Calibration & live preview bridge
  property bool calibrationOpen: false
  property bool calibrationRunning: false
  // A start_calibration was sent and its outcome is still expected. Worker
  // calibration messages are ignored otherwise: after a cancel (which the
  // worker doesn't confirm) a late start/progress/result must not revive or
  // commit the abandoned capture.
  property bool _calibrationRequested: false
  property int _calibrationId: 0      // id of the requested capture (echoed by the worker)
  function isCurrentCapture(captureId) {
    return _calibrationRequested && Number(captureId) === _calibrationId
  }
  property string calibrationMode: "seated"
  property real calibrationRemainingSec: 0
  property int calibrationSamples: 0
  property bool framingOk: false
  property string previewFrameUrl: ""
  property string calibrationNotice: ""
  property bool calibrationNoticeError: false
  // Hands-free calibration: capture starts once framing has been good for a
  // moment, and the view closes itself after a successful save.
  readonly property int calibrationAutoHoldMs: 1500
  readonly property int calibrationAutoMaxAttempts: 3
  property double _framingGoodSinceMs: 0
  property double _lastAutoFrameMs: 0
  property bool _autoCloseAfterPersist: false
  property bool _baselineSavePending: false
  property var pendingBaseline: null          // { mode, baseline } awaiting review
  property var pendingBaselineWarnings: []    // localized warning lines
  property string _wakeSuccessPending: ""
  // A gap longer than this between preview frames (lock, busy camera,
  // restart) breaks the hold; only continuously observed framing counts.
  readonly property int calibrationAutoMaxGapMs: 1000
  property int _autoCalAttempts: 0
  readonly property bool calibrationAutoArmed: calibrationOpen && !calibrationRunning
    && _autoCalAttempts < calibrationAutoMaxAttempts
  // Same eligibility drives the hold logic and the button label.
  readonly property bool calibrationAutoReady: calibrationAutoArmed
    && !_autoCloseAfterPersist && !baselineWriter.running && !pendingBaseline
    && !calibrationAutoCloseTimer.running && !autoCalCooldownTimer.running
  // Quick-recalibrate prompt: on boot, after waking from sleep, or when the
  // camera setup has visibly moved (not on a plain unlock).
  property bool pendingWakePrompt: true
  property bool pendingDriftPrompt: false     // setup moved; dropped if it moves back
  property double _lastErgoTickMs: 0
  property bool _lastFrameLookingAway: false   // latest frame, no hold delay
  // Last time a frame showed the setup shifted, and whether the latest frame
  // did. A queued drift prompt is shown only while the shift is current, and
  // is dropped once no shifted frame has been seen for driftPromptExpiryMs
  // (brief gaps keep it; 8 s observed back in place drops it via the model).
  property double _lastShiftedFrameMs: 0
  property bool _latestFrameShifted: false
  // Why a drift prompt is queued; each reason is checked (and expires)
  // against its own evidence. A lid tilt isn't dropped by "back in place":
  // the tilt-corrected features look in place while the lid stays tilted.
  property bool _shiftPromptPending: false
  property bool _tiltPromptPending: false
  property bool _latestFrameTilted: false
  property double _lastTiltedFrameMs: 0
  readonly property int driftPromptExpiryMs: 15000
  signal calibrationRequested(string mode)

  // Live metrics & state snapshot (reactive properties for Panel.qml)
  property var _state: Model.createState()
  property double _lastFrameMs: 0
  property int stateRevision: 0

  property string postureStage: "good"       // good | grace | amber | red | away | uncalibrated
  property string primaryIssue: "none"
  property var activeIssues: []
  property real severity: 0
  property bool userPresent: false
  property string postureMode: "seated"      // seated | standing
  property int sittingStreakSec: 0
  property int standingStreakSec: 0
  property bool sitBreakOverdue: false
  property int eyeRemainingSec: 1200
  property int hydrationRemainingSec: 3600
  property var liveMeters: ({
    turtleNeck: { score: 0, value: 0, unit: "%" },
    slouch: { score: 0, value: 0, unit: "%" },
    tilt: { score: 0, value: 0, unit: "deg" },
    proximity: { score: 0, value: 0, unit: "%" }
  })

  property string glowMode: "off"
  property real glowOpacity: 0
  property bool glowPulsing: false

  readonly property bool isSnoozed: snoozeUntilMs > Date.now()
  readonly property bool hasSeatedBaseline: !!(baselines && baselines.seated)
  readonly property bool hasStandingBaseline: !!(baselines && baselines.standing)
  readonly property bool hasActiveBaseline: !!(baselines && baselines[postureMode])

  readonly property bool shouldPauseCamera: !settings.enabled
    || depsMissing
    || manualPaused
    || isSnoozed
    || isLocked
    || isUserIdle
    || !contextHealthy

  // Hard camera gate enforced by the worker; preview/calibration cannot override it.
  readonly property bool captureAllowed: !isLocked && contextHealthy

  readonly property bool overlaySuppressed: shouldPauseCamera
    || workerStatus === "camera_busy"
    || workerStatus === "error"
    || cameraBlocked
    || calibrationOpen
    || (settings.suppressFullscreen && isFullscreen)
    || (settings.suppressRecording && isRecording)

  // Effective user-facing status key
  readonly property string effectiveStatus: {
    if (depsMissing) return "missingDeps"
    if (workerGaveUp) return "workerStopped"
    if (manualPaused || !settings.enabled) return "paused"
    if (isSnoozed) return "snoozed"
    if (isLocked) return "locked"
    if (isUserIdle) return "idle"
    if (!contextHealthy) return "contextUnknown"
    if (workerStatus === "camera_busy") return "cameraBusy"
    if (workerStatus === "error") return "error"
    if (cameraBlocked) return "cameraBlocked"
    if (!hasActiveBaseline) return "uncalibrated"
    return postureStage
  }

  // ------------------------------------------------------- settings & state

  function syncSettings(rawSettings) {
    var merged = Model.mergeSettings(rawSettings)
    var prev = JSON.stringify(settings)
    var next = JSON.stringify(merged)
    if (prev !== next) {
      settings = merged
      sendWorkerConfig()
      refreshGlow()
    }
  }

  function updateSetting(key, value) {
    var next = {}
    for (var k in settings) next[k] = settings[k]
    next[key] = value
    settings = Model.mergeSettings(next)
    if (shell && typeof shell.updateEntryInline === "function") {
      shell.updateEntryInline("better.posture", settings)
    }
    sendWorkerConfig()
    refreshGlow()
  }

  function syncSnapshot() {
    var cfg = settings
    postureStage = _state.postureStage
    primaryIssue = _state.primaryIssue
    activeIssues = _state.issues.slice()
    severity = _state.severity
    userPresent = _state.present
    postureMode = _state.mode
    sittingStreakSec = Math.round(_state.sittingStreakSec)
    standingStreakSec = Math.round(_state.standingStreakSec)
    sitBreakOverdue = _state.sitBreakOverdue
    eyeRemainingSec = Math.max(0, cfg.eyeRuleMinutes * 60 - Math.round(_state.eyeElapsedSec))
    hydrationRemainingSec = Math.max(0, cfg.hydrationMinutes * 60 - Math.round(_state.hydrationElapsedSec))
    refreshGlow()
    stateRevision++
  }

  function refreshGlow() {
    var g = Model.computeGlowState(_state, settings, overlaySuppressed)
    glowMode = g.mode
    glowOpacity = g.opacity
    glowPulsing = g.pulsing
  }

  function todayStats() {
    var key = Model.dateKeyFor(Date.now())
    var days = _state.stats && _state.stats.days ? _state.stats.days : {}
    var d = days[key] || Model.emptyDay()
    return {
      goodPercent: Model.goodPosturePercent(d),
      turtleAlerts: Number(d.turtleAlerts) || 0,
      seatedMin: Math.round((Number(d.seatedSec) || 0) / 60),
      standingMin: Math.round((Number(d.standingSec) || 0) / 60),
      breaksTaken: Number(d.breaksTaken) || 0
    }
  }

  function weeklyStats() {
    return Model.last7Days(_state.stats, Date.now())
  }

  // ------------------------------------------------------- user actions

  // An explicit pause or snooze also ends a guided calibration: its live
  // preview keeps the camera on regardless of the pause.
  function endCalibrationForPause() {
    if (calibrationOpen) closeCalibration()
  }

  function setPaused(paused) {
    if (paused) endCalibrationForPause()
    manualPaused = !!paused
    if (!manualPaused) snoozeUntilMs = 0
    if (manualPaused) {
      _state.postureStage = "good"
      _state.badDurationSec = 0
    }
    sendWorkerConfig()
    syncSnapshot()
  }

  function togglePaused() {
    if (manualPaused || isSnoozed) {
      manualPaused = false
      snoozeUntilMs = 0
    } else {
      endCalibrationForPause()
      manualPaused = true
    }
    sendWorkerConfig()
    syncSnapshot()
  }

  function snoozeMinutes(minutes) {
    var mins = Math.max(1, Number(minutes) || 15)
    endCalibrationForPause()
    // Deadline first: clearing the pause first would briefly unpause the camera.
    snoozeUntilMs = Date.now() + mins * 60 * 1000
    manualPaused = false
    _state.postureStage = "good"
    _state.badDurationSec = 0
    sendWorkerConfig()
    syncSnapshot()
  }

  function snoozeUntilTomorrow() {
    endCalibrationForPause()
    var d = new Date()
    d.setHours(24, 0, 0, 0)
    snoozeUntilMs = d.getTime()
    manualPaused = false
    _state.postureStage = "good"
    _state.badDurationSec = 0
    sendWorkerConfig()
    syncSnapshot()
  }

  function clearSnooze() {
    snoozeUntilMs = 0
    manualPaused = false
    sendWorkerConfig()
    syncSnapshot()
  }

  function setMode(modeName) {
    var m = modeName === "standing" ? "standing" : "seated"
    _state.mode = m
    _state.badDurationSec = 0
    _state.postureStage = baselines[m] ? "good" : "uncalibrated"
    sendWorkerConfig()
    syncSnapshot()
  }

  function markBreakTaken() {
    Model.markBreakTaken(_state, Date.now())
    breakPill.dismiss()
    saveStats()
    syncSnapshot()
  }

  function openCalibration(modeName) {
    // Switching modes mid-capture would file the running capture under the
    // new mode; keep the current session.
    if (calibrationRunning) return
    // Already open with a capture awaiting review: keep it for Keep / Retake.
    if (calibrationOpen && pendingBaseline) return
    calibrationMode = modeName === "standing" ? "standing" : "seated"
    pendingBaseline = null          // a new session drops an unreviewed capture
    pendingBaselineWarnings = []
    calibrationNotice = ""
    calibrationNoticeError = false
    _framingGoodSinceMs = 0
    _lastAutoFrameMs = 0
    _autoCalAttempts = 0
    startAutoCooldown(1000)   // let the preview settle first
    calibrationAutoCloseTimer.stop()
    calibrationOpen = true
    if (manualPaused || isSnoozed) {
      manualPaused = false
      snoozeUntilMs = 0
      sendWorkerConfig()
    }
    sendWorkerCommand({ cmd: "set_preview", enabled: true })
    refreshGlow()
  }

  function closeCalibration() {
    calibrationAutoCloseTimer.stop()
    pendingBaseline = null          // closing discards an unreviewed capture
    pendingBaselineWarnings = []
    _autoCloseAfterPersist = false
    if (calibrationRunning) {
      sendWorkerCommand({ cmd: "cancel_calibration" })
    }
    _calibrationRequested = false
    calibrationRunning = false
    calibrationOpen = false
    previewFrameUrl = ""
    sendWorkerCommand({ cmd: "set_preview", enabled: false })
    // Re-apply the real soft pause, which was masked while calibration was open.
    sendWorkerConfig()
    refreshGlow()
  }

  // ---- calibration commit / quality review

  function commitBaseline(savedMode, baseline) {
    var nextBases = {}
    for (var k in baselines) nextBases[k] = baselines[k]
    nextBases[savedMode] = baseline
    // The replaced baseline is kept as a saved setup, to be recognised later.
    setupHistory = Model.pushSetupHistory(setupHistory, savedMode, baselines[savedMode], baseline, Date.now())
    baselines = nextBases
    saveBaselines()
    _state.mode = savedMode
    _state.postureStage = "good"
    _state.badDurationSec = 0
    calibrationNoticeError = false
    var modeLabel = savedMode === "standing" ? strings.t("mode.standing") : strings.t("mode.seated")
    calibrationNotice = strings.t("calibrate.saved").arg(modeLabel)
    // Wake overlay success is reported only once the write succeeds.
    _wakeSuccessPending = wakeOverlay.opened ? calibrationNotice : ""
    // Auto-close only once the baseline is actually on disk (baselineWriter).
    _autoCloseAfterPersist = calibrationOpen
    sendWorkerConfig()
    syncSnapshot()
  }

  // Switches to a saved setup's baseline (the user is back at that desk or
  // screen position); the current baseline becomes a saved setup.
  function applySavedSetup(modeName, id) {
    var r = Model.takeSetup(setupHistory, baselines, modeName, id, Date.now())
    if (!r) return
    var nextBases = {}
    for (var k in baselines) nextBases[k] = baselines[k]
    nextBases[modeName] = r.baseline
    setupHistory = r.history
    baselines = nextBases
    saveBaselines()
    _state.mode = modeName
    _state.postureStage = "good"
    _state.badDurationSec = 0
    sendWorkerConfig()
    syncSnapshot()
    // A recalibration prompt already on screen is answered by the switch.
    if (wakeOverlay.opened && wakeOverlay.stage === "prompt") wakeOverlay.dismiss()
    // An informational notice: never replace a running reminder's countdown.
    if (!overlaySuppressed && !breakPill.opened) {
      var modeLabel = modeName === "standing" ? strings.t("mode.standing") : strings.t("mode.seated")
      breakPill.show("setup", strings.t("pill.setup.title"), strings.t("pill.setup.body").arg(modeLabel), 6)
    }
  }

  function forgetSavedSetups() {
    setupHistory = Model.emptySetupHistory()
    saveBaselines()
    sendWorkerConfig()
  }

  function baselineWarningText(w) {
    var code = String(w && w.code || "")
    var v = Number(w && w.value)
    // Distances follow the chosen unit, like the live screen-distance meter.
    if (code === "tooCloseCm" && settings.distanceUnit === "ft") {
      code = "tooCloseIn"
      v = Math.round(v / 2.54)
    }
    var key = "baseline.warn." + code
    var txt = strings.t(key)
    if (txt === key || txt === "") return ""
    return txt.indexOf("%1") >= 0 ? txt.arg(Commons.I18n.formatNumber(isFinite(v) ? v : 0)) : txt
  }

  // A capture that looks like bad posture is held for review instead of being
  // committed: the user chooses Retake or Keep anyway.
  function holdBaselineForReview(savedMode, baseline, warnings) {
    var texts = []
    for (var i = 0; i < warnings.length; i++) {
      var t = baselineWarningText(warnings[i])
      if (t !== "") texts.push(t)
    }
    // Unknown warning codes still require confirmation (never auto-commit).
    if (texts.length === 0) {
      var generic = strings.t("baseline.warn.generic")
      texts.push(generic && generic !== "baseline.warn.generic" ? generic : "Posture looked off during capture")
    }
    // Revert the worker to the committed baselines while the user decides.
    sendWorkerConfig()
    if (!calibrationOpen) {
      // Headless (wake) capture: never commit a questionable baseline silently.
      var msg = texts[0] + " — " + strings.t("baseline.review.openCalibrate")
      if (wakeOverlay.opened) wakeOverlay.showResult(false, msg)
      return
    }
    pendingBaseline = { mode: savedMode, baseline: baseline }
    pendingBaselineWarnings = texts
    calibrationNotice = ""
    calibrationNoticeError = false
  }

  function keepPendingBaseline() {
    if (!pendingBaseline) return
    var p = pendingBaseline
    pendingBaseline = null
    pendingBaselineWarnings = []
    commitBaseline(p.mode, p.baseline)
  }

  function retakePendingBaseline() {
    pendingBaseline = null
    pendingBaselineWarnings = []
    calibrationNotice = ""
    calibrationNoticeError = false
    _framingGoodSinceMs = 0
    _autoCalAttempts = 0
    startAutoCooldown(1500)   // time to sit up before the next automatic capture
  }

  // Refuse to start a capture that cannot run, instead of waiting forever.
  function calibrationBlockedReason() {
    if (workerGaveUp || !workerProcess.running) return "Detector is not running — press Retry first"
    if (!workerReady) return "Detector is starting — try again in a moment"
    if (!captureAllowed) return "Camera is paused (screen locked or context unavailable)"
    return ""
  }

  // A rejection means no new capture started. One already running keeps its
  // state and its progress card (clearing calibrationRunning here would let
  // a second capture start over it).
  function rejectCalibration(reason) {
    if (calibrationRunning) return
    calibrationNoticeError = true
    calibrationNotice = reason
    if (wakeOverlay.opened) wakeOverlay.showResult(false, reason)
  }

  function startCalibrationCapture(modeName) {
    pendingBaseline = null
    pendingBaselineWarnings = []
    var blocked = calibrationBlockedReason()
    if (blocked !== "") { rejectCalibration(blocked); return }
    var m = modeName === "standing" ? "standing" : "seated"
    calibrationMode = m
    calibrationRunning = true
    calibrationRemainingSec = 3.0
    calibrationSamples = 0
    calibrationNotice = ""
    calibrationNoticeError = false
    _calibrationRequested = true
    _calibrationId++
    sendWorkerCommand({ cmd: "start_calibration", mode: m, durationSec: 3.0, preview: true, captureId: _calibrationId })
  }

  // Headless capture has no preview override, so a pause that quick
  // calibration won't lift (disabled, idle, ...) would leave it waiting
  // forever. Checked before touching manual pause / snooze.
  function quickCalibrateBlockedReason() {
    var blocked = calibrationBlockedReason()
    if (blocked !== "") return blocked
    // A headless capture would replace the guided session's preview capture.
    if (calibrationOpen) return "Finish or cancel the open calibration first"
    if (!settings.enabled || depsMissing || isUserIdle) return "Monitoring is paused — resume it first"
    return ""
  }

  // Returns "" when a capture was started, otherwise the rejection reason.
  function quickCalibrate(modeName) {
    var blocked = quickCalibrateBlockedReason()
    if (blocked !== "") { rejectCalibration(blocked); return blocked }
    var m = modeName === "standing" ? "standing" : "seated"
    if (manualPaused || isSnoozed) {
      manualPaused = false
      snoozeUntilMs = 0
      sendWorkerConfig()
    }
    calibrationMode = m
    calibrationRunning = true
    calibrationRemainingSec = 2.0
    calibrationSamples = 0
    calibrationNotice = ""
    calibrationNoticeError = false
    _calibrationRequested = true
    _calibrationId++
    sendWorkerCommand({ cmd: "start_calibration", mode: m, durationSec: 2.0, preview: false, captureId: _calibrationId })
    return ""
  }

  function maybeAutoStartCalibration(now) {
    var gap = _lastAutoFrameMs > 0 ? now - _lastAutoFrameMs : 0
    _lastAutoFrameMs = now
    if (gap > calibrationAutoMaxGapMs) _framingGoodSinceMs = 0
    // Don't re-arm while the last capture is still being written to disk.
    if (!calibrationAutoReady) {
      _framingGoodSinceMs = 0
      return
    }
    if (!framingOk) {
      _framingGoodSinceMs = 0
      return
    }
    if (_framingGoodSinceMs === 0) {
      _framingGoodSinceMs = now
      return
    }
    if (now - _framingGoodSinceMs >= calibrationAutoHoldMs) {
      _framingGoodSinceMs = 0
      _autoCalAttempts++
      startCalibrationCapture(calibrationMode)
    }
  }

  function maybeShowWakePrompt() {
    // A queued drift prompt expires once the shift hasn't been seen for a
    // while (user left, camera paused, setup back in place).
    var nowMs = Date.now()
    if (_shiftPromptPending && nowMs - _lastShiftedFrameMs >= driftPromptExpiryMs) _shiftPromptPending = false
    if (_tiltPromptPending && nowMs - _lastTiltedFrameMs >= driftPromptExpiryMs) _tiltPromptPending = false
    if (pendingDriftPrompt && !_shiftPromptPending && !_tiltPromptPending) pendingDriftPrompt = false
    if (!pendingWakePrompt && !pendingDriftPrompt) return
    if (!settings.recalibrateOnWake) {
      pendingWakePrompt = false
      pendingDriftPrompt = false
      _tiltPromptPending = false
      _shiftPromptPending = false
      return
    }
    if (!hasActiveBaseline || shouldPauseCamera || overlaySuppressed || calibrationOpen || wakeOverlay.opened) return
    if (!userPresent || _lastFrameLookingAway || postureStage === "elsewhere" || postureStage === "outOfFrame" || workerStatus !== "running") return
    // A drift/tilt prompt waits while a saved setup is being recognised.
    if (_savedSetupMatching && !pendingWakePrompt) return
    var why = pendingWakePrompt ? "wake" : "drift"
    // A drift prompt needs one of its reasons to still be visible right now.
    var shiftNow = _shiftPromptPending && _latestFrameShifted && nowMs - _lastShiftedFrameMs <= 2000
    var tiltNow = _tiltPromptPending && _latestFrameTilted && nowMs - _lastTiltedFrameMs <= 2000
    if (why === "drift" && !shiftNow && !tiltNow) return
    pendingWakePrompt = false
    pendingDriftPrompt = false
    _tiltPromptPending = false
    _shiftPromptPending = false
    if (why === "drift") Model.markDriftPromptShown(_state, Date.now())
    wakeOverlay.showPrompt(why)
  }

  function retryWorker() {
    depsMissing = false
    workerGaveUp = false
    workerFailureCount = 0
    workerStatus = "starting"
    workerDetail = ""
    workerStableTimer.stop()
    restartWorkerTimer.stop()
    restartWorkerTimer.interval = 500
    if (workerProcess.running) {
      // The replacement is scheduled from handleWorkerExit once this exit lands.
      _workerStopRequested = true
      workerProcess.running = false
    } else {
      restartWorkerTimer.restart()
    }
    syncSnapshot()
  }

  function handleWorkerExit(exitCode) {
    workerReady = false
    framingOk = false
    workerStableTimer.stop()
    cameraBlocked = false
    distanceCm = 0
    cameraTiltDeg = null
    // Any in-flight capture died with the worker (crash or requested restart).
    _calibrationRequested = false
    if (calibrationRunning) {
      calibrationRunning = false
      calibrationNoticeError = true
      calibrationNotice = "Detector stopped during calibration — please try again"
      if (wakeOverlay.opened) wakeOverlay.showResult(false, calibrationNotice)
    }
    if (_workerStopRequested) {
      _workerStopRequested = false
      restartWorkerTimer.interval = 500
      restartWorkerTimer.restart()
      return
    }
    if (depsMissing) return
    var reason = _workerLastError !== "" ? _workerLastError : "Worker exited (" + exitCode + ")"
    _workerLastError = ""
    workerFailureCount++
    workerStatus = "error"
    _state.badDurationSec = 0
    _state.postureStage = "good"
    if (workerFailureCount >= workerMaxFailures) {
      workerGaveUp = true
      restartWorkerTimer.stop()
      workerDetail = Model.sanitizeText(reason + " — stopped after " + workerFailureCount + " failures", 140)
    } else {
      var delay = Math.min(workerBackoffMaxMs, workerBackoffBaseMs * Math.pow(2, workerFailureCount - 1))
      workerDetail = Model.sanitizeText(reason + " — retrying in " + Math.round(delay / 1000) + "s", 140)
      restartWorkerTimer.interval = delay
      restartWorkerTimer.restart()
    }
    syncSnapshot()
  }

  // ------------------------------------------------------- context probe

  // True from starting a lock probe until its result has been applied. A run
  // that never reports an exit (e.g. the process failed to start) stays in
  // flight and is failed closed by the deadline or by the next start.
  property bool _contextProbeInFlight: false

  function startContextProbe() {
    if (contextProbe.running) return
    if (_contextProbeInFlight) {
      // Previous run ended without a result: fail closed before retrying.
      _contextProbeInFlight = false
      markContextProbeFailed()
    }
    _contextProbeInFlight = true
    _contextProbeGotResult = false
    _pendingLock = null
    _lockProbePoisoned = false
    // Each attempt gets its own deadline, armed before starting. Restarting it
    // can't postpone a revocation: an unfinished previous run was failed
    // closed above.
    contextProbeDeadline.restart()
    contextProbe.running = true
    if (!overlayProbe.running) overlayProbe.running = true
  }

  // Capture grants expire a fixed time after the last verified unlock.
  readonly property int captureLeaseMs: 15000
  function captureUntilMs() {
    if (!captureAllowed || lastContextOkMs > Date.now()) return 0
    return lastContextOkMs + captureLeaseMs
  }

  // Fail closed and actively revoke: the worker drops any lease it holds
  // (captureAllowed=false), even if contextHealthy was already false.
  function markContextProbeFailed() {
    contextHealthy = false
    sendWorkerConfig()
  }

  // Lock probe output only. Exactly one well-formed LOCK line per run;
  // anything else (FAIL, a second LOCK line, garbage) poisons the run so it
  // fails closed at exit.
  property bool _lockProbePoisoned: false
  function handleLockLine(rawLine) {
    // Any other record, including a blank one, poisons the run.
    var parts = String(rawLine || "").trim().split(/\s+/)
    // Strict format: "LOCK 0|1 <epoch ms>" and nothing else on stdout.
    var wellFormed = parts.length === 3 && parts[0] === "LOCK"
      && (parts[1] === "0" || parts[1] === "1") && /^[0-9]{10,16}$/.test(parts[2])
    if (_pendingLock === null && !_lockProbePoisoned && wellFormed) {
      var observedMs = Number(parts[2])
      _pendingLock = { locked: parts[1] === "1", observedMs: observedMs }
      // A valid, fresh "locked" result is applied at once (revoking is always
      // safe). A malformed or stale one only fails the run closed below and
      // at exit, so it can't mark the user away on a bad reading.
      var ageMs = Date.now() - observedMs
      if (_pendingLock.locked) {
        if (ageMs >= -1000 && ageMs <= contextMaxResultAgeMs) {
          isLocked = true
        } else {
          // Stale "locked": revoke now, but as unknown rather than away.
          _pendingLock = null
          _lockProbePoisoned = true
          markContextProbeFailed()
        }
      }
    } else {
      _pendingLock = null
      _lockProbePoisoned = true
      markContextProbeFailed()
    }
  }

  // Overlay probe output only: never touches camera authorization.
  function handleOverlayLine(rawLine) {
    var parts = String(rawLine || "").trim().split(/\s+/)
    if (parts[0] === "CTX" && parts.length >= 3) {
      isFullscreen = parts[1] === "1"
      isRecording = parts[2] === "1"
    }
  }

  // Called once the lock probe has exited. Capture is granted/renewed only when
  // it succeeded (exit 0 with a well-formed lock line) and the observation is
  // still fresh; anything else fails closed and revokes.
  function finishContextProbe(exitCode) {
    _contextProbeInFlight = false
    contextProbeDeadline.stop()
    var lock = _lockProbePoisoned ? null : _pendingLock
    _pendingLock = null
    _lockProbePoisoned = false
    // Anchor freshness to when the probe observed the lock state, not when
    // the probe finished; a result delayed by a stall/suspend is rejected.
    var ageMs = lock ? Date.now() - lock.observedMs : Infinity
    var ok = exitCode === 0 && lock !== null
      && ageMs >= -1000 && ageMs <= contextMaxResultAgeMs
    _contextProbeGotResult = ok
    if (!ok) {
      markContextProbeFailed()
      return
    }
    // Timestamp first: the captureAllowed change below re-sends the config,
    // whose lease is computed from lastContextOkMs.
    lastContextOkMs = lock.observedMs
    isLocked = lock.locked
    contextHealthy = true
    // Renew the worker's capture lease only on a verified-unlocked probe,
    // anchored at this probe's observation time rather than at delivery.
    if (captureAllowed) sendWorkerCommand({ cmd: "renew_capture", captureUntilMs: captureUntilMs() })
  }

  function checkContextStaleness(now) {
    // A future-dated observation (wall clock stepped backward) is stale too.
    var age = now - lastContextOkMs
    if (contextHealthy && (age > contextStaleMs || age < 0)) markContextProbeFailed()
  }

  function requestCameraList() {
    sendWorkerCommand({ cmd: "list_cameras" })
  }

  function playSound(cue) {
    if (!settings.soundCues) return
    var file = cue === "done"
      ? "/usr/share/sounds/freedesktop/stereo/complete.oga"
      : "/usr/share/sounds/freedesktop/stereo/audio-volume-change.oga"
    var vol = cue === "done" ? "0.38" : "0.28"
    Quickshell.execDetached(["pw-play", "--volume", vol, file])
  }

  function triggerPill(ev) {
    if (overlaySuppressed) return
    if (ev.kind === "sitBreak") {
      playSound("start")
      breakPill.show(
        "sitBreak",
        strings.t("pill.sitBreak.title"),
        strings.t("pill.sitBreak.body")
          .arg(Commons.I18n.formatNumber(ev.seatedMin || settings.sittingLimitMinutes))
          .arg(Commons.I18n.formatNumber(ev.breakMin || settings.breakDurationMinutes)),
        ev.durationSec || 8
      )
    } else if (ev.kind === "eye") {
      playSound("start")
      var eyeBody = settings.distanceUnit === "ft"
        ? strings.t("pill.eye.bodyImperial")
        : strings.t("pill.eye.bodyMetric")
      breakPill.show("eye", strings.t("pill.eye.title"), eyeBody, ev.durationSec || 20)
    } else if (ev.kind === "stretch") {
      Model.startStretch(_state, ev.durationSec || 30, Date.now())
      playSound("start")
      breakPill.show("stretch", strings.t("pill.stretch.title"), strings.t("pill.stretch.body"), ev.durationSec || 30)
      syncSnapshot()
    } else if (ev.kind === "hydration") {
      playSound("start")
      breakPill.show("hydration", strings.t("pill.hydration.title"), strings.t("pill.hydration.body"), ev.durationSec || 6)
    }
  }

  // ------------------------------------------------------- worker process

  function sendWorkerCommand(obj) {
    if (!workerProcess.running) return
    try {
      workerProcess.write(JSON.stringify(obj) + "\n")
    } catch (e) {}
  }

  function sendWorkerConfig() {
    sendWorkerCommand({
      cmd: "configure",
      cameraDevice: settings.cameraDevice,
      cameraFovDeg: settings.cameraFovDeg,
      sensitivity: settings.sensitivity,
      mode: _state.mode,
      autoStandDetect: settings.autoStandDetect,
      baselines: baselines,
      setups: Model.setupsForWorker(setupHistory),
      paused: shouldPauseCamera && !calibrationOpen,
      captureAllowed: captureAllowed,
      captureUntilMs: captureUntilMs()
    })
  }

  function handleWorkerLine(rawLine) {
    var line = String(rawLine || "").trim()
    if (!line || line.charAt(0) !== "{") return
    var msg
    try {
      msg = JSON.parse(line)
    } catch (e) {
      return
    }

    var type = String(msg.type || "")
    if (type === "missing_deps") {
      depsMissing = true
      missingPackages = Array.isArray(msg.missing) ? msg.missing : ["python-onnxruntime-cpu", "python-opencv"]
      workerStatus = "error"
      syncSnapshot()
      return
    }

    if (type === "ready") {
      depsMissing = false
      workerReady = true
      _workerLastError = ""
      workerStableTimer.restart()
      if (Array.isArray(msg.cameras)) availableCameras = msg.cameras
      sendWorkerConfig()
      if (calibrationOpen) sendWorkerCommand({ cmd: "set_preview", enabled: true })
      return
    }

    if (type === "cameras") {
      if (Array.isArray(msg.cameras)) availableCameras = msg.cameras
      return
    }

    if (type === "status") {
      workerStatus = String(msg.status || "running")
      cameraBlocked = false
      if (workerStatus !== "running") {
        // No frames will replace the last readings: don't show them as live.
        framingOk = false
        distanceCm = 0
        cameraTiltDeg = null
        liveMeters = ({})
      }
      workerDetail = Model.sanitizeText(msg.detail || "", 120)
      if (workerStatus === "error" && workerDetail !== "") _workerLastError = workerDetail
      else if (workerStatus === "running") _workerLastError = ""
      if (msg.device) activeDevice = String(msg.device)
      if (workerStatus === "camera_busy" || workerStatus === "error" || workerStatus === "paused") {
        _state.badDurationSec = 0
        _state.postureStage = "good"
      }
      syncSnapshot()
      return
    }

    if (type === "calibration_started") {
      if (!isCurrentCapture(msg.captureId)) return
      calibrationRunning = true
      calibrationMode = String(msg.mode || calibrationMode)
      return
    }

    if (type === "calibration_saved") {
      if (!isCurrentCapture(msg.captureId)) return
      _calibrationRequested = false
      calibrationRunning = false
      var savedMode = String(msg.mode || "seated")
      if (msg.baseline && typeof msg.baseline === "object") {
        var warnings = Array.isArray(msg.warnings) ? msg.warnings : []
        if (warnings.length > 0) {
          holdBaselineForReview(savedMode, msg.baseline, warnings)
          return
        }
        commitBaseline(savedMode, msg.baseline)
      }
      return
    }

    if (type === "calibration_failed") {
      if (!isCurrentCapture(msg.captureId)) return
      _calibrationRequested = false
      calibrationRunning = false
      calibrationNoticeError = true
      calibrationNotice = Model.sanitizeText(msg.reason || "Calibration failed", 140)
      _framingGoodSinceMs = 0
      startAutoCooldown(3000)   // brief cooldown before auto-retry
      if (wakeOverlay.opened) wakeOverlay.showResult(false, calibrationNotice)
      return
    }

    if (type === "frame") {
      var now = Date.now()
      workerStatus = "running"
      // Freshness: sentAt (when the worker emitted it) detects frames queued
      // behind a shell stall; ts (acquisition time) bounds how old the image
      // is for the hands-free hold. Slow inference alone doesn't drop frames.
      var captureMs = Number(msg.ts) * 1000
      var sentMs = Number(msg.sentAt) * 1000
      if (!isFinite(sentMs) || sentMs <= 0) sentMs = captureMs
      var frameFresh = isFinite(sentMs) && sentMs > 0 && Math.abs(now - sentMs) <= 1000
      if (!frameFresh) {
        // Stale (queued behind a stall): drop it entirely so an old
        // observation can't drive meters, previews or alerts.
        framingOk = false
        _framingGoodSinceMs = 0
        return
      }
      _workerLastError = ""          // a good frame means any earlier error recovered
      var wasBlocked = cameraBlocked
      cameraBlocked = msg.cameraBlocked === true
      if (cameraBlocked) {
        // Nothing to evaluate: no posture, presence, drift or meters.
        framingOk = false
        previewFrameUrl = ""
        _framingGoodSinceMs = 0
        _lastFrameLookingAway = false
        _latestFrameShifted = false
        _latestFrameTilted = false
        liveMeters = ({})
        distanceCm = 0
        cameraTiltDeg = null
        _lastFrameMs = now
        // Only on entry: later reports mustn't erase idle/lock away time
        // the ergonomics tick keeps measuring meanwhile.
        if (!wasBlocked) Model.markCameraBlocked(_state)
        framingStaleTimer.restart()
        syncSnapshot()
        return
      }
      var tiltDeg = Number(msg.cameraTiltDeg)
      cameraTiltDeg = msg.cameraTiltDeg !== undefined && isFinite(tiltDeg) ? tiltDeg : null
      var d = Number(msg.distanceCm)
      distanceCm = isFinite(d) && d > 0 && !msg.lookingAway ? d : 0
      liveStaleTimer.restart()
      framingOk = !!msg.framingOk
      // Facing elsewhere or shoulders out of view: seen, but no verdict.
      _lastFrameLookingAway = msg.lookingAway === true || msg.outOfFrame === true
      // Queued prompt reasons whose evidence went stale (e.g. across a suspend)
      // expire before this frame can refresh their timestamps.
      if (_shiftPromptPending && now - _lastShiftedFrameMs >= driftPromptExpiryMs) _shiftPromptPending = false
      if (_tiltPromptPending && now - _lastTiltedFrameMs >= driftPromptExpiryMs) _tiltPromptPending = false
      if (pendingDriftPrompt && !_shiftPromptPending && !_tiltPromptPending) pendingDriftPrompt = false
      _latestFrameShifted = msg.setupShifted === true
      // A saved setup is being recognised: recalibration prompts wait (see
      // maybeShowWakePrompt) until it's applied or falls through.
      // Bounded: candidates that keep alternating can't hold prompts off forever.
      if (!msg.setupMatch) _savedMatchSinceMs = 0
      else if (!_savedMatchSinceMs) _savedMatchSinceMs = now
      _savedSetupMatching = !!msg.setupMatch && !shouldPauseCamera && !calibrationOpen &&
        now - _savedMatchSinceMs < 2 * 15000
      // A large lid tilt is tracked separately: a queued prompt is re-checked
      // against the evidence that queued it.
      _latestFrameTilted = msg.cameraTilted === true
      if (_latestFrameTilted) _lastTiltedFrameMs = now
      // A confirmed level lid (not just a missing measurement) drops a queued
      // tilt prompt; a later tilt has to earn its own hold.
      if (msg.cameraTilted === false && _tiltPromptPending) {
        _tiltPromptPending = false
        pendingDriftPrompt = _shiftPromptPending
      }
      if (_latestFrameShifted) _lastShiftedFrameMs = now
      // No evaluation while facing elsewhere: don't keep showing old readings.
      if (_lastFrameLookingAway) liveMeters = ({})
      framingStaleTimer.restart()
      if (msg.preview && calibrationOpen) {
        previewFrameUrl = String(msg.preview)
      }
      // The frame that finishes a capture still carries "calibrating" and can
      // arrive after calibration_saved; only a live countdown means running.
      if (msg.calibrating && isCurrentCapture(msg.calibrating.captureId) && Number(msg.calibrating.remainingSec) > 0) {
        calibrationRunning = true
        calibrationRemainingSec = Number(msg.calibrating.remainingSec) || 0
        calibrationSamples = Number(msg.calibrating.samples) || 0
      }

      // The hold only counts images that are themselves recent.
      if (isFinite(captureMs) && now - captureMs <= 2000) maybeAutoStartCalibration(captureMs)
      else _framingGoodSinceMs = 0

      if (msg.eval && msg.eval.meters) {
        liveMeters = msg.eval.meters
      }

      var dt = _lastFrameMs > 0 ? Math.min(3.0, Math.max(0.08, (now - _lastFrameMs) / 1000.0)) : 0.65
      _lastFrameMs = now

      if (!shouldPauseCamera && !calibrationOpen) {
        var events = Model.applyFrame(_state, msg, settings, dt, now)
        for (var i = 0; i < events.length; i++) {
          if (events[i].type === "pill") triggerPill(events[i])
          else if (events[i].type === "mode_switched") {
            Model.resetSetupDrift(_state)
            sendWorkerConfig()
          }
        }
        if (Model.trackCameraTilt(_state, msg, now)) {
          pendingDriftPrompt = true
          _tiltPromptPending = true
        }
        if (Model.trackSetupDrift(_state, msg, now)) {
          pendingDriftPrompt = true
          _shiftPromptPending = true
        } else if (_shiftPromptPending && Model.setupBackInPlace(_state, now)) {
          // Moved back before the prompt could be shown: nothing to recalibrate.
          _shiftPromptPending = false
          pendingDriftPrompt = _tiltPromptPending
        }
        // Back at a saved setup: use its baseline instead of asking.
        // Not during a capture (e.g. a hands-free quick calibration): it is
        // assessed against the baseline that was active when it started.
        if (calibrationRunning) Model.resetSetupMatch(_state)
        else {
          var savedMatch = Model.trackSetupMatch(_state, msg, now)
          if (savedMatch) applySavedSetup(savedMatch.mode, savedMatch.id)
        }
      }
      syncSnapshot()
    }
  }

  // A new baseline fits the current setup: restart drift tracking from it.
  onBaselinesChanged: {
    Model.resetSetupDrift(_state)
    pendingDriftPrompt = false
    _tiltPromptPending = false
    _shiftPromptPending = false
  }
  // Drift evidence and a queued drift prompt belong to the active baseline;
  // any mode change (manual, automatic or after a capture) starts over.
  onPostureModeChanged: {
    Model.resetSetupDrift(_state)
    pendingDriftPrompt = false
    _tiltPromptPending = false
    _shiftPromptPending = false
  }

  onCaptureAllowedChanged: sendWorkerConfig()

  // Each mode gets its own full framing hold before an automatic capture.
  // Switching mode (e.g. after a save, to do the other one) also cancels a
  // pending auto-close so the new mode's hold can complete.
  onCalibrationModeChanged: {
    _framingGoodSinceMs = 0
    _autoCalAttempts = 0   // fresh auto-capture budget for the new mode
    _autoCloseAfterPersist = false   // a save still being written must not close the new mode
    pendingBaseline = null           // switching mode discards an unreviewed capture
    pendingBaselineWarnings = []
    if (calibrationAutoCloseTimer.running) {
      calibrationAutoCloseTimer.stop()
      startAutoCooldown(1000)
    }
  }

  onShouldPauseCameraChanged: {
    sendWorkerConfig()
    refreshGlow()
  }

  onOverlaySuppressedChanged: {
    refreshGlow()
    // A reminder must not stay on top of a presentation, a recording or a pause.
    if (overlaySuppressed) {
      breakPill.dismiss()
      // An unanswered recalibrate prompt goes too (a capture in progress
      // keeps its card so its result is still shown).
      if (wakeOverlay.opened && wakeOverlay.stage === "prompt") wakeOverlay.dismiss()
    }
  }

  Process {
    id: workerProcess
    command: ["python3", "-u", root.workerScript, "--model", root.modelPath]
    stdinEnabled: true
    running: false

    stdout: SplitParser {
      onRead: function(line) { root.handleWorkerLine(line) }
    }

    onExited: function(exitCode) { root.handleWorkerExit(exitCode) }
  }

  // framingOk reflects only a recent frame: it clears when frames stop
  // (camera busy, pause, lock, worker exit), so the UI never shows a stale
  // "hold upright" instruction.
  Timer {
    id: framingStaleTimer
    interval: 1000
    repeat: false
    onTriggered: root.framingOk = false
  }

  // Frames stopped without a status change (stall): the last distance
  // reading is no longer live. (A shutter diagnosis stays until a fresh
  // frame or a status change replaces it, holding the ergonomics clock.)
  Timer {
    id: liveStaleTimer
    interval: 3000
    repeat: false
    onTriggered: {
      root.distanceCm = 0
      root.cameraTiltDeg = null
      root.liveMeters = ({})
    }
  }

  function startAutoCooldown(ms) {
    autoCalCooldownTimer.interval = ms
    autoCalCooldownTimer.restart()
  }

  Timer {
    id: autoCalCooldownTimer
    repeat: false
  }

  Timer {
    id: calibrationAutoCloseTimer
    interval: 1600
    repeat: false
    onTriggered: if (root.calibrationOpen && !root.calibrationRunning) root.closeCalibration()
  }

  Timer {
    id: restartWorkerTimer
    interval: root.workerBackoffBaseMs
    repeat: false
    onTriggered: {
      if (!root.depsMissing && !root.workerGaveUp && !workerProcess.running) {
        workerProcess.running = true
      }
    }
  }

  // Failure counter only resets after the worker has stayed up (post-"ready")
  // for a sustained period, or on explicit user retry.
  Timer {
    id: workerStableTimer
    interval: root.workerStableMs
    repeat: false
    onTriggered: root.workerFailureCount = 0
  }

  // ------------------------------------------------------- ergonomic 1Hz tick

  Timer {
    id: ergoTimer
    interval: 1000
    repeat: true
    running: true
    onTriggered: {
      var now = Date.now()
      // The 1 Hz timer doesn't run while the machine sleeps, so a long gap
      // between ticks means we just woke from suspend.
      if (root._lastErgoTickMs > 0 && now - root._lastErgoTickMs >= 60000) {
        root.pendingWakePrompt = true
      }
      root._lastErgoTickMs = now
      root.checkContextStaleness(now)
      // Auto-clear expired snooze
      if (root.snoozeUntilMs > 0 && now >= root.snoozeUntilMs) {
        root.snoozeUntilMs = 0
        root.sendWorkerConfig()
      }
      // A closed shutter holds the sitting streak: presence is unknown.
      var active = !root.shouldPauseCamera && root.workerStatus === "running" && !root.cameraBlocked
       
      var userAway = root.isLocked || root.isUserIdle
      var events = Model.tickErgonomics(root._state, root.settings, active, now, userAway)
      for (var i = 0; i < events.length; i++) {
        if (events[i].type === "pill") root.triggerPill(events[i])
        else if (events[i].type === "break_completed") {
          root.saveStats()
        }
      }
      root.syncSnapshot()
      root.maybeShowWakePrompt()
    }
  }

  // Persist stats atomically once every 60 seconds
  Timer {
    id: statsSaveTimer
    interval: 60000
    repeat: true
    running: true
    onTriggered: root.saveStats()
  }

  // ------------------------------------------------------- context sensors

  IdleMonitor {
    id: idleMonitor
    enabled: root.settings.enabled && root.settings.idlePauseSeconds > 0
    timeout: Math.max(30, root.settings.idlePauseSeconds)
    respectInhibitors: false
    onIsIdleChanged: {
      root.isUserIdle = isIdle
    }
  }

  // Poll lock state, fullscreen window, and screen recording / sharing every 3s
  Timer {
    id: contextPollTimer
    interval: 3000
    repeat: true
    running: true
    triggeredOnStart: true
    onTriggered: root.startContextProbe()
  }

  // Hard total deadline for one probe run; on expiry kill it and fail closed.
  Timer {
    id: contextProbeDeadline
    interval: root.contextProbeDeadlineMs
    repeat: false
    onTriggered: {
      // No successful result within the deadline, whether the probe is hung,
      // failed to start, or exited without a signal: revoke and fail closed.
      if (root._contextProbeInFlight || contextProbe.running) {
        root._contextProbeInFlight = false
        root._pendingLock = null
        root.markContextProbeFailed()
      }
      if (contextProbe.running) contextProbe.running = false
    }
  }

  Connections {
    target: Hyprland
    function onRawEvent(event) {
      var name = event ? String(event.name || "") : ""
      if (name === "fullscreen" || name === "activewindow" || name === "workspace" || name === "focusedmon") {
        root.startContextProbe()
      }
    }
  }

  // Lock probe: the only check that can grant or renew camera capture. It
  // has its own command and outer timeout, so slow optional checks can never
  // delay it past the freshness limit. The reply must be exactly "true" or
  // "false"; observedAtMs is taken *before* the query so any delay counts
  // toward age. A locked/FAIL result revokes at once; capture is granted or
  // renewed only after the probe exits 0 with a fresh "LOCK 0|1 <ms>" line.
  Process {
    id: contextProbe
    running: false
    command: [
      "timeout", "-k", "1", "4", "bash", "-lc",
      "obs=$(date +%s%3N); " +
      "lk=$(timeout -k 1 2 omarchy-shell lock isLocked 2>/dev/null) || lk=''; " +
      "if [[ $lk == true ]]; then echo \"LOCK 1 $obs\"; elif [[ $lk == false ]]; then echo \"LOCK 0 $obs\"; else echo 'LOCK FAIL'; exit 1; fi"
    ]
    stdout: SplitParser {
      onRead: function(line) { root.handleLockLine(line) }
    }
    onExited: function(exitCode) {
      contextProbeDeadline.stop()
      root.finishContextProbe(exitCode)
    }
  }

  // Overlay probe: fullscreen / screen recording only drive overlay
  // suppression and never affect camera gating. Every command has its own
  // timeout and the whole run an outer one; failures just read as "no".
  Process {
    id: overlayProbe
    running: false
    command: [
      "timeout", "-k", "1", "8", "bash", "-lc",
      "t() { timeout -k 1 2 \"$@\"; }; " +
      "fs=0; rec=0; " +
      "if command -v hyprctl >/dev/null 2>&1; then " +
      "  aw=$(t hyprctl activewindow -j 2>/dev/null) || aw=''; " +
      "  [[ -n $aw ]] && fs=$(printf '%s' \"$aw\" | t jq -r 'if (.fullscreen // 0) == 2 then 1 else 0 end' 2>/dev/null); " +
      "  [[ $fs == 1 ]] || fs=0; " +
      "fi; " +
      "if t pgrep -x 'gpu-screen-recorder|wf-recorder|wl-screenrec' >/dev/null 2>&1; then rec=1; fi; " +
      "if [[ $rec -eq 0 ]] && command -v pw-dump >/dev/null 2>&1; then " +
      "  pw=$(t pw-dump 2>/dev/null) || pw=''; " +
      "  if [[ -n $pw ]] && printf '%s' \"$pw\" | t jq -e 'any(.[]; .type == \"PipeWire:Interface:Node\" and (.info.props[\"media.class\"]? // \"\") == \"Stream/Input/Video\" and (.info.props[\"node.name\"]? // \"\" | test(\"xdg-desktop-portal|obs|screen|cast\"; \"i\")) and (.info.state? // \"\") == \"running\")' >/dev/null 2>&1; then rec=1; fi; " +
      "fi; " +
      "printf 'CTX %s %s\\n' \"$fs\" \"$rec\""
    ]
    stdout: SplitParser {
      onRead: function(line) { root.handleOverlayLine(line) }
    }
  }

  // ------------------------------------------------------- local persistence

  Process {
    id: stateLoader
    running: false
    command: [
      "bash", "-lc",
      // Owner-only: dir 0700, files 0600; also repairs permissions of existing state.
      "umask 077; mkdir -p -m 700 \"$1\" && chmod 700 \"$1\"; " +
      // Only the plugin's own files (and their leftover temp files) are repaired.
      "find \"$1\" -maxdepth 1 -type f \\( -name baselines.json -o -name stats.json -o -name 'baselines.json.tmp.*' -o -name 'stats.json.tmp.*' \\) ! -perm 600 -exec chmod 600 {} + 2>/dev/null; " +
      "b='{}'; [[ -f \"$2\" ]] && b=$(cat \"$2\"); " +
      "s='{\"days\":{}}'; [[ -f \"$3\" ]] && s=$(cat \"$3\"); " +
      "printf 'B:%s\\nS:%s\\n' \"$(printf '%s' \"$b\" | tr -d '\\n')\" \"$(printf '%s' \"$s\" | tr -d '\\n')\"",
      "--", root.stateDir, root.baselinesPath, root.statsPath
    ]
    stdout: SplitParser {
      onRead: function(line) {
        var str = String(line || "")
        if (str.indexOf("B:") === 0) {
          try {
            var parsedB = JSON.parse(str.slice(2))
            if (parsedB && typeof parsedB === "object") {
              root.setupHistory = Model.validSetupHistory(parsedB.setupHistory)
              root.baselines = Model.validBaselines(parsedB)
              root._baselinesLoaded = true   // read (or absent: "{}"), not failed
            }
          } catch (e) {}
        } else if (str.indexOf("S:") === 0) {
          try {
            var parsedS = JSON.parse(str.slice(2))
            if (parsedS && parsedS.days) root._state.stats = Model.pruneStats(parsedS, Date.now())
          } catch (e) {}
        }
      }
    }
    onExited: {
      root.syncSnapshot()
      if (!workerProcess.running) workerProcess.running = true
    }
  }

  // Atomic owner-only write: umask 077 + mktemp (0600) + explicit chmod, then rename.
  readonly property string atomicWriteScript:
    "umask 077; mkdir -p -m 700 \"$1\" && chmod 700 \"$1\" && " +
    "tmp=$(mktemp \"$2.tmp.XXXXXX\") && " +
    "{ printf '%s\\n' \"$3\" > \"$tmp\" && chmod 600 \"$tmp\" && mv -fT \"$tmp\" \"$2\"; } || { rm -f \"$tmp\"; exit 1; }"

  Process {
    id: baselineWriter
    running: false
    onExited: function(exitCode) {
      if (root._baselineSavePending) {
        // A newer save is queued; persist that one before deciding anything.
        root._baselineSavePending = false
        root.saveBaselines()
        return
      }
      var wanted = root._autoCloseAfterPersist
      root._autoCloseAfterPersist = false
      var wakeMsg = root._wakeSuccessPending
      root._wakeSuccessPending = ""
      if (exitCode !== 0) {
        // Disarm hands-free capture: retaking would just hit the same disk error
        // and replace a good in-memory capture. The user can Retry/Cancel.
        root._autoCalAttempts = root.calibrationAutoMaxAttempts
        root.calibrationNoticeError = true
        root.calibrationNotice = "Baseline captured but could not be saved to disk (exit " + exitCode + ")"
        if (wakeOverlay.opened) wakeOverlay.showResult(false, root.calibrationNotice)
        return
      }
      root._baselinesLoaded = true   // the file now holds what's in memory
      if (wakeMsg !== "" && wakeOverlay.opened) wakeOverlay.showResult(true, wakeMsg)
      if (wanted && root.calibrationOpen && !root.calibrationRunning) calibrationAutoCloseTimer.restart()
    }
  }

  Process {
    id: statsWriter
    running: false
  }

  function saveBaselines() {
    var data = {}
    for (var k in baselines) data[k] = baselines[k]
    data.setupHistory = setupHistory
    var json = JSON.stringify(data)
    baselineWriter.command = [
      "bash", "-lc",
      root.atomicWriteScript,
      "--", stateDir, baselinesPath, json
    ]
    if (baselineWriter.running) {
      _baselineSavePending = true   // re-run with the latest baselines on exit
      return
    }
    baselineWriter.running = true
  }

  function saveStats() {
    var pruned = Model.pruneStats(_state.stats, Date.now())
    _state.stats = pruned
    var json = JSON.stringify(pruned)
    statsWriter.command = [
      "bash", "-lc",
      root.atomicWriteScript,
      "--", stateDir, statsPath, json
    ]
    if (!statsWriter.running) statsWriter.running = true
  }

  // ------------------------------------------------------- overlays

  property string testGlowOverride: ""

  Timer {
    id: testGlowTimer
    interval: 4000
    repeat: false
    onTriggered: {
      root.testGlowOverride = ""
      root.refreshGlow()
    }
  }

  EdgeGlowOverlay {
    id: edgeGlow
    glowMode: root.testGlowOverride !== "" ? root.testGlowOverride : root.glowMode
    targetOpacity: root.testGlowOverride !== "" ? root.settings.edgeOpacity : root.glowOpacity
    thickness: root.settings.edgeThickness
    pulsing: root.testGlowOverride === "red" ? true : root.glowPulsing
  }

  BreakPill {
    id: breakPill
    onFinished: function(pillKind) {
      if (pillKind === "eye" || pillKind === "stretch") {
        root.playSound("done")
      }
    }
  }

  WakeRecalibrateOverlay {
    id: wakeOverlay
    service: root
  }

  // ------------------------------------------------------- CLI / Hyprland IPC

  ShellIpc {
    target: "better.posture"

    function toggle(): string {
      root.togglePaused()
      return root.manualPaused ? "paused" : "running"
    }

    function pause(): string {
      root.setPaused(true)
      return "paused"
    }

    function resume(): string {
      root.setPaused(false)
      return "running"
    }

    function snooze(minutes: string): string {
      var m = Number(minutes)
      if (minutes === "tomorrow") {
        root.snoozeUntilTomorrow()
        return "snoozed:tomorrow"
      }
      root.snoozeMinutes(m > 0 ? m : 15)
      return "snoozed:" + (m > 0 ? m : 15) + "m"
    }

    function mode(name: string): string {
      root.setMode(name)
      return root.postureMode
    }

    function calibrate(modeName: string): string {
      var m = modeName === "standing" ? "standing" : "seated"
      if (root.calibrationRunning) return "rejected:A calibration is already in progress"
      root.openCalibration(m)
      root.calibrationRequested(root.calibrationMode)
      return "calibrating:" + root.calibrationMode   // a pending review keeps its own mode
    }

    function markBreak(): string {
      root.markBreakTaken()
      return "ok"
    }

    function testGlow(modeName: string): string {
      var m = (modeName === "red" || modeName === "break_cyan" || modeName === "stretch_green") ? modeName : "amber"
      root.testGlowOverride = m
      testGlowTimer.restart()
      return "testing:" + m
    }

    function stretch(): string {
      root.triggerPill({ type: "pill", kind: "stretch", durationSec: 30 })
      return "stretching:30s"
    }

    function quickCalibrate(modeName: string): string {
      var m = modeName === "standing" ? "standing" : root.postureMode
      var blocked = root.quickCalibrateBlockedReason()
      if (blocked !== "") return "rejected:" + blocked
      wakeOverlay.showPrompt()
      wakeOverlay.startQuickCapture(m)
      return "quickCalibrating:" + m
    }

    function testWakePrompt(): string {
      if (root.calibrationRunning) return "rejected:a calibration is in progress"
      wakeOverlay.showPrompt()
      return "ok"
    }

    function retry(): string {
      root.retryWorker()
      return "retrying"
    }

    function testEye(): string {
      root.triggerPill({ type: "pill", kind: "eye", durationSec: 20 })
      return "ok"
    }

    function forgetSetups(): string {
      // Before the stored file is read, saving would overwrite the calibrations.
      if (!root._baselinesLoaded) return "not ready, try again"
      root.forgetSavedSetups()
      return "cleared (saving to disk in the background)"
    }

    function status(): string {
      return JSON.stringify({
        status: root.effectiveStatus,
        stage: root.postureStage,
        primaryIssue: root.primaryIssue,
        issues: root.activeIssues,
        mode: root.postureMode,
        present: root.userPresent,
        sittingStreakSec: root.sittingStreakSec,
        standingStreakSec: root.standingStreakSec,
        sitBreakOverdue: root.sitBreakOverdue,
        calibrated: {
          seated: root.hasSeatedBaseline,
          standing: root.hasStandingBaseline
        },
        savedSetups: Model.setupHistoryCount(root.setupHistory),
        suppressed: root.overlaySuppressed,
        panelConnected: Bus.listenerCount() > 0,
        context: {
          workerStatus: root.workerStatus,
          workerDetail: root.workerDetail,
          cameraBlocked: root.cameraBlocked,
          distanceCm: root.distanceCm,
          cameraTiltDeg: root.cameraTiltDeg,
          device: root.activeDevice,
          locked: root.isLocked,
          idle: root.isUserIdle,
          fullscreen: root.isFullscreen,
          recording: root.isRecording
        },
        today: root.todayStats()
      })
    }
  }

  Component.onCompleted: {
    Bus.register(root)
    stateLoader.running = true
  }

  Component.onDestruction: {
    if (Bus.service() === root) Bus.register(null)
    saveStats()
    if (workerProcess.running) {
      sendWorkerCommand({ cmd: "quit" })
      workerProcess.running = false
    }
  }
}
