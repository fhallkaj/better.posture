// Pure state machine for posture escalation, ergonomic break schedulers, and
// local 7-day statistics aggregation. Shared between QML (Service.qml / Panel.qml)
// and automated Node unit tests.

function defaultSettings() {
  return {
    enabled: true,
    cameraDevice: "auto",
    sensitivity: "balanced",
    graceSeconds: 15,
    redDelaySeconds: 45,
    recoverySeconds: 1.5,
    edgeOpacity: 0.52,
    edgeThickness: 56,
    distanceUnit: "m",
    cameraFovDeg: 70,
    soundCues: true,
    recalibrateOnWake: true,
    showBarTimer: true,
    suppressFullscreen: true,
    suppressRecording: true,
    autoStandDetect: true,
    sittingLimitMinutes: 45,
    breakDurationMinutes: 5,
    breakEdgePulse: true,
    eyeRuleEnabled: true,
    eyeRuleMinutes: 20,
    microStretchEnabled: true,
    microStretchAlerts: 3,
    hydrationEnabled: true,
    hydrationMinutes: 60,
    idlePauseSeconds: 180
  }
}

function mergeSettings(raw) {
  var base = defaultSettings()
  if (!raw || typeof raw !== "object") return base
  for (var k in base) {
    if (raw[k] !== undefined && raw[k] !== null) base[k] = raw[k]
  }
  base.graceSeconds = Math.max(3, Math.min(60, Number(base.graceSeconds) || 15))
  base.redDelaySeconds = Math.max(base.graceSeconds + 5, Math.min(180, Number(base.redDelaySeconds) || 45))
  base.recoverySeconds = Math.max(0.5, Math.min(10, Number(base.recoverySeconds) || 1.5))
  base.edgeOpacity = Math.max(0.10, Math.min(0.85, Number(base.edgeOpacity) || 0.52))
  base.edgeThickness = Math.max(20, Math.min(120, Math.round(Number(base.edgeThickness) || 56)))
  base.distanceUnit = String(base.distanceUnit) === "ft" ? "ft" : "m"
  base.cameraFovDeg = Math.max(40, Math.min(120, Math.round(Number(base.cameraFovDeg) || 70)))
  base.soundCues = base.soundCues !== false
  base.recalibrateOnWake = base.recalibrateOnWake !== false
  base.sittingLimitMinutes = Math.max(15, Math.min(120, Math.round(Number(base.sittingLimitMinutes) || 45)))
  base.breakDurationMinutes = Math.max(1, Math.min(20, Math.round(Number(base.breakDurationMinutes) || 5)))
  base.eyeRuleMinutes = Math.max(10, Math.min(60, Math.round(Number(base.eyeRuleMinutes) || 20)))
  base.microStretchAlerts = Math.max(2, Math.min(10, Math.round(Number(base.microStretchAlerts) || 3)))
  base.hydrationMinutes = Math.max(20, Math.min(180, Math.round(Number(base.hydrationMinutes) || 60)))
  base.idlePauseSeconds = Math.max(30, Math.min(1800, Math.round(Number(base.idlePauseSeconds) || 180)))
  if (["low", "balanced", "strict"].indexOf(String(base.sensitivity)) === -1) base.sensitivity = "balanced"
  return base
}

function dateKeyFor(nowMs) {
  var d = new Date(nowMs)
  var y = d.getFullYear()
  var m = String(d.getMonth() + 1)
  var day = String(d.getDate())
  if (m.length < 2) m = "0" + m
  if (day.length < 2) day = "0" + day
  return y + "-" + m + "-" + day
}

function emptyDay() {
  return {
    goodSec: 0,
    badSec: 0,
    seatedSec: 0,
    standingSec: 0,
    turtleAlerts: 0,
    breaksTaken: 0
  }
}

function ensureDay(statsStore, key) {
  if (!statsStore.days || typeof statsStore.days !== "object") statsStore.days = {}
  if (!statsStore.days[key]) statsStore.days[key] = emptyDay()
  return statsStore.days[key]
}

function pruneStats(statsStore, nowMs) {
  if (!statsStore || !statsStore.days) return { days: {} }
  var cutoffMs = nowMs - 14 * 86400 * 1000
  var cutoffKey = dateKeyFor(cutoffMs)
  var pruned = { days: {} }
  for (var k in statsStore.days) {
    if (k >= cutoffKey && statsStore.days[k] && typeof statsStore.days[k] === "object") {
      pruned.days[k] = normalizeDay(statsStore.days[k])
    }
  }
  return pruned
}

// Every counter present and a finite, non-negative number (a hand-edited or
// partial stats file must not turn later increments into NaN).
function normalizeDay(day) {
  var out = emptyDay()
  for (var key in out) {
    var v = day[key]
    if (typeof v === "number" && isFinite(v) && v >= 0) out[key] = v
  }
  return out
}

