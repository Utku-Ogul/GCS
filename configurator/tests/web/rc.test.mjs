// RADIO tab: live bars, flight mode positions, calibration, reversal, options and failsafe, and what is written.
import test, { describe, before, beforeEach } from "node:test";
import assert from "node:assert/strict";
import { page, flush, refuse } from "./leaflet_fly.mjs";

const FS = { 0: "Disabled", 1: "Enabled always RTL", 3: "Enabled always Land" };
const FM = { 0: "Stabilize", 2: "AltHold", 3: "Auto", 5: "Loiter", 6: "RTL", 9: "Land" };
const parameters = (over = {}) => {
  const p = { RCMAP_ROLL: 1, RCMAP_PITCH: 2, RCMAP_THROTTLE: 3, RCMAP_YAW: 4, FLTMODE_CH: 5, FS_THR_ENABLE: 1, FS_THR_VALUE: 975 };
  [0, 2, 3, 5, 6, 9].forEach((v, i) => { p[`FLTMODE${i + 1}`] = v; });
  for (let c = 1; c <= 16; c++) Object.assign(p, { [`RC${c}_MIN`]: 1100, [`RC${c}_MAX`]: 1900, [`RC${c}_TRIM`]: 1500, [`RC${c}_REVERSED`]: 0, [`RC${c}_OPTION`]: 0 });
  Object.assign(p, over);
  return Object.entries(p).filter(([, v]) => v !== undefined).map(([name, value]) => ({ name, value,
    v: name.startsWith("FLTMODE") && name !== "FLTMODE_CH" ? FM : name === "FS_THR_ENABLE" ? FS : name.endsWith("_OPTION") ? { 0: "Do Nothing", 7: "Save WP", 41: "ArmDisarm" } : undefined }));
};

let F, rc, S, toasts;
const sticks = (o) => { for (const [ch, v] of Object.entries(o)) S.status[`RC_CHANNELS.chan${ch}_raw`] = v; rc.onTelemetry(); };
async function open({ params = {}, st = {}, status = {}, routes = {}, html } = {}) {
  F = page({ html, routes: { "GET /api/vehicle/params": () => parameters(params), "POST /api/vehicle/param": (b) => ({ ok: true, name: b.name, value: b.value }), ...routes } });
  toasts = [];
  S = { st: { connected: true, armed: false, firmware: "4.6.3", params_complete: true, ...st }, status };
  const { api } = await F.mod("util.js");
  rc = (await F.mod("rc.js")).initRc({ S, api, toast: (t, c) => toasts.push([t, c]) });
  rc.show(); await flush(); rc.onTelemetry();
}
const written = () => Object.fromEntries(F.server.sent("/api/vehicle/param").map((c) => [c.body.name, c.body.value]));
const slot = () => F.$$(".rc-mode.on").map((e) => Number(e.dataset.slot));
const bar = (ch) => F.$$("#rc-bars .rc-ch")[ch - 1];

describe("flight mode positions (ArduPilot read_6pos_switch)", () => {
  before(() => open());
  for (const [pwm, want] of [[900, 1], [1000, 1], [1165, 1], [1230, 1], [1231, 2], [1295, 2], [1360, 2], [1361, 3], [1425, 3], [1490, 3], [1491, 4], [1555, 4], [1620, 4],
    [1621, 5], [1685, 5], [1749, 5], [1750, 6], [1815, 6], [2000, 6], [2199, 6]]) {
    test(`${pwm} µs is position ${want}`, () => { sticks({ 5: pwm }); assert.deepEqual(slot(), [want]); });
  }
  for (const pwm of [0, undefined, null]) test(`no signal (${pwm}): no position lights up`, () => { sticks({ 5: pwm }); assert.deepEqual(slot(), []); });
  for (const pwm of [700, 800, 2200, 65535]) {
    test(`${pwm} µs is not a valid pulse: no position`, () => {
      sticks({ 5: pwm }); assert.deepEqual(slot(), []);
    });
  }
});
test("the mode channel comes from FLTMODE_CH", async () => {
  await open({ params: { FLTMODE_CH: 8 } });
  sticks({ 5: 1100, 8: 1900 });
  assert.deepEqual(slot(), [6]);
  assert.match(F.text("#rc-modes"), /CH8/);
  assert.match(bar(8).textContent, /Mode/);
  assert.ok(F.$('#rc-opts [data-k="RC5_OPTION"]') && !F.$('#rc-opts [data-k="RC8_OPTION"]'));
});
test("FLTMODE_CH = 0 (disabled) does not pretend that channel 5 switches the mode", async () => {
  await open({ params: { FLTMODE_CH: 0 } });
  sticks({ 5: 1100 });
  assert.deepEqual(slot(), []);
  assert.ok(F.$('#rc-opts [data-k="RC5_OPTION"]'));
  assert.match(F.text("#rc-modes"), /No channel switches the flight mode/);
});

