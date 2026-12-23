// Extra panels of the flight screen: checklist, servo/relay, gimbal, calibration, parameters, status, graph, camera.
import test, { describe, before, beforeEach } from "node:test";
import assert from "node:assert/strict";
import { page, flush, clock, state, refuse, T0 } from "./leaflet_fly.mjs";

let F, S, p, cmds, toasts, shown, visible;
async function open({ st = {}, tel = {}, status = {}, hidden = [], ...o } = {}) {
  F = page({ ...o, routes: { "GET /api/vehicle/params": [], ...o.routes } }); F.$("#panel-src").hidden = false; cmds = []; toasts = []; shown = []; visible = new Set(["camera", "status", "graph", "servo", "checklist", "params", "calib"].filter((x) => !hidden.includes(x)));
  S = { st: state(st, tel), status };
  const { api } = await F.mod("util.js");
  const toast = (t, c) => toasts.push([t, c]);
  const C = { S, api, toast, command: (...a) => { cmds.push(a); return o.refuse ? undefined : "accepted"; }, hooks: { resize: {} }, fmtN: (v, d = 1) => (v === null || v === undefined ? "—" : Number(v).toFixed(d)),
    act: async (fn, ok) => { try { const r = await fn(); toast(ok, "ok"); return r; } catch (e) { toast(e.message, "err"); } },
    ws: { isVisible: (id) => visible.has(id), setVisible: (id, on) => { shown.push([id, on]); on ? visible.add(id) : visible.delete(id); } } };
  p = (await F.mod("panels.js")).initPanels(C);
  p.onStatus(); await flush();
}