function goodPosturePercent(day) {
  if (!day) return 100
  var total = (Number(day.goodSec) || 0) + (Number(day.badSec) || 0)
  if (total < 10) return 100
  return Math.round(((Number(day.goodSec) || 0) / total) * 100)
}

function last7Days(statsStore, nowMs) {
  var out = []
  var days = statsStore && statsStore.days ? statsStore.days : {}
  for (var i = 6; i >= 0; i--) {
    var ts = nowMs - i * 86400 * 1000
    var key = dateKeyFor(ts)
    var d = days[key] || emptyDay()
    var total = (Number(d.goodSec) || 0) + (Number(d.badSec) || 0)
    var dt = new Date(ts)
    var shortNames = ["Su", "Mo", "Tu", "We", "Th", "Fr", "Sa"]
    out.push({
      key: key,
      label: shortNames[dt.getDay()],
      percent: total >= 10 ? goodPosturePercent(d) : -1,
      turtleAlerts: Number(d.turtleAlerts) || 0,
      seatedMin: Math.round((Number(d.seatedSec) || 0) / 60),
      standingMin: Math.round((Number(d.standingSec) || 0) / 60),
      breaksTaken: Number(d.breaksTaken) || 0
    })
  }
  return out
}

function createState() {
  return {
    postureStage: "good",        // good | grace | amber | red | away | elsewhere | outOfFrame | uncalibrated
    elsewhereSec: 0,
    primaryIssue: "none",
    issues: [],
    severity: 0,
    present: false,
    badDurationSec: 0,
    goodRecoverySec: 0,
    awayDurationSec: 0,
    absentSinceMs: 0,
    countedRedThisEpisode: false,

    mode: "seated",              // seated | standing
    modeSwitchCandidate: "",
    modeSwitchHoldSec: 0,

    sittingStreakSec: 0,
    standingStreakSec: 0,
    sitBreakOverdue: false,
    sitBreakOverdueSec: 0,
    lastSitBreakNudgeSec: -1,

    eyeElapsedSec: 0,
    hydrationElapsedSec: 0,
    recentRedTurtleMs: [],
    lastStretchPromptMs: 0,
    stretchActiveUntilMs: 0,
    autoStretchUntilMs: 0,
    prevMeterTilt: null,
    prevMeterTurtle: null,
    prevMeterSlouch: null,
    motionEnergy: 0,
    stretchMotionFrames: 0,
    lastTickMs: 0,

    stats: { days: {} }
  }
}

// Advance posture escalation from a new vision frame sample.
var ELSEWHERE_AFTER_SEC = 4.0

