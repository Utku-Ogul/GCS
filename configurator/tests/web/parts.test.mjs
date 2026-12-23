// Parts form: templates, fields, instances, ports, custom frame, custom parameters.
import test, { describe, beforeEach } from "node:test";
import assert from "node:assert/strict";
import { page } from "./leaflet_fly.mjs";

const num = (id, o = {}) => ({ id, label: id, type: "number", default: null, ...o });
const port = { id: "port", label: "Port", type: "port", default: null };
const CATALOG = () => structuredClone({
  options: [{ id: "fence", label: "Fence", type: "bool", default: true }, num("fence_alt", { default: 120, unit: "m", show_if: { fence: true } })],
  categories: [
    { id: "frame", title: "Frame", required: true, max_instances: 1, presets: [{ id: "x500", name: "X500", values: { size: 500, cls: 1 } }, { id: "own", name: "Own", values: { cls: 15, motors: [{ angle: 0, dist: 1, dir: "cw", throttle: 1 }] } }],
      fields: [num("size", { min: 50, max: 5000, step: 1, unit: "mm", required: true }), { id: "cls", label: "Class", type: "select", default: 1, options: [{ value: 1, label: "Quad" }, { value: 2, label: "Hexa" }, { value: 15, label: "Custom" }] },
        { id: "motors", label: "Motors", type: "motors", default: [{ angle: 45, dist: 1, dir: "ccw", throttle: 1 }], show_if: { cls: 15 } }] },
    { id: "vtol_frame", title: "QuadPlane", required: false, max_instances: 1, presets: [{ id: "q", name: "Q", values: {} }], fields: [num("span")] },
    { id: "flight_controller", title: "Flight controller", required: true, max_instances: 1, presets: [{ id: "big", name: "Big", values: { ports: "TELEM1=1, GPS1=3;telem2=2" } }, { id: "small", name: "Small", values: { ports: "TELEM1=1" } }], fields: [{ id: "ports", label: "Ports", type: "portmap", default: "" }] },
    { id: "gps", title: "GPS (receiver)", required: false, max_instances: 2, presets: [{ id: "m10", name: "M10", vendor: "Holybro", verify: true, need_input: ["rate"], values: { rate: 5, port: "GPS1" }, specs: { chip: "<b>M10</b>" }, notes: "<i>n</i>", sources: ["https://e.org/a", "javascript:alert(1)"] }],
      fields: [port, num("rate", { default: 10, param: "GPS{b}_RATE" }), num("adv", { advanced: true }), { id: "mask", label: "Mask", type: "bitmask", default: null, bits: [{ bit: 0, label: "GPS" }, { bit: 3, label: "Galileo" }, { bit: 6, label: "GLONASS" }] },
        { id: "type", label: "Type", type: "select", default: null, options: [{ value: 0, label: "None" }, { value: 1, label: "Auto" }] }, { id: "txt", label: "Text", type: "text", default: "" }] }],
});
let F, m, form, changes;
beforeEach(async () => {
  F = page({ html: `<div id="parts"></div>` }); m = await F.mod("parts.js"); changes = 0;
  form = new m.PartsForm(F.$("#parts"), CATALOG(), () => changes++);
  for (const [c, p] of [["frame", "x500"], ["flight_controller", "big"], ["gps", "m10"]]) form.components[c] = [m.presetValues(form.cat(c), p)];
  form.components.vtol_frame = []; form.render();
});
const choose = async (cat, id) => { await F.click(`[data-pick="${cat}"]`); await F.click(`[data-choose="${id}"]`); };
const gps = (i = 0) => form.components.gps[i], fld = (id) => F.$(`#f-${id}`);

test("a part saved as my part is selected in its card at once", async () => {
  F.dialogs.prompt = ["Mine"]; const n = changes;
  await F.click('[data-save="frame"]'); await new Promise((r) => setImmediate(r));
  assert.match(F.text("#parts"), /Mine/); assert.ok(F.$('[data-forget="frame"]')); assert.equal(changes, n + 1);
});