describe("pre-flight checklist", () => {
  before(() => open());
  const check = async (label, st = {}, tel = {}, status = {}) => {
    S.st = state(st, tel); S.status = { "VIBRATION.vibration_x": 1, "VIBRATION.vibration_y": 1, "VIBRATION.vibration_z": 1, ...status };
    p.onStatus();
    const el = F.$$("#checklist div.ck").find((x) => x.textContent.includes(label));
    return el.querySelector(".s").className.replace("s ", "");
  };
  for (const [label, want, st, tel, status] of [
    ["Link", "ok"], ["Link", "bad", { connected: false }],
    ["GPS 3D fix", "ok", {}, { fix: 3 }], ["GPS 3D fix", "bad", {}, { fix: 2 }], ["GPS 3D fix", "bad", {}, { fix: null }],
    ["GPS 3D fix", "warn", { connected: false }, { fix: 3 }], ["Battery ≥ 50%", "warn", { connected: false }], ["No PreArm errors", "warn", { connected: false }],
    ["HDOP < 2", "ok", {}, { hdop: 1.99 }], ["HDOP < 2", "bad", {}, { hdop: 2 }], ["HDOP < 2", "bad", {}, { hdop: null }],
    ["EKF healthy", "ok", {}, { ekf_ok: true }], ["EKF healthy", "bad", {}, { ekf_ok: false }], ["EKF healthy", "bad", {}, { ekf_ok: undefined }],
    ["Home position", "ok"], ["Home position", "bad", { home: null }],
    ["Battery ≥ 50%", "ok", {}, { battery: 50 }], ["Battery ≥ 50%", "bad", {}, { battery: 49 }], ["Battery ≥ 50%", "bad", {}, { battery: 0 }], ["Battery ≥ 50%", "warn", {}, { battery: null }],
    ["No PreArm errors", "warn"], ["No PreArm errors", "ok", {}, {}, { "SYS_STATUS.onboard_control_sensors_present": 0x10000000, "SYS_STATUS.onboard_control_sensors_health": 0x1000ffff }], ["No PreArm errors", "bad", {}, {}, { "SYS_STATUS.onboard_control_sensors_present": 0x10000000, "SYS_STATUS.onboard_control_sensors_health": 0xffff }],
    ["No PreArm errors", "bad", { messages: [{ t: T0 / 1000 - 29, sev: "CRIT", text: "PreArm: Compass not calibrated" }] }],
    ["No PreArm errors", "bad", { messages: [{ t: T0 / 1000 - 1, sev: "CRIT", text: "Arm: Throttle too high" }] }],
    ["No PreArm errors", "warn", { messages: [{ t: T0 / 1000 - 31, sev: "CRIT", text: "PreArm: Compass not calibrated" }] }],
    ["No PreArm errors", "warn", { messages: [{ t: T0 / 1000 - 1, sev: "INFO", text: "EKF3 IMU0 is using GPS" }] }],
    ["Vibration", "ok", {}, {}, { "VIBRATION.vibration_z": 29.9 }], ["Vibration", "bad", {}, {}, { "VIBRATION.vibration_z": 30 }],
    ["Vibration", "bad", {}, {}, { "VIBRATION.vibration_x": 31 }], ["Vibration", "bad", {}, {}, { "VIBRATION.vibration_y": 60 }],
  ]) {
    test(`${label} is ${want} with ${JSON.stringify([st, tel, status])}`, async () => assert.equal(await check(label, st, tel, status), want));
  }
  test("vibration without any data is not reported as good", async () => {
    assert.equal(await check("Vibration", {}, {}, { "VIBRATION.vibration_x": undefined, "VIBRATION.vibration_y": undefined, "VIBRATION.vibration_z": undefined }), "warn");
    assert.match(F.text("#checklist"), /Vibration < 30 m\/s².?no data/);
  });
  test("an old battery value is not reported as good, a low one still as bad", async () => {
    const t = { att_time: 100, pos_time: 100, batt_time: 85 };
    assert.equal(await check("Battery ≥ 50%", {}, t), "warn"); assert.match(F.text("#checklist"), /15 s old/);
    assert.equal(await check("Battery ≥ 50%", {}, { ...t, battery: 30 }), "bad");
  });
  test("the newest PreArm text is shown, as text", async () => {
    await open({ st: { messages: [{ t: T0 / 1000 - 5, sev: "CRIT", text: "PreArm: old" }, { t: T0 / 1000 - 1, sev: "CRIT", text: "PreArm: <img src=x>" }] } });
    assert.match(F.text("#checklist"), /PreArm: <img src=x>/);
    assert.equal(F.$("#checklist img"), null);
  });
  test("manual ticks survive redrawing and reloading in this tab", async () => {
    await open();
    await F.set('#checklist [data-m="2"]', true);
    p.onStatus();
    assert.equal(F.$('#checklist [data-m="2"]').checked, true);
    assert.deepEqual(JSON.parse(F.window.sessionStorage.getItem("gcs-check")), { 2: true });
    for (const [raw, on] of [['{"0":true}', true], ["{", false], ["[1]", false], ["5", false], ["null", false]]) {
      await open({ session: { "gcs-check": raw } });
      assert.equal(F.$('#checklist [data-m="0"]').checked, on, raw);
    }
  });
});

