// web/alarms.js: what raises an alarm, what must not, the tone, the voice and the acknowledgement.
import test, { describe, beforeEach } from "node:test";
import assert from "node:assert/strict";
import { openFly, page, state, advance, clock, DOWN, T0 } from "./leaflet_fly.mjs";
import { readFileSync } from "node:fs";
import CATALOG from "../../web/locales/tr.js";

// ---------------------------------------------------------------- fake audio
let tones, spoken, voices, allowed;
class Param { setValueAtTime() {} linearRampToValueAtTime() {} }
class FakeAudio {
  constructor() { this.state = allowed ? "running" : "suspended"; this.currentTime = 0; }
  async resume() { if (allowed) this.state = "running"; }
  createGain() { return { gain: new Param(), connect: () => ({}) }; }
  createOscillator() { return { frequency: {}, connect: (g) => g, start: (t) => tones.push([clock.now, t]), stop() {} }; }
}
const EN = { lang: "en-US", name: "English", localService: true }, TR = { lang: "tr-TR", name: "Turkish", localService: true };
function audio() {
  tones = []; spoken = []; voices = [EN, TR]; allowed = true;
  globalThis.AudioContext = FakeAudio;
  globalThis.SpeechSynthesisUtterance = class { constructor(text) { this.text = text; } };
  globalThis.speechSynthesis = { getVoices: () => voices, speak: (u) => spoken.push(u.text), cancel() {} };
}

let F;
const fly = (over = {}, tel = {}) => state({ armed: true, foreign_mode: null, ...over }, { system_status: 4, ...tel });
const chips = () => F.$$("#alarm-strip .al").map((e) => e.textContent);
const open = async (st = fly(), opts = {}) => { F = await openFly({ st, ...opts }); await F.poll(); tones.length = spoken.length = 0; };
const show = async (st, ms = 2000) => { F.st = st; await advance(ms); };
const msg = (text, sev = "CRIT", t = clock.now) => ({ t: T0 / 1000 + t, sev, text });
const beeps = () => new Set(tones.map(([at]) => at)).size;          // one per series of tones
const ack = () => F.click("#alarm-strip button");

beforeEach(audio);

const SEVERITY = readFileSync(new URL("../../app/flight.py", import.meta.url), "utf8").match(/^SEVERITY = \[(.*)\]$/m)[1].match(/\w+/g);
describe("what the message of a vehicle means", async () => {
  audio(); F = await openFly({ st: state() });
  const { classify } = await F.mod("alarms.js");
  for (const [sev, text, want] of [
    ["NOTICE", "Circle fence breached", "Geofence breached"], ["WARN", "Radio Failsafe - Continuing Auto", "Failsafe"], ["CRIT", "EKF Failsafe: changed to LAND Mode", "Failsafe"],
    ["WARN", "Battery 1 is critical 13.20V used 4100 mAh", "Battery critical"], ["WARN", "Battery 1 is low 14.00V used 3000 mAh", "Battery low"],
    ["EMERG", "Crash: Disarming: AngErr=60>30", "Critical message from the vehicle"], ["CRIT", "GPS Glitch or Compass error", "Critical message from the vehicle"],
    ["CRIT", "EKF Failsafe Cleared", null], ["CRIT", "Glitch cleared", null], ["NOTICE", "Fence breach cleared", null], ["WARN", "Throttle failsafe off", null],
    ["CRIT", "Vibration compensation OFF", null], ["CRIT", "PreArm: Compass not calibrated", null], ["INFO", "Mission: 3 WP", null], ["WARN", "EKF primary changed:1", null],
  ]) test(`${sev}: ${text}`, () => { assert.ok(SEVERITY.includes(sev)); assert.equal(classify({ sev, text })?.[1] ?? null, want); });
  test("the names are those of the server: the first three are critical, the fourth a notice, the rest nothing", () =>
    assert.deepEqual(SEVERITY.map((sev) => classify({ sev, text: "x" })?.[0]), [true, true, true, false, undefined, undefined, undefined, undefined]));
});

describe("old data", () => {
  test("values that stop in flight sound and are spoken until they come again; the banner says which", async () => {
    await open(); await show(fly({ silent: { attitude: 6, position: 6 } }), 6000);
    assert.ok(beeps() >= 2); assert.ok(spoken.some((s) => /No new data from the vehicle/.test(s))); assert.deepEqual(chips(), []);
    await show(fly({ silent: {} }), 7000); tones.length = 0; await advance(5000); assert.equal(beeps(), 0);
  });
  for (const [name, st] of [["on the ground", fly({ armed: false, silent: { attitude: 6 } })], ["what never came", fly({ silent: { gps: null } })]])
    test(`${name}: no alarm`, async () => { await open(st); await show(st, 6000); assert.equal(beeps(), 0); });
});

