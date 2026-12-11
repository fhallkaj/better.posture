import assert from "node:assert/strict";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const __dirname = path.dirname(fileURLToPath(import.meta.url));
const Model = require(path.resolve(__dirname, "../../PostureModel.js"));

const BASE_NOW = Date.UTC(2026, 10, 28, 10, 0, 0);

// 1. Escalation: good -> grace (0-15s) -> amber (15-45s) -> red (>45s) -> quick recovery (1.5s)
{
  const s = Model.createState();
  const cfg = Model.defaultSettings();
  const badFrame = {
    present: true,
    calibrated: true,
    eval: { isBad: true, primaryIssue: "turtleNeck", issues: ["turtleNeck"], severity: 1.4 }
  };
  const goodFrame = {
    present: true,
    calibrated: true,
    eval: { isBad: false, primaryIssue: "none", issues: [], severity: 0.2 }
  };

  for (let i = 0; i < 10; i++) Model.applyFrame(s, badFrame, cfg, 1.0, BASE_NOW + i * 1000);
  assert.equal(s.postureStage, "grace");
  assert.equal(Model.computeGlowState(s, cfg, false).mode, "off");

  for (let i = 10; i < 20; i++) Model.applyFrame(s, badFrame, cfg, 1.0, BASE_NOW + i * 1000);
  assert.equal(s.postureStage, "amber");
  assert.equal(Model.computeGlowState(s, cfg, false).mode, "amber");

  for (let i = 20; i < 47; i++) Model.applyFrame(s, badFrame, cfg, 1.0, BASE_NOW + i * 1000);
  assert.equal(s.postureStage, "red");
  assert.equal(Model.computeGlowState(s, cfg, false).mode, "red");
  assert.equal(Model.computeGlowState(s, cfg, true).mode, "off", "suppressed must turn glow off");

  // Single 0.6s good frame should not flicker off immediately (hysteresis)
  Model.applyFrame(s, goodFrame, cfg, 0.6, BASE_NOW + 48000);
  assert.equal(s.postureStage, "red");

  // Reaching >= 1.5s good posture clears immediately
  Model.applyFrame(s, goodFrame, cfg, 1.0, BASE_NOW + 49000);
  assert.equal(s.postureStage, "good");
  assert.equal(Model.computeGlowState(s, cfg, false).mode, "off");
}

// 2. Micro-stretch nudge triggers after 3 red turtle-neck episodes within 30 minutes
{
  const s = Model.createState();
  const cfg = { ...Model.defaultSettings(), graceSeconds: 3, redDelaySeconds: 8, microStretchAlerts: 3 };
  const bad = {
    present: true,
    calibrated: true,
    eval: { isBad: true, primaryIssue: "turtleNeck", issues: ["turtleNeck"], severity: 1.5 }
  };
  const good = {
    present: true,
    calibrated: true,
    eval: { isBad: false, primaryIssue: "none", issues: [], severity: 0.1 }
  };

  let stretchFired = 0;
  let t = BASE_NOW;
  for (let ep = 0; ep < 3; ep++) {
    for (let i = 0; i < 10; i++) {
      const ev = Model.applyFrame(s, bad, cfg, 1.0, t);
      stretchFired += ev.filter((e) => e.type === "pill" && e.kind === "stretch").length;
      t += 1000;
    }
    for (let i = 0; i < 3; i++) {
      Model.applyFrame(s, good, cfg, 1.0, t);
      t += 1000;
    }
  }
  assert.equal(stretchFired, 1, "Micro-stretch should fire once after 3 red turtle-neck episodes");
}