function applyFrame(state, frame, settings, dtSec, nowMs) {
  var cfg = mergeSettings(settings)
  var dt = Math.max(0.05, Math.min(5.0, Number(dtSec) || 0.65))
  var events = []

  if (!frame || !frame.present) {
    state.present = false
    state.elsewhereSec = 0
    if (!state.absentSinceMs) state.absentSinceMs = nowMs
    state.awayDurationSec = Math.max(state.awayDurationSec + dt, (nowMs - state.absentSinceMs) / 1000.0)
    state.goodRecoverySec = 0
    if (state.awayDurationSec >= 10.0) {
      state.postureStage = "away"
      state.badDurationSec = 0
      state.primaryIssue = "none"
      state.issues = []
      state.severity = 0
      state.countedRedThisEpisode = false
    }
    return events
  }

  state.present = true
  state.awayDurationSec = 0
  state.absentSinceMs = 0

  // At the desk but facing another screen (half a face in view): still
  // sitting, so no break is credited, but posture can't be judged. A short
  // glance keeps the current stage; a sustained one shows "elsewhere".
  // Shoulders cut off by the frame's bottom edge: same handling, its own
  // stage so the user is told how to fix the view.
  if (frame.lookingAway || frame.outOfFrame) {
    state.elsewhereSec = (Number(state.elsewhereSec) || 0) + dt
    // No sit/stand evidence while facing elsewhere: drop any pending switch.
    state.modeSwitchCandidate = ""
    state.modeSwitchHoldSec = 0
    // Motion is measured between consecutive evaluated frames only: a glance
    // breaks the sequence, so it can't complete a stretch detection later.
    state.prevMeterTilt = null
    state.prevMeterTurtle = null
    state.prevMeterSlouch = null
    state.stretchMotionFrames = 0
    state.motionEnergy = 0
    // A brief glance pauses posture timers (no reset), so repeated glances
    // can't keep a bad posture from escalating.
    if (state.elsewhereSec >= ELSEWHERE_AFTER_SEC) {
      state.goodRecoverySec = 0
      state.badDurationSec = 0
      state.postureStage = frame.outOfFrame ? "outOfFrame" : "elsewhere"
      state.primaryIssue = "none"
      state.issues = []
      state.severity = 0
      state.countedRedThisEpisode = false
    }
    return events
  }
  if (state.postureStage === "elsewhere" || state.postureStage === "outOfFrame") state.postureStage = "good"
  state.elsewhereSec = 0

  // Auto sit-stand baseline detection with 6s hold hysteresis
  if (cfg.autoStandDetect && frame.suggestedMode && frame.suggestedMode !== state.mode) {
    if (state.modeSwitchCandidate === frame.suggestedMode) {
      state.modeSwitchHoldSec += dt
      if (state.modeSwitchHoldSec >= 6.0) {
        state.mode = frame.suggestedMode
        state.modeSwitchCandidate = ""
        state.modeSwitchHoldSec = 0
        state.badDurationSec = 0
        state.postureStage = "good"
        events.push({ type: "mode_switched", mode: state.mode })
      }
    } else {
      state.modeSwitchCandidate = frame.suggestedMode
      state.modeSwitchHoldSec = dt
    }
  } else {
    state.modeSwitchCandidate = ""
    state.modeSwitchHoldSec = 0
  }

  if (!frame.calibrated || !frame.eval) {
    state.postureStage = "uncalibrated"
    state.badDurationSec = 0
    state.primaryIssue = "none"
    state.issues = []
    state.severity = 0
    return events
  }

  var ev = frame.eval
  state.severity = Number(ev.severity) || 0
  state.primaryIssue = String(ev.primaryIssue || "none")
  state.issues = Array.isArray(ev.issues) ? ev.issues : []

  // Detect sustained, deliberate neck/shoulder stretching motion (requires
  // multiple consecutive high-motion frames so normal glances or shifting never false-trigger)
  if (ev.meters) {
    var curTilt = Number(ev.meters.tilt && ev.meters.tilt.value) || 0
    var curTurtle = Number(ev.meters.turtleNeck && ev.meters.turtleNeck.value) || 0
    var curSlouch = Number(ev.meters.slouch && ev.meters.slouch.value) || 0
    if (state.prevMeterTilt !== null) {
      var dTilt = Math.abs(curTilt - state.prevMeterTilt)
      var dTurtle = Math.abs(curTurtle - state.prevMeterTurtle)
      var dSlouch = Math.abs(curSlouch - state.prevMeterSlouch)
      var frameMotion = (dTilt / 4.5) + (dTurtle / 10.0) + (dSlouch / 10.0)
      state.motionEnergy = state.motionEnergy * 0.60 + frameMotion
      if (frameMotion >= 1.4) {
        state.stretchMotionFrames = Math.min(10, state.stretchMotionFrames + 1)
      } else {
        state.stretchMotionFrames = Math.max(0, state.stretchMotionFrames - 1)
      }
      if (state.stretchMotionFrames >= 3 && state.motionEnergy >= 3.8) {
        state.autoStretchUntilMs = Math.max(state.autoStretchUntilMs, nowMs + 4500)
      }
    }
    state.prevMeterTilt = curTilt
    state.prevMeterTurtle = curTurtle
    state.prevMeterSlouch = curSlouch
  }

  // While stretching (guided or auto-detected), suppress posture warnings and show relaxing green
  if (nowMs < Math.max(state.stretchActiveUntilMs, state.autoStretchUntilMs)) {
    state.postureStage = "stretching"
    state.badDurationSec = 0
    state.goodRecoverySec = 0
    state.primaryIssue = "none"
    state.issues = []
    state.countedRedThisEpisode = false
    return events
  }

  var day = ensureDay(state.stats, dateKeyFor(nowMs))

  if (ev.isBad) {
    state.goodRecoverySec = 0
    state.badDurationSec += dt
    day.badSec += dt

    if (state.badDurationSec >= cfg.redDelaySeconds) {
      state.postureStage = "red"
      if (!state.countedRedThisEpisode) {
        state.countedRedThisEpisode = true
        if (state.issues.indexOf("turtleNeck") !== -1) {
          day.turtleAlerts += 1
          state.recentRedTurtleMs.push(nowMs)
          // Prune turtle-neck episodes older than 30 min
          var windowStart = nowMs - 30 * 60 * 1000
          state.recentRedTurtleMs = state.recentRedTurtleMs.filter(function(t) { return t >= windowStart })
          if (cfg.microStretchEnabled
              && state.recentRedTurtleMs.length >= cfg.microStretchAlerts
              && (nowMs - state.lastStretchPromptMs) >= 30 * 60 * 1000) {
            state.lastStretchPromptMs = nowMs
            events.push({ type: "pill", kind: "stretch", durationSec: 30 })
          }
        }
      }
    } else if (state.badDurationSec >= cfg.graceSeconds) {
      state.postureStage = "amber"
    } else {
      state.postureStage = "grace"
    }
  } else {
    day.goodSec += dt
    state.goodRecoverySec += dt
    if (state.postureStage === "good" || state.goodRecoverySec >= cfg.recoverySeconds) {
      state.postureStage = "good"
      state.badDurationSec = 0
      state.primaryIssue = "none"
      state.issues = []
      state.countedRedThisEpisode = false
    }
  }

  return events
}