describe("values", () => {
  for (const [show_if, values, want] of [[undefined, {}, true], [{ a: 1 }, { a: 1 }, true], [{ a: 1 }, { a: "1" }, true], [{ a: 1 }, { a: 2 }, false], [{ a: [1, 2] }, { a: 2 }, true], [{ a: [1, 2] }, { a: 3 }, false], [{ a: 1, b: 2 }, { a: 1, b: 3 }, false], [{ a: true }, { a: true }, true], [{ a: true }, { a: false }, false], [{ a: true }, {}, false], [{ a: 0 }, { a: null }, false]]) {
    test(`visible ${JSON.stringify([show_if, values])}`, () => assert.equal(m.visible({ show_if }, values), want));
  }
  test("a value without data is empty, never the default", () => { assert.equal(gps().rate, null); assert.ok(fld("gps-0-rate").closest(".field").classList.contains("missing")); assert.match(F.text("#parts"), /No data found for this part/); });
  test("defaults and templates are copied, not shared", () => {
    const cat = form.cat("frame"), a = m.presetValues(cat, "own"), b = m.presetValues(cat, "own"), d = m.defaults(cat.fields);
    a.motors[0].angle = 99; d.motors[0].angle = 99;
    assert.equal(b.motors[0].angle, 0); assert.equal(m.defaults(cat.fields).motors[0].angle, 45);
  });
  test("no or an unknown template: defaults, no template name", () => { for (const id of [null, "gone"]) assert.deepEqual([m.presetValues(form.cat("frame"), id)._preset, m.presetValues(form.cat("frame"), id).cls], [null, 1]); });
  test("ports of the flight controller", () => { assert.deepEqual(form.fcPorts(), ["TELEM1", "GPS1", "TELEM2"]); form.components.flight_controller = []; assert.deepEqual(form.fcPorts(), []); });
});

describe("fields", () => {
  for (const [typed, want] of [["7.5", 7.5], ["0", 0], ["-3", -3], ["", null], ["1e2", 100], ["abc", null]]) test(`number "${typed}" is ${want}`, async () => { await F.set(fld("gps-0-rate"), typed); assert.equal(gps().rate, want); assert.ok(changes > 0); });
  test("0 is shown as 0 and is not missing", () => { form.components.frame[0].size = 0; form.render(); assert.equal(fld("frame-0-size").value, "0"); assert.ok(!fld("frame-0-size").closest(".field").classList.contains("missing")); });
  test("empty required field is marked", () => { form.components.frame[0].size = null; form.render(); assert.match(fld("frame-0-size").closest(".field").textContent, /Required/); });
  test("select without default: empty = not written", async () => { assert.equal(fld("gps-0-type").value, ""); await F.set(fld("gps-0-type"), "0"); assert.equal(gps().type, "0"); await F.set(fld("gps-0-type"), ""); assert.equal(gps().type, null); });
  test("bit mask adds and removes single bits; none = keep the default", async () => {
    const bit = (b) => F.$(`#parts [data-field="mask"][data-bit="${b}"]`);
    await F.set(bit(0), true); await F.set(bit(6), true); await F.set(bit(3), true); assert.equal(gps().mask, 73);
    assert.deepEqual([0, 3, 6].map((b) => bit(b).checked), [true, true, true]); assert.match(F.text("#parts"), /Value: 73/);
    await F.set(bit(3), false); assert.equal(gps().mask, 65); await F.set(bit(0), false); await F.set(bit(6), false); assert.equal(gps().mask, null);
  });
  test("conditional field appears with its condition", async () => { assert.equal(fld("frame-0-motors"), null); assert.equal(F.$(".motors"), null); await F.set(fld("frame-0-cls"), "15"); assert.ok(F.$(".motors")); });
  test("typing does not redraw (the focus stays)", async () => { const el = fld("gps-0-rate"); el.focus(); await F.set(el, "1", "input"); assert.equal(fld("gps-0-rate"), el); assert.equal(F.document.activeElement, el); });
  test("parameter name of the second instance", () => { form.components.gps.push(m.presetValues(form.cat("gps"), null)); form.render(); assert.deepEqual(F.$$('label[for$="-rate"] code').map((c) => c.textContent), ["GPS_RATE", "GPS2_RATE"]); });
  test("general options", async () => { assert.ok(fld("__options-0-fence_alt")); await F.set(fld("__options-0-fence_alt"), "80"); assert.deepEqual(form.options, { fence_alt: 80 }); await F.set(fld("__options-0-fence"), false); assert.equal(fld("__options-0-fence_alt"), null); assert.equal(form.options.fence, false); });
  test("texts are not HTML, only http links are links", () => { gps().txt = '"><img src=x>'; form.render(); assert.equal(F.$("#parts img, #parts .specs b b, #parts .pnote i"), null); assert.deepEqual(F.$$("#parts .psrc a").map((a) => a.href), ["https://e.org/a"]); assert.equal(fld("gps-0-txt").value, '"><img src=x>'); });
  test("a damaged number of a saved build is not HTML", () => { gps().rate = '"><img src=x>'; form.render(); assert.equal(F.$("#parts img"), null); });
  test("damaged numbers of a custom motor layout are not HTML", () => {
    const bad = '"><img src=x>'; F.$("#parts").innerHTML = form.motorsHTML("frame", 0, [{ angle: bad, dist: bad, throttle: bad, dir: "cw" }]);
    assert.equal(F.$("#parts img"), null);
  });
});