describe("bars", () => {
  beforeEach(() => open());
  test("value, and a dash without a signal", () => {
    sticks({ 1: 1500, 2: 0 });
    assert.equal(bar(1).querySelector(".val").textContent, "1500");
    assert.equal(bar(2).querySelector(".val").textContent, "—");
    assert.equal(bar(2).querySelector("b").className, "none");
    assert.equal(bar(1).querySelector("b").style.left, "50%");
  });
  for (const [v, left] of [[800, "0%"], [700, "0%"], [2200, "100%"], [2500, "100%"], [1150, "25%"]]) {
    test(`${v} µs stays inside the bar`, () => { sticks({ 1: v }); assert.equal(bar(1).querySelector("b").style.left, left); });
  }
  for (const [n, want] of [[undefined, 8], [4, 8], [8, 8], [12, 12], [16, 16], [18, 16]]) {
    test(`${n} channels reported: ${want} bars`, () => { S.status["RC_CHANNELS.chancount"] = n; rc.onTelemetry(); assert.equal(F.$$("#rc-bars .rc-ch").length, want); });
  }
  test("the sticks are named by RCMAP", async () => {
    await open({ params: { RCMAP_THROTTLE: 1, RCMAP_ROLL: 3 } });
    assert.match(bar(1).textContent, /CH1 · Throttle/);
    assert.match(bar(3).textContent, /CH3 · Roll/);
  });
});

