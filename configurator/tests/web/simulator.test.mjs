// "Run simulation": dialog, start, progress, stop, and the mark that no real vehicle is flown.
import test, { describe, beforeEach } from "node:test";
import assert from "node:assert/strict";
import { page, flush, advance, refuse, deferred, DOWN } from "./leaflet_fly.mjs";

const OFF = { phase: "off", running: false, installed: { copter: true, plane: false }, notes: [], progress: 0 };
let F, sim, st, errors, started, build;
async function open(o = {}) {
  F = page({ html: `<button id="btn-sim">Run simulation</button>`, routes: { "GET /api/simulator": () => st, ...o.routes }, storage: o.storage });
  st = { ...OFF, ...o.st }; errors = []; started = 0;
  build = { components: { frame: [{}] }, options: { a: 1 } };
  sim = (await F.mod("simulator.js")).initSimulator({ getBuild: o.noBuild ? undefined : () => build, error: (m) => errors.push(m), started: () => started++ });
}
const dlg = () => F.$("dialog"), text = () => F.text("dialog"), button = (t) => F.$$("dialog button").find((b) => b.textContent === t);
const begin = async () => { await F.click("#btn-sim"); await F.click(button("Start simulation")); };
beforeEach(() => open());

describe("start", () => {
  test("says that commands go to a simulated vehicle; cancel does nothing", async () => {
    await F.click("#btn-sim");
    assert.match(text(), /simulated vehicle, not to a real one/); assert.doesNotMatch(text(), /downloaded once/);
    await F.click(button("Cancel")); assert.equal(dlg().open, false); assert.deepEqual(F.server.log, []);
  });
  test("sends the build and the position, and remembers it", async () => {
    await F.click("#btn-sim"); F.$("#sim-lat").value = "-33.5"; F.$("#sim-lon").value = "151.25"; F.$("#sim-alt").value = "0"; F.$("#sim-fresh").checked = true;
    await F.click(button("Start simulation"));
    assert.deepEqual(F.server.log, [["POST", "/api/simulator/start", { ...build, lat: -33.5, lon: 151.25, alt: 0, fresh: true }]]);
    assert.deepEqual(JSON.parse(F.window.localStorage.getItem("gcs-sim-home")), { lat: -33.5, lon: 151.25, alt: 0 });
  });
  for (const [id, v] of [["lat", ""], ["lat", "90.1"], ["lat", "-91"], ["lon", "181"], ["lon", ""], ["alt", ""], ["alt", "6001"], ["alt", "-501"]]) {
    test(`${id} = "${v}" is not accepted`, async () => { await F.click("#btn-sim"); F.$(`#sim-${id}`).value = v; await F.click(button("Start simulation")); assert.deepEqual(F.server.log, []); });
  }
  test("a quadplane needs the plane simulator: download is announced", async () => { build.components.vtol_frame = [{}]; await F.click("#btn-sim"); assert.match(text(), /downloaded once/); });
  test("without a build from the page the saved one is used, damaged or not", async () => {
    await open({ noBuild: true, storage: { "gcs-configurator-build-v2": { components: { esc: [1] }, options: { o: 2 } } } }); await begin();
    assert.deepEqual([F.server.log[0][2].components, F.server.log[0][2].options], [{ esc: [1] }, { o: 2 }]);
    await open({ noBuild: true, storage: { "gcs-configurator-build-v2": 5, "gcs-sim-home": "x" } }); await begin();
    assert.deepEqual([F.server.log[0][2].components, F.server.log[0][2].lat], [{}, 39.925018]);
  });
  test("refused start and unreachable server are shown as text", async () => {
    F.server.routes["POST /api/simulator/start"] = () => refuse(409, "<b>vehicle connected</b>"); await begin();
    assert.equal(F.$("dialog p b"), null); assert.match(text(), /<b>vehicle connected<\/b>/); await F.click(button("Close")); assert.equal(dlg().open, false);
    F.server.routes["GET /api/simulator"] = DOWN; await F.click("#btn-sim"); assert.equal(errors.length, 1); assert.equal(dlg().open, false);
  });
});