// 3. Sitting streak limit, cyan overdue pulse, and auto-reset via walking away or standing
{
  const s = Model.createState();
  const cfg = {
    ...Model.defaultSettings(),
    sittingLimitMinutes: 45,
    breakDurationMinutes: 5,
    eyeRuleEnabled: true,
    eyeRuleMinutes: 20,
    hydrationEnabled: true,
    hydrationMinutes: 60
  };
  s.present = true;
  s.mode = "seated";

  let eyeCount = 0;
  let sitCount = 0;
  let hydCount = 0;
  for (let sec = 0; sec < 60 * 60; sec++) {
    const ev = Model.tickErgonomics(s, cfg, true, BASE_NOW + sec * 1000);
    for (const e of ev) {
      if (e.kind === "eye") eyeCount++;
      if (e.kind === "sitBreak") sitCount++;
      if (e.kind === "hydration") hydCount++;
    }
  }
  assert.equal(eyeCount, 3, "20-20-20 fires 3 times in 60m");
  assert.equal(hydCount, 1, "hydration fires once in 60m");
  assert.ok(sitCount >= 1, "sitting break fires at 45m");
  assert.equal(s.sitBreakOverdue, true);
  assert.equal(Model.computeGlowState(s, cfg, false).mode, "break_cyan");

  // Switching to standing for 60s clears sitting streak and credits a break
  s.mode = "standing";
  let completed = false;
  for (let sec = 0; sec < 65; sec++) {
    const ev = Model.tickErgonomics(s, cfg, true, BASE_NOW + 3600000 + sec * 1000);
    if (ev.some((e) => e.type === "break_completed" && e.source === "standing")) completed = true;
  }
  assert.equal(completed, true);
  assert.equal(s.sittingStreakSec, 0);
  assert.equal(s.sitBreakOverdue, false);
}

// 4. Away during idle/lock or laptop suspend resets sitting streak & eye timer
{
  const s = Model.createState();
  const cfg = { ...Model.defaultSettings(), sittingLimitMinutes: 45, breakDurationMinutes: 5 };
  s.present = true;
  s.mode = "seated";

  let t = BASE_NOW;
  for (let sec = 0; sec < 20 * 60; sec++) {
    Model.tickErgonomics(s, cfg, true, t, false);
    t += 1000;
  }
  assert.equal(Math.round(s.sittingStreakSec), 20 * 60);

  // User locks screen / goes idle for 6 minutes (camera paused: activeMonitoring=false, userAway=true)
  let resetFired = false;
  for (let sec = 0; sec < 6 * 60; sec++) {
    const ev = Model.tickErgonomics(s, cfg, false, t, true);
    if (ev.some((e) => e.type === "break_completed" && e.source === "idle_or_lock")) resetFired = true;
    t += 1000;
  }
  assert.equal(resetFired, true, "Lock/idle longer than break duration must reset sitting streak");
  assert.equal(s.sittingStreakSec, 0);
  assert.equal(s.eyeElapsedSec, 0);

  // Laptop suspend / 15-minute wall-clock jump also resets sitting streak without inflating seated time
  s.present = true;
  s.awayDurationSec = 0;
  for (let sec = 0; sec < 10 * 60; sec++) {
    Model.tickErgonomics(s, cfg, true, t, false);
    t += 1000;
  }
  assert.equal(Math.round(s.sittingStreakSec), 10 * 60);
  t += 15 * 60 * 1000;
  const wakeEv = Model.tickErgonomics(s, cfg, true, t, false);
  assert.ok(wakeEv.some((e) => e.type === "break_completed" && e.source === "suspend"));
  assert.equal(s.sittingStreakSec, 0);
}

// 5. Active neck stretching motion triggers relaxing green glow instead of posture warning
{
  const s = Model.createState();
  const cfg = Model.defaultSettings();
  let t = BASE_NOW;
  const sequence = [
    { tilt: 2, turtle: 3, slouch: 2 },
    { tilt: 14, turtle: 6, slouch: 4 },
    { tilt: 3, turtle: 12, slouch: 3 },
    { tilt: 16, turtle: 5, slouch: 8 }
  ];
  for (const m of sequence) {
    Model.applyFrame(
      s,
      {
        present: true,
        calibrated: true,
        eval: {
          isBad: true,
          primaryIssue: "tilt",
          issues: ["tilt"],
          severity: 1.4,
          meters: {
            tilt: { value: m.tilt, score: 1.3, unit: "deg" },
            turtleNeck: { value: m.turtle, score: 0.4, unit: "%" },
            slouch: { value: m.slouch, score: 0.3, unit: "%" },
            proximity: { value: 0, score: 0, unit: "%" }
          }
        }
      },
      cfg,
      0.9,
      t
    );
    t += 900;
  }
  assert.equal(s.postureStage, "stretching");
  assert.equal(Model.computeGlowState(s, cfg, false).mode, "stretch_green");
}