describe("servo and relay", () => {
  test("outputs: value, also those without a signal so far (AUX), inputs", async () => {
    await open({ status: { "SERVO_OUTPUT_RAW.servo1_raw": 1500, "SERVO_OUTPUT_RAW.servo2_raw": 0, "SERVO_OUTPUT_RAW.servo9_raw": 0, "SERVO_OUTPUT_RAW.servo10_raw": 1100, "RC_CHANNELS.chan1_raw": 2200, "RC_CHANNELS.chan9_raw": 1500 } });
    assert.deepEqual(F.$$("[data-servo]").map((e) => [e.dataset.servo, e.value]), [["1", "1500"], ["2", ""], ["9", ""], ["10", "1100"]]);
    assert.deepEqual(F.$$("#servo-table .bar > div").map((e) => Math.round(parseFloat(e.style.width))), [50, 0, 0, 21, 100]);
    assert.equal(F.$('[data-servo="9"]').placeholder, "off");
    await F.set('[data-servo="9"]', "1750");
    assert.deepEqual(cmds, [[183, [9, 1750], "OUT9 = 1750"]]);
    assert.match(F.text("#servo-table"), /RC12200$/);
  });
  test("while a box is in use the others go on; what was refused does not stay", async () => {
    const at = (a, b) => ({ "SERVO_OUTPUT_RAW.servo1_raw": a, "SERVO_OUTPUT_RAW.servo2_raw": b }), box = (n) => F.$(`[data-servo="${n}"]`);
    await open({ status: at(1500, 1500), refuse: true });
    box(1).focus(); box(1).value = "1234"; S.status = at(1600, 1700); p.onStatus();
    assert.deepEqual([box(1).value, box(2).value, F.document.activeElement === box(1)], ["1234", "1700", true]);
    F.fire(box(1), "change"); await flush(); assert.equal(box(1).value, "1600");
  });
  test("no data says so", async () => { await open(); assert.match(F.text("#servo-table"), /No data/); });
  test("a typed value is DO_SET_SERVO for this output, and not overwritten while typing", async () => {
    await open({ status: { "SERVO_OUTPUT_RAW.servo9_raw": 1100 } });
    const el = F.$('[data-servo="9"]'); el.focus(); el.value = "1900";
    p.onStatus();
    assert.equal(F.$('[data-servo="9"]').value, "1900");
    await F.set(el, "1900");
    assert.deepEqual(cmds, [[183, [9, 1900], "OUT9 = 1900"]]);
  });
  test("an emptied box does not move the servo", async () => {
    await open({ status: { "SERVO_OUTPUT_RAW.servo9_raw": 1100 } });
    for (const v of ["", "0", "799", "2201"]) {
      await F.set('[data-servo="9"]', v);
      assert.deepEqual([cmds, F.$('[data-servo="9"]').value], [[], "1100"]); assert.match(toasts.at(-1)[0], /between 800 and 2200/);
    }
    await F.set('[data-servo="9"]', "800"); await F.set('[data-servo="9"]', "2200");
    assert.deepEqual(cmds.map((c) => c[1]), [[9, 800], [9, 2200]]);
  });
  for (const [on, n] of [["1", 0], ["0", 3]]) {
    test(`relay ${n} ${on === "1" ? "on" : "off"}`, async () => {
      await open(); F.$("#relay-n").value = String(n);
      await F.click(`[data-relay="${on}"]`);
      assert.deepEqual(cmds, [[181, [n, Number(on)], `Relay ${n}: ${on === "1" ? "on" : "off"}`]]);
    });
  }
});

describe("gimbal and camera commands", () => {
  beforeEach(() => open());
  test("angles: pitch, roll 0, yaw, MAVLink targeting", async () => {
    await F.set("#gim-pitch", "-45", "input"); await F.set("#gim-yaw", "30", "input");
    assert.deepEqual([F.text("#gim-pitch-v"), F.text("#gim-yaw-v")], ["-45°", "30°"]);
    assert.deepEqual(cmds, [], "moving the slider alone sends nothing");
    await F.click("#gim-send"); await F.click("#gim-down"); await F.click("#gim-center");
    assert.deepEqual(cmds.map((c) => [c[0], c[1]]), [[205, [-45, 0, 30, 0, 0, 0, 2]], [205, [-90, 0, 0, 0, 0, 0, 2]], [205, [0, 0, 0, 0, 0, 0, 2]]]);
    assert.equal(F.text("#gim-pitch-v"), "0°");
  });
  for (const [id, want] of [["#cam-shot", [203, [0, 0, 0, 0, 1, 0, 0]]], ["#cam-rec", [2500, [0, 0]]], ["#cam-rec-stop", [2501, [0]]]]) {
    test(id, async () => { await F.click(id); assert.deepEqual(cmds.map((c) => [c[0], c[1]]), [want]); });
  }
});