describe("calibration", () => {
  beforeEach(() => open());
  const start = async () => { await F.click("#rc-cal"); F.dialogs.asked = []; };
  test("asks first (propellers off); no means no", async () => {
    F.dialogs.confirm = false;
    await F.click("#rc-cal");
    assert.match(F.dialogs.asked[0], /Remove the propellers/);
    assert.equal(F.text("#rc-cal"), "Start calibration");
  });
  test("not while armed", async () => {
    S.st.armed = true;
    await F.click("#rc-cal");
    assert.deepEqual([toasts, F.dialogs.asked], [[["DISARM to calibrate", "err"]], []]);
  });
  test("min, max and trim are recorded and written after a question", async () => {
    await start();
    for (const [a, t] of [[1500, 1000], [1000, 2000], [2000, 1200], [1510, 1004]]) sticks({ 1: a, 3: t });
    await F.click("#rc-cal");
    assert.deepEqual(F.server.log, [], "nothing is written by finishing");
    assert.match(F.text("#rc-cal-result"), /CH1.*1100 → 1000.*1500 → 1510.*1900 → 2000/);
    await F.click('[data-w="cal"]');
    assert.match(F.dialogs.asked[0], /RC1_MIN: 1100 → 1000/);
    assert.deepEqual(written(), { RC1_MIN: 1000, RC1_MAX: 2000, RC1_TRIM: 1510, RC3_MIN: 1000, RC3_MAX: 2000, RC3_TRIM: 1000 });
    assert.equal(F.$("#rc-cal-result").innerHTML, "");
  });
  test("throttle trim is the lower end, on the channel given by RCMAP_THROTTLE", async () => {
    await open({ params: { RCMAP_THROTTLE: 1, RCMAP_ROLL: 3 } });
    await start();
    for (const v of [1000, 2000, 1500]) sticks({ 1: v, 3: v });
    await F.click("#rc-cal"); await F.click('[data-w="cal"]');
    assert.equal(written().RC1_TRIM, 1000);
    assert.equal(written().RC3_TRIM, undefined, "1500 is unchanged");
  });
  for (const [range, used] of [[199, false], [200, true]]) {
    test(`a channel moved by ${range} µs is ${used ? "used" : "left alone"}`, async () => {
      await start();
      sticks({ 1: 1500 }); sticks({ 1: 1500 + range }); sticks({ 1: 1600 });
      await F.click("#rc-cal");
      assert.equal(/CH1/.test(F.text("#rc-cal-result")), used);
      if (!used) assert.equal(toasts.at(-1)[1], "err");
    });
  }
  for (const [why, change] of [["the vehicle was armed", () => { S.st.armed = true; }], ["the link was lost", () => { S.st.connected = false; }]]) test(`recording stops when ${why}`, async () => {
    await start(); sticks({ 1: 1000 }); change(); rc.watch();
    assert.equal(F.text("#rc-cal"), "Start calibration"); assert.equal(toasts.at(-1)[1], "err");
    const n = toasts.length; rc.watch(); assert.equal(toasts.length, n, "said once");
  });
  test("a refused write keeps the measured values", async () => {
    await start(); for (const v of [1000, 2000, 1500]) sticks({ 1: v });
    await F.click("#rc-cal"); F.dialogs.confirm = false; await F.click('[data-w="cal"]');
    assert.deepEqual(F.server.log, []); assert.match(F.text("#rc-cal-result"), /CH1/);
  });
  test("impossible pulses and signal gaps do not become end points", async () => {
    await start();
    for (const v of [1000, 799, 0, 2201, 65535, 2000, 1500]) sticks({ 1: v });
    await F.click("#rc-cal"); await F.click('[data-w="cal"]');
    assert.deepEqual([written().RC1_MIN, written().RC1_MAX], [1000, 2000]);
  });
  test("800 and 2200 are the outermost accepted pulses", async () => {
    await start();
    for (const v of [800, 2200, 1500]) sticks({ 1: v });
    await F.click("#rc-cal"); await F.click('[data-w="cal"]');
    assert.deepEqual([written().RC1_MIN, written().RC1_MAX], [800, 2200]);
  });
  test("the radio is off at 'Finish': the lower end does not become the centre", async () => {
    await start();
    for (const v of [1000, 2000, 1500, 0]) sticks({ 1: v });
    await F.click("#rc-cal");
    assert.equal(F.$('[data-w="cal"]'), null);
    assert.match(toasts.at(-1)[0], /No radio signal on CH1:/);
    sticks({ 1: 1510 }); await F.click("#rc-cal"); await F.click('[data-w="cal"]');          // radio on again: nothing has to be repeated
    assert.deepEqual([written().RC1_MIN, written().RC1_TRIM, written().RC1_MAX], [1000, 1510, 2000]);
  });
  test("a stick at its end is no centre: after a loss of the signal ArduPilot repeats the last pulses", async () => {
    await start(); for (const v of [1100, 1500, 1900]) sticks({ 1: v, 2: v, 3: v }); await F.click("#rc-cal");
    assert.equal(F.$('[data-w="cal"]'), null); assert.match(toasts.at(-1)[0], /Not centred: CH1, CH2\./);          // not the throttle
    sticks({ 1: 1500, 2: 1490, 3: 1100 }); await F.click("#rc-cal"); assert.ok(F.$('[data-w="cal"]'));
  });
  for (const [present, health, ok] of [[65536, 65536, true], [65536, 0, false], [0, 0, true]]) test(`receiver present ${present}, healthy ${health}: ${ok ? "used" : "no signal"}`, async () => {
    await start(); for (const v of [1000, 2000, 1500]) sticks({ 1: v });
    S.status["SYS_STATUS.onboard_control_sensors_present"] = present; S.status["SYS_STATUS.onboard_control_sensors_health"] = health;
    await F.click("#rc-cal"); assert.equal(!!F.$('[data-w="cal"]'), ok); if (!ok) assert.match(toasts.at(-1)[0], /receives no radio signal/);
  });
  test("discard writes nothing, and a new run starts from zero", async () => {
    await start(); for (const v of [1000, 2000, 1500]) sticks({ 1: v }); await F.click("#rc-cal");
    await F.click('[data-w="cal-cancel"]');
    assert.deepEqual([F.$("#rc-cal-result").innerHTML, F.server.log], ["", []]);
    await start(); for (const v of [1200, 1800, 1500]) sticks({ 1: v }); await F.click("#rc-cal");
    assert.match(F.text("#rc-cal-result"), /→ 1200.*→ 1800/);
  });
  test("armed after calibrating: nothing is written", async () => {
    await start(); for (const v of [1000, 2000, 1500]) sticks({ 1: v }); await F.click("#rc-cal");
    S.st.armed = true;
    await F.click('[data-w="cal"]');
    assert.deepEqual(F.server.log, []);
    assert.match(toasts.at(-1)[0], /only be written while DISARMED/);
  });
});

