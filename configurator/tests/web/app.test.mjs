// Parts Configurator page: wizard, warnings, preview, writing to the vehicle, builds, connection.
import test, { describe, beforeEach } from "node:test";
import assert from "node:assert/strict";
import { reply } from "./helpers.mjs";
import { page, flush, advance, refuse, deferred, DOWN } from "./leaflet_fly.mjs";

const CATALOG = () => structuredClone({
  versions: ["4.5.7", "4.6.3"], default_version: "4.6.3", starter: { frame: "x500", gps: ["m10"] }, options: [{ id: "fence", label: "Fence", type: "bool", default: true }],
  drone_types: [{ id: "cine", name: "Cinewhoop", description: "<b>small</b>", typical: { prop_in: [2.5, 3], cells: [4, 4] }, apply: { frame: "tiny" }, frame_values: { cls: 2 }, notes: "note", sources: ["https://e.org/x"] }, { id: "plain", name: "Plain" }],
  categories: [{ id: "frame", title: "Frame", required: true, max_instances: 1, presets: [{ id: "x500", name: "X500", values: { size: 500 } }, { id: "tiny", name: "Tiny", verify: true, values: { size: 100 } }],
    fields: [{ id: "size", label: "Size", type: "number", default: null, unit: "mm" }, { id: "cls", label: "Class", type: "select", default: 1, options: [{ value: 1, label: "Quad" }, { value: 2, label: "Hexa" }] }] },
  { id: "vtol_frame", title: "QuadPlane", required: false, max_instances: 1, presets: [], fields: [] },
  { id: "esc", title: "ESC", required: true, max_instances: 1, presets: [{ id: "e1", name: "E1", values: {} }], fields: [] },
  { id: "gps", title: "GPS", required: false, max_instances: 2, presets: [{ id: "m10", name: "M10", values: {} }], fields: [] }],
});
const P = (name, value, status = "changed", o = {}) => ({ name, value, current: 1, status, reboot: false, known: true, issues: [], doc: "", title: "", source: "frame", reason: "because", ...o });
const RESULT = (o = {}) => ({ params: [P("A_PARAM", 5, "changed", { reboot: true, bits: [1] }), P("B_PARAM", 1, "same"), P("C_PARAM", 2, "missing"), P("D_PARAM", 3, "kept")], errors: [], warnings: [], notes: [], files: [], alerts: [], firmware: "ArduCopter", version: "4.6.3", vehicle: true, ...o });
const VEH = (o = {}) => ({ connected: true, link_open: true, armed: false, params_loading: false, params_received: 900, param_count: 900, firmware: "4.6.3", autopilot: "ArduCopter", metadata_version: "4.6.3", simulated: false, ...o });
const JOB = (o = {}) => ({ id: "j", state: "done", phase: "write", done: 2, total: 2, results: [{ name: "A_PARAM", status: "written", old: 1, new: 5 }], backup: "/x/backups/b 1.param", kept: [], reboot_needed: false, ...o });
let F;
async function open({ veh = VEH(), result = RESULT(), routes = {}, ...o } = {}) {
  F = page({ html: "index.html", ...o, routes: { "GET /api/catalog": CATALOG(), "GET /api/vehicle": () => F.veh, "POST /api/generate": () => F.result, "GET /api/builds": ["one", "<b>two</b>"],
    "GET /api/param-names/4.6.3": [["A_PARAM", "help"]], "GET /api/operator": { you: "operator", waiting: [] }, "GET /api/version": { version: "1", build: "", branch: "", release: true }, "POST /api/vehicle/write": JOB(), ...routes } });
  F.veh = veh; F.result = result;
  await F.mod("app.js"); await flush(12); await advance(250); F.server.clear();
}
const go = async (n) => F.click(`#stepper [data-step="${n}"]`);
const dlg = () => ({ open: F.$("#dlg").open, title: F.text("#dlg-title"), text: F.text("#dlg-content") });
const press = (t) => F.click(F.$$("#dlg-actions button").find((b) => b.textContent === t));
const writes = () => F.server.sent("/api/vehicle/write").map((c) => c.body);

