import test from "node:test";
import assert from "node:assert/strict";
import { loadPage, reply } from "./helpers.mjs";

const flush = async () => { for (let i = 0; i < 10; i++) await new Promise((r) => setImmediate(r)); };
const realInterval = globalThis.setInterval;
/** answer: what GET /api/operator gives (may be changed), take/join: Response or function of the call. */
async function open({ st = { you: "operator" }, observer = false, take = reply({}), join = reply({ session: "S9" }), storage = {}, language } = {}) {
  const calls = [], alerts = [], timers = [];
  const page = loadPage({ storage, language, globals: { alert: (m) => alerts.push(m), FormData: null, setInterval: (fn, ms) => { timers.push([fn, ms]); return 0; },
    fetch: async (url, init) => {
      calls.push({ url, ...init });
      if (url === "/api/operator") { if (ctl.st instanceof Error) throw ctl.st; return ctl.st.status ? ctl.st : reply(ctl.st); }
      return url.endsWith("/take") ? take : ctl.join;
    } } });
  globalThis.FormData = page.window.FormData;
  const ctl = { st, join };
  if (observer) page.document.body.dataset.observer = "1";
  const m = await page.mod("operator.js");
  const changes = []; m.operator.onChange = (o) => changes.push(o);
  m.initOperator(); await flush();
  globalThis.setInterval = realInterval;
  const $ = (s) => page.document.querySelector(s);
  return { ...page, ...m, ctl, calls, alerts, timers, changes, $, gate: $(".gate"), poll: async () => { timers[0][0](); await flush(); },
    refused: async (status) => { page.window.dispatchEvent(new page.window.CustomEvent("gcs-refused", { detail: status })); await flush(); },
    submit: async (name, code) => { $("[name=name]").value = name; $("[name=code]").value = code; $("#gate-join").dispatchEvent(new page.window.Event("submit", { bubbles: true, cancelable: true })); await flush(); } };
}
const other = (more = {}) => ({ you: "waiting", free: false, holder: "Ay\u015fe", waiting: [], ...more });

test("the browser in control sees no gate", async () => {
  const t = await open();
  assert.equal(t.gate.hidden, true);
  assert.equal(t.operator.st.you, "operator");
  assert.deepEqual(t.changes, [{ you: "operator" }]);
  assert.equal(t.timers[0][1], 2000);
});
test("somebody else is in control: the gate names them, taking over is locked", async () => {
  const t = await open({ st: other() });
  assert.equal(t.gate.hidden, false);
  assert.match(t.gate.textContent, /Ay\u015fe controls the vehicle/);
  assert.equal(t.$("#gate-take").disabled, true);
});
test("control is free: it can be taken, the gate closes", async () => {
  const t = await open({ st: other({ free: true, holder: null }) });
  assert.equal(t.$("#gate-take").disabled, false);
  t.ctl.st = { you: "operator" };
  t.$("#gate-take").click(); await flush();
  const c = t.calls.filter((x) => x.url === "/api/operator/take");
  assert.deepEqual(c.map((x) => [x.method, x.body]), [["POST", "{}"]]);
  assert.equal(t.gate.hidden, true);
});
test("taking control fails: the reason is shown, the gate stays", async () => {
  const t = await open({ st: other({ free: true }), take: reply({ detail: "Somebody was faster" }, { status: 409 }) });
  t.$("#gate-take").click(); await flush();
  assert.deepEqual(t.alerts, ["Somebody was faster"]);
  assert.equal(t.gate.hidden, false);
});
test("clicks elsewhere in the gate do not take the control", async () => {
  const t = await open({ st: other({ free: true }) });
  t.$(".gate h2").click(); await flush();
  assert.ok(t.calls.every((c) => c.url === "/api/operator"));
});
test("the gate follows the state: free, taken, handed over", async () => {
  const t = await open({ st: other({ free: true }) });
  t.ctl.st = other({ holder: "Bora" }); await t.poll();
  assert.match(t.gate.textContent, /Bora/);
  t.ctl.st = { you: "operator" }; await t.poll();
  assert.equal(t.gate.hidden, true);
  t.ctl.st = other(); await t.poll();
  assert.equal(t.gate.hidden, false);
  assert.equal(t.changes.length, 4);
});
test("an unreachable server does not change the gate", async () => {
  for (const [st, hidden] of [[{ you: "operator" }, true], [other(), false]]) {
    const t = await open({ st });
    t.ctl.st = new TypeError("network"); await t.poll();
    assert.equal(t.gate.hidden, hidden);
    assert.equal(t.changes.length, 1);
  }
});
test("no answer yet: no gate", async () => {
  const t = await open({ st: new TypeError("network") });
  assert.deepEqual([t.gate.hidden, t.operator.st], [true, null]);
});
test("a refused command (423) checks the control at once", async () => {
  const t = await open();
  t.ctl.st = other(); await t.refused(423);
  assert.equal(t.gate.hidden, false);
  const n = t.calls.length; await t.refused(423);              // already known: no storm of requests
  assert.equal(t.calls.length, n);
  await t.refused(401);
  assert.equal(t.calls.length, n);
});
test("the name is typed in peace: the same state does not rebuild the gate", async () => {
  const t = await open({ st: other() });
  const el = t.$("#gate-name"); el.value = "Ca"; await t.poll();
  assert.equal(t.$("#gate-name"), el);
  assert.equal(el.value, "Ca");
});
test("the name is trimmed, cut and stored; then sent with the requests", async () => {
  const t = await open({ st: other() });
  t.$("#gate-name").value = `  ${"x".repeat(50)}`;
  t.$("#gate-name").dispatchEvent(new t.window.Event("change", { bubbles: true }));
  assert.equal(JSON.parse(t.window.localStorage.getItem("gcs-name")), "x".repeat(40));
  await t.poll();
  assert.equal(t.calls.at(-1).headers["X-GCS-Name"], "x".repeat(40));
});
test("names of other people are escaped", async () => {
  const x = `"><img src=x onerror=1>`;
  const t = await open({ st: other({ holder: x }), storage: { "gcs-name": x } });
  assert.equal(t.$(".gate img"), null);
  assert.ok(t.gate.textContent.includes(x));
  assert.equal(t.$("#gate-name").value, x);
});
test("a holder without a name", async () => assert.match((await open({ st: other({ holder: "" }) })).gate.textContent, /Another browser controls/));