describe("writing", () => {
  beforeEach(() => open());
  test("only changed flight modes, shown old → new", async () => {
    await F.set('[data-k="FLTMODE2"]', "6");
    await F.click('[data-w="modes"]');
    assert.match(F.dialogs.asked[0], /1 parameters[\s\S]*FLTMODE2: 2 → 6/);
    assert.deepEqual(written(), { FLTMODE2: 6 });
    assert.deepEqual(toasts.at(-1), ["1 parameters written", "ok"]);
  });
  test("no change, no question, no request", async () => {
    for (const w of ["modes", "opts", "fs"]) await F.click(`[data-w="${w}"]`);
    assert.deepEqual([F.dialogs.asked, F.server.log], [[], []]);
  });
  test("no at the question", async () => {
    F.dialogs.confirm = false;
    await F.set('[data-k="FLTMODE1"]', "9"); await F.click('[data-w="modes"]');
    assert.deepEqual(F.server.log, []);
  });
  for (const w of ["modes", "opts", "fs"]) {
    test(`${w}: not while armed`, async () => {
      await F.set('[data-k="FLTMODE1"]', "9"); await F.set('[data-k="RC7_OPTION"]', "41"); await F.set('[data-k="FS_THR_VALUE"]', "950");
      S.st.armed = true;
      await F.click(`[data-w="${w}"]`);
      assert.deepEqual([F.dialogs.asked, F.server.log], [[], []]);
      assert.equal(toasts.at(-1)[1], "err");
    });
  }
  test("reversal and options of a channel", async () => {
    F.$('[data-rev="2"]').checked = true;
    await F.set('[data-k="RC7_OPTION"]', "41");
    await F.click('[data-w="opts"]');
    assert.deepEqual(written(), { RC2_REVERSED: 1, RC7_OPTION: 41 });
  });
  test("taking a reversal back", async () => {
    await open({ params: { RC2_REVERSED: 1 } });
    assert.equal(F.$('[data-rev="2"]').checked, true);
    F.$('[data-rev="2"]').checked = false;
    await F.click('[data-w="opts"]');
    assert.deepEqual(written(), { RC2_REVERSED: 0 });
  });
  test("a value the list does not know is kept", async () => {
    await open({ params: { FLTMODE3: 77 } });
    assert.equal(F.$('[data-k="FLTMODE3"]').value, "77");
    await F.click('[data-w="modes"]');
    assert.deepEqual(F.server.log, []);
  });
  test("partial failure is reported with the reason; the failed value stays unwritten", async () => {
    F.server.routes["POST /api/vehicle/param"] = (b) => (b.name === "FLTMODE2" ? refuse(409, "no answer") : { value: b.value });
    await F.set('[data-k="FLTMODE1"]', "9"); await F.set('[data-k="FLTMODE2"]', "9"); await F.set('[data-k="FLTMODE4"]', "9");
    await F.click('[data-w="modes"]');
    assert.deepEqual(toasts.at(-1), ["2 written, 1 failed: FLTMODE2: no answer", "err"]);
    assert.deepEqual([1, 2, 4].map((i) => F.$(`[data-k="FLTMODE${i}"]`).value), ["9", "2", "9"]);
  });
  test("the value the vehicle reports back is shown", async () => {
    F.server.routes["POST /api/vehicle/param"] = { value: 5 };
    await F.set('[data-k="FLTMODE1"]', "9"); await F.click('[data-w="modes"]');
    assert.equal(F.$('[data-k="FLTMODE1"]').value, "5");
  });
});

