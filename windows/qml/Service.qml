import QtQuick
import "../../PostureModel.js" as Model

// Windows port of the Omarchy plugin's Service.qml. The posture, ergonomics,
// calibration and capture-gating logic is kept identical; Quickshell services
// are replaced by Python host objects set as context properties:
//   host    - persistence, settings, catalogs, sounds, commands (tray + CLI)
//   worker  - the posture worker process (same NDJSON protocol)
//   context - lock / idle / fullscreen / recording sensors (Win32)
Item {
  id: root
  visible: false

  Translations {
    id: strings
  }

  readonly property string stateDir: host.stateDir()

  // Settings (loaded from settings.json via host + runtime edits)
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
  // A lock probe without a result by this deadline revokes capture.
  property int contextProbeDeadlineMs: 6000
  readonly property int contextStaleMs: 12000
  readonly property int contextMaxResultAgeMs: 3000
  property bool contextHealthy: false
  property double lastContextOkMs: 0
  property bool _contextProbeGotResult: false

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
  property bool _baselinePersistPending: false   // a save whose result is not yet handled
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
    && !_autoCloseAfterPersist && !_baselinePersistPending && !pendingBaseline
    && !calibrationAutoCloseTimer.running && !autoCalCooldownTimer.running
  // Recalibrate prompt: on boot, after waking from sleep, or when the camera
  // setup has visibly moved (not on a plain unlock).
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
  readonly property int frameStaleMs: 15000
  // Ticks every second (ergoTimer) so frame freshness can expire in bindings.
  property double _clockMs: Date.now()
  // A posture observation from the current capture, no older than frameStaleMs.
  readonly property bool hasFreshObservation: _lastFrameMs > 0 && _clockMs >= _lastFrameMs
    && _clockMs - _lastFrameMs < frameStaleMs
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
    || _settingsRecoveryPending   // survives snoozes; only an explicit resume clears it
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
    if (manualPaused || _settingsRecoveryPending || !settings.enabled) return "paused"
    if (isSnoozed) return "snoozed"
    if (isLocked) return "locked"
    if (isUserIdle) return "idle"
    if (!contextHealthy) return "contextUnknown"
    // No observation yet (startup / restart): don't report a posture.
    if (workerStatus === "starting") return "starting"
    // Worker paused (e.g. lease expired) and no fresh frame since: same.
    if (workerStatus === "paused") return "starting"
    if (workerStatus === "camera_busy") return "cameraBusy"
    if (workerStatus === "error") return "error"
    // A shutter report is only current while frames keep arriving.
    if (cameraBlocked && hasFreshObservation) return "cameraBlocked"
    if (!hasActiveBaseline) return "uncalibrated"
    // Camera open but no current observation (just resumed, or frames stalled).
    if (!hasFreshObservation) return "starting"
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
    // While settings recovery is pending the unreadable file stays untouched
    // (so monitoring stays paused across restarts); the change is kept in
    // memory and written when the user resumes (recoverSettings).
    if (!_settingsRecoveryPending && !host.saveSettings(JSON.stringify(settings)))
      host.notify(false, "Settings could not be saved — this change lasts until better.posture restarts")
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

  // Set when settings.json was unreadable at startup; an explicit resume is
  // the user's go-ahead, and rewrites the file with the current settings.
  property bool _settingsRecoveryPending: false
  property string _settingsRecoveryError: ""
  function confirmSettingsRecovery() {
    _settingsRecoveryError = ""
    if (!_settingsRecoveryPending) return true
    var r = null
    try {
      r = JSON.parse(host.recoverSettings(JSON.stringify(settings)))
    } catch (e) {
      r = null
    }
    if (!r || !r.ok) {
      _settingsRecoveryError = r && r.message ? r.message : "Settings could not be recovered — monitoring stays paused"
      host.notify(false, _settingsRecoveryError)
      return false
    }
    if (r.settings) syncSettings(r.settings)   // the file is readable again: it wins
    _settingsRecoveryPending = false
    return true
  }

  // An explicit pause or snooze also ends a guided calibration: its live
  // preview keeps the camera on regardless of the pause.
  function endCalibrationForPause() {
    if (calibrationOpen) closeCalibration()
  }

  function setPaused(paused) {
    if (paused) endCalibrationForPause()
    manualPaused = !!paused
    if (!manualPaused) confirmSettingsRecovery()
    if (!manualPaused) snoozeUntilMs = 0
    if (manualPaused) {
      _state.postureStage = "good"
      _state.badDurationSec = 0
    }
    sendWorkerConfig()
    syncSnapshot()
  }

  function togglePaused() {
    if (manualPaused || isSnoozed || _settingsRecoveryPending) {
      manualPaused = false
      snoozeUntilMs = 0
      confirmSettingsRecovery()
    } else {
      endCalibrationForPause()
      _settingsRecoveryError = ""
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
    confirmSettingsRecovery()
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
    var saved = saveStats()
    syncSnapshot()
    return saved
  }

  // Returns "" when calibration opened, otherwise why not (the caller tells
  // the user: a tray/CLI command replies, the dashboard notifies). Opening lifts a
  // manual pause (the preview needs the camera), so it must not bypass the
  // settings-recovery pause.
  function openCalibration(modeName) {
    // Switching modes now would file the running capture under the new one.
    if (calibrationRunning) return "A calibration is already in progress"
    if (_settingsRecoveryPending) return "Settings could not be read — resume monitoring from the tray first"
    // Already open with a capture awaiting review: keep it for Keep / Retake.
    if (calibrationOpen && pendingBaseline) return ""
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
    return ""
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
    // Auto-close only once the baseline is actually on disk (handleBaselinesPersisted).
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
    var ok = saveBaselines()
    sendWorkerConfig()
    return ok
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
    return txt.indexOf("%1") >= 0 ? txt.arg(strings.formatNumber(isFinite(v) ? v : 0)) : txt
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
      // Windows: no review screen yet; point at the tray's quick capture.
      var msg = texts[0] + " — hold your usual upright posture and choose “Calibrate…” in the tray to retake"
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
    if (calibrationRunning) return "A calibration is already in progress"
    if (_workerStopRequested) return "Detector is restarting — try again in a moment"
    if (workerGaveUp || !worker.running) return "Detector is not running — press Retry first"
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
    if (_settingsRecoveryPending) return "Settings could not be read — resume monitoring from the tray first"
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
    if (worker.running) {
      // The replacement is scheduled from handleWorkerExit once this exit lands.
      _workerStopRequested = true
      worker.stop()
    } else {
      restartWorkerTimer.restart()
    }
    syncSnapshot()
  }

  function handleWorkerExit(exitCode) {
    workerReady = false
    framingOk = false
    _lastFrameMs = 0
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

  // The Win32 probe runs on a background thread; its result lines use the
  // same format the Linux shell probe prints. The lock result (lockReady) is
  // the only thing that can grant or renew capture, and it is applied (and
  // any revocation sent to the worker) before the reminder-only checks run
  // (contextReady). A missing, malformed or late lock result fails closed.

  // True from starting a lock probe until its result has been applied. A run
  // that never reports (a hung Win32 query) is failed closed by the deadline
  // or by the next start.
  property bool _contextProbeInFlight: false
  property int _contextProbeId: 0    // id of the run in flight; results are matched to it

  function startContextProbe() {
    // A lock result still pending is left to its own deadline, so a slow but
    // valid answer is not cut off by the next poll.
    if (_contextProbeInFlight) return
    // Runs off the UI thread. While the previous run is still busy (a slow
    // reminder-only scan, or a lock query already failed by its deadline),
    // this poll is skipped: the last verified result keeps expiring on its
    // own (staleness check and capture lease), so nothing is granted.
    var id = Number(context.request(!!settings.suppressRecording))
    if (!(id > 0)) return
    _contextProbeId = id
    _contextProbeInFlight = true
    contextProbeDeadline.restart()
  }

  // Lock probe output only: exactly one strictly formatted
  // "LOCK 0|1 <epoch ms>" line from the probe in flight. Anything else
  // (FAIL, garbage) fails closed; a late answer from a run the deadline
  // already failed (any other id) is ignored and never grants.
  function handleLockProbe(id, rawLine) {
    if (!_contextProbeInFlight || Number(id) !== _contextProbeId) return
    _contextProbeInFlight = false
    contextProbeDeadline.stop()
    var parts = String(rawLine || "").trim().split(/\s+/)
    var wellFormed = parts.length === 3 && parts[0] === "LOCK"
      && (parts[1] === "0" || parts[1] === "1") && /^[0-9]{10,16}$/.test(parts[2])
    // Anchor freshness to when the probe observed the lock state, not when
    // we read the line; a result delayed by a stall/suspend is rejected.
    var observedMs = wellFormed ? Number(parts[2]) : NaN
    var ageMs = Date.now() - observedMs
    _contextProbeGotResult = wellFormed && ageMs >= -1000 && ageMs <= contextMaxResultAgeMs
    if (!_contextProbeGotResult) {
      markContextProbeFailed()
      return
    }
    // Timestamp first: the captureAllowed change below re-sends the config,
    // whose lease is computed from lastContextOkMs.
    lastContextOkMs = observedMs
    isLocked = parts[1] === "1"
    contextHealthy = true
    // Renew the worker's capture lease only on a verified-unlocked probe,
    // anchored at this probe's time rather than at delivery.
    if (captureAllowed) sendWorkerCommand({ cmd: "renew_capture", captureUntilMs: captureUntilMs() })
  }

  // Overlay probe output only: never touches camera authorization.
  function handleOverlayLine(rawLine) {
    var parts = String(rawLine || "").trim().split(/\s+/)
    if (parts[0] === "CTX" && parts.length >= 3) {
      isFullscreen = parts[1] === "1"
      isRecording = parts[2] === "1"
    }
  }

  Connections {
    target: context
    function onLockReady(id, line) { root.handleLockProbe(id, line) }
    function onContextReady(line) { root.handleOverlayLine(line) }
  }

  Timer {
    id: contextProbeDeadline
    interval: root.contextProbeDeadlineMs
    repeat: false
    onTriggered: {
      // No result within the deadline (hung Win32 query): revoke now
      // rather than waiting for the lease to run out.
      if (root._contextProbeInFlight) {
        root._contextProbeInFlight = false
        root.markContextProbeFailed()
      }
    }
  }

  function updateIdle() {
    var limit = Number(settings.idlePauseSeconds)
    if (!settings.enabled || !(limit > 0)) {
      isUserIdle = false
      return
    }
    var idle = Number(context.idleSeconds())   // -1 when unknown
    // An unknown reading never ends an idle pause; only a successful
    // reading that shows fresh input does.
    if (!isFinite(idle) || idle < 0) return
    isUserIdle = idle >= Math.max(30, limit)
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
    host.playSound(cue === "done" ? "done" : "start", cue === "done" ? 0.38 : 0.28)
  }

  function triggerPill(ev) {
    if (overlaySuppressed) return
    if (ev.kind === "sitBreak") {
      playSound("start")
      breakPill.show(
        "sitBreak",
        strings.t("pill.sitBreak.title"),
        strings.t("pill.sitBreak.body")
          .arg(strings.formatNumber(ev.seatedMin || settings.sittingLimitMinutes))
          .arg(strings.formatNumber(ev.breakMin || settings.breakDurationMinutes)),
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
    if (!worker.running) return
    try {
      worker.write(JSON.stringify(obj) + "\n")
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
      // A (re)opened or stopped capture: earlier frames no longer describe the user.
      _lastFrameMs = 0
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
      workerStatus = "running"        // only an accepted (fresh) frame restores monitoring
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
        // Blocked time isn't credited to the first visible frame afterwards.
        _lastFrameMs = now
        _clockMs = now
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
      _clockMs = now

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

  Connections {
    target: worker
    function onLineRead(line) { root.handleWorkerLine(line) }
    function onExited(exitCode) { root.handleWorkerExit(exitCode) }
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
      if (!root.depsMissing && !root.workerGaveUp && !worker.running) {
        worker.start()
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
      root._clockMs = now
      root.updateIdle()
      root.checkContextStaleness(now)
      // Auto-clear expired snooze
      if (root.snoozeUntilMs > 0 && now >= root.snoozeUntilMs) {
        root.snoozeUntilMs = 0
        root.sendWorkerConfig()
      }
      // Monitoring only counts while observations are current: a stalled
      // worker must not keep crediting the last frame.
      // A closed shutter holds the sitting streak: presence is unknown.
      var active = !root.shouldPauseCamera && root.workerStatus === "running" && root.hasFreshObservation
        && !root.cameraBlocked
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

  // Poll lock state, fullscreen window, and screen recording every 2s
  Timer {
    id: contextPollTimer
    interval: 2000
    repeat: true
    running: true
    triggeredOnStart: true
    onTriggered: root.startContextProbe()
  }

  // ------------------------------------------------------- local persistence

  function loadPersistedState() {
    var data = ({})
    try {
      data = JSON.parse(host.loadState())
    } catch (e) {
      data = ({})
    }
    if (data && data.baselines && typeof data.baselines === "object") {
      setupHistory = Model.validSetupHistory(data.baselines.setupHistory)
      baselines = Model.validBaselines(data.baselines)
    }
    if (data && data.stats && data.stats.days) _state.stats = Model.pruneStats(data.stats, Date.now())
    syncSnapshot()
  }

  // Writes are synchronous (atomic temp + rename in host), but the result is
  // handled on the next event-loop turn, as the Linux async writer's exit
  // was: commitBaseline() arms auto-close / wake success after saving.
  function saveBaselines() {
    var data = {}
    for (var k in baselines) data[k] = baselines[k]
    data.setupHistory = setupHistory
    var ok = host.writeState("baselines", JSON.stringify(data))
    _baselinePersistPending = true
    Qt.callLater(root.handleBaselinesPersisted, ok)
    return ok
  }

  function handleBaselinesPersisted(ok) {
    _baselinePersistPending = false
    var wanted = _autoCloseAfterPersist
    _autoCloseAfterPersist = false
    var wakeMsg = _wakeSuccessPending
    _wakeSuccessPending = ""
    if (!ok) {
      // Disarm hands-free capture: retaking would just hit the same disk error
      // and replace a good in-memory capture. The user can Retry/Cancel.
      _autoCalAttempts = calibrationAutoMaxAttempts
      calibrationNoticeError = true
      calibrationNotice = "Baseline captured but could not be saved to disk"
      if (wakeOverlay.opened) wakeOverlay.showResult(false, calibrationNotice)
      return
    }
    pendingWakePrompt = false   // just calibrated: no need to prompt for it
    if (wakeMsg !== "" && wakeOverlay.opened) wakeOverlay.showResult(true, wakeMsg)
    if (wanted && calibrationOpen && !calibrationRunning) calibrationAutoCloseTimer.restart()
  }

  // True while the last stats write failed; the user is told once per
  // failure streak, not on every periodic save.
  property bool _statsSaveFailing: false
  function saveStats() {
    var pruned = Model.pruneStats(_state.stats, Date.now())
    _state.stats = pruned
    var ok = !!host.writeState("stats", JSON.stringify(pruned))
    if (!ok && !_statsSaveFailing) host.notify(false, "Posture stats could not be saved — check free disk space and permissions")
    _statsSaveFailing = !ok
    return ok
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
      // Re-check suppression: pause/lock/presentation may have started
      // since the reminder began.
      if ((pillKind === "eye" || pillKind === "stretch") && !root.overlaySuppressed) {
        root.playSound("done")
      }
    }
  }

  WakeRecalibrateOverlay {
    id: wakeOverlay
    service: root
  }

  Dashboard {
    id: dashboard
    svc: root
  }

  // Dashboard popup (tray icon click, "show", "calibrate").
  function openPanel() { dashboard.openPanel() }
  function togglePanel() { dashboard.togglePanel() }

  // ------------------------------------------------------- tray / CLI commands

  // Commands from the tray menu and the CLI (better-posture <command> [arg]).
  function handleCommand(cmd, arg) {
    var a = String(arg || "")
    switch (String(cmd)) {
    // Pause/resume reply with the effective status: clearing a manual pause
    // does not override other gates (disabled, locked, idle, ...).
    case "toggle":
      togglePaused()
      return _settingsRecoveryError !== "" ? "error: " + _settingsRecoveryError : effectiveStatus
    case "pause":
      setPaused(true)
      return effectiveStatus
    case "resume":
      setPaused(false)
      return _settingsRecoveryError !== "" ? "error: " + _settingsRecoveryError : effectiveStatus
    case "snooze":
      if (a === "tomorrow") {
        snoozeUntilTomorrow()
        return "snoozed:tomorrow"
      }
      var mins = a === "" ? 15 : Number(a)
      if (!(isFinite(mins) && mins >= 1 && mins <= 7 * 24 * 60))
        return "error: snooze takes 1-10080 minutes or 'tomorrow'"
      snoozeMinutes(mins)
      return "snoozed:" + mins + "m"
    case "mode":
      if (a !== "seated" && a !== "standing") return "error: mode must be 'seated' or 'standing'"
      setMode(a)
      return postureMode
    case "forgetSetups":
      return forgetSavedSetups() ? "ok" : "error: saved setups could not be cleared on disk"
    case "markBreak":
      return markBreakTaken() ? "ok" : "error: break recorded but stats could not be saved"
    case "show":
      openPanel()
      return "shown"
    case "calibrate":
      if (a !== "" && a !== "seated" && a !== "standing") return "error: mode must be 'seated' or 'standing'"
      var calMode = a === "" ? postureMode : a
      var calBlocked = openCalibration(calMode)
      if (calBlocked !== "") return "rejected:" + calBlocked
      openPanel()
      return "calibrating:" + calibrationMode   // a pending review keeps its own mode
    case "testGlow":
      var glow = (a === "red" || a === "break_cyan" || a === "stretch_green") ? a : "amber"
      testGlowOverride = glow
      testGlowTimer.restart()
      return "testing:" + glow
    case "testEye":
      triggerPill({ type: "pill", kind: "eye", durationSec: 20 })
      return overlaySuppressed ? "rejected:reminders are paused right now" : "ok"
    case "testWakePrompt":
      if (calibrationRunning) return "rejected:a calibration is in progress"
      wakeOverlay.showPrompt("wake")
      return "ok"
    case "stretch":
      if (overlaySuppressed) return "rejected:reminders are paused right now"
      triggerPill({ type: "pill", kind: "stretch", durationSec: 30 })
      return "stretching:30s"
    case "quickCalibrate":
      if (a !== "" && a !== "seated" && a !== "standing") return "error: mode must be 'seated' or 'standing'"
      var quickMode = a === "" ? postureMode : a
      var blocked = quickCalibrateBlockedReason()
      if (blocked !== "") return "rejected:" + blocked
      wakeOverlay.startQuickCapture(quickMode)
      return "quickCalibrating:" + quickMode
    case "retry":
      retryWorker()
      return "retrying"
    case "status":
      return statusJson()
    }
    return "error: unknown command"
  }

  Connections {
    target: host
    function onCommand(requestId, cmd, arg) {
      var result = ""
      try {
        result = String(root.handleCommand(cmd, arg))
      } catch (e) {
        result = "error: " + e
      }
      host.reply(requestId, result)
    }
  }

  // Outcome of the latest headless calibration, for CLI-only use (status).
  property var lastCalibration: null
  function noteCalibrationResult(state, mode, message) {
    lastCalibration = { state: String(state), mode: String(mode || ""),
                        message: String(message || ""), atMs: Date.now() }
  }

  readonly property string missingPackagesText: depsMissing ? missingPackages.join(", ") : ""

  function statusJson() {
    return JSON.stringify({
      status: effectiveStatus,
      stage: postureStage,
      primaryIssue: primaryIssue,
      issues: activeIssues,
      mode: postureMode,
      present: userPresent,
      sittingStreakSec: sittingStreakSec,
      standingStreakSec: standingStreakSec,
      sitBreakOverdue: sitBreakOverdue,
      calibrated: {
        seated: hasSeatedBaseline,
        standing: hasStandingBaseline
      },
      suppressed: overlaySuppressed,
      context: {
        workerStatus: workerStatus,
        workerDetail: workerDetail,
        cameraBlocked: cameraBlocked,
        distanceCm: distanceCm,
        cameraTiltDeg: cameraTiltDeg,
        missingPackages: depsMissing ? missingPackages : [],
        lastCalibration: lastCalibration,
        device: activeDevice,
        locked: isLocked,
        idle: isUserIdle,
        fullscreen: isFullscreen,
        recording: isRecording
      },
      today: todayStats()
    })
  }

  // Tray label for the current status.
  readonly property string statusLabel: strings.t("state." + effectiveStatus,
    effectiveStatus === "starting" ? "Starting detector…" : effectiveStatus)

  Component.onCompleted: {
    var loaded = ({})
    try {
      loaded = JSON.parse(host.loadSettings())
    } catch (e) {
      loaded = ({ status: "error" })
    }
    syncSettings(loaded && loaded.settings ? loaded.settings : ({}))
    if (!loaded || (loaded.status !== "ok" && loaded.status !== "missing")) {
      // The unreadable file may have disabled monitoring: fail closed, on
      // every launch, until the user explicitly resumes.
      manualPaused = true
      _settingsRecoveryPending = true
      host.notify(false, "Settings could not be read — monitoring is paused. Resume from the tray when ready.")
    }
    updateIdle()   // before the first camera grant, not only on the 1 Hz tick
    loadPersistedState()
    if (!worker.running) worker.start()
  }

  // Called by the app on quit (before the worker is stopped).
  function shutdown() {
    saveStats()
    if (worker.running) sendWorkerCommand({ cmd: "quit" })
  }
}