describe("conditions", () => {
  for (const [name, st, want] of [
    ["failsafe", fly({}, { system_status: 5 }), ["FAILSAFE"]],
    ["GPS lost", fly({}, { fix: 1 }), ["GPS LOST"]],
    ["battery critical", fly({}, { battery: 19 }), ["BATTERY CRITICAL: 19 %"]],
    ["battery low", fly({}, { battery: 29 }), ["Battery low: 29 %"]],
    ["two at once, the critical one first", fly({}, { battery: 29, system_status: 6 }), ["FAILSAFE", "Battery low: 29 %"]],
    ["nothing", fly(), []], ["at the limit", fly({}, { battery: 30 }), []], ["battery unknown", fly({}, { battery: null }), []],
  ]) test(name, async () => {
    await open(); await show(st);
    assert.deepEqual(chips(), want); assert.equal(tones.length > 0, want.length > 0); assert.equal(spoken.length > 0, want.length > 0);
    assert.equal(F.$("#alarm-strip").hidden, !want.length);
  });
  test("a bad EKF counts after two seconds, a short glitch does not", async () => {
    await open(); await show(fly({}, { ekf_ok: false }), 1500); assert.deepEqual(chips(), []);
    await show(fly()); assert.equal(tones.length, 0);
    await show(fly({}, { ekf_ok: false }), 8000); assert.deepEqual(chips(), ["EKF ERROR"]);
  });
  test("on the ground nothing sounds, whatever the values are", async () => {
    await open(state()); await show(state({ messages: [msg("EKF variance")] }, { fix: 0, ekf_ok: false, battery: 3, system_status: 5 }), 6000);
    assert.deepEqual(chips(), []); assert.equal(tones.length + spoken.length, 0);
  });
  test("flying without GPS from the start is no alarm", async () => {
    await open(state({ home: null }, { fix: 0, ekf_ok: false })); await show(fly({ home: null }, { fix: 0, ekf_ok: false }), 6000);
    assert.deepEqual(chips(), []);
  });
  test("GPS and EKF were lost before the page was opened", async () => {
    await open(fly({}, { fix: 1, ekf_ok: false })); await show(fly({}, { fix: 1, ekf_ok: false }), 6000);
    assert.deepEqual(chips(), ["GPS LOST", "EKF ERROR"]); assert.ok(beeps());
  });
  test("a battery at the limit does not come and go", async () => {
    await open();
    for (const battery of [29, 30, 29, 31, 29]) await show(fly({}, { battery }), 1000);
    assert.equal(beeps(), 1);
  });
  test("a replay is silent", async () => {
    await open(); await show(fly({ replay: { file: "x" } }, { system_status: 5 })); assert.equal(tones.length, 0); assert.deepEqual(chips(), []);
  });
});

describe("the link", () => {
  test("lost in flight: sounds until it is acknowledged, the red banner says the rest", async () => {
    await open(); await show(fly({ connected: false, link_age_s: 6 }), 9000);
    assert.equal(beeps(), 3); assert.deepEqual(spoken, ["Vehicle link lost"]); assert.deepEqual(chips(), []);
    assert.match(F.text("#link-banner"), /VEHICLE LINK LOST/); assert.equal(F.$("#alarm-strip").hidden, false);
    await ack(); tones.length = 0; await advance(20000);
    assert.equal(tones.length, 0); assert.equal(F.$("#alarm-strip").hidden, true);
  });
  test("lost on the ground, or closed on purpose in flight: nothing", async () => {
    await open(state()); await show(state({ connected: false, link_age_s: 9 }), 5000); assert.equal(tones.length, 0);
    await show(fly()); await show(fly({ connected: false, link_age_s: null, armed: false }), 5000); assert.equal(tones.length, 0);
  });
  test("comes back and is lost again within seconds: the acknowledgement stays; much later it is a new alarm", async () => {
    const lost = fly({ connected: false, link_age_s: 6 });
    await open(); await show(lost); await ack(); await show(fly(), 2000); tones.length = 0; await show(lost, 5000); assert.equal(tones.length, 0);
    await show(fly(), 8000); await show(lost); assert.ok(tones.length);
  });
  test("the server dies in flight and starts again: not connected must not look like a normal start", async () => {
    let down = false;
    await open(fly(), { routes: { "GET /api/flight": () => (down ? DOWN() : F?.st ?? fly()) } });
    down = true; await advance(4500);
    assert.ok(tones.length); assert.match(spoken.join(), /server is not answering/); assert.deepEqual(chips(), []);
    down = false; await show(state({ connected: false, link_age_s: null, mode: null }, {}), 3000);
    assert.deepEqual(chips(), ["The ground station was restarted: NOT CONNECTED to the vehicle"]); assert.match(spoken.join(), /Not connected/);
    await ack(); await advance(8000); assert.equal(F.$("#alarm-strip").hidden, true);
  });
});