describe("progress", () => {
  test("download, connecting, running", async () => {
    await F.click("#btn-sim"); st = { ...OFF, phase: "downloading", progress: 0.426 }; await F.click(button("Start simulation"));
    assert.match(text(), /Downloading the simulator… 43 %/);
    st = { ...OFF, phase: "connecting" }; await advance(400); assert.match(text(), /Connecting/); assert.equal(started, 0);
    assert.equal(F.fire(dlg(), "cancel").defaultPrevented, true, "Esc does not hide a running start");
    st = { ...OFF, phase: "running", running: true, notes: ["<b>n</b>"] }; await advance(400);
    assert.equal(started, 1); assert.match(text(), /connected.*<b>n<\/b>/); assert.equal(F.$("dialog li b"), null);
    assert.equal(F.fire(dlg(), "cancel").defaultPrevented, false);
    F.server.clear(); await advance(3000); assert.equal(F.server.calls.length, 0);
  });
  test("failed", async () => { await F.click("#btn-sim"); st = { ...OFF, phase: "starting" }; await F.click(button("Start simulation")); st = { ...OFF, phase: "failed", error: "<i>port busy</i>" }; await advance(400); assert.match(text(), /<i>port busy<\/i>/); assert.equal(started, 0); });
  test("switched off elsewhere closes the dialog", async () => { await F.click("#btn-sim"); st = { ...OFF, phase: "starting" }; await F.click(button("Start simulation")); st = OFF; await advance(400); assert.equal(dlg().open, false); assert.equal(started, 0); });
  test("the button joins a start that is already running", async () => { st = { ...OFF, phase: "starting" }; await F.click("#btn-sim"); assert.match(text(), /Starting/); assert.deepEqual(F.server.log, []); });
  test("cancel stops the simulator and the questions", async () => {
    await F.click("#btn-sim"); st = { ...OFF, phase: "starting" }; await F.click(button("Start simulation")); F.server.clear();
    await F.click(button("Cancel")); assert.deepEqual(F.server.log, [["POST", "/api/simulator/stop", undefined]]); assert.equal(dlg().open, false);
    F.server.clear(); await advance(2000); assert.equal(F.server.calls.length, 0);
  });
  test("an answer that arrives after cancelling does not bring the dialog back", async () => {
    await F.click("#btn-sim"); st = { ...OFF, phase: "starting" }; await F.click(button("Start simulation"));
    const d = deferred(); F.server.routes["GET /api/simulator"] = () => d.promise; await advance(400);
    await F.click(button("Cancel")); d.resolve({ ...OFF, phase: "connecting" }); await flush();
    assert.equal(dlg().open, false);
  });
  test("an error that arrives after cancelling does not bring the dialog back either", async () => {
    await F.click("#btn-sim"); st = { ...OFF, phase: "starting" }; await F.click(button("Start simulation"));
    const d = deferred(); F.server.routes["GET /api/simulator"] = () => d.promise; await advance(400);
    await F.click(button("Cancel")); d.reject(new Error("late")); await flush();
    assert.equal(dlg().open, false);
  });
});

describe("mark", () => {
  test("banner, button and page follow the vehicle", async () => {
    const seen = () => [F.$(".sim-banner").hidden, F.document.body.classList.contains("simulated"), F.text("#btn-sim")];
    for (const [v, want] of [[true, [false, true, "Stop simulation"]], [false, [true, false, "Run simulation"]], [true, [false, true, "Stop simulation"]], [undefined, [true, false, "Run simulation"]], [null, [true, false, "Run simulation"]]]) { sim.show(v); assert.deepEqual(seen(), want); }
    sim.show(true); assert.match(F.text(".sim-banner"), /SIMULATION: no real vehicle/);
  });
  test("while simulating the button stops", async () => { sim.show(true); await F.click("#btn-sim"); assert.deepEqual(F.server.log, [["POST", "/api/simulator/stop", undefined]]); F.server.routes["POST /api/simulator/stop"] = () => refuse(500, "x"); await F.click("#btn-sim"); assert.deepEqual(errors, ["x"]); });
});