describe("calibration", () => {
  const CAL = { gyro: [241, [1, 0, 0, 0, 0, 0, 0]], baro: [241, [0, 0, 1, 0, 0, 0, 0]], level: [241, [0, 0, 0, 0, 2, 0, 0]], accel: [241, [0, 0, 0, 0, 1, 0, 0]],
    compass: [42424, [0, 1, 1, 0, 0]], "compass-cancel": [42426, [0]] };
  for (const [k, want] of Object.entries(CAL)) {
    test(`${k}: the MAVLink command, and nothing while armed`, async () => {
      await open();
      await F.click(`[data-cal="${k}"]`);
      assert.deepEqual(cmds.map((c) => [c[0], c[1]]), [want]);
      assert.equal(F.$("#accel-pos").classList.contains("hidden"), k !== "accel");
      assert.deepEqual(shown, [["msgs", true]], "the instructions of the vehicle become visible");
      S.st.armed = true; cmds.length = 0;
      await F.click(`[data-cal="${k}"]`);
      assert.deepEqual([cmds, toasts.at(-1)], [[], ["DISARM to calibrate", "err"]]);
    });
  }
  test("RC/ESC button is information only", async () => { await open(); await F.click('[data-cal="esc"]'); assert.equal(cmds.length, 0); assert.equal(toasts.length, 1); });
  for (const [n, name] of [[1, "Level"], [2, "Left side"], [3, "Right side"], [4, "Nose down"], [5, "Nose up"], [6, "Upside down"]]) {
    test(`position ${name} = ${n} (ACCELCAL_VEHICLE_POS)`, async () => {
      await open();
      const b = F.$$("[data-apos]").find((x) => x.textContent === name);
      await F.click(b);
      assert.deepEqual(cmds.map((c) => [c[0], c[1]]), [[42429, [n]]]);
    });
  }
  const cal = (accel = {}, compass = [], compass_started = false) => ({ st: { calibration: { accel: { position: null, result: null, ...accel }, compass, compass_started } } });
  test("no button that ends a running compass calibration by 'accepting' it", async () => { await open(); assert.equal(F.$('[data-cal="compass-accept"]'), null); });
  for (const [n, name] of [[1, "Level"], [3, "Right side"], [6, "Upside down"]]) {
    test(`the vehicle asks for ${name}: it is named and only its button works, also after a reload`, async () => {
      await open(cal({ position: n }));
      assert.equal(F.$("#accel-pos").classList.contains("hidden"), false);
      assert.match(F.text("#calib-status"), new RegExp(`next position: ${name}\\.`));
      assert.deepEqual(F.$$("[data-apos]").filter((b) => !b.disabled).map((b) => b.textContent), [name]);
      assert.deepEqual(F.$$("[data-apos].next").map((b) => b.textContent), [name]);
    });
  }
  test("positions stay visible from the start to the first question, and go away with the result", async () => {
    await open(cal()); await F.click('[data-cal="accel"]'); p.onStatus();
    assert.equal(F.$("#accel-pos").classList.contains("hidden"), false);
    for (const [result, text] of [["success", "SUCCESS"], ["failed", "FAILED"]]) {
      S.st = state(cal({ result }).st); p.onStatus();
      assert.equal(F.$("#accel-pos").classList.contains("hidden"), true); assert.equal(F.text("#calib-status"), `Accelerometer result: ${text}`);
    }
  });
  test("each compass has its own line; a good one does not hide a failing one", async () => {
    await open(cal({}, [{ id: 0, pct: 100, attempt: 1, result: 4, fitness: 5.123, saved: true }, { id: 1, pct: 41, attempt: 3, result: null }]));
    assert.match(F.text("#calib-status"), /^Compass 1 result: SUCCESS · fitness 5\.12 · stored.*Compass 2: 41% · attempt 3, the one before failed$/);
    assert.equal(F.$("#calib-status .bar div").style.width, "41%");
    S.st = state(cal({}, [{ id: 0, pct: 100, result: 4, fitness: 5, saved: true }, { id: 1, pct: 100, result: 5, fitness: 90, saved: false }]).st); p.onStatus();
    assert.match(F.text("#calib-status"), /Compass 2 result: FAILED · fitness 90\.00.*Reboot the autopilot/);
  });
  test("started, nothing reported yet", async () => { await open(cal({}, [], true)); assert.match(F.text("#calib-status"), /waiting for the first progress report/); });
  for (const [n, text] of [[0, "Not started"], [1, "Waiting"], [2, "Step 1"], [3, "Step 2"], [4, "SUCCESS"], [5, "FAILED"], [6, "Bad orientation"], [7, "Bad radius"], [9, "9"]]) {
    test(`compass result ${n} is ${text}`, async () => {
      await open(cal({}, [{ id: 0, pct: 100, result: n, fitness: 7.123, saved: false }, { id: 1, pct: 5, result: null }]));
      assert.ok(F.text("#calib-status").startsWith(`Compass 1 result: ${text} · fitness 7.12${n === 4 ? " · NOT stored" : ""}Compass 2: 5%`), F.text("#calib-status"));
    });
  }
  test("compass progress", async () => { await open(cal({}, [{ id: 0, pct: 42, attempt: 1, result: null }])); assert.match(F.text("#calib-status"), /42%/); assert.equal(F.$("#calib-status .bar div").style.width, "42%"); });
});