// Advance ergonomic timers using real wall-clock elapsed time (called at ~1Hz
// by Service.qml). Handles three break sources cleanly:
//   1. Camera sees user absent (present === false)
//   2. Session locked or user idle (userAwayContext === true) even while camera is paused
//   3. Laptop suspend / wall-clock jump (dtSec >= breakDurationMinutes * 60)
function tickErgonomics(state, settings, activeMonitoring, nowMs, userAwayContext) {
  var cfg = mergeSettings(settings)
  var events = []

  var prevMs = Number(state.lastTickMs) || 0
  var dtSec = prevMs > 0 ? Math.max(0, (nowMs - prevMs) / 1000.0) : 1.0
  state.lastTickMs = nowMs

  var day = ensureDay(state.stats, dateKeyFor(nowMs))
  var breakResetSec = cfg.breakDurationMinutes * 60

  // Helper to reset streaks once a full break has elapsed
  function completeBreak(source) {
    if (state.sittingStreakSec > 0 || state.sitBreakOverdue) {
      if (state.sittingStreakSec >= 300 || state.sitBreakOverdue) {
        day.breaksTaken += 1
      }
      state.sittingStreakSec = 0
      state.sitBreakOverdue = false
      state.sitBreakOverdueSec = 0
      state.lastSitBreakNudgeSec = -1
      state.eyeElapsedSec = 0
      events.push({ type: "break_completed", source: source })
    }
  }

  // Case 1: Large wall-clock jump (e.g., laptop lid closed / suspend / resume)
  if (dtSec >= 30.0) {
    state.awayDurationSec += dtSec
    state.badDurationSec = 0
    state.postureStage = "good"
    if (state.awayDurationSec >= breakResetSec) {
      completeBreak("suspend")
    }
    return events
  }

  // Clamp normal tick delta so jitter never over-credits active sitting
  var stepSec = Math.min(5.0, Math.max(0.1, dtSec))

  // Case 2: Screen locked or OS idle — camera is paused, but away time still counts
  if (userAwayContext) {
    state.present = false
    if (!state.absentSinceMs) state.absentSinceMs = nowMs - stepSec * 1000
    state.awayDurationSec = Math.max(state.awayDurationSec, (nowMs - state.absentSinceMs) / 1000.0)
    state.badDurationSec = 0
    if (state.awayDurationSec >= breakResetSec) {
      completeBreak("idle_or_lock")
    }
    return events
  }

  if (!activeMonitoring) return events

  // Case 3: Camera running and user is absent from desk
  if (!state.present) {
    if (!state.absentSinceMs) state.absentSinceMs = nowMs - stepSec * 1000
    state.awayDurationSec = Math.max(state.awayDurationSec, (nowMs - state.absentSinceMs) / 1000.0)
    if (state.awayDurationSec >= breakResetSec) {
      completeBreak("away")
    }
    return events
  }

  if (state.mode === "standing") {
    day.standingSec += stepSec
    state.standingStreakSec += stepSec
    // Standing for >= 60s clears the sitting streak
    if (state.sittingStreakSec > 0 && state.standingStreakSec >= 60) {
      var hadOverdue = state.sitBreakOverdue || state.sittingStreakSec >= cfg.sittingLimitMinutes * 60
      state.sittingStreakSec = 0
      state.sitBreakOverdue = false
      state.sitBreakOverdueSec = 0
      state.lastSitBreakNudgeSec = -1
      if (hadOverdue) {
        day.breaksTaken += 1
        events.push({ type: "break_completed", source: "standing" })
      }
    }
  } else {
    day.seatedSec += stepSec
    state.standingStreakSec = 0
    state.sittingStreakSec += stepSec

    var sitLimitSec = cfg.sittingLimitMinutes * 60
    if (state.sittingStreakSec >= sitLimitSec) {
      state.sitBreakOverdue = true
      state.sitBreakOverdueSec = state.sittingStreakSec - sitLimitSec
      if (state.lastSitBreakNudgeSec < 0 || (state.sittingStreakSec - state.lastSitBreakNudgeSec) >= 600) {
        state.lastSitBreakNudgeSec = state.sittingStreakSec
        events.push({
          type: "pill",
          kind: "sitBreak",
          durationSec: 8,
          seatedMin: Math.round(state.sittingStreakSec / 60),
          breakMin: cfg.breakDurationMinutes
        })
      }
    }
  }

  // 20-20-20 Eye Rule
  if (cfg.eyeRuleEnabled) {
    state.eyeElapsedSec += stepSec
    if (state.eyeElapsedSec >= cfg.eyeRuleMinutes * 60) {
      state.eyeElapsedSec = 0
      events.push({ type: "pill", kind: "eye", durationSec: 20 })
    }
  }

  // Hydration Reminder
  if (cfg.hydrationEnabled) {
    state.hydrationElapsedSec += stepSec
    if (state.hydrationElapsedSec >= cfg.hydrationMinutes * 60) {
      state.hydrationElapsedSec = 0
      events.push({ type: "pill", kind: "hydration", durationSec: 6 })
    }
  }

  return events
}