// 6. Markup neutralization regression check (per Omarchy plugin UI safety rules)
{
  const evil = '<img src="https://example.invalid/tracker"> <b>hello</b>\nworld';
  const safe = Model.sanitizeText(evil, 120);
  assert.ok(!safe.includes("<") && !safe.includes(">"));
}

// 7. Stored baselines: only usable modes count as calibrated
{
  const good = { shoulderWidth: 0.3, headToShoulderRatio: 0.5, neckLengthNorm: 0.4, noseY: 0.3, shoulderMidY: 0.5 };
  assert.deepEqual(Model.validBaselines({ seated: { shoulderWidth: 1 }, standing: good, lying: good }), { standing: good });
  assert.deepEqual(Model.validBaselines({ seated: { ...good, eyeRollDeg: null } }), {});
  assert.deepEqual(Model.validBaselines({ seated: { ...good, noseY: "0.3" } }), {});
  assert.deepEqual(Model.validBaselines(JSON.parse('{"seated": {"shoulderWidth": 0.3, "headToShoulderRatio": 0.5, "neckLengthNorm": 0.4, "noseY": 1e400, "shoulderMidY": 0.5}}')), {});
  assert.deepEqual(Model.validBaselines({ seated: { ...good, shoulderTiltDeg: 2 } }), { seated: { ...good, shoulderTiltDeg: 2 } });
  assert.deepEqual(Model.validBaselines(null), {});
}

// 8. Restored stats: partial or damaged days are normalized
{
  const key = Model.dateKeyFor(BASE_NOW);
  const pruned = Model.pruneStats({ days: { [key]: { breaksTaken: 2, goodSec: "x", badSec: -5 } } }, BASE_NOW);
  assert.deepEqual(pruned.days[key], { ...Model.emptyDay(), breaksTaken: 2 });
  const s = Model.createState();
  s.stats = Model.pruneStats({ days: { [key]: {} } }, BASE_NOW);
  s.sittingStreakSec = 600; // a break only counts after sitting a while
  Model.markBreakTaken(s, BASE_NOW);
  assert.equal(s.stats.days[key].breaksTaken, 1);
}

// 9. Setup drift: only a sustained shift prompts, once, then cools down
{
  const s = Model.createState();
  const f = (shifted) => ({ present: true, calibrated: true, setupShifted: shifted });
  const run = (from, secs, shifted) => {
    let fired = 0;
    for (let t = from; t < from + secs; t++) if (Model.trackSetupDrift(s, f(shifted), BASE_NOW + t * 1000)) fired++;
    return fired;
  };
  assert.equal(run(0, 50, true), 0, "50 s shifted is not enough");
  assert.equal(run(50, 3, false), 0, "a brief return doesn't reset");
  assert.equal(run(53, 15, true), 1, "sustained shift prompts once");
  Model.markDriftPromptShown(s, BASE_NOW + 68 * 1000);
  assert.equal(run(68, 120, true), 0, "cooldown after the prompt is shown: no repeat");
  const q = Model.createState();
  for (let i = 0; i < 62; i++) Model.trackSetupDrift(q, f(true), BASE_NOW + i * 1000);
  // Prompt queued but never shown: a later sustained shift can prompt again.
  let again = false;
  for (let i = 62; i < 200; i++) again = Model.trackSetupDrift(q, f(true), BASE_NOW + i * 1000) || again;
  assert.equal(again, true, "unseen prompt doesn't start the cooldown");

  const t = Model.createState();
  for (let i = 0; i < 40; i++) Model.trackSetupDrift(t, f(true), BASE_NOW + i * 1000);
  for (let i = 40; i < 50; i++) Model.trackSetupDrift(t, f(false), BASE_NOW + i * 1000);
  let fired = false;
  for (let i = 50; i < 100; i++) fired = Model.trackSetupDrift(t, f(true), BASE_NOW + i * 1000) || fired;
  assert.equal(fired, false, "8 s back in place restarts the 60 s timer");

  const u = Model.createState();
  for (let i = 0; i < 60; i++) Model.trackSetupDrift(u, f(true), BASE_NOW + i * 1000);
  Model.resetSetupDrift(u);
  assert.equal(Model.trackSetupDrift(u, f(true), BASE_NOW + 61000), false, "recalibration resets");
  assert.equal(Model.trackSetupDrift(u, { present: true, calibrated: true }, BASE_NOW + 62000), false, "no flag, no drift");
}