describe("wizard", () => {
  beforeEach(() => open());
  test("starts at step 1 and walks through all nine", async () => {
    assert.match(F.text("#step-head"), /Step 1 \/ 9/); assert.equal(F.$("#btn-prev").disabled, true);
    const seen = [];
    for (let i = 0; i < 9; i++) { seen.push(F.text("#step-head h2")); await F.click("#btn-next"); }
    assert.deepEqual(seen, ["Drone type", "Frame", "Flight controller", "Propulsion", "Power", "Position and sensors", "Communication", "General options", "Preview"]);
    assert.ok(F.$("#btn-next").classList.contains("hidden")); assert.ok(!F.$("#preview").classList.contains("hidden"));
    await F.click("#btn-prev"); assert.equal(F.text("#btn-next"), "Preview →");
    assert.equal(F.window.localStorage.getItem("gcs-wizard-step"), "7");
  });
  test("each step shows only its parts", async () => { await go(1); assert.deepEqual(F.$$("#parts .card").map((c) => c.dataset.cat), ["frame", "vtol_frame"]); await go(3); assert.deepEqual(F.$$("#parts .card").map((c) => c.dataset.cat), ["esc"]); });
  for (const [raw, title] of [["3", /Step 4/], ["99", /Step 9/], ["-4", /Step 1/], ["", /Step 1/]]) test(`saved step "${raw}"`, async () => { await open({ raw: { "gcs-wizard-step": raw } }); assert.match(F.text("#step-head"), title); });
});
for (const raw of ["abc", "NaN", "1.5"]) {
  test(`saved step "${raw}" does not stop the page`, async () => { await open({ raw: { "gcs-wizard-step": raw } }).catch(() => {}); assert.match(F.text("#step-head"), /Step \d \/ 9/); });
}