describe("things that happen", () => {
  test("messages from before the page was loaded are old news", async () => {
    await open(fly({ messages: [msg("EKF variance", "CRIT", 0)], foreign_mode: { n: 3, from: "AUTO", to: "RTL" } }));
    await advance(5000); assert.deepEqual(chips(), []); assert.equal(tones.length, 0);
  });
  test("a critical message stays until it is acknowledged, its tone ends by itself", async () => {
    await open(); const messages = [msg("EKF variance")];
    await show(fly({ messages }), 60000);
    assert.deepEqual(chips(), ["EKF variance"]); assert.ok(beeps() >= 7 && beeps() <= 9, String(beeps()));
    await ack(); assert.deepEqual(chips(), []); await advance(3000); assert.equal(F.$("#alarm-strip").hidden, true);
  });
  test("six critical messages at once: none goes away unseen, notices make room", async () => {
    await open(); const crit = ["Battery 1 is critical", "Battery Failsafe", "EKF variance", "GPS Glitch", "Compass error", "Hard landing"];
    await show(fly({ messages: [...crit.map((t) => msg(t)), ...[1, 2, 3, 4, 5, 6].map((i) => msg(`remark ${i}`, "ERROR"))] }));
    for (const t of crit) assert.ok(chips().includes(t), t);
    await show(fly({ messages: Array.from({ length: 40 }, (_, i) => msg(`fault ${i}`)) })); assert.ok(chips().length <= 12, "the strip must not cover the map");
  });
  test("a message that the vehicle repeats does not come back after the acknowledgement", async () => {
    await open(); let messages = [msg("Potential Thrust Loss (3)", "EMERG")];
    await show(fly({ messages })); await ack(); tones.length = 0;
    for (let i = 0; i < 5; i++) { messages = [...messages, msg("Potential Thrust Loss (3)", "EMERG")]; await show(fly({ messages }), 3000); }
    assert.equal(tones.length, 0); assert.deepEqual(chips(), []);
  });
  test("the crash message arrives after the disarm", async () => {
    await open(); await show(state({ messages: [msg("Crash: Disarming: AngErr=60>30", "EMERG")] }));
    assert.deepEqual(chips(), ["Crash: Disarming: AngErr=60>30"]); assert.ok(tones.length);
  });
  test("a mode that nobody chose here: said once, gone after half a minute", async () => {
    await open(); await show(fly({ mode: "SMART_RTL", foreign_mode: { n: 1, from: "AUTO", to: "SMART_RTL" } }), 15000);
    assert.deepEqual(chips(), ["Mode changed: AUTO → SMART_RTL (not from this screen)"]); assert.deepEqual(spoken, ["Mode SMART RTL"]); assert.equal(beeps(), 1);
    await advance(20000); assert.deepEqual(chips(), []);
  });
  test("a second change within seconds is said again", async () => {
    await open(); await show(fly({ foreign_mode: { n: 1, from: "AUTO", to: "RTL" } })); await show(fly({ foreign_mode: { n: 2, from: "RTL", to: "LAND" } }));
    assert.deepEqual(spoken, ["Mode RTL", "Mode LAND"]); assert.equal(chips().length, 1);
  });
  test("HTML in a message stays text", async () => {
    await open(); await show(fly({ messages: [msg("<img src=x onerror=1>")] })); assert.deepEqual(chips(), ["<img src=x onerror=1>"]); assert.equal(F.$$("#alarm-strip img").length, 0);
  });
});