function markBreakTaken(state, nowMs) {
  var day = ensureDay(state.stats, dateKeyFor(nowMs))
  if (state.sittingStreakSec >= 300 || state.sitBreakOverdue) {
    day.breaksTaken += 1
  }
  state.sittingStreakSec = 0
  state.sitBreakOverdue = false
  state.sitBreakOverdueSec = 0
  state.lastSitBreakNudgeSec = -1
}

function startStretch(state, durationSec, nowMs) {
  var dur = Math.max(5, Number(durationSec) || 30)
  state.stretchActiveUntilMs = nowMs + dur * 1000
  state.postureStage = "stretching"
  state.badDurationSec = 0
  state.primaryIssue = "none"
  state.issues = []
  state.countedRedThisEpisode = false
}

// Compute what EdgeGlowOverlay should display right now.
function computeGlowState(state, settings, suppressed) {
  var cfg = mergeSettings(settings)
  if (suppressed) return { mode: "off", opacity: 0, pulsing: false }

  if (state.postureStage === "stretching") {
    return {
      mode: "stretch_green",
      opacity: cfg.edgeOpacity * 0.52,
      pulsing: true
    }
  }
  if (state.postureStage === "red") {
    return {
      mode: "red",
      opacity: Math.min(0.85, cfg.edgeOpacity * 1.25),
      pulsing: true
    }
  }
  if (state.postureStage === "amber") {
    return {
      mode: "amber",
      opacity: cfg.edgeOpacity * 0.82,
      pulsing: false
    }
  }
  if (cfg.breakEdgePulse && state.sitBreakOverdue && state.sitBreakOverdueSec >= 300 && state.present) {
    return {
      mode: "break_cyan",
      opacity: cfg.edgeOpacity * 0.62,
      pulsing: true
    }
  }
  return { mode: "off", opacity: 0, pulsing: false }
}

// Camera-setup drift (desk/laptop moved). The worker flags each calibrated
// frame whose shoulder position/size in the frame is far from the baseline
// (frame.setupShifted). Only a sustained shift triggers a recalibrate prompt:
// brief leans, stretches or someone walking by must not.
var DRIFT_SUSTAIN_MS = 60000      // observed shifted for this long in total
var DRIFT_CLEAR_MS = 8000         // this long back in place resets the timer
var DRIFT_ABSENT_RESET_MS = 15000 // user gone this long resets the timer
var DRIFT_COOLDOWN_MS = 30 * 60000
var DRIFT_MAX_STEP_MS = 3000      // credit at most this per observed frame

function resetSetupDrift(state) {
  resetSetupMatch(state)
  state.driftShiftedMs = 0
  state.driftPrevShifted = false
  state.driftInPlaceSinceMs = 0
  state.driftLastFrameMs = 0
  // A lid-tilt hold also belongs to the active baseline.
  state.tiltSinceMs = 0
  state.tiltLastFrameMs = 0
}

// True once the setup has been observed back in place long enough to drop a
// queued drift prompt.
function setupBackInPlace(state, nowMs) {
  return !!state.driftInPlaceSinceMs && nowMs - state.driftInPlaceSinceMs >= DRIFT_CLEAR_MS
}