// ------------------------------------------------------------------ observer
test("an observer never asks for the control", async () => {
  const t = await open({ observer: true });
  assert.deepEqual([t.calls.length, t.timers.length, t.gate.hidden], [0, 0, true]);
  await t.refused(423);
  assert.deepEqual([t.calls.length, t.gate.hidden], [0, true]);
});
test("observer: the code is asked for, sent in a header and never in the address", async () => {
  const t = await open({ observer: true, storage: { "gcs-name": "Can" } });
  await t.refused(401);
  assert.equal(t.gate.hidden, false);
  assert.equal(t.$("[name=name]").value, "Can");
  await t.submit("Can 2", " ab12cd ");
  assert.equal(t.calls[0].url, "/api/observe/join");
  assert.equal(t.calls[0].headers["X-GCS-Observer-Code"], "AB12CD");
  assert.equal(t.calls[0].headers["X-GCS-Name"], "Can%202");
  assert.equal(t.gate.hidden, true);
  assert.equal(t.window.sessionStorage.getItem("gcs-observer"), "S9");
});
test("observer: a wrong code keeps the form and what was typed", async () => {
  const t = await open({ observer: true, join: reply({ detail: "Wrong code" }, { status: 401 }) });
  await t.refused(401);
  await t.submit("Can", "XXX");
  assert.equal(t.$("#gate-err").textContent, "Wrong code");
  assert.deepEqual([t.gate.hidden, t.$("[name=code]").value, t.window.sessionStorage.getItem("gcs-observer")], [false, "XXX", null]);
  t.ctl.join = reply({ session: "S2" });
  await t.submit("Can", "YYY");
  assert.equal(t.gate.hidden, true);
});
test("observer: requests refused while typing do not empty the form", async () => {
  const t = await open({ observer: true });
  await t.refused(401);
  t.$("[name=code]").value = "AB"; await t.refused(401);
  assert.equal(t.$("[name=code]").value, "AB");
});
test("observer: after losing the session the code is asked for again", async () => {
  const t = await open({ observer: true });
  await t.refused(401); await t.submit("Can", "AB");
  await t.refused(401);
  assert.equal(t.gate.hidden, false);
});
test("Turkish gate", async () => {
  const t = await open({ st: other(), language: "tr" });
  assert.doesNotMatch(t.gate.textContent, /control|Your name/);
  assert.match(t.gate.textContent, /Ay\u015fe/);
});
test("a name cut in the middle of an emoji is stored without the half", async () => {
  const t = await open({ st: other() });
  t.$("#gate-name").value = `${"x".repeat(39)}\u{1f681}`;
  t.$("#gate-name").dispatchEvent(new t.window.Event("change", { bubbles: true }));
  assert.equal(JSON.parse(t.window.localStorage.getItem("gcs-name")), "x".repeat(39));
});