// 10. Facing another screen: not away, no alerts, recovers on return
{
  const s = Model.createState();
  const cfg = Model.defaultSettings();
  const bad = { present: true, calibrated: true, eval: { isBad: true, primaryIssue: "slouch", issues: ["slouch"], severity: 1.3 } };
  const away = { present: true, calibrated: true, lookingAway: true };
  for (let i = 0; i < 30; i++) Model.applyFrame(s, bad, cfg, 1.0, BASE_NOW + i * 1000);
  assert.equal(s.postureStage, "amber");
  Model.applyFrame(s, away, cfg, 1.0, BASE_NOW + 30000);
  assert.equal(s.postureStage, "amber", "a short glance keeps the stage");
  for (let i = 31; i < 300; i++) Model.applyFrame(s, away, cfg, 1.0, BASE_NOW + i * 1000);
  assert.equal(s.postureStage, "elsewhere");
  assert.equal(s.present, true, "still at the desk");
  assert.equal(s.badDurationSec, 0);
  assert.deepEqual(Model.tickErgonomics(s, cfg, true, BASE_NOW + 300000, false).filter(e => e.type === "break_completed"), []);
  Model.applyFrame(s, bad, cfg, 1.0, BASE_NOW + 301000);
  assert.equal(s.postureStage, "grace", "posture tracking resumes from scratch");
  assert.equal(s.elsewhereSec, 0);
}

// 11. Review regressions: glances, gaps and in-place frames
{
  const cfg = Model.defaultSettings();
  const bad = { present: true, calibrated: true, eval: { isBad: true, primaryIssue: "slouch", issues: ["slouch"], severity: 1.3 } };
  const glance = { present: true, calibrated: true, lookingAway: true };
  // Brief glances pause, not reset, escalation.
  const s = Model.createState();
  let t = 0;
  for (; t < 30; t++) Model.applyFrame(s, bad, cfg, 1.0, BASE_NOW + t * 1000);
  const before = s.badDurationSec;
  for (let k = 0; k < 10; k++) {
    Model.applyFrame(s, glance, cfg, 1.0, BASE_NOW + t++ * 1000);
    Model.applyFrame(s, bad, cfg, 1.0, BASE_NOW + t++ * 1000);
  }
  assert.ok(s.badDurationSec > before, "glances must not reset bad duration");
  assert.notEqual(s.postureStage, "grace");
  // Leaving the frame clears the glance timer.
  const g = Model.createState();
  for (let i = 0; i < 3; i++) Model.applyFrame(g, glance, cfg, 1.0, BASE_NOW + i * 1000);
  Model.applyFrame(g, { present: false }, cfg, 1.0, BASE_NOW + 4000);
  Model.applyFrame(g, glance, cfg, 1.0, BASE_NOW + 5000);
  assert.notEqual(g.postureStage, "elsewhere", "separate glances don't add up");

  const f = (shifted) => ({ present: true, calibrated: true, setupShifted: shifted });
  // A gap (camera paused) restarts the drift episode.
  const d = Model.createState();
  for (let i = 0; i <= 55; i++) assert.equal(Model.trackSetupDrift(d, f(true), BASE_NOW + i * 1000), false);
  // Camera paused 60 s; 10 s of shifted frames afterwards would cross the
  // threshold only if the 55 s from before the pause were kept.
  let afterPause = false;
  for (let i = 0; i < 10; i++) afterPause = Model.trackSetupDrift(d, f(true), BASE_NOW + (116 + i) * 1000) || afterPause;
  assert.equal(afterPause, false, "a pause restarts the drift episode");
  // No prompt on an in-place frame.
  const e = Model.createState();
  for (let i = 0; i < 58; i++) Model.trackSetupDrift(e, f(true), BASE_NOW + i * 1000);
  let fired = false;
  for (let i = 58; i < 63; i++) fired = Model.trackSetupDrift(e, f(false), BASE_NOW + i * 1000) || fired;
  assert.equal(fired, false, "back in place must not prompt");
}