// Returns true once per sustained drift episode (then cools down). Only time
// actually observed shifted counts; brief returns to the usual spot pause the
// count, and DRIFT_CLEAR_MS back in place (or a gap) resets it.
function trackSetupDrift(state, frame, nowMs) {
  // A glance at another screen (or shoulders flickering out of view at the
  // frame edge) is seen but not measurable: the shifted time gathered so far
  // is kept, but no time is credited across the glance (only intervals
  // between two consecutive shifted frames count), and it isn't time back in
  // place.
  if (frame && frame.present && (frame.lookingAway || frame.outOfFrame)) {
    if (state.driftLastFrameMs && nowMs - state.driftLastFrameMs >= DRIFT_ABSENT_RESET_MS) resetSetupDrift(state)
    state.driftLastFrameMs = nowMs
    state.driftPrevShifted = false
    state.driftInPlaceSinceMs = 0
    return false
  }
  if (!frame || !frame.present || !frame.calibrated || frame.setupShifted === undefined) {
    // Unobserved: keep the total, but neither shifted nor in-place time is
    // credited across this gap.
    state.driftPrevShifted = false
    state.driftInPlaceSinceMs = 0
    if (state.driftLastFrameMs && nowMs - state.driftLastFrameMs >= DRIFT_ABSENT_RESET_MS) resetSetupDrift(state)
    return false
  }
  // A long gap in observations (camera paused, locked) restarts the episode.
  if (state.driftLastFrameMs && nowMs - state.driftLastFrameMs >= DRIFT_ABSENT_RESET_MS) resetSetupDrift(state)
  var stepMs = state.driftLastFrameMs ? Math.min(DRIFT_MAX_STEP_MS, Math.max(0, nowMs - state.driftLastFrameMs)) : 0
  state.driftLastFrameMs = nowMs
  var prevShifted = state.driftPrevShifted === true
  state.driftPrevShifted = frame.setupShifted === true
  if (frame.setupShifted !== true) {
    if (!state.driftInPlaceSinceMs) state.driftInPlaceSinceMs = nowMs
    if (nowMs - state.driftInPlaceSinceMs >= DRIFT_CLEAR_MS) state.driftShiftedMs = 0
    return false
  }
  state.driftInPlaceSinceMs = 0
  // Credit only the interval between two consecutive shifted observations.
  if (prevShifted) state.driftShiftedMs = (Number(state.driftShiftedMs) || 0) + stepMs
  if ((Number(state.driftShiftedMs) || 0) < DRIFT_SUSTAIN_MS) return false
  if ((state.driftCooldownUntilMs || 0) > nowMs) return false
  resetSetupDrift(state)
  return true
}

// Saved setups: earlier calibrations, kept when a new one replaces them, so
// moving back to a known desk or screen position picks its baseline again
// without a prompt. The worker reports frame.setupMatch ({mode, id}) when the
// user is clearly at a saved setup's position (and away from the active one).
var SETUP_MATCH_SUSTAIN_MS = 15000 // observed at the same saved setup this long
var SETUP_HISTORY_MAX = 5          // per mode, besides the active baseline
// Mirrors worker/metrics.py SETUP_MATCH: positions this close are one setup.
var SETUP_SAME = { maxCenterShiftX: 0.06, maxCenterShiftY: 0.05, maxWidthDev: 0.12 }

function resetSetupMatch(state) {
  state.matchKey = ""
  state.matchMs = 0
  state.matchPrev = false
  state.matchMissSinceMs = 0
  state.matchLastFrameMs = 0
}

// Returns {mode, id} once the same saved setup has been matched for
// SETUP_MATCH_SUSTAIN_MS of observed time; null otherwise.
function trackSetupMatch(state, frame, nowMs) {
  var last = Number(state.matchLastFrameMs) || 0
  if (last && nowMs - last >= DRIFT_ABSENT_RESET_MS) resetSetupMatch(state)
  var observed = !!(frame && frame.present && frame.calibrated && !frame.lookingAway && !frame.outOfFrame &&
                    frame.setupShifted !== undefined)
  if (!observed) {
    // Nothing credited across a glance or a gap.
    state.matchPrev = false
    return null
  }
  var stepMs = state.matchLastFrameMs ? Math.min(DRIFT_MAX_STEP_MS, Math.max(0, nowMs - state.matchLastFrameMs)) : 0
  state.matchLastFrameMs = nowMs
  var m = frame.setupMatch
  var id = m ? Number(m.id) : NaN
  var key = m && (m.mode === "seated" || m.mode === "standing") && isFinite(id) ? m.mode + ":" + id : ""
  if (!key) {
    state.matchPrev = false
    if (!state.matchMissSinceMs) state.matchMissSinceMs = nowMs
    if (nowMs - state.matchMissSinceMs >= DRIFT_CLEAR_MS) {
      state.matchKey = ""
      state.matchMs = 0
    }
    return null
  }
  state.matchMissSinceMs = 0
  if (key !== state.matchKey) {
    state.matchKey = key
    state.matchMs = 0
    state.matchPrev = true
    return null
  }
  if (state.matchPrev) state.matchMs = (Number(state.matchMs) || 0) + stepMs
  state.matchPrev = true
  if (state.matchMs < SETUP_MATCH_SUSTAIN_MS) return null
  resetSetupMatch(state)
  return { mode: m.mode, id: id }
}

function sameSetup(a, b) {
  if (!a || !b) return false
  var bw = Number(a.shoulderWidth), w = Number(b.shoulderWidth)
  var dx = Math.abs(Number(a.shoulderMidX) - Number(b.shoulderMidX))
  var dy = Math.abs(Number(a.shoulderMidY) - Number(b.shoulderMidY))
  if (!(bw > 0) || !(w > 0) || !isFinite(dx) || !isFinite(dy)) return false
  return dx <= SETUP_SAME.maxCenterShiftX && dy <= SETUP_SAME.maxCenterShiftY &&
    Math.abs(Math.log(w / bw)) <= Math.log(1 + SETUP_SAME.maxWidthDev)
}