describe("throttle failsafe", () => {
  beforeEach(() => open());
  for (const [value, asks] of [[975, false], [1089, false], [1090, true], [1100, true]]) {
    test(`threshold ${value} with throttle MIN 1100: extra question ${asks}`, async () => {
      F.$('[data-k="FS_THR_VALUE"]').value = String(value); await F.set('[data-k="FS_THR_ENABLE"]', "3");
      rc.onTelemetry();
      assert.equal(/at least 10 below/.test(F.text("#rc-fs-hint")), asks);
      await F.click('[data-w="fs"]');
      assert.equal(F.dialogs.asked.some((t) => /very close to the throttle MIN/.test(t)), asks);
      assert.equal(written().FS_THR_ENABLE, 3);
    });
  }
  test("the extra question answered with no writes nothing", async () => {
    F.dialogs.confirm = (t) => !/very close/.test(t);
    await F.set('[data-k="FS_THR_VALUE"]', "1095"); await F.click('[data-w="fs"]');
    assert.deepEqual(F.server.log, []);
  });
  test("a switched off failsafe needs no threshold question", async () => {
    await F.set('[data-k="FS_THR_ENABLE"]', "0"); await F.set('[data-k="FS_THR_VALUE"]', "1095"); await F.click('[data-w="fs"]');
    assert.ok(!F.dialogs.asked.some((t) => /very close/.test(t)));
  });
  test("an emptied threshold is not written as 0", async () => {
    await F.set('[data-k="FS_THR_VALUE"]', ""); await F.click('[data-w="fs"]');
    assert.deepEqual(F.server.log, []); assert.match(toasts.at(-1)[0], /between 910 and 1100/);
    for (const [v, ok] of [[909, false], [1101, false], [910, true]]) {
      F.server.clear(); await F.set('[data-k="FS_THR_VALUE"]', String(v)); await F.click('[data-w="fs"]');
      assert.equal(written().FS_THR_VALUE, ok ? v : undefined);
    }
  });
  test("an unusual threshold already on the vehicle does not block switching the failsafe", async () => {
    await open({ params: { FS_THR_VALUE: 900 } });
    await F.set('[data-k="FS_THR_ENABLE"]', "3"); await F.click('[data-w="fs"]');
    assert.deepEqual([written().FS_THR_ENABLE, written().FS_THR_VALUE], [3, undefined]);
  });
  test("throttle pulse live, dash without a signal", () => {
    sticks({ 3: 1105 }); assert.match(F.text("#rc-fs-hint"), /1105 · RC3_MIN: 1100/);
    sticks({ 3: 0 }); assert.match(F.text("#rc-fs-hint"), /PWM: —/);
  });
  test("no failsafe parameter at all: no such section", async () => {
    await open({ params: { FS_THR_ENABLE: undefined } });
    assert.equal(F.$("#rc-fs").innerHTML, "");
  });
  describe("plane", () => {
    const PLANE = { FS_THR_ENABLE: undefined, FS_THR_VALUE: undefined, THR_FAILSAFE: 1, THR_FS_VALUE: 950, FS_SHORT_ACTN: 0, FS_LONG_ACTN: 0, FS_LONG_TIMEOUT: 5 };
    test("switch, threshold and both actions are shown and written", async () => {
      await open({ params: PLANE });
      assert.deepEqual(F.$$("#rc-fs [data-k]").map((e) => [e.dataset.k, e.value]), [["THR_FAILSAFE", "1"], ["THR_FS_VALUE", "950"], ["FS_SHORT_ACTN", "0"], ["FS_LONG_ACTN", "0"], ["FS_LONG_TIMEOUT", "5"]]);
      await F.set('[data-k="FS_LONG_ACTN"]', "1"); await F.set('[data-k="THR_FS_VALUE"]', "960"); await F.click('[data-w="fs"]');
      assert.deepEqual(written(), { THR_FS_VALUE: 960, FS_LONG_ACTN: 1 });
    });
    for (const [reversed, v, asks] of [[0, 1089, false], [0, 1090, true], [1, 1950, false], [1, 1910, true]]) test(`reversed ${reversed}, threshold ${v}: extra question ${asks}`, async () => {
      await open({ params: { ...PLANE, RC3_REVERSED: reversed } });
      await F.set('[data-k="THR_FS_VALUE"]', String(v)); await F.click('[data-w="fs"]');
      assert.equal(F.dialogs.asked.some((t) => /very close to the throttle MIN/.test(t)), asks);
    });
  });
});

describe("loading", () => {
  test("not connected: nothing to edit", async () => {
    await open({ st: { connected: false }, routes: { "GET /api/vehicle/params": [] } });
    assert.match(F.text("#rc-info"), /not connected/);
    assert.equal(F.$$("[data-w]").length, 0);
  });
  test("armed: the information says so", async () => { await open({ st: { armed: true } }); assert.match(F.text("#rc-info"), /ARMED/); });
  test("a refused list is reported", async () => { await open({ routes: { "GET /api/vehicle/params": () => refuse(409, "busy") } }); assert.deepEqual(toasts, [["busy", "err"]]); });
  test("read once, again after another firmware or a completed list", async () => {
    await open({ st: { params_complete: false } });
    const n = () => F.server.gets("/api/vehicle/params").length;
    rc.onTelemetry(); rc.show(); assert.equal(n(), 1);
    S.st.params_complete = true; rc.onTelemetry(); assert.equal(n(), 2);
    S.st.firmware = "4.7.0"; rc.onTelemetry(); assert.equal(n(), 3);
  });
  test("names of the vehicle are text", async () => {
    await open({ routes: { "GET /api/vehicle/params": parameters().map((p) => (p.v ? { ...p, v: { 0: "<img src=x>", [p.value]: "<img src=x>" } } : p)) } });
    assert.equal(F.$("#rc-view img"), null);
    assert.match(F.text("#rc-modes"), /<img src=x>/);
  });
});