// 12. Sparse shifted frames don't add up to drift; glances drop mode switches
{
  const f = (shifted) => ({ present: true, calibrated: true, setupShifted: shifted });
  const s = Model.createState();
  let fired = false;
  for (let t = 0; t < 300; t++) fired = Model.trackSetupDrift(s, f(t % 7 === 0), BASE_NOW + t * 1000) || fired;
  assert.equal(fired, false, "one shifted frame per 7 s is not drift");

  const cfg = Model.defaultSettings();
  const m = Model.createState();
  const standing = { present: true, calibrated: true, suggestedMode: "standing", eval: { isBad: false, issues: [], severity: 0 } };
  for (let i = 0; i < 5; i++) Model.applyFrame(m, standing, cfg, 1.0, BASE_NOW + i * 1000);
  Model.applyFrame(m, { present: true, calibrated: true, lookingAway: true }, cfg, 1.0, BASE_NOW + 6000);
  const ev = Model.applyFrame(m, standing, cfg, 1.0, BASE_NOW + 7000);
  assert.equal(ev.filter(e => e.type === "mode_switched").length, 0, "hold restarts after a glance");
}

// 13. Out-of-view time isn't credited; back-in-place is reported
{
  const f = (shifted) => ({ present: true, calibrated: true, setupShifted: shifted });
  const s = Model.createState();
  let fired = false;
  // 1 s shifted + 2 s out of view, repeated: only ~1/3 of wall time observed shifted.
  for (let t = 0; t < 120; t += 3) {
    fired = Model.trackSetupDrift(s, f(true), BASE_NOW + t * 1000) || fired;
    fired = Model.trackSetupDrift(s, f(true), BASE_NOW + (t + 1) * 1000) || fired;
    Model.trackSetupDrift(s, { present: false }, BASE_NOW + (t + 2) * 1000);
  }
  assert.equal(fired, false, "gaps out of view don't count toward drift");
  const b = Model.createState();
  for (let i = 0; i < 9; i++) Model.trackSetupDrift(b, f(false), BASE_NOW + i * 1000);
  assert.equal(Model.setupBackInPlace(b, BASE_NOW + 8000), true);
  assert.equal(Model.setupBackInPlace(Model.createState(), BASE_NOW), false);
  const g = Model.createState();
  Model.trackSetupDrift(g, f(false), BASE_NOW);
  for (let i = 1; i < 10; i++) Model.trackSetupDrift(g, { present: true, calibrated: true, lookingAway: true }, BASE_NOW + i * 1000);
  assert.equal(Model.setupBackInPlace(g, BASE_NOW + 10000), false, "unobserved time isn't recovery");
}

// 14. Glances interleaved with a shifted setup still add up to drift
{
  const f = (shifted) => ({ present: true, calibrated: true, setupShifted: shifted });
  const away = { present: true, calibrated: true, lookingAway: true };
  const s = Model.createState();
  let fired = false;
  // 2 s shifted, 1 s glance, repeated: 1 s per cycle is between two
  // consecutive shifted frames, so 60 s of it accrue over ~180 s.
  for (let t = 0; t < 300 && !fired; t += 3) {
    fired = Model.trackSetupDrift(s, f(true), BASE_NOW + t * 1000) || fired;
    fired = Model.trackSetupDrift(s, f(true), BASE_NOW + (t + 1) * 1000) || fired;
    Model.trackSetupDrift(s, away, BASE_NOW + (t + 2) * 1000);
  }
  assert.equal(fired, true, "glances don't restart a drift episode");
  // Alternating shifted and glance frames never have two consecutive shifted
  // observations, so no amount of it adds up to drift.
  const g = Model.createState();
  let early = false;
  for (let t = 0; t < 600; t += 2) {
    early = Model.trackSetupDrift(g, f(true), BASE_NOW + t * 1000) || early;
    Model.trackSetupDrift(g, away, BASE_NOW + (t + 1) * 1000);
  }
  assert.equal(early, false, "glance time doesn't count as shifted");
  // A long glance (past the 15 s unobserved reset) keeps earlier shifted
  // time but earns none itself.
  const h = Model.createState();
  for (let t = 0; t <= 59; t++) assert.equal(Model.trackSetupDrift(h, f(true), BASE_NOW + t * 1000), false);
  for (let t = 60; t <= 80; t++) Model.trackSetupDrift(h, away, BASE_NOW + t * 1000);
  assert.equal(Model.trackSetupDrift(h, f(true), BASE_NOW + 81000), false, "the glance isn't credited");
  assert.equal(Model.trackSetupDrift(h, f(true), BASE_NOW + 82000), true, "time before the glance is kept");
}

