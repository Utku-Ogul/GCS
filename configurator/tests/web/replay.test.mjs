// Telemetry recordings: list, playback bar, separation from a live vehicle.
import test, { describe, beforeEach } from "node:test";
import assert from "node:assert/strict";
import { page, flush, refuse } from "./leaflet_fly.mjs";

let F, S, r, toasts, opened;
const FILES = [{ name: "a b.tlog", size: 3145728 }, { name: "<img src=x>.tlog", size: 1 }];
const R = (o = {}) => ({ file: "a.tlog", time: 1e9, duration: 125.5, position: 65.9, playing: true, speed: 2, ...o });
beforeEach(async () => {
  F = page({ routes: { "GET /api/replay/files": FILES, "POST /api/replay/open": { ok: true } } });
  S = { st: { replay: null } }; toasts = []; opened = 0;
  r = (await F.mod("replay.js")).initReplay({ S, toast: (t, c) => toasts.push([t, c]), onOpen: () => opened++ });
});
const show = (replay) => { S.st = { replay }; r.onTelemetry(); };

describe("bar", () => {
  for (const st of [null, {}, { replay: null }]) test(`hidden with ${JSON.stringify(st)}`, () => { S.st = st; r.onTelemetry(); assert.equal(F.$("#replay-bar").hidden, true); assert.ok(!F.document.body.classList.contains("replay")); });
  test("shows file, position and speed, marked as REPLAY", () => {
    show(R({ file: "<b>x</b>.tlog" }));
    assert.equal(F.$("#replay-bar").hidden, false);
    assert.ok(F.document.body.classList.contains("replay"));
    assert.ok(F.text("#rp-name").startsWith("<b>x</b>.tlog · "));
    assert.deepEqual([F.text("#rp-time"), F.$("#rp-pos").max, F.$("#rp-pos").value, F.$("#rp-speed").value, F.text("#rp-play")], ["1:05 / 2:05", "125.5", "65.9", "2", "⏸"]);
    show(null);
    assert.ok(!F.document.body.classList.contains("replay"));
  });
  for (const [s, t] of [[0, "0:00"], [9.99, "0:09"], [59.9, "0:59"], [60, "1:00"], [3600, "60:00"]]) test(`${s} s = ${t}`, () => { show(R({ position: s, duration: 3600 })); assert.equal(F.text("#rp-time"), `${t} / 60:00`); });
  test("play/pause follows the state of the server", async () => {
    show(R({ playing: true })); await F.click("#rp-play");
    show(R({ playing: false })); assert.equal(F.text("#rp-play"), "▶"); await F.click("#rp-play");
    assert.deepEqual(F.server.log, [["POST", "/api/replay/control", { action: "pause" }], ["POST", "/api/replay/control", { action: "play" }]]);
  });
  test("speed, close", async () => {
    await F.set("#rp-speed", "10"); await F.click("#rp-stop");
    assert.deepEqual(F.server.log.map((x) => x[2]), [{ action: "speed", value: 10 }, { action: "stop" }]);
    assert.equal(opened, 1, "the trail of the recording is removed");
  });
  test("dragging is not disturbed by telemetry; seeking to 0 is sent as 0", async () => {
    show(R()); await F.set("#rp-pos", "20", "input"); show(R({ position: 70 }));
    assert.equal(F.$("#rp-pos").value, "20");
    await F.set("#rp-pos", "0");
    assert.deepEqual(F.server.log, [["POST", "/api/replay/control", { action: "seek", value: 0 }]]);
    show(R({ position: 71 })); assert.equal(F.$("#rp-pos").value, "71");
  });
  test("a failed seek is reported and the bar follows again", async () => {
    F.server.routes["POST /api/replay/control"] = () => refuse(409, "no recording open");
    show(R()); await F.set("#rp-pos", "20", "input"); await F.set("#rp-pos", "20");
    assert.deepEqual(toasts, [["no recording open", "err"]]);
    show(R({ position: 71 })); assert.equal(F.$("#rp-pos").value, "71");
  });
});

describe("list", () => {
  test("names are text", async () => { await r.list(); assert.equal(F.$("#rp-files img"), null); assert.match(F.text("#rp-files"), /a b\.tlog3\.0 MB/); });
  test("playing: open, forget the old trail, then play", async () => {
    await r.list(); await F.click('[data-play="a b.tlog"]'); await flush();
    assert.deepEqual(F.server.log, [["POST", "/api/replay/open", { name: "a b.tlog" }], ["POST", "/api/replay/control", { action: "play" }]]);
    assert.equal(opened, 1);
  });
  test("a recording that cannot be opened is not started (e.g. vehicle connected)", async () => {
    F.server.routes["POST /api/replay/open"] = () => refuse(409, "Disconnect first");
    await r.list(); await F.click('[data-play="a b.tlog"]'); await flush();
    assert.equal(F.server.sent().length, 1);
    assert.deepEqual([opened, toasts], [0, [["Disconnect first", "err"]]]);
  });
  test("delete: only this file, name encoded, list read again", async () => {
    await r.list(); F.server.clear(); await F.click('[data-del="<img src=x>.tlog"]'); await flush();
    assert.deepEqual(F.server.calls.map((c) => `${c.method} ${c.path}`), ["DELETE /api/replay/files/%3Cimg%20src%3Dx%3E.tlog", "GET /api/replay/files"]);
  });
  test("empty list and an error", async () => {
    F.server.routes["GET /api/replay/files"] = []; await r.list(); assert.match(F.text("#rp-files"), /No recordings yet/);
    F.server.routes["GET /api/replay/files"] = () => refuse(500, "disk"); await F.click("#rp-reload"); assert.deepEqual(toasts, [["disk", "err"]]);
  });
});