describe("instances and templates", () => {
  test("add up to the maximum, remove the right one", async () => {
    gps().txt = "first"; await F.click('[data-add="gps"]'); gps(1).txt = "second"; assert.equal(F.$('[data-add="gps"]'), null);
    await F.click('[data-remove="gps"][data-i="0"]'); assert.deepEqual(form.components.gps.map((g) => g.txt), ["second"]);
  });
  test("switching an optional part off and on starts from the template", async () => { gps().rate = 3; await F.set('[data-toggle="gps"]', false); assert.deepEqual(form.components.gps, []); await F.set('[data-toggle="gps"]', true); assert.deepEqual([gps()._preset, gps().rate], ["m10", null]); });
  test("a required part cannot be switched off", () => { assert.equal(F.$('[data-toggle="frame"]'), null); assert.equal(F.$('[data-remove="frame"]'), null); });
  test("another template replaces the values but keeps the custom parameters", async () => { gps()._overrides = "A=1"; gps().txt = "x"; await choose("gps", ""); assert.deepEqual([gps()._preset, gps().rate, gps().txt, gps()._overrides], [null, 10, "", "A=1"]); });
  test("a QuadPlane frame hides the copter frame", async () => { assert.ok(F.$('[data-cat="frame"]')); await F.set('[data-toggle="vtol_frame"]', true); assert.equal(form.vtol, true); assert.equal(F.$('.card[data-cat="frame"]'), null); });
  test("wizard step shows only its categories", () => { form.only = ["gps"]; form.render(); assert.deepEqual(F.$$(".card").map((c) => c.dataset.cat), ["gps"]); form.only = ["__options"]; form.render(); assert.deepEqual(F.$$(".card").map((c) => c.dataset.cat), ["__options"]); });
});

describe("ports", () => {
  test("another flight controller: ports it does not have are cleared, others stay", async () => {
    form.components.gps.push({ ...m.presetValues(form.cat("gps"), null), port: "telem1" });
    await choose("flight_controller", "small");
    assert.deepEqual(form.components.gps.map((g) => g.port), [null, "telem1"]);
    assert.match(fld("gps-0-port").value, /^$/);
  });
  test("a port the board does not have stays visible until then", () => { gps().port = "UART9"; form.render(); assert.equal(fld("gps-0-port").value, "UART9"); });
  test("editing the port map checks again", async () => { await F.set(fld("flight_controller-0-ports"), "TELEM1=1"); assert.equal(gps().port, null); });
});