// 15. A closed shutter credits neither away time nor sitting
{
  const cfg = Model.defaultSettings();
  assert.equal(cfg.cameraFovDeg, 70);
  assert.equal(Model.mergeSettings({ cameraFovDeg: 500 }).cameraFovDeg, 120);
  assert.equal(Model.mergeSettings({ cameraFovDeg: "x" }).cameraFovDeg, 70);
  const good = { present: true, calibrated: true, eval: { isBad: false, issues: [], severity: 0 } };
  const s = Model.createState();
  // 10 min seated...
  for (let t = 0; t < 600; t++) {
    Model.applyFrame(s, good, cfg, 1.0, BASE_NOW + t * 1000);
    Model.tickErgonomics(s, cfg, true, BASE_NOW + t * 1000, false);
  }
  const streak = s.sittingStreakSec;
  assert.ok(streak >= 590);
  // ...then absent for 4 min, then the shutter closes for 10 min.
  for (let t = 600; t < 840; t++) {
    Model.applyFrame(s, { present: false }, cfg, 1.0, BASE_NOW + t * 1000);
    Model.tickErgonomics(s, cfg, true, BASE_NOW + t * 1000, false);
  }
  s.postureStage = "red";
  s.countedRedThisEpisode = true;
  Model.markCameraBlocked(s);
  let ev = [];
  for (let t = 840; t < 1440; t++) ev = ev.concat(Model.tickErgonomics(s, cfg, false, BASE_NOW + t * 1000, false));
  assert.equal(ev.filter(e => e.type === "break_completed").length, 0);
  assert.equal(s.sittingStreakSec, streak, "the sitting streak is held, not reset");
  assert.equal(s.awayDurationSec, 0, "away time doesn't carry across a closed shutter");
  assert.equal(s.postureStage, "good", "an earlier alert doesn't resume");
  assert.equal(s.countedRedThisEpisode, false);
  // Shutter opens, still absent: only a full fresh absence completes the break.
  let early = [], full = [];
  for (let t = 1441; t < 1441 + 290; t++) {
    Model.applyFrame(s, { present: false }, cfg, 1.0, BASE_NOW + t * 1000);
    early = early.concat(Model.tickErgonomics(s, cfg, true, BASE_NOW + t * 1000, false));
  }
  assert.equal(early.filter(e => e.type === "break_completed").length, 0, "pre-shutter absence isn't counted");
  for (let t = 1731; t < 1760; t++) {
    Model.applyFrame(s, { present: false }, cfg, 1.0, BASE_NOW + t * 1000);
    full = full.concat(Model.tickErgonomics(s, cfg, true, BASE_NOW + t * 1000, false));
  }
  assert.equal(full.filter(e => e.type === "break_completed").length, 1);
}

