// LOGS tab: list, download with progress, erase, summary.
import test, { describe, beforeEach } from "node:test";
import assert from "node:assert/strict";
import { page, flush, advance, refuse, HANG } from "./leaflet_fly.mjs";

let F, S, logs, toasts;
const LIST = [{ id: 1, size: 1048576, time_utc: 1700000000 }, { id: 2, size: 500, time_utc: 0 }];
const text = (s) => F.text(s);
async function open({ st = {}, list = LIST, routes = {}, ...o } = {}) {
  F = page({ routes: { "GET /api/vehicle/logs": () => ({ result: list }), "GET /api/logs/files": [], ...routes }, ...o });
  toasts = []; S = { st: { connected: true, armed: false, firmware: "4.6.3", url: "udpin:127.0.0.1:14551", ...st } };
  const { api } = await F.mod("util.js");
  logs = (await F.mod("logs.js")).initLogs({ S, api, toast: (t, c) => toasts.push([t, c]), hooks: {} });
  logs.show(); await flush();
}
const pick = (id) => F.set(`#lg-body [data-id="${id}"]`, true);
const off = () => ["list", "dl", "erase"].map((k) => F.$(`#lg-${k}`).disabled);

describe("what is possible", () => {
  test("connected and disarmed: read once on its own", async () => {
    await open(); logs.onTelemetry(); logs.show(); await flush();
    assert.equal(F.server.gets("/api/vehicle/logs").length, 1);
    assert.deepEqual(off(), [false, true, false]);
    S.st.firmware = "4.7"; logs.onTelemetry(); await flush();
    assert.equal(F.server.gets("/api/vehicle/logs").length, 2);
  });
  for (const [name, st, info] of [["armed", { armed: true }, /ARMED/], ["not connected", { connected: false }, /not connected/]]) {
    test(`${name}: nothing is asked from the vehicle, buttons off`, async () => {
      await open({ st }); logs.onTelemetry(); await flush();
      assert.equal(F.server.gets("/api/vehicle/logs").length, 0);
      assert.deepEqual(off(), [true, true, true]);
      assert.match(text("#lg-info"), info);
    });
  }
  test("arming afterwards turns the buttons off", async () => { await open(); await pick(1); assert.deepEqual(off(), [false, false, false]); S.st.armed = true; logs.onTelemetry(); assert.deepEqual(off(), [true, true, true]); });
  test("an empty vehicle cannot be erased", async () => { await open({ list: [] }); assert.match(text("#lg-body"), /No logs/); assert.equal(F.$("#lg-erase").disabled, true); });
});

describe("list", () => {
  test("date, unknown date, size", async () => {
    await open();
    assert.match(text("#lg-body"), /2023-11-14 22:13:201\.0 MB—/);
    assert.match(text("#lg-body"), /no GPS time\)1 KB/);
  });
  for (const [size, rate, want] of [[45000, 1000, "45 s"], [60000, 1000, "1 min 0 s"], [125000, 1000, "2 min 5 s"], [7500000, 1000, "2 h 5 min"]]) {
    test(`${size} B at ${rate} B/s takes ${want}`, async () => { await open({ list: [{ id: 1, size, time_utc: 0 }], raw: { "gcs-log-rate": String(rate) } }); assert.equal(F.$$("#lg-body td")[4].textContent, want); });
  }
  for (const [size, want] of [[59600, "1 min 0 s"], [7190000, "2 h 0 min"]]) {
    test(`${size / 1000} s rounds to ${want}`, async () => { await open({ list: [{ id: 1, size, time_utc: 0 }], raw: { "gcs-log-rate": "1000" } }); assert.equal(F.$$("#lg-body td")[4].textContent, want); });
  }
  test("serial link: estimate from the baud rate (80 % of baud/10)", async () => {
    await open({ st: { url: "/dev/ttyUSB0" }, list: [{ id: 1, size: 46080, time_utc: 0 }], storage: { "gcs-conn": { baud: 57600 } } });
    assert.equal(F.$$("#lg-body td")[4].textContent, "10 s");
  });
  for (const raw of [{ "gcs-log-rate": "abc", "gcs-conn": "{" }, { "gcs-log-rate": "-5", "gcs-conn": "null" }]) {
    test(`damaged saved values ${JSON.stringify(raw)}`, async () => { await open({ st: { url: "COM3" }, list: [{ id: 1, size: 46080, time_utc: 0 }], raw }); assert.equal(F.$$("#lg-body td")[4].textContent, "10 s"); });
  }
  test("select all, and a selection survives only for existing logs", async () => {
    await open(); await F.set("#lg-all", true);
    assert.ok(F.$$("#lg-body input").every((x) => x.checked));
    F.server.routes["GET /api/vehicle/logs"] = { result: [LIST[1]] };
    await F.click("#lg-list");
    assert.equal(F.$$("#lg-body input:checked").length, 1);
    await F.set("#lg-all", false); assert.equal(F.$("#lg-dl").disabled, true);
  });
  test("an error is reported and the buttons come back", async () => { await open({ routes: { "GET /api/vehicle/logs": () => refuse(409, "busy") } }); assert.deepEqual(toasts, [["busy", "err"]]); assert.equal(F.$("#lg-list").disabled, false); });
  test("while reading, no second request can be started", async () => { await open({ routes: { "GET /api/vehicle/logs": HANG } }); assert.equal(F.$("#lg-list").disabled, true); logs.onTelemetry(); assert.equal(F.server.gets("/api/vehicle/logs").length, 1); });
});