describe("sound", () => {
  const FS = fly({}, { system_status: 5 });
  test("two alarms within half a second are both spoken", async () => {
    await open(); await show(FS, 300); await show(fly({}, { system_status: 5, battery: 25 }), 2000);
    assert.deepEqual(spoken, ["Failsafe. Battery low, 25 percent"]);
  });
  test("a battery failsafe as ArduPilot sends it: said once each, with what the vehicle does now", async () => {
    await open(); await show(fly({ mode: "RTL", messages: [msg("Battery 1 is low 10.20V used 140 mAh", "WARN"), msg("Battery Failsafe", "WARN")], foreign_mode: { n: 1, from: "AUTO", to: "RTL" } }, { system_status: 5 }));
    assert.deepEqual(spoken, ["Failsafe. Battery low. Mode RTL"]); assert.equal(chips().length, 3); assert.ok(!chips().includes("FAILSAFE"));
    await ack(); assert.deepEqual(chips(), ["FAILSAFE"]);          // still true, but no longer urgent
  });
  test("an EKF failsafe as ArduPilot sends it: what is known is said before 'critical message'", async () => {
    await open(); await show(fly({ mode: "LAND", messages: [msg("EKF variance"), msg("EKF Failsafe: changed to Land Mode")], foreign_mode: { n: 1, from: "GUIDED", to: "LAND" } }));
    assert.deepEqual(spoken, ["Failsafe. Critical message from the vehicle. Mode LAND"]);
  });
  test("before the first click the browser is silent: the strip says so, a click anywhere helps", async () => {
    allowed = false; await open(); await show(FS);
    assert.equal(tones.length, 0); assert.match(F.text("#alarm-strip"), /click anywhere/); assert.equal(F.text("#btn-sound"), "🔇");
    allowed = true; F.fire("#map", "pointerdown"); await advance(5000);
    assert.ok(tones.length); assert.doesNotMatch(F.text("#alarm-strip"), /click anywhere/); assert.equal(F.text("#btn-sound"), "🔊");
  });
  test("the button: the first click only wakes the browser, then it switches off and on, also after a reload", async () => {
    allowed = false; await open(); allowed = true;
    F.fire("#btn-sound", "pointerdown"); await F.click("#btn-sound"); assert.equal(F.text("#btn-sound"), "🔊");
    await advance(2000); F.fire("#btn-sound", "pointerdown"); await F.click("#btn-sound"); assert.equal(F.text("#btn-sound"), "🔇");
    tones.length = 0; await show(FS, 5000); assert.equal(tones.length + spoken.length, 0); assert.match(F.text("#alarm-strip"), /sound is off/);
    assert.equal(JSON.parse(F.window.localStorage.getItem("gcs-alarms-v1")).sound, false);
    await F.click("#btn-sound"); await advance(5000); assert.ok(tones.length);
  });
  test("Turkish voice, or English words with an English voice, or only tones", async () => {
    await open(fly(), { language: "tr", storage: { "gcs-lang": "tr" } }); await show(fly({ connected: false, link_age_s: 6 })); assert.deepEqual(spoken, [CATALOG["Vehicle link lost"]]);
    audio(); voices = [EN]; await open(fly(), { storage: { "gcs-lang": "tr" } }); await show(fly({}, { battery: 25 })); assert.deepEqual(spoken, ["Battery low, 25 percent"]);
    audio(); voices = []; await open(); await show(FS); assert.deepEqual(spoken, []); assert.ok(tones.length);
  });
  test("a browser without any sound still shows the alarms", async () => {
    for (const k of ["AudioContext", "speechSynthesis", "SpeechSynthesisUtterance"]) delete globalThis[k];
    await open(); await show(FS); assert.deepEqual(chips(), ["FAILSAFE"]); await ack(); assert.equal(F.$$("#alarm-strip .acked").length, 1);
  });
  test("damaged settings fall back to the defaults", async () => {
    for (const bad of ['"x"', "[]", '{"low":"a","critical":-5}', '{"low":1e9,"critical":null}', "{"]) {
      audio(); await open(fly(), { raw: { "gcs-alarms-v1": bad } }); await show(fly({}, { battery: 29 })); assert.deepEqual(chips(), ["Battery low: 29 %"], bad);
    }
  });
  test("the limits can be changed in the settings, nonsense is refused", async () => {
    await open(); await F.click("#btn-settings"); await F.click('.set-tabs button[data-tab="alarms"]');
    await F.set('#set-body [data-al="low"]', "50"); await show(fly({}, { battery: 45 })); assert.deepEqual(chips(), ["Battery low: 45 %"]);
    await F.set('#set-body [data-al="low"]', "900"); assert.equal(F.$('#set-body [data-al="low"]').value, "30");
    await F.set('#set-body [data-al="voice"]', false); spoken.length = 0; await show(FS); assert.deepEqual(spoken, []);
  });
  test("a separate window stays silent: the main screen speaks", async () => {
    const P = page({ html: "fly.html" }); P.window.history.replaceState(null, "", "/fly.html?window=hud"); globalThis.location = P.window.location;
    const { initAlarms } = await P.mod("alarms.js"), a = initAlarms({ S: { st: FS, lastOk: clock.now } });
    a.update(); await advance(2000); a.update();
    assert.equal(tones.length + spoken.length, 0); assert.ok(P.$("#btn-sound").hidden && P.$("#alarm-strip").hidden);
  });
});