// 16. A sustained lid tilt prompts after a few seconds, once per cooldown
{
  const tilted = { present: true, calibrated: true, cameraTilted: true };
  const level = { present: true, calibrated: true, cameraTilted: false };
  const s = Model.createState();
  let fired = 0;
  for (let t = 0; t <= 4; t++) fired += Model.trackCameraTilt(s, tilted, BASE_NOW + t * 1000) ? 1 : 0;
  assert.equal(fired, 0, "a brief tilt isn't enough");
  fired += Model.trackCameraTilt(s, tilted, BASE_NOW + 5000) ? 1 : 0;
  assert.equal(fired, 1);
  // A level frame restarts the hold.
  const r = Model.createState();
  for (let t = 0; t < 4; t++) Model.trackCameraTilt(r, tilted, BASE_NOW + t * 1000);
  Model.trackCameraTilt(r, level, BASE_NOW + 4000);
  let again = false;
  for (let t = 5; t < 9; t++) again = Model.trackCameraTilt(r, tilted, BASE_NOW + t * 1000) || again;
  assert.equal(again, false, "level frames restart the hold");
  // A gap in frames (camera paused) restarts it too.
  const g = Model.createState();
  for (let t = 0; t < 4; t++) Model.trackCameraTilt(g, tilted, BASE_NOW + t * 1000);
  assert.equal(Model.trackCameraTilt(g, tilted, BASE_NOW + 60000), false);
  // The shared drift cooldown applies.
  const c = Model.createState();
  Model.markDriftPromptShown(c, BASE_NOW);
  let cool = false;
  for (let t = 0; t < 30; t++) cool = Model.trackCameraTilt(c, tilted, BASE_NOW + t * 1000) || cool;
  assert.equal(cool, false, "no tilt prompt during the drift cooldown");
  // A baseline or mode change restarts the hold (it belongs to the old baseline).
  const m = Model.createState();
  for (let t = 0; t < 4; t++) Model.trackCameraTilt(m, tilted, BASE_NOW + t * 1000);
  Model.resetSetupDrift(m);
  assert.equal(Model.trackCameraTilt(m, tilted, BASE_NOW + 5000), false);
  // A shutter closure restarts it as well.
  const b = Model.createState();
  for (let t = 0; t < 4; t++) Model.trackCameraTilt(b, tilted, BASE_NOW + t * 1000);
  Model.markCameraBlocked(b);
  assert.equal(Model.trackCameraTilt(b, tilted, BASE_NOW + 5000), false, "the shutter breaks the hold");
}

// 17. Shoulders out of view: no verdict, its own stage, recovers
{
  const s = Model.createState();
  const cfg = Model.defaultSettings();
  const red = { present: true, calibrated: true, eval: { isBad: true, primaryIssue: "turtleNeck", issues: ["turtleNeck"], severity: 2 } };
  const cut = { present: true, calibrated: true, outOfFrame: true };
  for (let i = 0; i < 10; i++) Model.applyFrame(s, cut, cfg, 1.0, BASE_NOW + i * 1000);
  assert.equal(s.postureStage, "outOfFrame");
  assert.deepEqual(s.issues, [], "no turtle neck from a guessed shoulder line");
  assert.equal(s.present, true);
  Model.applyFrame(s, red, cfg, 1.0, BASE_NOW + 11000);
  assert.notEqual(s.postureStage, "outOfFrame", "back in view: tracking resumes");
}