describe("parameter panel", () => {
  const LIST = [{ name: "RTL_ALT", value: 1500, h: "RTL <b>altitude</b>", u: "cm", r: [30, 300000] }, { name: "WP_SPD", value: 10.100000381, h: null }];
  const openP = (o = {}) => open({ st: { params_complete: true }, routes: { "GET /api/vehicle/params": LIST.map((x) => ({ ...x })), "POST /api/vehicle/param": (b) => ({ value: b.value }), ...o } });
  const box = () => F.$('[data-p="RTL_ALT"]');
  test("shown without float noise and without HTML from the vehicle", async () => {
    await openP();
    assert.deepEqual(F.$$("[data-p]").map((e) => e.value), ["1500", "10.1"]);
    assert.equal(F.$("#param-list b"), null);
  });
  test("a change asks, shows old → new and is written", async () => {
    await openP(); await F.set(box(), "2000");
    assert.match(F.dialogs.asked[0], /RTL_ALT: 1500 → 2000/);
    assert.deepEqual(F.server.log, [["POST", "/api/vehicle/param", { name: "RTL_ALT", value: 2000 }]]);
    await F.set(box(), "2100"); assert.match(F.dialogs.asked[1], /RTL_ALT: 2000 → 2100/);
  });
  test("no: the old value comes back", async () => { await openP(); F.dialogs.confirm = false; await F.set(box(), "2000"); assert.deepEqual([box().value, F.server.log], ["1500", []]); });
  for (const v of ["", " "]) test(`"${v}" is not written as 0`, async () => { await openP(); await F.set(box(), v); assert.deepEqual([box().value, F.server.log, F.dialogs.asked], ["1500", [], []]); });
  test("a bit mask is shown with all its digits", async () => {
    await openP({ "GET /api/vehicle/params": [{ name: "SERVO_GPIO_MASK", value: 268435456, h: "" }, { name: "X", value: 0.10000000149, h: "" }] });
    assert.deepEqual(F.$$("[data-p]").map((e) => e.value), ["268435456", "0.1"]);
  });
  test("a refusal is shown and the box has the value of the vehicle again", async () => {
    await openP({ "POST /api/vehicle/param": () => refuse(409, "refused") });
    const was = box().value; F.fire(box(), "input"); await F.set(box(), "2000");
    assert.deepEqual([toasts.at(-1), box().value, box().classList.contains("dirty")], [["refused", "err"], was, false]);
  });
  test("search by name or description", async () => {
    await openP(); await F.set("#param-q", "altit", "input"); assert.equal(F.$$("[data-p]").length, 1);
    await F.set("#param-q", "wp_", "input"); assert.equal(F.$$("[data-p]")[0].dataset.p, "WP_SPD");
  });
  test("read once per vehicle, only when the list is complete", async () => {
    await openP(); const n = () => F.server.gets("/api/vehicle/params").length;
    p.onStatus(); assert.equal(n(), 1);
    S.st.params_complete = false; p.onStatus(); assert.equal(n(), 1);
    S.st.firmware = "x"; S.st.params_complete = true; p.onStatus(); assert.equal(n(), 2);
  });
  test("refresh reads from the vehicle first", async () => {
    await openP(); F.server.clear(); await F.click("#param-reload"); await flush();
    assert.deepEqual(F.server.calls.map((c) => `${c.method} ${c.path}`), ["POST /api/vehicle/refresh", "GET /api/vehicle/params"]);
  });
  test("not connected: help text", async () => { await open({ st: { connected: false } }); await F.set("#param-q", "", "input"); assert.match(F.text("#param-list"), /not connected/); });
});

