// Panels in separate windows: what the main screen does when one opens, crashes or is blocked, and who counts as the operator.
import test, { describe, beforeEach } from "node:test";
import assert from "node:assert/strict";
import { FakeChannel } from "./helpers.mjs";
import { openFly, page, advance } from "./leaflet_fly.mjs";

let F, win;
const out = (id) => F.$(`.win[data-id="${id}"]`).classList.contains("out");
const detach = (id) => F.click(`.win[data-id="${id}"] [data-wact="detach"]`);
beforeEach(async () => {
  F = await openFly(); win = { closed: false, focused: 0, focus() { this.focused++; }, moveTo() {} };
  F.opened = []; F.window.open = (...a) => { F.opened.push(a); return win; };
  Object.assign(globalThis, { screenX: 0, screenY: 0 });
});

describe("main screen", () => {
  test("a detached panel leaves the screen, asked for with its own address", async () => {
    await detach("hud"); assert.equal(F.opened.length, 1); assert.match(F.opened[0][0], /\?window=hud$/); assert.ok(out("hud")); assert.ok(!out("actions"));
  });
  test("blocked by the browser: the panel stays, with a message", async () => {
    win = null; await detach("hud"); assert.ok(!out("hud")); assert.equal(F.toast().cls, "toast err");
  });
  test("the window is closed: the panel comes back", async () => {
    await detach("hud"); win.closed = true; await advance(2100); assert.ok(!out("hud"));
  });
  test("a window that no longer answers: the panel comes back after some seconds", async () => {
    await detach("actions"); await advance(4000); assert.ok(out("actions")); await advance(6000); assert.ok(!out("actions"));
  });
  test("it polls as the operator", async () => { F.server.log.length = 0; await F.poll(); assert.ok(F.server.log.every(([, p]) => p !== "/api/flight?observer=1")); });
});

describe("separate window", () => {
  const popup = async (opener) => {
    const P = page({ html: "fly.html" }); P.window.history.replaceState(null, "", "/fly.html?window=hud");
    Object.defineProperty(P.window, "opener", { value: opener, configurable: true });
    return P.mod("windows.js");
  };
  test("with its flight screen it is part of the operator", async () => {
    const m = await popup({ closed: false, location: { origin: "http://127.0.0.1:8080" } }); assert.equal(m.POPUP, "hud"); assert.equal(m.mainAlive(), true);
  });
  for (const [name, opener] of [["none", null], ["closed", { closed: true, location: { origin: "http://127.0.0.1:8080" } }], ["another site", { closed: false, location: { origin: "http://example.org" } }],
    ["not readable", { closed: false, get location() { throw new Error("cross origin"); } }]]) {
    test(`alone it does not count as the operator: opener ${name}`, async () => assert.equal((await popup(opener)).mainAlive(), false));
  }
  test("the main screen asks which windows are open", async () => { FakeChannel.posted.length = 0; await openFly(); assert.deepEqual(FakeChannel.posted[0], ["gcs-windows", { who: 1 }]); });
});