describe("custom frame", () => {
  const motors = () => form.components.frame[0].motors, btn = (s) => F.click(`#parts ${s}`);
  beforeEach(() => { form.components.frame = [m.presetValues(form.cat("frame"), "own")]; form.render(); });
  // ArduPilot quad X: front right CCW, rear right CW, rear left CCW, front left CW (seen from above, clockwise from the front right)
  for (const [n, angles] of [[4, [45, 135, 225, 315]], [6, [30, 90, 150, 210, 270, 330]], [8, [23, 68, 113, 158, 203, 248, 293, 338]], [3, [0, 120, 240]]]) {
    test(`even layout ${n}`, async () => { await btn(`[data-motor-fill="${n}"]`); assert.deepEqual(motors().map((x) => x.angle), angles); assert.deepEqual(motors().map((x) => x.dir), angles.map((_, i) => (i % 2 ? "cw" : "ccw"))); assert.ok(motors().every((x) => x.dist === 1 && x.throttle === 1)); });
  }
  test("add, edit, delete", async () => {
    await btn("[data-motor-add]"); assert.deepEqual(motors().map((x) => x.dir), ["cw", "cw"]);
    await F.set('[data-motor="1"][data-mf="angle"]', "90"); await F.set('[data-motor="1"][data-mf="dir"]', "ccw"); await F.set('[data-motor="1"][data-mf="dist"]', "0.5", "input");
    assert.deepEqual(motors()[1], { angle: 90, dist: 0.5, dir: "ccw", throttle: 1 });
    await btn('[data-motor-del="0"]'); assert.deepEqual(motors().map((x) => x.angle), [90]);
  });
  test("drawing: 0° is up (nose), 90° is right", () => {
    form.components.frame[0].motors = [{ angle: 0, dist: 1, dir: "cw" }, { angle: 90, dist: 2, dir: "ccw" }]; form.render();
    const c = F.$$("#parts svg .prop").map((e) => [+(+e.getAttribute("cx")).toFixed(1) + 0, +(+e.getAttribute("cy")).toFixed(1) + 0]);
    assert.deepEqual(c, [[0, -47.5], [95, 0]]);
  });
});

describe("custom parameters", () => {
  const box = (k, of) => F.$(`[data-cat="gps"][data-ovr="${k}"][data-of="${of}"]`);
  test("typed as NAME=value lines, names in capitals", async () => {
    await F.click('[data-ovr-add="gps"]'); await F.set(box(0, "name"), "gps_type", "input"); await F.set(box(0, "value"), "2", "input");
    await F.click('[data-ovr-add="gps"]'); await F.set(box(1, "name"), "B", "input"); await F.set(box(1, "value"), "-1.5", "input");
    assert.equal(gps()._overrides, "GPS_TYPE=2\nB=-1.5");
    await F.click('[data-cat="gps"][data-ovr-del="0"]'); assert.equal(gps()._overrides, "B=-1.5"); assert.equal(box(0, "name").value, "B");
  });
  test("value is text, section stays open", async () => { gps()._overrides = '"><img src=x>=1'; form.render(); assert.equal(F.$("#parts img"), null); });
  test("belongs to its own instance", async () => { form.components.gps.push(m.presetValues(form.cat("gps"), null)); form.render(); await F.click('[data-ovr-add="gps"][data-i="1"]'); await F.set('[data-ovr="0"][data-of="name"][data-i="1"]', "X", "input"); assert.deepEqual(form.components.gps.map((g) => g._overrides), ["", "X="]); });
});

describe("part search", () => {
  const list = [{ id: "a", name: "2207 1950KV", vendor: "Emax" }, { id: "b", name: "2207 2450KV", vendor: "iFlight", specs: { cells: "4-6S" } }, { id: "c", name: "Cube", values: { hwdef: "CubeOrange" } }];
  for (const [q, vendor, want] of [["", "", ["a", "b", "c"]], ["2207 1950", "", ["a"]], ["1950 2207 emax", "", ["a"]], ["6s", "", ["b"]], ["cubeorange", "", ["c"]], ["2207", "iFlight", ["b"]], ["  ", "", ["a", "b", "c"]], ["(", "", []]]) {
    test(`"${q}" ${vendor}`, () => assert.deepEqual(m.searchPresets(list, q, vendor).map((p) => p.id), want));
  }
  test("Escape closes the list and changes nothing", async () => {
    const before = structuredClone(gps()); await F.click('[data-pick="gps"]'); assert.ok(F.$(".picker"));
    F.$("[data-pickq]").dispatchEvent(new F.window.KeyboardEvent("keydown", { key: "Escape", bubbles: true })); assert.equal(F.$(".picker"), null); assert.deepEqual(gps(), before);
  });
  test("damaged own parts in the browser are not HTML and do not stop the page", async () => {
    for (const mine of [5, [], { gps: "x" }, { gps: [{ id: '"><img src=x>', name: "<img src=x>", values: {} }] }]) {
      F.window.localStorage.setItem("gcs-my-parts", JSON.stringify(mine));
      const f = new m.PartsForm(F.$("#parts"), CATALOG(), () => {}); f.components = structuredClone(form.components); f.render();
      f.pick = { cat: "gps", i: 0, q: "", vendor: "" }; f.render(); assert.ok(F.$(".picker")); assert.equal(F.$("#parts img"), null);
    }
  });
});
