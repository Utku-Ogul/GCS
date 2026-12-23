// Settings > Security: protections, signing key, operator and observers.
import test, { describe, beforeEach } from "node:test";
import assert from "node:assert/strict";
import { page, flush, advance, refuse, DOWN } from "./leaflet_fly.mjs";

const VALUES = { local_only: true, source_lock: false, flood_guard: true, operator_lock: true, observers: false, record_telemetry: true, adsb: false, max_observers: 3 };
const SG = { active: false, label: "", vehicle_signed: false, key_stored: false };
let F, S, el, render, operator, toasts, values, door;
beforeEach(async () => {
  values = { ...VALUES }; toasts = [];
  door = { open: true, addresses: ["10.0.0.2"], port: 8081, code: "AB<b>12", sessions: [] };
  F = page({ routes: {
    "GET /api/settings": () => ({ values, warnings: [] }), "GET /api/observers": () => door,
    "POST /api/settings": (b) => { Object.assign(values, b.changes); return { values, warnings: [] }; } } });
  S = { st: { connected: true, replay: null, signing: { ...SG }, link: null } };
  const toast = (t, c) => toasts.push([t, c]);
  operator = (await F.mod("operator.js")).operator; operator.st = null;
  render = (await F.mod("security.js")).initSecurity({ S, toast, act: async (fn, ok) => { try { await fn(); toast(ok, "ok"); } catch (e) { toast(e.message, "err"); } } });
  F.$("#settings").open = true; el = F.$("#set-body");
});
const show = async () => { await render(el); await flush(); };
const box = (k) => F.$(`[data-set="${k}"]`);

describe("switches", () => {
  test("show what the server says", async () => { await show(); for (const [k, v] of Object.entries(VALUES)) if (k !== "max_observers") assert.equal(box(k).checked, v, k); });
  for (const k of Object.keys(VALUES).filter((x) => x !== "max_observers")) {
    test(`${k} changes only itself`, async () => { await show(); await F.set(box(k), !VALUES[k]); assert.deepEqual(F.server.log, [["POST", "/api/settings", { changes: { [k]: !VALUES[k] } }]]); assert.equal(box(k).checked, !VALUES[k]); assert.deepEqual(toasts, [["Saved", "ok"]]); });
  }
  test("refused (armed): the switch shows the old, still active state again", async () => {
    F.server.routes["POST /api/settings"] = () => refuse(409, "The vehicle is ARMED");
    await show(); await F.set(box("local_only"), false);
    assert.equal(box("local_only").checked, true);
    assert.deepEqual(toasts, [["The vehicle is ARMED", "err"]]);
  });
  test("warnings stand at their switch and are text", async () => {
    F.server.routes["GET /api/settings"] = { values, warnings: [{ key: "source_lock", msg: "<i>open</i>" }] };
    await show(); assert.equal(F.$("#set-body i"), null);
    assert.match(box("source_lock").closest("label").textContent, /⚠ <i>open<\/i>/);
    assert.doesNotMatch(box("local_only").closest("label").textContent, /⚠/);
  });
  test("unreachable server: no switches with invented states", async () => { F.server.routes["GET /api/settings"] = DOWN; await show(); assert.equal(F.$$("[data-set]").length, 0); assert.equal(toasts[0][1], "err"); });
});