// 18. Saved setups: history kept on recalibration, recognised after a steady match
{
  const B = (o) => Object.assign({ shoulderWidth: 0.47, headToShoulderRatio: 0.4, neckLengthNorm: 0.5, noseY: 0.5, shoulderMidY: 0.78, shoulderMidX: 0.5 }, o);
  const home = B({});
  const office = B({ shoulderMidX: 0.3, shoulderMidY: 0.6, shoulderWidth: 0.35 });
  let h = Model.emptySetupHistory();
  h = Model.pushSetupHistory(h, "seated", null, home, BASE_NOW);
  assert.equal(h.seated.length, 0, "first calibration: nothing to keep");
  h = Model.pushSetupHistory(h, "seated", home, office, BASE_NOW);
  assert.equal(h.seated.length, 1);
  assert.deepEqual(h.seated[0].baseline, home);
  h = Model.pushSetupHistory(h, "seated", office, B({ shoulderMidX: 0.31, shoulderMidY: 0.61, shoulderWidth: 0.36 }), BASE_NOW + 1);
  assert.equal(h.seated.length, 1, "a retake at the same spot isn't a new setup");
  // Recalibrating at a saved spot drops that saved copy.
  const h2 = Model.pushSetupHistory(h, "seated", office, B({ shoulderMidX: 0.51 }), BASE_NOW + 2);
  assert.equal(h2.seated.length, 1);
  assert.deepEqual(h2.seated[0].baseline, office);
  // Capped, newest first, unique ids.
  let c = Model.emptySetupHistory();
  let prev = null;
  for (let i = 0; i < 8; i++) {
    const b = B({ shoulderMidX: 0.1 + i * 0.1 });
    c = Model.pushSetupHistory(c, "standing", prev, b, BASE_NOW);
    prev = b;
  }
  assert.equal(c.standing.length, 5);
  assert.equal(c.standing[0].baseline.shoulderMidX.toFixed(1), "0.7");
  assert.equal(new Set(c.standing.map(e => e.id)).size, 5);
  // Taking a saved setup swaps it with the active baseline.
  const id = h.seated[0].id;
  const t = Model.takeSetup(h, { seated: office }, "seated", id, BASE_NOW + 5);
  assert.deepEqual(t.baseline, home);
  assert.equal(t.history.seated.length, 1);
  assert.deepEqual(t.history.seated[0].baseline, office);
  assert.equal(Model.takeSetup(h, { seated: office }, "seated", 12345, BASE_NOW), null);
  assert.equal(Model.setupsForWorker(t.history).length, 1);
  // Junk in the stored file is dropped.
  const v = Model.validSetupHistory({ seated: [{ id: 1, baseline: home }, { id: 1, baseline: home }, { id: "x", baseline: home }, { id: 2, baseline: { shoulderWidth: 1 } }], standing: "nope" });
  assert.equal(v.seated.length, 1);
  assert.deepEqual(v.standing, []);
  assert.deepEqual(Model.validSetupHistory(null), { seated: [], standing: [] });
  const legacy = Object.assign({}, home); delete legacy.shoulderMidX;
  assert.equal(Model.pushSetupHistory(Model.emptySetupHistory(), "seated", legacy, office, BASE_NOW).seated.length, 0,
    "a calibration without a position can't be recognised: not kept");

  // Recognition needs a steady match.
  const match = { present: true, calibrated: true, setupShifted: true, setupMatch: { mode: "seated", id: 7 } };
  const s = Model.createState();
  let got = null;
  for (let i = 0; i <= 14 && !got; i++) got = Model.trackSetupMatch(s, match, BASE_NOW + i * 1000);
  assert.equal(got, null, "not before 15 s");
  got = Model.trackSetupMatch(s, match, BASE_NOW + 15000);
  assert.deepEqual(got, { mode: "seated", id: 7 });
  // A different setup restarts; a glance doesn't credit time; a long gap resets.
  const r = Model.createState();
  for (let i = 0; i < 10; i++) Model.trackSetupMatch(r, match, BASE_NOW + i * 1000);
  Model.trackSetupMatch(r, Object.assign({}, match, { setupMatch: { mode: "seated", id: 8 } }), BASE_NOW + 10000);
  got = null;
  for (let i = 11; i < 20 && !got; i++) got = Model.trackSetupMatch(r, match, BASE_NOW + i * 1000);
  assert.equal(got, null, "switching setups restarts the count");
  const g = Model.createState();
  for (let i = 0; i < 10; i++) Model.trackSetupMatch(g, match, BASE_NOW + i * 1000);
  assert.equal(Model.trackSetupMatch(g, match, BASE_NOW + 40000), null, "a gap restarts");
  const a = Model.createState();
  for (let i = 0; i < 10; i++) Model.trackSetupMatch(a, match, BASE_NOW + i * 1000);
  Model.trackSetupMatch(a, { present: true, calibrated: true, lookingAway: true }, BASE_NOW + 10000);
  got = null;
  for (let i = 11; i <= 15 && !got; i++) got = Model.trackSetupMatch(a, match, BASE_NOW + i * 1000);
  assert.equal(got, null, "the glance interval isn't credited");
  // A baseline or mode change restarts it.
  const z = Model.createState();
  for (let i = 0; i < 14; i++) Model.trackSetupMatch(z, match, BASE_NOW + i * 1000);
  Model.resetSetupDrift(z);
  assert.equal(Model.trackSetupMatch(z, match, BASE_NOW + 15000), null);
}

console.log("PostureModel.js tests passed (18 suites)");