describe("status and graph", () => {
  const draw = (ms = 0) => { clock.now += ms; p.onFrame(); };
  test("search, rounding, no HTML", async () => {
    await open({ status: { "A.<b>x</b>": 1.234567, "B.name": "<i>t</i>" } });
    assert.equal(F.$("#status-grid b, #status-grid i"), null);
    assert.match(F.text("#status-grid"), /1\.2346/);
    await F.set("#status-q", "b.NAME", "input"); assert.equal(F.$$("#status-grid > div").length, 1);
  });
  test("a click adds the field to the graph and opens it", async () => {
    await open({ status: { "A.x": 1 }, hidden: ["graph"] });
    await F.click('[data-k="A.x"]'); await F.click('[data-k="A.x"]');
    assert.deepEqual(F.$$("#graph-legend [data-f]").map((e) => e.dataset.f), ["roll", "pitch", "A.x"]);
    assert.deepEqual(shown, [["graph", true]]);
    await F.click('#graph-legend [data-f="roll"]');
    assert.deepEqual(JSON.parse(F.window.localStorage.getItem("gcs-graph")), ["pitch", "A.x"]);
  });
  test("live value in the legend; pause freezes it", async () => {
    await open({ tel: { roll: 5 } }); draw(200); assert.equal(F.text("#gl-0"), "5.000");
    await F.click("#graph-pause"); S.st.telemetry.roll = 9; draw(200); assert.equal(F.text("#gl-0"), "5.000");
    await F.click("#graph-pause"); draw(200); assert.equal(F.text("#gl-0"), "9.000");
  });
  test("old samples leave the 30 s window", async () => {
    await open({ storage: { "gcs-graph": ["roll"] }, tel: { roll: 1000 } }); draw(200);
    S.st.telemetry.roll = 1; for (let i = 0; i < 40; i++) draw(1000);
    assert.ok(F.ctx("#graph").texts.every((t) => Number(t.text) < 10), JSON.stringify(F.ctx("#graph").texts.map((t) => t.text)));
  });
  test("values are shown in the chosen units", async () => {
    await open({ storage: { "gcs-graph": ["alt", "roll"], "gcs-units": { alt: "ft" } }, tel: { alt: 100, roll: 5 } }); draw(200);
    assert.deepEqual([F.text("#gl-0"), F.text("#gl-1")], ["328.084 ft", "5.000"]);
  });
  test("a missing value leaves a gap, it is not drawn as 0", async () => {
    await open({ storage: { "gcs-graph": ["voltage"] }, tel: { voltage: null } }); draw(200);
    assert.equal(F.text("#gl-0"), "");
  });
  test("an unknown field draws nothing", async () => { await open({ storage: { "gcs-graph": ["nope"] } }); draw(200); assert.equal(F.text("#gl-0"), ""); });
  test("adding by name", async () => { await open(); F.$("#graph-add").value = "  <b>  "; await F.click("#graph-add-btn"); assert.equal(F.$$("#graph-legend [data-f]").at(-1).dataset.f, "<b>"); await F.click("#graph-add-btn"); assert.equal(F.$$("#graph-legend [data-f]").length, 3); });
});