describe("download", () => {
  test("after a reload of the page the running download is shown again and can be stopped", async () => {
    const steps = [job({ log_id: 5, done: 524288, rate: 1000 }), job({ log_id: 5, state: "cancelled" })];
    await open({ routes: { "GET /api/vehicle/logs/jobs": [job({ log_id: 5 })], "GET /api/vehicle/logs/jobs/j": () => steps.shift(), "POST /api/vehicle/logs/cancel": {} } });
    assert.equal(F.server.gets("/api/vehicle/logs").length, 0, "the vehicle does not answer a list request now");
    await advance(500); assert.equal(F.$("#lg-bar").style.width, "50%"); assert.match(text("#lg-ptext"), /^Log 5 \(1\/1\)/); assert.ok(!F.$("#lg-cancel").classList.contains("hidden"));
    await F.click("#lg-cancel"); await advance(500); assert.equal(F.server.sent("/api/vehicle/logs/cancel").length, 1); assert.deepEqual(toasts, [["Download stopped", "err"]]);
    assert.equal(F.server.gets("/api/vehicle/logs").length, 1); assert.equal(F.server.sent("/api/vehicle/logs/download").length, 0);
  });
  const job = (o) => ({ id: "j", state: "running", done: 0, total: 1048576, rate: 0, ...o });
  test("progress, summary, speed remembered", async () => {
    const steps = [job({ done: 524288, rate: 52429 }), job({ state: "done", done: 1048576, rate: 50000.4, file: "log1.bin", summary: { vehicle: "<b>C</b>" } })];
    await open({ routes: { "POST /api/vehicle/logs/download": job(), "GET /api/vehicle/logs/jobs/j": () => steps.shift() } });
    await pick(1); await F.click("#lg-dl");
    assert.deepEqual(F.server.log, [["POST", "/api/vehicle/logs/download", { id: 1 }]]);
    assert.ok(!F.$("#lg-progress").classList.contains("hidden") && !F.$("#lg-cancel").classList.contains("hidden"));
    assert.equal(F.$("#lg-erase").disabled, true, "no erasing during a download");
    await advance(500);
    assert.equal(F.$("#lg-bar").style.width, "50%");
    assert.equal(text("#lg-ptext"), "Log 1 (1/1): 512 KB / 1.0 MB · 51 KB/s · 10 s left");
    await advance(500);
    assert.deepEqual(toasts.at(-1), ["Log 1 downloaded: log1.bin", "ok"]);
    assert.ok(F.$("#lg-progress").classList.contains("hidden"));
    assert.equal(F.window.localStorage.getItem("gcs-log-rate"), "50000");
    assert.equal(F.$("#lg-summary dd b"), null);
    assert.equal(F.$$("#lg-body input:checked").length, 0);
    assert.ok(F.$("#lg-body tr").classList.contains("dl"));
  });
  test("several logs one after the other; a failure stops the rest", async () => {
    await open({ routes: { "POST /api/vehicle/logs/download": (b) => (b.id === 1 ? job({ state: "failed", error: "link lost" }) : job({ state: "done" })) } });
    await F.set("#lg-all", true); await F.click("#lg-dl"); await flush();
    assert.equal(F.server.sent().length, 1);
    assert.deepEqual(toasts.at(-1), ["link lost", "err"]);
    assert.equal(F.$$("#lg-body input:checked").length, 2, "still selected");
  });
  test("cancelled", async () => {
    let st = "running";
    await open({ routes: { "POST /api/vehicle/logs/download": job(), "GET /api/vehicle/logs/jobs/j": () => job({ state: st }) } });
    await F.set("#lg-all", true); await F.click("#lg-dl"); await F.click("#lg-cancel"); st = "cancelled"; await advance(500);
    assert.deepEqual(F.server.log.map((x) => x[1]), ["/api/vehicle/logs/download", "/api/vehicle/logs/cancel"]);
    assert.deepEqual(toasts.at(-1), ["Download stopped", "err"]);
  });
  for (const [size, asks] of [[600000, false], [601000, true]]) {
    test(`more than 10 minutes asks first (${size / 1000} s: ${asks})`, async () => {
      await open({ list: [{ id: 1, size, time_utc: 0 }], raw: { "gcs-log-rate": "1000" }, routes: { "POST /api/vehicle/logs/download": job({ state: "done", file: "f" }) } });
      F.dialogs.confirm = false; await pick(1); await F.click("#lg-dl"); await flush();
      assert.deepEqual([F.dialogs.asked.length, F.server.sent().length], asks ? [1, 0] : [0, 1]);
    });
  }
});