// Saved setups are recognised by position: older calibrations without it
// can't be, so they aren't kept.
function measurableSetup(b) {
  if (!validBaseline(b)) return false
  var keys = ["shoulderMidX", "shoulderMidY", "shoulderWidth"]
  for (var i = 0; i < keys.length; i++) {
    if (typeof b[keys[i]] !== "number" || !isFinite(b[keys[i]])) return false
  }
  return b.shoulderWidth > 0
}

function emptySetupHistory() {
  return { seated: [], standing: [] }
}

function validSetupHistory(raw) {
  var out = emptySetupHistory()
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return out
  var modes = ["seated", "standing"]
  for (var i = 0; i < modes.length; i++) {
    var list = raw[modes[i]]
    if (!Array.isArray(list)) continue
    var seen = {}
    for (var j = 0; j < list.length && out[modes[i]].length < SETUP_HISTORY_MAX; j++) {
      var e = list[j]
      if (!e || typeof e !== "object" || typeof e.id !== "number" || !isFinite(e.id) || seen[e.id]) continue
      if (!measurableSetup(e.baseline)) continue
      seen[e.id] = true
      out[modes[i]].push({ id: e.id, baseline: e.baseline })
    }
  }
  return out
}

function _copyHistory(history) {
  var h = validSetupHistory(history)
  return { seated: h.seated.slice(), standing: h.standing.slice() }
}

function _nextSetupId(h, nowMs) {
  var id = Math.floor(Number(nowMs) || 0)
  var all = h.seated.concat(h.standing)
  for (var i = 0; i < all.length; i++) if (all[i].id >= id) id = all[i].id + 1
  return id
}

// A new baseline for mode replaces oldBaseline: keep the old one as a saved
// setup (unless it's the same position), newest first. Saved setups at the new
// baseline's position are dropped: the new capture supersedes them.
function pushSetupHistory(history, mode, oldBaseline, newBaseline, nowMs) {
  var h = _copyHistory(history)
  if (mode !== "seated" && mode !== "standing") return h
  var list = []
  for (var i = 0; i < h[mode].length; i++) {
    var e = h[mode][i]
    if (sameSetup(e.baseline, newBaseline)) continue
    if (oldBaseline && sameSetup(e.baseline, oldBaseline)) continue
    list.push(e)
  }
  if (measurableSetup(oldBaseline) && !sameSetup(oldBaseline, newBaseline)) {
    list.unshift({ id: _nextSetupId(h, nowMs), baseline: oldBaseline })
  }
  h[mode] = list.slice(0, SETUP_HISTORY_MAX)
  return h
}

// Makes saved setup id of mode the active baseline; the current one becomes
// a saved setup. Returns {history, baseline} or null when it's gone.
function takeSetup(history, baselines, mode, id, nowMs) {
  var h = _copyHistory(history)
  if (mode !== "seated" && mode !== "standing") return null
  var entry = null
  var rest = []
  for (var i = 0; i < h[mode].length; i++) {
    if (!entry && h[mode][i].id === id) entry = h[mode][i]
    else rest.push(h[mode][i])
  }
  if (!entry) return null
  h[mode] = rest
  var current = baselines ? baselines[mode] : null
  return { history: pushSetupHistory(h, mode, current, entry.baseline, nowMs), baseline: entry.baseline }
}

// The worker's view: [{mode, id, baseline}].
function setupsForWorker(history) {
  var h = validSetupHistory(history)
  var out = []
  var modes = ["seated", "standing"]
  for (var i = 0; i < modes.length; i++) {
    for (var j = 0; j < h[modes[i]].length; j++) {
      out.push({ mode: modes[i], id: h[modes[i]][j].id, baseline: h[modes[i]][j].baseline })
    }
  }
  return out
}

function setupHistoryCount(history) {
  var h = validSetupHistory(history)
  return h.seated.length + h.standing.length
}

// Laptop lid tilted beyond what the worker corrects (frame.cameraTilted):
// offer a recalibration after TILT_HOLD_MS of tilted frames, without the
// minute-long wait drift needs (the background measurement is direct).
// Shares the drift prompt's cooldown.
var TILT_HOLD_MS = 5000
var TILT_GAP_MS = 3000

function trackCameraTilt(state, frame, nowMs) {
  var last = Number(state.tiltLastFrameMs) || 0
  state.tiltLastFrameMs = nowMs
  if (!frame || frame.cameraTilted !== true || (last && nowMs - last > TILT_GAP_MS)) {
    state.tiltSinceMs = frame && frame.cameraTilted === true ? nowMs : 0
    return false
  }
  if (!state.tiltSinceMs) state.tiltSinceMs = nowMs
  if (nowMs - state.tiltSinceMs < TILT_HOLD_MS) return false
  if ((state.driftCooldownUntilMs || 0) > nowMs) return false
  state.tiltSinceMs = 0
  return true
}

