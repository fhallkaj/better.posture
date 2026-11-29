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
  property string workerDetail: ""
  property string activeDevice: ""
  property var availableCameras: []
  property var baselines: ({})

  // Manual / context pause controls
  property bool manualPaused: false
  property double snoozeUntilMs: 0
  property bool isLocked: false
  property bool isUserIdle: false
  property bool isFullscreen: false
  property bool isRecording: false

  // Calibration & live preview bridge
  property bool calibrationOpen: false
  property bool calibrationRunning: false
  property string calibrationMode: "seated"
  property real calibrationRemainingSec: 0
  property int calibrationSamples: 0
  property bool framingOk: false
  property string previewFrameUrl: ""
  property string calibrationNotice: ""
  property bool calibrationNoticeError: false
  property bool pendingWakePrompt: true
  property double lockedSinceMs: 0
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

  readonly property bool overlaySuppressed: shouldPauseCamera
    || workerStatus === "camera_busy"
    || workerStatus === "error"
    || calibrationOpen
    || (settings.suppressFullscreen && isFullscreen)
    || (settings.suppressRecording && isRecording)

  // Effective user-facing status key
  readonly property string effectiveStatus: {
    if (depsMissing) return "missingDeps"
    if (manualPaused || !settings.enabled) return "paused"
    if (isSnoozed) return "snoozed"
    if (isLocked) return "locked"
    if (isUserIdle) return "idle"
    if (workerStatus === "camera_busy") return "cameraBusy"
    if (workerStatus === "error") return "error"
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

  function setPaused(paused) {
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
      manualPaused = true
    }
    sendWorkerConfig()
    syncSnapshot()
  }

  function snoozeMinutes(minutes) {
    var mins = Math.max(1, Number(minutes) || 15)
    manualPaused = false
    snoozeUntilMs = Date.now() + mins * 60 * 1000
    _state.postureStage = "good"
    _state.badDurationSec = 0
    sendWorkerConfig()
    syncSnapshot()
  }

  function snoozeUntilTomorrow() {
    var d = new Date()
    d.setHours(24, 0, 0, 0)
    manualPaused = false
    snoozeUntilMs = d.getTime()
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
    calibrationMode = modeName === "standing" ? "standing" : "seated"
    calibrationNotice = ""
    calibrationNoticeError = false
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
    if (calibrationRunning) {
      sendWorkerCommand({ cmd: "cancel_calibration" })
    }
    calibrationRunning = false
    calibrationOpen = false
    previewFrameUrl = ""
    sendWorkerCommand({ cmd: "set_preview", enabled: false })
    refreshGlow()
  }

  function startCalibrationCapture(modeName) {
    var m = modeName === "standing" ? "standing" : "seated"
    calibrationMode = m
    calibrationRunning = true
    calibrationRemainingSec = 3.0
    calibrationSamples = 0
    calibrationNotice = ""
    calibrationNoticeError = false
    sendWorkerCommand({ cmd: "start_calibration", mode: m, durationSec: 3.0, preview: true })
  }

  function quickCalibrate(modeName) {
    var m = modeName === "standing" ? "standing" : "seated"
    calibrationMode = m
    calibrationRunning = true
    calibrationRemainingSec = 2.0
    calibrationSamples = 0
    calibrationNotice = ""
    calibrationNoticeError = false
    if (manualPaused || isSnoozed) {
      manualPaused = false
      snoozeUntilMs = 0
      sendWorkerConfig()
    }
    sendWorkerCommand({ cmd: "start_calibration", mode: m, durationSec: 2.0, preview: false })
  }

  function maybeShowWakePrompt() {
    if (!pendingWakePrompt) return
    if (!settings.recalibrateOnWake) {
      pendingWakePrompt = false
      return
    }
    if (!hasActiveBaseline || shouldPauseCamera || overlaySuppressed || calibrationOpen || wakeOverlay.opened) return
    if (!userPresent || workerStatus !== "running") return
    pendingWakePrompt = false
    wakeOverlay.showPrompt()
  }

  function retryWorker() {
    depsMissing = false
    workerStatus = "starting"
    workerDetail = ""
    if (workerProcess.running) workerProcess.running = false
    restartWorkerTimer.restart()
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
      sensitivity: settings.sensitivity,
      mode: _state.mode,
      autoStandDetect: settings.autoStandDetect,
      baselines: baselines,
      paused: shouldPauseCamera && !calibrationOpen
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
      workerDetail = Model.sanitizeText(msg.detail || "", 120)
      if (msg.device) activeDevice = String(msg.device)
      if (workerStatus === "camera_busy" || workerStatus === "error" || workerStatus === "paused") {
        _state.badDurationSec = 0
        _state.postureStage = "good"
      }
      syncSnapshot()
      return
    }

    if (type === "calibration_started") {
      calibrationRunning = true
      calibrationMode = String(msg.mode || calibrationMode)
      return
    }

    if (type === "calibration_saved") {
      calibrationRunning = false
      var savedMode = String(msg.mode || "seated")
      if (msg.baseline && typeof msg.baseline === "object") {
        var nextBases = {}
        for (var k in baselines) nextBases[k] = baselines[k]
        nextBases[savedMode] = msg.baseline
        baselines = nextBases
        saveBaselines()
        _state.mode = savedMode
        _state.postureStage = "good"
        _state.badDurationSec = 0
        calibrationNoticeError = false
        var modeLabel = savedMode === "standing" ? strings.t("mode.standing") : strings.t("mode.seated")
        calibrationNotice = strings.t("calibrate.saved").arg(modeLabel)
        if (wakeOverlay.opened) wakeOverlay.showResult(true, calibrationNotice)
        sendWorkerConfig()
        syncSnapshot()
      }
      return
    }

    if (type === "calibration_failed") {
      calibrationRunning = false
      calibrationNoticeError = true
      calibrationNotice = Model.sanitizeText(msg.reason || "Calibration failed", 140)
      if (wakeOverlay.opened) wakeOverlay.showResult(false, calibrationNotice)
      return
    }

    if (type === "frame") {
      workerStatus = "running"
      framingOk = !!msg.framingOk
      if (msg.preview && calibrationOpen) {
        previewFrameUrl = String(msg.preview)
      }
      if (msg.calibrating) {
        calibrationRunning = true
        calibrationRemainingSec = Number(msg.calibrating.remainingSec) || 0
        calibrationSamples = Number(msg.calibrating.samples) || 0
      }

      if (msg.eval && msg.eval.meters) {
        liveMeters = msg.eval.meters
      }

      var now = Date.now()
      var dt = _lastFrameMs > 0 ? Math.min(3.0, Math.max(0.08, (now - _lastFrameMs) / 1000.0)) : 0.65
      _lastFrameMs = now

      if (!shouldPauseCamera && !calibrationOpen) {
        var events = Model.applyFrame(_state, msg, settings, dt, now)
        for (var i = 0; i < events.length; i++) {
          if (events[i].type === "pill") triggerPill(events[i])
          else if (events[i].type === "mode_switched") sendWorkerConfig()
        }
      }
      syncSnapshot()
    }
  }

  onIsLockedChanged: {
    if (isLocked) {
      lockedSinceMs = Date.now()
    } else if (lockedSinceMs > 0) {
      // Prompt for quick recalibration if locked for >= 5 minutes (likely moved desk/lid)
      if ((Date.now() - lockedSinceMs) >= 5 * 60 * 1000) {
        pendingWakePrompt = true
      }
      lockedSinceMs = 0
    }
  }

  onShouldPauseCameraChanged: {
    sendWorkerConfig()
    refreshGlow()
  }

  onOverlaySuppressedChanged: refreshGlow()

  Process {
    id: workerProcess
    command: ["python3", "-u", root.workerScript, "--model", root.modelPath]
    stdinEnabled: true
    running: false

    stdout: SplitParser {
      onRead: function(line) { root.handleWorkerLine(line) }
    }

    onExited: function(exitCode) {
      if (!root.depsMissing) {
        root.workerStatus = "error"
        root.workerDetail = "Worker exited (" + exitCode + ")"
        restartWorkerTimer.restart()
      }
    }
  }

  Timer {
    id: restartWorkerTimer
    interval: 4000
    repeat: false
    onTriggered: {
      if (!root.depsMissing && !workerProcess.running) {
        workerProcess.running = true
      }
    }
  }

  // ------------------------------------------------------- ergonomic 1Hz tick

  Timer {
    id: ergoTimer
    interval: 1000
    repeat: true
    running: true
    onTriggered: {
      var now = Date.now()
      // Auto-clear expired snooze
      if (root.snoozeUntilMs > 0 && now >= root.snoozeUntilMs) {
        root.snoozeUntilMs = 0
        root.sendWorkerConfig()
      }
      var active = !root.shouldPauseCamera && root.workerStatus === "running"
      var userAway = root.isLocked || root.isUserIdle
      var events = Model.tickErgonomics(root._state, root.settings, active, now, userAway)
      for (var i = 0; i < events.length; i++) {
        if (events[i].type === "pill") root.triggerPill(events[i])
        else if (events[i].type === "break_completed") {
          root.saveStats()
          if (events[i].source === "suspend") root.pendingWakePrompt = true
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
    onTriggered: {
      if (!contextProbe.running) contextProbe.running = true
    }
  }

  Connections {
    target: Hyprland
    function onRawEvent(event) {
      var name = event ? String(event.name || "") : ""
      if (name === "fullscreen" || name === "activewindow" || name === "workspace" || name === "focusedmon") {
        if (!contextProbe.running) contextProbe.running = true
      }
    }
  }

  Process {
    id: contextProbe
    running: false
    command: [
      "bash", "-lc",
      "locked=0; " +
      "if [[ $(omarchy-shell lock isLocked 2>/dev/null || echo false) == \"true\" ]]; then locked=1; fi; " +
      "fs=0; " +
      "if command -v hyprctl >/dev/null 2>&1; then " +
      "  fs=$(hyprctl activewindow -j 2>/dev/null | jq -r 'if (.fullscreen // 0) == 2 then 1 else 0 end' 2>/dev/null || echo 0); " +
      "fi; " +
      "rec=0; " +
      "if pgrep -x 'gpu-screen-recorder|wf-recorder|wl-screenrec' >/dev/null 2>&1; then rec=1; fi; " +
      "if [[ $rec -eq 0 ]] && command -v pw-dump >/dev/null 2>&1; then " +
      "  if pw-dump 2>/dev/null | jq -e 'any(.[]; .type == \"PipeWire:Interface:Node\" and (.info.props[\"media.class\"]? // \"\") == \"Stream/Input/Video\" and (.info.props[\"node.name\"]? // \"\" | test(\"xdg-desktop-portal|obs|screen|cast\"; \"i\")) and (.info.state? // \"\") == \"running\")' >/dev/null 2>&1; then rec=1; fi; " +
      "fi; " +
      "printf '%s %s %s\\n' \"$locked\" \"$fs\" \"$rec\""
    ]
    stdout: SplitParser {
      onRead: function(line) {
        var parts = String(line || "").trim().split(/\s+/)
        if (parts.length >= 3) {
          root.isLocked = parts[0] === "1"
          root.isFullscreen = parts[1] === "1"
          root.isRecording = parts[2] === "1"
        }
      }
    }
  }

  // ------------------------------------------------------- local persistence

  Process {
    id: stateLoader
    running: false
    command: [
      "bash", "-lc",
      "mkdir -p \"$1\"; " +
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
            if (parsedB && typeof parsedB === "object") root.baselines = parsedB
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

  Process {
    id: baselineWriter
    running: false
  }

  Process {
    id: statsWriter
    running: false
  }

  function saveBaselines() {
    var json = JSON.stringify(baselines)
    baselineWriter.command = [
      "bash", "-lc",
      "mkdir -p \"$1\" && tmp=\"$2.tmp.$$\" && printf '%s\\n' \"$3\" > \"$tmp\" && mv \"$tmp\" \"$2\"",
      "--", stateDir, baselinesPath, json
    ]
    if (!baselineWriter.running) baselineWriter.running = true
  }

  function saveStats() {
    var pruned = Model.pruneStats(_state.stats, Date.now())
    _state.stats = pruned
    var json = JSON.stringify(pruned)
    statsWriter.command = [
      "bash", "-lc",
      "mkdir -p \"$1\" && tmp=\"$2.tmp.$$\" && printf '%s\\n' \"$3\" > \"$tmp\" && mv \"$tmp\" \"$2\"",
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
      root.openCalibration(m)
      root.calibrationRequested(m)
      return "calibrating:" + m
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
      wakeOverlay.showPrompt()
      wakeOverlay.startQuickCapture()
      return "quickCalibrating:" + m
    }

    function testWakePrompt(): string {
      wakeOverlay.showPrompt()
      return "ok"
    }

    function testEye(): string {
      root.triggerPill({ type: "pill", kind: "eye", durationSec: 20 })
      return "ok"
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
        suppressed: root.overlaySuppressed,
        panelConnected: Bus.listenerCount() > 0,
        context: {
          workerStatus: root.workerStatus,
          workerDetail: root.workerDetail,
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