describe("erase", () => {
  test("asks; no erases nothing", async () => { await open(); F.dialogs.confirm = false; await F.click("#lg-erase"); assert.match(F.dialogs.asked[0], /ALL 2 logs.*permanently/s); assert.deepEqual(F.server.log, []); });
  test("yes erases and reads the list again", async () => {
    await open({ routes: { "POST /api/vehicle/logs/erase": { result: 0 } } }); await F.click("#lg-erase"); await flush();
    assert.deepEqual(F.server.log, [["POST", "/api/vehicle/logs/erase", { confirm: true }]]);
    assert.deepEqual(toasts[0], ["Logs on the vehicle erased", "ok"]);
    assert.equal(F.server.gets("/api/vehicle/logs").length, 2);
  });
  test("a refused erase is reported, the list stays", async () => { await open({ routes: { "POST /api/vehicle/logs/erase": () => refuse(409, "ARMED") } }); await F.click("#lg-erase"); await flush(); assert.deepEqual(toasts[0], ["ARMED", "err"]); assert.equal(F.$$("#lg-body input").length, 2); });
  test("logs left on the vehicle are an error", async () => { await open({ routes: { "POST /api/vehicle/logs/erase": { result: 3 } } }); await F.click("#lg-erase"); assert.deepEqual(toasts[0], ["3 logs are still on the vehicle after erasing", "err"]); });
});

describe("summary", () => {
  const sum = async (s) => { await open({ routes: { "GET /api/logs/files": [{ name: "a/<b>.bin", size: 2048 }], "GET /api/logs/files/a%2F%3Cb%3E.bin/summary": s } }); await F.click("[data-sum]"); await flush(); };
  const dd = (name) => F.$$("#lg-summary dt").find((x) => x.textContent === name).nextElementSibling;
  test("missing values are dashes, zero stays zero", async () => {
    await sum({ clip: 0, max_alt_m: 0, vibe_max: [1, 2, 3] });
    assert.deepEqual(["Vehicle", "Duration", "Highest altitude", "Lowest voltage", "Highest current", "Consumed", "Most satellites", "Modes"].map((k) => dd(k).textContent), ["—", "—", "0 m", "—", "—", "—", "—", "—"]);
  });
  test("a second battery has its own line", async () => {
    await sum({ clip: 0, min_voltage: 10.4, used_mah: 753, batteries: [{ n: 1, min_voltage: 10.4, max_current: 20, used_mah: 753 }, { n: 2, min_voltage: 4.12, max_current: null, used_mah: 55 }, { n: 3 }] });
    assert.deepEqual(["Lowest voltage", "Consumed", "Battery 2", "Battery 3"].map((k) => dd(k).textContent), ["10.4 V", "753 mAh", "lowest 4.12 V · 55 mAh", "—"]); assert.doesNotMatch(F.text("#lg-summary"), /Battery 1/);
  });
  test("units", async () => { await sum({ clip: 0, duration_s: 3725, max_alt_m: 12.5, min_voltage: 14.1, max_current: 33, used_mah: 900, max_sats: 12 }); assert.deepEqual(["Duration", "Highest altitude", "Lowest voltage", "Highest current", "Consumed", "Most satellites"].map((k) => dd(k).textContent), ["1 h 2 min", "12.5 m", "14.1 V", "33 A", "900 mAh", "12"]); });
  for (const [key, s, bad] of [["Most satellites", { max_sats: 7 }, true], ["Most satellites", { max_sats: 8 }, false], ["Vibration (X/Y/Z)", { vibe_max: [0, 30, 0] }, false], ["Vibration (X/Y/Z)", { vibe_max: [0, 0, 30.1] }, true], ["IMU clipping", { clip: 0 }, false], ["IMU clipping", { clip: 1 }, true]]) {
    test(`${key} ${JSON.stringify(s)}: ${bad ? "marked" : "fine"}`, async () => { await sum({ clip: 0, ...s }); assert.equal(dd(key).className, bad ? "bad" : ""); });
  }
  test("texts from the log are not HTML", async () => {
    const x = "<img src=x>"; await sum({ clip: 0, vehicle: x, modes: [x, "RTL"], notes: [x], errors: [x], messages: [x] });
    assert.equal(F.$("#lg-summary img, #lg-files b"), null);
    assert.equal(dd("Modes").textContent, `${x} → RTL`);
  });
  test("an unreadable log and a server error", async () => {
    await sum({ error: "<i>corrupt</i>" }); assert.match(text("#lg-summary"), /<i>corrupt<\/i>/);
    await sum(() => refuse(500, "<i>boom</i>")); assert.equal(text("#lg-summary"), "<i>boom</i>");
  });
});