describe("signing", () => {
  const form = () => F.$("#sg-form");
  const submit = async () => { F.fire(form(), "submit"); await flush(); };
  for (const [name, st] of [["not connected", { connected: false, signing: null }], ["replay", { connected: true, replay: {}, signing: { ...SG } }]]) test(`${name}: no form`, async () => { S.st = st; await show(); assert.equal(form(), null); assert.match(F.text("#set-body"), /Connect to a vehicle/); });
  test("random key: no secret is sent", async () => {
    await show(); F.$('[name="label"]').value = "X1"; await submit();
    assert.deepEqual(F.server.log, [["POST", "/api/vehicle/signing", { enable: true, source: "random", secret: "", label: "X1" }]]);
  });
  test("passphrase: field appears, is hidden text, and its content does not leave with a random key", async () => {
    await show(); assert.equal(F.$('input[name="secret"]').hidden, true);
    await F.set('[name="source"]', "passphrase"); assert.equal(F.$('input[name="secret"]').hidden, false);
    assert.equal(F.$('input[name="secret"]').type, "password");
    F.$('[name="secret"]').value = "correct horse battery"; await submit();
    assert.deepEqual(F.server.log[0][2], { enable: true, source: "passphrase", secret: "correct horse battery", label: "" });
    await F.set('[name="source"]', "random"); await submit(); assert.equal(F.server.log[1][2].secret, "");
  });
  test("active: turn off, show the key on request only", async () => {
    S.st.signing = { ...SG, active: true, label: "<b>v</b>" };
    F.server.routes["POST /api/vehicle/signing/export"] = { key: "ab".repeat(32) };
    await show(); assert.equal(form(), null); assert.match(F.text("#set-body"), /— <b>v<\/b>/);
    assert.ok(!F.text("#set-body").includes("abab"));
    await F.click('[data-sg="show"]'); assert.equal(F.dialogs.prompts[0][1], "ab".repeat(32));
    F.server.clear(); await F.click('[data-sg="off"]'); assert.deepEqual(F.server.log, [["POST", "/api/vehicle/signing", { enable: false }]]);
  });
  test("a stored key can be removed without a connection", async () => {
    let keys = [{ system: 1, label: "<i>Survey</i>" }, { system: 7, label: "" }];
    F.server.routes["GET /api/vehicle/signing/keys"] = () => keys;
    F.server.routes["POST /api/vehicle/signing/forget"] = (b) => (keys = keys.filter((k) => k.system !== b.system));
    S.st = { connected: false, signing: null }; await show();
    assert.match(F.text("#set-body"), /Vehicle ID 1 — <i>Survey<\/i>[^]*Vehicle ID 7/); assert.equal(F.$("#set-body i"), null);
    F.server.clear(); await F.click('[data-forget="1"]');
    assert.deepEqual(F.server.log.filter((x) => x[0] === "POST"), [["POST", "/api/vehicle/signing/forget", { system: 1 }]]);
    assert.equal(F.$('[data-forget="1"]'), null); assert.ok(F.$('[data-forget="7"]'));
  });
  test("connected: the stored keys are not offered for removal", async () => {
    F.server.routes["GET /api/vehicle/signing/keys"] = [{ system: 1, label: "" }]; await show(); assert.equal(F.$("[data-forget]"), null);
  });
  test("refusals are reported", async () => { F.server.routes["POST /api/vehicle/signing"] = () => refuse(409, "ARMED"); await show(); await submit(); assert.deepEqual(toasts, [["ARMED", "err"]]); });
});

describe("operator and observers", () => {
  test("release and hand over to exactly the chosen person", async () => {
    operator.st = { lock: true, waiting: [{ id: "id1", name: "<b>A</b>" }, { id: "id2", name: "B" }] };
    await show(); assert.equal(F.$("[data-give] b"), null);
    await F.click('[data-give="id2"]'); await F.click('[data-op="release"]');
    assert.deepEqual(F.server.log, [["POST", "/api/operator/give", { to: "id2" }], ["POST", "/api/operator/release", {}]]);
  });
  test("nobody waiting; lock off", async () => { operator.st = { lock: true, waiting: [] }; await show(); assert.match(F.text('[data-live="op"]'), /Nobody is waiting/); operator.st = { lock: false, waiting: [] }; await show(); assert.equal(F.text('[data-live="op"]'), ""); });
  test("observer door: address, code, people, removing", async () => {
    values.observers = true; door.sessions = [{ id: "s1", name: "<i>Eve</i>", ip: "10.0.0.9" }];
    await show(); const t = F.text('[data-live="door"]');
    assert.match(t, /http:\/\/10\.0\.0\.2:8081\/.*AB<b>12.*<i>Eve<\/i> 10\.0\.0\.9/);
    await F.click('[data-kick="s1"]'); assert.deepEqual(F.server.log, [["POST", "/api/observers/remove", { id: "s1" }]]);
    await F.set("[data-max]", "5"); assert.deepEqual(F.server.log[1][2], { changes: { max_observers: 5 } });
  });
  test("door closed: no address or code, and the observers are not even asked for", async () => { await show(); assert.equal(F.text('[data-live="door"]'), ""); assert.equal(F.server.gets("/api/observers").length, 0); });
});

describe("live part", () => {
  test("refreshes every 2 s without touching a form being filled in, and stops with the window", async () => {
    values.observers = true; await show();
    F.$('[name="label"]').value = "typing"; S.st.link = { locked: "10.0.0.7<b>", foreign_dropped: 4, flood_dropped: 5 };
    door.sessions = [{ id: "s", name: "New", ip: "1" }];
    await advance(2000);
    assert.match(F.text('[data-live="link"]'), /10\.0\.0\.7<b>.*refused: 4.*guard: 5/); assert.match(F.text('[data-live="door"]'), /New/);
    S.st.link = { locked: null, listening: false, foreign_dropped: 0, flood_dropped: 0 }; await advance(2000);
    assert.match(F.text('[data-live="link"]'), /Only packets from the address of this link/);          // udpout: there is nothing to lock onto
    assert.equal(F.$('[name="label"]').value, "typing");
    F.$("#settings").open = false; await advance(2000); F.server.clear(); await advance(6000);
    assert.equal(F.server.calls.length, 0);
  });
  test("a field with the focus is not replaced", async () => { values.observers = true; await show(); const i = F.$("[data-max]"); i.focus(); i.value = "7"; await advance(4000); assert.equal(F.$("[data-max]").value, "7"); });
});
