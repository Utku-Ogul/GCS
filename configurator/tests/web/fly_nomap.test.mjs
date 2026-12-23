// Flight screen in the field, without internet: the map library does not arrive. Everything except the map must work.
import test, { describe, before } from "node:test";
import assert from "node:assert/strict";
import { openFly, state, advance } from "./leaflet_fly.mjs";

for (const noMap of ["refused", "silent"]) describe(`map library ${noMap}`, () => {
  let F;
  before(async () => { F = await openFly({ noMap, routes: { "POST /api/flight/mode": { ok: true } } }); });

  test("the operator is told, in the place of the map", () => assert.match(F.text("#map .no-map"), /map could not be loaded/));
  test("the vehicle is still polled: the ground station heartbeat depends on it", async () => {
    F.server.clear(); await advance(3000);
    assert.ok(F.server.gets("/api/flight").length >= 10);
  });
  test("the horizon and the vehicle state follow the telemetry", async () => {
    await F.show(state({ armed: true, mode: "AUTO" }, { alt: 77 }));
    assert.ok(F.hud()); assert.match(F.text("#veh-pill"), /AUTO/);
  });
  test("RTL is sent", async () => {
    F.server.clear(); await F.click('button[data-mode="RTL"]');
    assert.equal(F.server.sent("/api/flight/mode").length, 1);
  });
  test("every view opens, and a waypoint without a position is kept but not written to the vehicle", async () => {
    for (const v of ["plan", "params", "rc", "logs", "data", "plan"]) { await F.click(`#tabs button[data-view=${v}]`); await F.poll(); }
    await F.show(state({}, { lat: null, lon: null }));
    await F.click("#btn-wp-takeoff"); await F.click("#wp-body [data-op=below]");          // the new one is placed at the middle of the map
    const plan = JSON.parse(F.window.localStorage.getItem("gcs-plan"));
    assert.deepEqual(plan.map((it) => [it.command, it.lat, it.lon]), [[22, 0, 0], [16, 0, 0]]);
    F.server.clear(); await F.click("#btn-wp-write");
    assert.deepEqual(F.server.log, []); assert.match(F.toast().text, /no position/);
  });
});