// The cooldown starts when the user actually sees a drift prompt, so a
// queued prompt that was dropped unseen doesn't silence the next one.
function markDriftPromptShown(state, nowMs) {
  state.driftCooldownUntilMs = nowMs + DRIFT_COOLDOWN_MS
}

// Sanitize dynamic strings before passing to shared tooltips/notifications.
// Fields the worker's evaluate_posture() needs (worker/metrics.py
// REQUIRED_BASELINE_KEYS); the optional ones must be numbers when present.
var BASELINE_REQUIRED_KEYS = ["shoulderWidth", "headToShoulderRatio", "neckLengthNorm", "noseY", "shoulderMidY"]
var BASELINE_OPTIONAL_KEYS = ["eyeRollDeg", "shoulderTiltDeg"]

// Only the posture modes whose stored baseline is usable. The worker drops
// the others, so the host must not report them as calibrated either.
// A closed privacy shutter: the camera runs but sees nothing, so presence is
// unknown. Neither sitting nor away time is credited (the ergonomics tick is
// held while blocked), and away time measured before the shutter closed
// doesn't carry over into a break afterwards.
function markCameraBlocked(state) {
  // Presence is unknown, not observed: status consumers read cameraBlocked.
  state.present = false
  // A lid-tilt hold doesn't survive a shutter closure either.
  state.tiltSinceMs = 0
  state.tiltLastFrameMs = 0
  // No observation: an earlier alert must not resume when it reopens.
  state.postureStage = "good"
  state.primaryIssue = "none"
  state.issues = []
  state.severity = 0
  state.countedRedThisEpisode = false
  // Covered time is unobserved for setup drift too (neither shifted nor
  // back in place).
  state.driftPrevShifted = false
  state.driftInPlaceSinceMs = 0
  state.absentSinceMs = 0
  state.awayDurationSec = 0
  state.badDurationSec = 0
  state.goodRecoverySec = 0
  state.elsewhereSec = 0
  state.modeSwitchCandidate = ""
  state.modeSwitchHoldSec = 0
  state.prevMeterTilt = null
  state.prevMeterTurtle = null
  state.prevMeterSlouch = null
  state.stretchMotionFrames = 0
  state.motionEnergy = 0
}

function validBaseline(b) {
  if (!b || typeof b !== "object" || Array.isArray(b)) return false
  for (var j = 0; j < BASELINE_REQUIRED_KEYS.length; j++) {
    var v = b[BASELINE_REQUIRED_KEYS[j]]
    if (typeof v !== "number" || !isFinite(v)) return false
  }
  for (var k = 0; k < BASELINE_OPTIONAL_KEYS.length; k++) {
    if (!(BASELINE_OPTIONAL_KEYS[k] in b)) continue
    var o = b[BASELINE_OPTIONAL_KEYS[k]]
    if (typeof o !== "number" || !isFinite(o)) return false
  }
  return true
}

function validBaselines(raw) {
  var out = {}
  if (!raw || typeof raw !== "object") return out
  var modes = ["seated", "standing"]
  for (var i = 0; i < modes.length; i++) {
    if (validBaseline(raw[modes[i]])) out[modes[i]] = raw[modes[i]]
  }
  return out
}

function sanitizeText(raw, maxLen) {
  var s = String(raw === undefined || raw === null ? "" : raw)
  s = s.replace(/[<>]/g, "").replace(/[\x00-\x1f\x7f]/g, " ").trim()
  var limit = maxLen || 160
  return s.length > limit ? s.slice(0, limit - 1) + "…" : s
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = {
    defaultSettings: defaultSettings,
    mergeSettings: mergeSettings,
    dateKeyFor: dateKeyFor,
    emptyDay: emptyDay,
    pruneStats: pruneStats,
    goodPosturePercent: goodPosturePercent,
    last7Days: last7Days,
    createState: createState,
    applyFrame: applyFrame,
    tickErgonomics: tickErgonomics,
    markBreakTaken: markBreakTaken,
    startStretch: startStretch,
    computeGlowState: computeGlowState,
    validBaselines: validBaselines,
    sanitizeText: sanitizeText,
    trackSetupDrift: trackSetupDrift,
    setupBackInPlace: setupBackInPlace,
    markDriftPromptShown: markDriftPromptShown,
    resetSetupDrift: resetSetupDrift,
    markCameraBlocked: markCameraBlocked,
    trackCameraTilt: trackCameraTilt,
    trackSetupMatch: trackSetupMatch,
    resetSetupMatch: resetSetupMatch,
    sameSetup: sameSetup,
    emptySetupHistory: emptySetupHistory,
    validSetupHistory: validSetupHistory,
    pushSetupHistory: pushSetupHistory,
    takeSetup: takeSetup,
    setupsForWorker: setupsForWorker,
    setupHistoryCount: setupHistoryCount
  }
}