describe("drone type", () => {
  beforeEach(() => open());
  const cards = () => F.$$(".type-card.on").map((c) => c.dataset.type);
  test("names and typical values, as text", () => { assert.match(F.text("#type-grid"), /2\.5–3" prop.*4S/); assert.equal(F.$("#type-grid .td b"), null); assert.deepEqual(cards(), [""]); });
  test("apply the parts", async () => {
    await F.click('[data-type="cine"]'); assert.match(dlg().text, /Frame: Tiny/); await press("Apply parts"); await advance(200);
    const b = F.server.sent("/api/generate").at(-1).body;
    assert.deepEqual([b.components.frame[0]._preset, b.components.frame[0].size, b.components.frame[0].cls, b.options.drone_type], ["tiny", 100, 2, "cine"]); assert.deepEqual(cards(), ["cine"]);
  });
  test("only the type: own parts stay", async () => { await F.click('[data-type="cine"]'); await press("Select the type only"); await advance(200); const b = F.server.sent("/api/generate").at(-1).body; assert.deepEqual([b.components.frame[0].size, b.options.drone_type], [500, "cine"]); });
  test("a type without parts needs no question; back to custom", async () => { await F.click('[data-type="plain"]'); assert.equal(dlg().open, false); assert.deepEqual(cards(), ["plain"]); await F.click('[data-type=""]'); await advance(200); assert.ok(!("drone_type" in F.server.sent("/api/generate").at(-1).body.options)); });
});

describe("warnings", () => {
  const alerts = [{ level: "critical", step: "esc", msg: "<b>too weak</b>" }, { level: "caution", step: "gps", msg: "no compass" }, { level: "critical", blocking: true, msg: "no motors" }, { level: "caution", step: "unknown_thing", msg: "odd" }];
  test("counted, shown at their step and on the preview", async () => {
    await open({ result: RESULT({ alerts }) });
    assert.match(F.text("#foot-mid"), /4 parameters 2 critical\s?2 caution/);
    assert.deepEqual(F.$$("#stepper .st").map((s) => s.querySelector(".critical")?.textContent || "").join(), ",,,1,,,,,1");
    await go(3); assert.match(F.text("#step-alerts"), /<b>too weak<\/b>/); assert.equal(F.$("#step-alerts b"), null);
    await go(2); assert.equal(F.text("#step-alerts"), "");
    await go(8); assert.match(F.text("#alert-board"), /Critical \(2\).*blocks the output.*Caution \(2\)/);
    await F.click('[data-goto="sensors"]'); assert.match(F.text("#step-head"), /Position and sensors/);
  });
  test("no warnings", async () => { await open(); await go(8); assert.match(F.text("#alert-board"), /No warnings/); });
});

describe("preview", () => {
  test("parameter table: values without float noise, marks, text", async () => {
    await open({ result: RESULT({ params: [P("<i>X</i>", 16.799999237, "changed", { known: false, override: true, reboot: true, title: "T", issues: [{ level: "soft", msg: "range" }] }), P("Y", 0, "same", { current: null })] }) }); await go(8);
    const r = F.$$("#params tbody tr"); assert.equal(F.$("#params i"), null);
    assert.equal(r[0].querySelector(".val").textContent.trim(), "16.8"); assert.match(r[0].textContent, /reboot.*not in this version.*custom.*outside documented range/s);
    assert.equal(r[1].querySelector(".val").textContent.trim(), "0"); assert.equal(r[1].querySelector(".cur-col").textContent.trim(), "—");
  });
  test("filter and search", async () => {
    await open(); await go(8); const names = () => F.$$("#params td.name").map((x) => x.firstChild.textContent);
    await F.click('[data-f="changed"]'); assert.deepEqual(names(), ["A_PARAM", "C_PARAM"]); await F.click('[data-f="reboot"]'); assert.deepEqual(names(), ["A_PARAM"]);
    await F.click('[data-f="all"]'); await F.set("#search", "b_p", "input"); assert.deepEqual(names(), ["B_PARAM"]); await F.set("#search", "zzz", "input"); assert.match(F.text("#params tbody"), /No parameters/);
  });
  test("part summary: values, missing required parts, double parts; edit goes to the step", async () => {
    await open({ storage: { "gcs-configurator-build-v2": { components: { frame: [{ _preset: "x500", size: 500, cls: 1 }], esc: [], gps: [{ _preset: "m10" }, {}] } } } }); await go(8);
    const t = F.text("#part-summary");
    assert.match(t, /Frame ?X500 Size: 500 mm ?Class: Quad/); assert.match(t, /ESC ?MISSING/); assert.match(t, /QuadPlane ?not fitted/); assert.match(t, /GPS #1 ?M10.*GPS #2 ?Custom values/);
    await F.click('#part-summary [data-step="3"]'); assert.match(F.text("#step-head"), /Propulsion/);
  });
  test("parameters adapted for the simulator are marked", async () => { await open({ result: RESULT({ params: [P("X", 1, "kept", { simulated: "<b>no BLHeli</b>" }), P("Y", 1, "changed", { simulated: "r", units: "<i>m</i>" })] }) }); await go(8); assert.match(F.text("#params tbody"), /not in the simulation.*adapted for the simulation/); assert.equal(F.$("#params tbody i"), null); });
  test("extra files can be downloaded", async () => { await open({ result: RESULT({ files: [{ name: "scripts/<b>.lua", content: "x=1", help: "h" }], notes: ["<i>n</i>"] }) }); await go(8); assert.equal(F.$("#messages i"), null); await F.click('[data-file="0"]'); assert.deepEqual([F.downloads[0].name, await F.downloads[0].blob.text()], ["<b>.lua", "x=1"]); });
});

describe("generating", () => {
  test("typing waits 200 ms and sends once", async () => { await open(); await go(1); for (const v of ["1", "12", "123"]) { await F.set("#f-frame-0-size", v, "input"); await advance(100); } assert.equal(F.server.sent("/api/generate").length, 0); await advance(100); assert.equal(F.server.sent("/api/generate").length, 1); assert.equal(F.server.sent("/api/generate")[0].body.components.frame[0].size, 123); });
  test("a slow old answer does not replace the newer one", async () => {
    await open(); const d = [deferred(), deferred()]; let n = 0; F.server.routes["POST /api/generate"] = () => d[n++].promise;
    await F.set("#build-name", "a", "input"); await advance(200); await F.set("#build-name", "b", "input"); await advance(200);
    d[1].resolve(RESULT({ params: [P("NEW", 1)] })); await flush(); d[0].resolve(RESULT({ params: [P("OLD", 1), P("OLD2", 1)] })); await flush();
    assert.match(F.text("#foot-mid"), /^1 parameters/);
  });
  for (const [name, r] of [["refused", () => refuse(422, "<b>bad motor</b>")], ["unreachable", DOWN]]) test(`${name}: critical, and nothing can be written or exported`, async () => { await open({ routes: { "POST /api/generate": r } }); await go(8); assert.match(F.text("#alert-board"), /could not be generated/); assert.equal(F.$("#alert-board b"), null); assert.deepEqual([F.$("#btn-write").disabled, F.$("#btn-export").disabled], [true, true]); assert.match(F.text("#params tbody"), /Fix the errors/); });
});

describe("vehicle state", () => {
  for (const [name, veh, result, cls, pill, write, reboot] of [
    ["ready", VEH(), RESULT(), "on", /Connected · ArduCopter 4\.6\.3 · 900 params/, false, false], ["armed", VEH({ armed: true }), RESULT(), "armed", /ARMED/, true, true],
    ["loading", VEH({ params_loading: true, params_received: 5 }), RESULT(), "busy", /Parameters 5\/900/, true, false], ["waiting", VEH({ connected: false }), RESULT(), "busy", /Waiting for heartbeat/, true, true],
    ["not connected", VEH({ connected: false, link_open: false }), RESULT(), "off", /Not connected/, true, true], ["build for another vehicle", VEH(), RESULT({ vehicle: false }), "on", /Connected/, true, false], ["errors", VEH(), RESULT({ errors: ["x"] }), "on", /Connected/, true, false]]) {
    test(name, async () => { await open({ veh, result }); assert.ok(F.$("#veh-pill").classList.contains(cls)); assert.match(F.text("#veh-pill"), pill); if (name !== "loading") assert.deepEqual([F.$("#btn-write").disabled, F.$("#btn-reboot").disabled], [write, reboot]); });
  }
  test("arming afterwards blocks writing", async () => { await open(); assert.equal(F.$("#btn-write").disabled, false); F.veh = VEH({ armed: true }); await advance(1500); assert.equal(F.$("#btn-write").disabled, true); });
  test("a lost server is not shown as connected", async () => { await open(); F.server.routes["GET /api/vehicle"] = DOWN; await advance(1500); assert.equal(F.text("#veh-pill"), "Not connected"); assert.equal(F.$("#btn-write").disabled, true); });
  test("an old answer does not cover a newer one", async () => {
    await open(); const slow = deferred(); let n = 0; F.server.routes["GET /api/vehicle"] = () => (n++ ? VEH({ armed: true }) : slow.promise);
    await advance(3000); assert.match(F.text("#veh-pill"), /ARMED/); slow.resolve(VEH()); await flush(); assert.match(F.text("#veh-pill"), /ARMED/);
  });
  test("a server slower than the polling still updates the page", async () => {
    await open(); F.server.routes["GET /api/vehicle"] = () => new Promise((r) => setTimeout(() => r(VEH({ armed: true })), 4000));
    await advance(6000); assert.match(F.text("#veh-pill"), /ARMED/);
  });
  test("a finished parameter list generates again", async () => { await open({ veh: VEH({ params_loading: true, params_received: 1 }) }); F.server.clear(); await advance(1500); assert.equal(F.server.sent("/api/generate").length, 0); F.veh = VEH(); await advance(1500); assert.equal(F.server.sent("/api/generate").length, 1); });
  test("connect, refusal, disconnect", async () => {
    await open({ veh: VEH({ connected: false, link_open: false }) }); F.$("#conn-url").value = " tcp:1:2 "; await F.click("#btn-connect");
    assert.deepEqual(F.server.sent("/api/vehicle/connect")[0].body, { url: "tcp:1:2" }); assert.equal(F.window.localStorage.getItem("gcs-conn-url"), "tcp:1:2");
    F.server.routes["POST /api/vehicle/connect"] = () => refuse(409, "<b>no</b>"); await F.click("#btn-connect"); assert.deepEqual(dlg(), { open: true, title: "Could not connect", text: "<b>no</b>" }); assert.equal(F.$("#btn-connect").disabled, false);
    F.veh = VEH(); await advance(1500); F.server.routes["POST /api/vehicle/disconnect"] = () => refuse(409, "ARMED"); await F.click("#btn-connect"); assert.equal(dlg().title, "Could not disconnect");
  });
});

describe("disconnecting an armed vehicle", () => {
  const cut = () => F.server.sent("/api/vehicle/disconnect").length;
  test("asks first", async () => {
    await open({ veh: VEH({ armed: true }), routes: { "POST /api/vehicle/disconnect": {} } }); await F.click("#btn-connect");
    assert.deepEqual([dlg().open, cut()], [true, 0]); assert.match(dlg().text, /ARMED.*Disconnect\?/); await press("Cancel"); assert.equal(cut(), 0);
    await F.click("#btn-connect"); await press("Disconnect"); assert.equal(cut(), 1);
  });
  for (const [name, v] of [["disarmed", {}], ["simulated", { armed: true, simulated: true }], ["a dead link", { armed: true, connected: false }]]) test(`no question: ${name}`, async () => { await open({ veh: VEH(v), routes: { "POST /api/vehicle/disconnect": {} } }); await F.click("#btn-connect"); assert.deepEqual([dlg().open, cut()], [false, 1]); });
});

describe("writing to the vehicle", () => {
  const start = async () => { await go(8); await F.click("#btn-write"); };
  test("asks, writes exactly the differing parameters, shows the backup", async () => {
    await open(); await start(); assert.match(dlg().text, /2 parameters will be written \(1 already.*1 parameters describe hardware.*1 of them need a reboot/);
    assert.deepEqual(writes(), []); await press("Write"); await flush();
    assert.deepEqual(writes(), [{ params: [{ name: "A_PARAM", value: 5, bits: [1] }, { name: "C_PARAM", value: 2 }] }]);
    assert.equal(dlg().title, "Writing finished"); assert.match(dlg().text, /written: 1.*A_PARAM: 1 → 5.*Backup: b 1\.param/); assert.equal(F.$("#dlg-content a").getAttribute("href"), "/api/vehicle/backups/b%201.param");
  });
  test("cancel writes nothing", async () => { await open(); await start(); await press("Cancel"); assert.deepEqual([writes(), dlg().open], [[], false]); });
  test("critical warnings: an extra step, 'Go back' ends it", async () => {
    await open({ result: RESULT({ alerts: [{ level: "critical", step: "esc", msg: "ESC too weak" }] }) }); await start();
    assert.match(dlg().text, /ESC too weak/); await press("Go back"); assert.deepEqual([writes(), dlg().open], [[], false]);
    await F.click("#btn-write"); await press("Continue anyway"); assert.equal(dlg().title, "Write to the vehicle?"); assert.deepEqual(writes(), []); await press("Write"); assert.equal(writes().length, 1);
  });
  const settled = () => new Promise((r) => setImmediate(() => setImmediate(r)));
  test("each dialog stays open until it is answered", async () => {
    await open({ result: RESULT({ alerts: [{ level: "critical", step: "esc", msg: "ESC too weak" }] }), routes: { "POST /api/vehicle/write": JOB({ results: [{ name: "A", status: "failed", old: 1, new: null, error: "refused" }] }) } }); await start();
    await press("Continue anyway"); await settled(); assert.deepEqual([dlg().open, dlg().title], [true, "Write to the vehicle?"]);
    await press("Write"); await flush(); await settled(); assert.equal(writes().length, 1); assert.deepEqual([dlg().open, dlg().title], [true, "Writing finished"]); assert.match(dlg().text, /refused/);
    F.$("#dlg").close(); await settled(); await press("Close"); assert.equal(dlg().open, false);
  });
  test("Escape answers with nothing", async () => { await open(); await start(); F.$("#dlg").close(); await settled(); await flush(); assert.deepEqual([writes(), dlg().open], [[], false]); await F.click("#btn-write"); assert.equal(dlg().title, "Write to the vehicle?"); });
  test("refused start", async () => { await open({ routes: { "POST /api/vehicle/write": () => refuse(409, "The vehicle is ARMED") } }); await start(); await press("Write"); assert.deepEqual(dlg(), { open: true, title: "Writing could not be started", text: "The vehicle is ARMED" }); });
  test("progress until the end", async () => {
    const steps = [JOB({ state: "running", done: 1 }), JOB()]; await open({ routes: { "POST /api/vehicle/write": JOB({ state: "running", done: 0 }), "GET /api/vehicle/jobs/j": () => steps.shift() } }); await start(); await press("Write");
    assert.match(dlg().text, /0\/2/); assert.equal(F.$$("#dlg-actions button").length, 0); await advance(400); assert.match(dlg().text, /1\/2/); assert.equal(F.$("#dlg-content .progress div").style.width, "50%"); await advance(400); assert.equal(dlg().title, "Writing finished");
  });
  test("progress cannot be read: says that writing may go on", async () => { await open({ routes: { "POST /api/vehicle/write": JOB({ state: "running" }), "GET /api/vehicle/jobs/j": DOWN } }); await start(); await press("Write"); await advance(400); assert.equal(dlg().title, "The write status could not be read"); assert.match(dlg().text, /may still be in progress/); });
  test("failed job is not called finished", async () => { await open({ routes: { "POST /api/vehicle/write": JOB({ state: "failed", error: "link <b>lost</b>", results: [] }) } }); await start(); await press("Write"); await flush(); assert.equal(dlg().title, "Writing failed"); assert.match(dlg().text, /link <b>lost<\/b>/); });
  test("single failures and invisible parameters are listed", async () => { await open({ routes: { "POST /api/vehicle/write": JOB({ results: [{ name: "A", status: "failed", old: 1, new: null, error: "<i>e</i>" }, { name: "B", status: "not_on_vehicle", old: null, new: 2 }, { name: "S", status: "same" }] }) } }); await start(); await press("Write"); await flush(); assert.match(dlg().text, /Error: 1 · not on vehicle: 1 · same: 1/); assert.match(F.text(".result-list"), /A: 1 → — \(Error\) — <i>e<\/i>\s?B: — → 2/); assert.doesNotMatch(F.text(".result-list"), /S:/); });
  test("values that differ from a real vehicle are listed after a simulation", async () => { await open({ routes: { "POST /api/vehicle/write": JOB({ kept: [{ name: "BLH", value: null, reason: "<b>r</b>" }, { name: "Z", value: 0, reason: "q" }] }) } }); await start(); await press("Write"); await flush(); assert.match(dlg().text, /2 parameters differ from a real vehicle.*BLH: not written — <b>r<\/b>.*Z: 0 — q/); });
  test("after writing the vehicle is read and compared again", async () => { await open(); await start(); await press("Write"); await flush(); F.server.clear(); await press("Close"); await flush(); assert.equal(F.server.gets("/api/vehicle").length, 1); assert.equal(F.server.sent("/api/generate").length, 1); });
  test("reboot is offered only if needed, and then done", async () => {
    await open({ routes: { "POST /api/vehicle/write": JOB({ reboot_needed: true }) } }); await start(); await press("Write"); await flush(); await press("Reboot"); assert.equal(F.server.sent("/api/vehicle/reboot").length, 1);
  });
});

describe("reboot", () => {
  const refreshes = () => F.server.sent("/api/vehicle/refresh").length;
  beforeEach(async () => { await open(); await go(8); await F.click("#btn-reboot"); });
  test("asks; cancel sends nothing", async () => { assert.equal(F.server.sent("/api/vehicle/reboot").length, 0); await press("Cancel"); assert.equal(F.server.sent("/api/vehicle/reboot").length, 0); });
  const reads = () => F.server.gets("/api/vehicle").length;
  // The page looks every second while it waits for the vehicle, afterwards only every 1.5 s
  const waiting = async () => { F.server.clear(); await advance(6000, 100); return reads() > 6; };
  test("waits for the link to drop and come back, then until the server has read all parameters", async () => {
    await press("Reboot"); await advance(2000); F.veh = VEH({ connected: false }); assert.equal(await waiting(), true);
    F.veh = VEH({ params_loading: true, params_received: 5 }); assert.equal(await waiting(), true); assert.match(F.text("#veh-pill"), /Parameters 5\/900/);
    F.veh = VEH({ params_received: 899 }); assert.equal(await waiting(), true, "one parameter is missing");
    F.veh = VEH(); await advance(1100, 100); assert.equal(await waiting(), false); assert.equal(refreshes(), 0, "the server reads them by itself");
  });
  test("a drop that is never seen: goes on after about 12 s", async () => { await press("Reboot"); await advance(6000, 100); assert.equal(await waiting(), true); await advance(2000, 100); assert.equal(await waiting(), false); });
  test("the vehicle does not come back: no reading", async () => { await press("Reboot"); F.veh = VEH({ connected: false }); await advance(70000, 500); assert.equal(refreshes(), 0); assert.equal(F.$("#btn-write").disabled, true); });
  test("refusal", async () => { F.server.routes["POST /api/vehicle/reboot"] = () => refuse(409, "ARMED"); await press("Reboot"); assert.match(dlg().text, /ARMED/); });
});

describe("builds and export", () => {
  beforeEach(() => open());
  test("a name is needed; the name is encoded", async () => { await F.click("#btn-save"); assert.equal(dlg().title, "A build name is required"); assert.equal(F.server.sent().length, 0); await F.set("#build-name", "X/1 \u00fc", "input"); await F.click("#btn-save"); const c = F.server.sent().find((x) => x.method === "PUT"); assert.equal(c.path, `/api/builds/${encodeURIComponent("X/1 \u00fc")}`); assert.equal(c.body.name, "X/1 \u00fc"); });
  test("names are text", () => { assert.equal(F.$("#build-list b"), null); assert.deepEqual(F.$$("#build-list option").map((o) => o.value), ["", "one", "<b>two</b>"]); });
  test("load: old single-part format, options, firmware", async () => { F.server.routes["GET /api/builds/one"] = { name: "one", firmware: "4.5.7", components: { frame: { size: 77, cls: 1 }, gps: null }, options: { fence: false } }; F.veh = VEH({ connected: false }); await advance(1500); await F.set("#build-list", "one"); await advance(200); const b = F.server.sent("/api/generate").at(-1).body; assert.deepEqual(b, { name: "one", firmware: "4.5.7", components: { frame: [{ size: 77, cls: 1 }], gps: [] }, options: { fence: false } }); });
  test("delete: asks, deletes, and what is on the screen counts as not saved", async () => {
    await F.click("#btn-delete"); assert.equal(dlg().title, "Could not delete"); assert.equal(F.server.sent().length, 0);
    F.server.routes["GET /api/builds/one"] = { name: "one", firmware: null, components: { frame: [{ size: 77, cls: 1 }] }, options: {} };
    F.server.routes["DELETE /api/builds/one"] = { ok: true };
    await F.set("#build-list", "one"); F.dialogs.confirm = false; await F.click("#btn-delete"); assert.equal(F.server.sent("/api/builds/one").length, 0);
    F.dialogs.confirm = true; F.dialogs.asked.length = 0; await F.click("#btn-delete");
    assert.match(F.dialogs.asked[0], /'one'\? This cannot be undone/); assert.equal(F.server.sent("/api/builds/one").length, 1);
    F.dialogs.asked.length = 0; await F.click("#btn-new"); assert.equal(F.dialogs.asked.length, 1, "not saved any more");
  });
  test("load and save errors", async () => { F.server.routes["GET /api/builds/one"] = () => refuse(404, "gone"); await F.set("#build-list", "one"); assert.deepEqual([dlg().title, dlg().text], ["Could not load", "gone"]); F.server.routes["PUT /api/builds/z"] = () => refuse(500, "disk"); await F.set("#build-name", "z", "input"); await F.click("#btn-save"); assert.equal(dlg().title, "Could not save"); });
  test("export: safe file name", async () => { F.server.routes["POST /api/export"] = () => reply("A 1\n", { type: "text/plain" }); await F.set("#build-name", "../X 1/\u00fc", "input"); await F.click("#btn-export"); assert.equal(F.downloads[0].name, ".._X_1_.param"); assert.equal(await F.downloads[0].blob.text(), "A 1\n"); F.server.routes["POST /api/export"] = () => refuse(422, "bad"); await F.click("#btn-export"); assert.equal(dlg().title, "Could not export"); });
  test("new: example build, step 1", async () => { await go(1); await F.set("#f-frame-0-size", "1"); await F.click("#btn-new"); await advance(200); const b = F.server.sent("/api/generate").at(-1).body; assert.deepEqual([b.name, b.components.frame[0].size, b.components.esc[0]._preset, b.components.vtol_frame], ["", 500, "e1", []]); assert.match(F.text("#step-head"), /Step 1/); });
  test("firmware choice", async () => { F.veh = null; await advance(1500); await F.set("#fw-select", "4.5.7"); await advance(200); assert.equal(F.server.sent("/api/generate").at(-1).body.firmware, "4.5.7"); assert.equal(F.server.gets("/api/param-names/4.5.7").length, 1); });
});

describe("saved work", () => {
  const KEY = "gcs-configurator-build-v2";
  test("comes back after a reload", async () => { await open({ storage: { [KEY]: { build: { name: "N", firmware: null }, components: { frame: [{ size: 42, cls: 2 }] }, options: { fence: false } } } }); await go(1); assert.equal(F.$("#f-frame-0-size").value, "42"); assert.equal(F.$("#build-name").value, "N"); });
  for (const raw of ["{", "null", "5", "[]", "{}", '{"components":null}']) test(`damaged ${raw}: example build`, async () => { await open({ raw: { [KEY]: raw } }); await go(1); assert.equal(F.$("#f-frame-0-size").value, "500"); });
  test("parts that are not lists do not stop the page", async () => { await open({ raw: { [KEY]: '{"components":{"frame":{"size":5}}}', "gcs-wizard-step": "1" } }).catch(() => {}); assert.ok(F.$("#f-frame-0-size")); });
});

describe("nothing is lost by accident", () => {
  test("new and load ask when there are changes that are not saved", async () => {
    await open(); await go(1); await F.set("#f-frame-0-size", "1");
    F.dialogs.confirm = false; await F.click("#btn-new"); await advance(200);
    assert.equal(F.dialogs.asked.length, 1); assert.match(F.text("#step-head"), /Step 2/); assert.equal(F.$("#f-frame-0-size").value, "1");
    F.dialogs.confirm = true; await F.click("#btn-new"); await advance(200); assert.match(F.text("#step-head"), /Step 1/);
    F.dialogs.asked.length = 0; await F.click("#btn-new"); assert.deepEqual(F.dialogs.asked, [], "nothing to lose now");
  });
});