describe("camera", () => {
  const go = async (src, url) => { F.$("#cam-src").value = src; F.fire("#cam-src", "change"); F.$("#cam-url").value = url; await F.click("#cam-start"); };
  beforeEach(() => open());
  for (const src of ["mjpeg", "video"]) for (const url of ["javascript:alert(1)", "data:text/html,x", "file:///etc/passwd", "rtsp://1.2.3.4/x", "not a url", ""]) {
    test(`${src}: ${url || "(empty)"} is refused`, async () => {
      await go(src, url);
      assert.equal(toasts.at(-1)[1], "err");
      assert.equal(F.$("#cam-img").getAttribute("src"), null);
      assert.equal(F.$("#cam-video").getAttribute("src"), null);
      assert.equal(F.$(".cam-view iframe"), null);
    });
  }
  test("MJPEG picture, stop", async () => {
    await go("mjpeg", "http://10.0.0.5/s.mjpg");
    assert.equal(F.$("#cam-img").src, "http://10.0.0.5/s.mjpg");
    assert.ok(F.$("#cam-empty").classList.contains("hidden"));
    await F.click("#cam-stop");
    assert.equal(F.$("#cam-img").getAttribute("src"), null);
    assert.ok(!F.$("#cam-empty").classList.contains("hidden"));
  });
  test("WebRTC page in a frame, but never a page of this server", async () => {
    await go("video", "http://10.0.0.5:8889/cam/"); assert.equal(F.$(".cam-view iframe").src, "http://10.0.0.5:8889/cam/");
    await go("video", "http://127.0.0.1:8080/webrtc"); assert.equal(F.$(".cam-view iframe"), null); assert.match(toasts.at(-1)[0], /page of this server/);
  });
  test("a video that cannot be opened says so", async () => {
    F.$("#cam-video").play = async () => { throw Object.assign(new Error("x"), { name: "NotSupportedError" }); };
    await go("video", "https://h/none.mp4"); assert.deepEqual(toasts.at(-1), ["Camera: The video could not be opened", "err"]);
    F.$("#cam-video").play = async () => { throw Object.assign(new Error("x"), { name: "NotAllowedError" }); }; toasts.length = 0;          // the browser wants a click first
    await go("video", "https://h/v.mp4"); assert.deepEqual(toasts, []);
  });
  test("plain video file", async () => { await go("video", "https://h/v.mp4"); assert.equal(F.$("#cam-video").getAttribute("src"), "https://h/v.mp4"); });
  test("HLS: the library is loaded from a pinned version with a checksum", async () => {
    F.$("#cam-video").canPlayType = () => "";
    await go("video", "https://h/live.m3u8?a=1");
    const s = F.$('script[src*="hls.js@"]');
    assert.match(s.src, /hls\.js@\d+\.\d+\.\d+\//); assert.match(s.integrity, /^sha384-/); assert.equal(s.crossOrigin, "anonymous");
    const used = []; F.window.Hls = class { loadSource(u) { used.push(u); } attachMedia(v) { used.push(v); } destroy() { used.push("destroyed"); } };
    s.onload(); await flush(); assert.deepEqual(used, ["https://h/live.m3u8?a=1", F.$("#cam-video")]);
    await F.click("#cam-stop"); assert.equal(used.at(-1), "destroyed");
  });
  test("a chosen camera is opened, and released by Stop", async () => {
    let asked, stopped = 0;
    Object.defineProperty(F.window.navigator, "mediaDevices", { value: { enumerateDevices: async () => [{ kind: "videoinput", deviceId: "c1", label: "Cam" }], getUserMedia: async (x) => { asked = x; return { getTracks: () => [{ stop: () => stopped++ }] }; } }, configurable: true });
    F.$("#cam-device").innerHTML = '<option value="c1">x</option>'; await go("device", "");
    assert.deepEqual([asked.video.deviceId, asked.audio], [{ exact: "c1" }, false]);
    await F.click("#cam-stop"); assert.equal(stopped, 1);
  });
  test("no camera access is reported", async () => {
    Object.defineProperty(F.window.navigator, "mediaDevices", { value: { enumerateDevices: async () => [{ kind: "videoinput", deviceId: "1", label: "<b>c</b>" }, { kind: "audioinput", deviceId: "2" }], getUserMedia: async () => { throw new Error("denied"); } }, configurable: true });
    await go("device", ""); assert.match(toasts.at(-1)[0], /denied/);
  });
});
