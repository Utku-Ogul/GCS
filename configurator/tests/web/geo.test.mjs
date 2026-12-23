import test from "node:test";
import assert from "node:assert/strict";
import { reply } from "./helpers.mjs";
import { setup, haversine } from "./leaflet_plan.mjs";
const tick = async () => { for (let i = 0; i < 4; i++) await new Promise((r) => setImmediate(r)); };

const RET = 5000, IN = 5001, OUT = 5002, CIN = 5003, COUT = 5004, RALLY = 5100;       // MAV_CMD_NAV_FENCE_* / MAV_CMD_NAV_RALLY_POINT
const TRI = [[39.9, 32.8], [39.91, 32.8], [39.91, 32.82]], SQ = [[-1, -2], [-1, 3], [4, 3], [4, -2]];
const poly = (pts, incl = true) => ({ type: "poly", incl, pts }), circle = (c, r, incl = true) => ({ type: "circle", incl, c, r }), ret = (c) => ({ type: "return", c });
const near = (a, b, tol = 1e-6) => assert.ok(Math.abs(a - b) <= tol, `${a} != ${b}`);
const pure = async () => { const t = await setup({ html: "" }); return t.mod("geo.js"); };
const PARAMS = { FENCE_ENABLE: 1, FENCE_TYPE: 7, FENCE_ACTION: 1, FENCE_RADIUS: 300, FENCE_ALT_MAX: 100, FENCE_ALT_MIN: -10, FENCE_MARGIN: 2 };
const ACTIONS = { 0: "Report Only", 1: "RTL or Land", 2: "Always Land" };
const paramList = (p = PARAMS, v = ACTIONS) => [{ name: "ACRO_YAW", value: 1 }, ...Object.entries(p).map(([name, value]) => ({ name, value, v: name === "FENCE_ACTION" ? v : null }))];
const st = { connected: true, params_complete: true };
const ok = { ok: true, verified: true, warnings: [], result: 1 };

async function page({ fence = [], rally = [], stored, ...o } = {}) {
  const t = await setup({ ...o, storage: { "gcs-geo": stored ?? { fence, rally }, ...o.storage }, routes: { "POST /api/flight/fence": ok, "POST /api/flight/rally": ok,
    "GET /api/vehicle/params": paramList(), "POST /api/vehicle/param": (b) => ({ value: b.value }), ...o.routes } });
  t.geo = (await t.mod("geo.js")).initGeo(t.ctx);
  t.draw = (mode, ...pts) => { t.$(`[data-geo="${mode}"]`).click(); for (const [la, lo] of pts) t.map.click(la, lo); };
  t.press = async (sel) => { t.$(sel).click(); await t.settle(); };
  t.data = () => t.stored("gcs-geo");
  t.rows = () => t.$$("#geo-list .gi").length;
  t.settings = async () => { const d = t.$(".geo-params"); d.open = true; await t.settle(); };
  t.params = () => Object.fromEntries(t.sent("POST", "/api/vehicle/param").map((c) => [c.body.name, c.body.value]));
  return t;
}

// ------------------------------------------------------------------ conversion
test("fence items: commands, corner count, order lat/lon", async () => {
  const { toFenceItems } = await pure();
  assert.deepEqual(toFenceItems([poly(TRI), poly(SQ, false), circle([1, 2], 50.5), circle([3, 4], 7, false), ret([5, 6])]), [
    ...TRI.map(([lat, lon]) => ({ command: IN, lat, lon, p1: 3 })), ...SQ.map(([lat, lon]) => ({ command: OUT, lat, lon, p1: 4 })),
    { command: CIN, lat: 1, lon: 2, p1: 50.5 }, { command: COUT, lat: 3, lon: 4, p1: 7 }, { command: RET, lat: 5, lon: 6, p1: 0 }]);
  assert.deepEqual(toFenceItems([]), []);
});
for (const [name, f] of [["nothing", []], ["one polygon", [poly(TRI)]], ["two equal polygons next to each other", [poly(TRI), poly(TRI)]], ["allowed then forbidden", [poly(TRI), poly(TRI, false)]],
  ["everything", [circle([1, 2], 50), poly(SQ, false), ret([0.5, -0.5]), circle([-3, 4], 7.25, false), poly(TRI)]], ["70 corners", [poly(Array.from({ length: 70 }, (_, k) => [k / 10, -k / 10]))]]]) {
  test(`fence round trip: ${name}`, async () => {
    const { toFenceItems, fromFenceItems } = await pure();
    assert.deepEqual(fromFenceItems(toFenceItems(f)), f);
  });
}
test("items as the server reads them from the vehicle (more fields, text numbers)", async () => {
  const { fromFenceItems } = await pure();
  const items = TRI.map(([lat, lon], seq) => ({ seq, command: String(IN), frame: 0, p1: 3.0000001, p2: 0, p3: 0, p4: 0, lat, lon, alt: 0 }));
  assert.deepEqual(fromFenceItems(items), [poly(TRI)]);
});
test("unknown items are skipped, bad corner counts end without a loop", async () => {
  const { fromFenceItems } = await pure();
  assert.deepEqual(fromFenceItems([{ command: 16, lat: 1, lon: 1 }, { command: RET, lat: 5, lon: 6 }]), [ret([5, 6])]);
  for (const p1 of [0, -3, NaN, undefined, null, "x"]) assert.equal(fromFenceItems(TRI.map(([lat, lon]) => ({ command: IN, lat, lon, p1 }))).length, 3);
  assert.deepEqual(fromFenceItems(TRI.map(([lat, lon]) => ({ command: IN, lat, lon, p1: 1e9 }))), [poly(TRI)]);
});
test("a wrong corner count does not swallow the forbidden circle after the polygon", async () => {
  const { fromFenceItems } = await pure();
  const out = fromFenceItems([...TRI.map(([lat, lon]) => ({ command: IN, lat, lon, p1: 4 })), { command: COUT, lat: 9, lon: 9, p1: 50 }]);
  assert.deepEqual(out.at(-1), circle([9, 9], 50, false));
});

// ------------------------------------------------------------------ stored data
for (const [name, stored] of [["text", "x"], ["number", 3], ["list", []], ["lists of other things", { fence: "x", rally: 5 }], ["null entries", { fence: [null, 5, "a"], rally: [null] }],
  ["unknown type", { fence: [{ type: "box", c: [1, 2] }] }], ["two corners", { fence: [poly(TRI.slice(0, 2))] }], ["bad corners", { fence: [poly([[1, 2], [3, "x"], [5], [1, 2, 3], null])] }],
  ["circle without a size", { fence: [circle([1, 2], 0), circle([1, 2], -5), circle([1, 2], "x"), circle([1], 5), circle(null, 5)] }],
  ["markup", { fence: [ret(["<img src=x>", 2])], rally: [{ lat: 1, lon: 2, alt: "<img src=x>" }] }], ["rally without an altitude", { rally: [{ lat: 1, lon: 2 }] }]]) {
  test(`stored fence data is refused: ${name}`, async () => {
    const t = await page({ stored });
    assert.equal(t.rows(), 0);
    assert.equal(t.$("#geo-list img"), null);
  });
}
test("stored good shapes are kept, only known fields are taken", async () => {
  const t = await page({ fence: [{ ...poly(TRI), evil: 1 }, { type: "x" }, circle([1, 2], "50")], rally: [{ lat: "1", lon: 2, alt: 30, x: "<b>" }] });
  await t.press("#geo-write");
  assert.equal(t.sent("POST", "/api/flight/fence")[0].body.items.length, 4);
  assert.deepEqual(t.sent("POST", "/api/flight/rally")[0].body.items, [{ command: RALLY, lat: 1, lon: 2, alt: 30, p1: 0, frame: 3 }]);
});

// ------------------------------------------------------------------ drawing
for (const [mode, incl] of [["poly_in", true], ["poly_out", false]]) {
  test(`draw ${mode}`, async () => {
    const t = await page();
    t.draw(mode, ...TRI);
    assert.equal(t.S.geoDraw, true);                      // plan.js does not add waypoints meanwhile
    t.$("#geo-finish").click();
    assert.deepEqual(t.data(), { fence: [poly(TRI, incl)], rally: [] });
    assert.equal(t.S.geoDraw, false);
    assert.equal(t.$("#geo-draw").classList.contains("hidden"), true);
  });
}
test("a polygon with two corners is refused and drawing goes on", async () => {
  const t = await page();
  t.draw("poly_in", ...TRI.slice(0, 2)); t.$("#geo-finish").click();
  assert.deepEqual([t.errors().length, t.S.geoDraw, t.rows()], [1, true, 0]);
  t.map.click(...TRI[2]); t.$("#geo-finish").click();
  assert.deepEqual(t.data().fence, [poly(TRI)]);
});
for (const [mode, incl] of [["circle_in", true], ["circle_out", false]]) test(`draw ${mode}: centre, then edge`, async () => {
  const t = await page(), edge = [39.901, 32.8];
  t.draw(mode, [39.9, 32.8], [39.9, 32.8]);               // the same point twice: radius 0
  assert.deepEqual([t.errors().length, t.rows()], [1, 0]);
  t.map.click(...edge);
  assert.deepEqual(t.data().fence, [circle([39.9, 32.8], Math.round(haversine([39.9, 32.8], edge)), incl)]);
  assert.equal(t.S.geoDraw, false);
});
test("there is one return point only", async () => {
  const t = await page({ fence: [ret([1, 1]), poly(TRI)] });
  t.draw("return", [2, 2]);
  assert.deepEqual(t.data().fence, [poly(TRI), ret([2, 2])]);
});
test("rally points: several, with the default altitude in metres", async () => {
  const t = await page({ storage: { "gcs-units": { alt: "ft" } } });
  t.type("#def-alt", "100");
  t.draw("rally", [1, 2], [3, 4]);
  t.type("#def-alt", ""); t.map.click(5, 6);
  t.$("#geo-finish").click();
  const r = t.data().rally;
  assert.deepEqual(r.map((x) => [x.lat, x.lon]), [[1, 2], [3, 4], [5, 6]]);
  near(r[0].alt, 30.48); assert.equal(r[2].alt, 30);
});
for (const how of ["#geo-cancel", "Escape", "view"]) test(`drawing is dropped by ${how}`, async () => {
  const t = await page({ rally: [{ lat: 1, lon: 1, alt: 5 }] });
  t.draw("poly_in", ...TRI);
  assert.equal(t.geo.ctxClear(), true);
  if (how === "Escape") t.key("Escape"); else if (how === "view") t.geo.onView(); else t.$(how).click();
  t.map.click(1, 1); t.$("#geo-finish").click();
  assert.deepEqual([t.rows(), t.S.geoDraw, t.geo.ctxClear(), t.$$("[data-geo].on").length], [1, false, false, 0]);
});
test("clicks outside the plan screen draw nothing", async () => {
  const t = await page();
  t.draw("return"); t.S.view = "data"; t.map.click(1, 1);
  assert.equal(t.rows(), 0);
});
test("choosing another tool starts again", async () => {
  const t = await page();
  t.draw("poly_in", ...TRI); t.draw("poly_out", ...SQ); t.$("#geo-finish").click();
  assert.deepEqual(t.data().fence, [poly(SQ, false)]);
});
test("while a fence is drawn the mission stays as it is", async () => {
  const t = await page();
  (await t.mod("plan.js")).initPlan(t.ctx);
  t.draw("poly_in", ...TRI); t.$("#geo-finish").click();
  assert.equal(t.$$("#wp-body tr[data-i]").length, 0);
  t.map.click(1, 1);
  assert.equal(t.$$("#wp-body tr[data-i]").length, 1);
  assert.equal(t.rows(), 1);
});

// ------------------------------------------------------------------ map and list
test("colours: allowed and forbidden areas look different", async () => {
  const t = await page({ fence: [poly(TRI), poly(SQ, false)] });
  const [a, b] = t.layers("polygon").map((l) => l.opts.color);
  assert.notEqual(a, b);
  assert.match(t.$("#geo-list").textContent, /Allowed polygon · 3 corners[^]*Forbidden polygon · 4 corners/);
});
test("corners: drag, delete, never fewer than three", async () => {
  const t = await page({ fence: [poly(SQ)] });
  const v = () => t.layers("marker", "geo-vtx");
  v()[1].dragTo(7, 8);
  assert.deepEqual(t.data().fence[0].pts, [SQ[0], [7, 8], SQ[2], SQ[3]]);
  v()[0].fire("contextmenu");
  assert.deepEqual(t.data().fence[0].pts, [[7, 8], SQ[2], SQ[3]]);
  v()[0].fire("contextmenu");
  assert.equal(t.data().fence[0].pts.length, 3);
  assert.equal(t.errors().length, 1);
});
test("circle centre, return point and rally point can be dragged", async () => {
  const t = await page({ fence: [circle([1, 1], 50), ret([2, 2])], rally: [{ lat: 3, lon: 3, alt: 25 }] });
  t.layers("marker", "geo-vtx")[0].dragTo(1.5, 1.6); t.layers("marker", "fret-icon")[0].dragTo(2.5, 2.6); t.layers("marker", "rally-icon")[0].dragTo(3.5, 3.6);
  assert.deepEqual(t.data(), { fence: [circle([1.5, 1.6], 50), ret([2.5, 2.6])], rally: [{ lat: 3.5, lon: 3.6, alt: 25 }] });
  t.layers("marker", "rally-icon")[0].fire("contextmenu");
  assert.deepEqual(t.data().rally, []);
});
test("outside the plan screen nothing can be moved or deleted on the map", async () => {
  const t = await page({ fence: [poly(TRI), ret([1, 1])], rally: [{ lat: 1, lon: 1, alt: 5 }], planView: false });
  assert.equal(t.layers("marker", "geo-vtx").length, 0);
  assert.ok(t.layers("marker").every((m) => !m.opts.draggable));
  t.layers("marker", "rally-icon")[0].fire("contextmenu");
  assert.equal(t.rows(), 3);
});
test("radius and rally altitude in the list are in the chosen unit, stored in metres", async () => {
  const t = await page({ fence: [ret([1, 1]), circle([1, 1], 100)], rally: [{ lat: 1, lon: 1, alt: 30 }], storage: { "gcs-units": { alt: "ft", dist: "ft" } } });
  assert.deepEqual([t.$("[data-r]").value, t.$("[data-ralt]").value], ["328", "98"]);
  t.type("[data-r]", "1000"); t.type("[data-ralt]", "200");
  near(t.data().fence[1].r, 304.8, 1e-4); near(t.data().rally[0].alt, 60.96, 1e-5);
});
for (const sel of ["[data-r]", "[data-ralt]"]) for (const v of ["", "0", "-5"]) test(`list ${sel} refuses "${v}"`, async () => {
  const t = await page({ fence: [circle([1, 1], 100)], rally: [{ lat: 1, lon: 1, alt: 30 }] });
  t.type(sel, v);
  assert.equal(t.errors().length, 1);
  assert.deepEqual([t.$("[data-r]").value, t.$("[data-ralt]").value], ["100", "30"]);
});
test("delete in the list removes exactly that entry", async () => {
  const t = await page({ fence: [poly(TRI), circle([1, 1], 9), ret([2, 2])], rally: [{ lat: 1, lon: 1, alt: 5 }, { lat: 2, lon: 2, alt: 6 }] });
  t.$('[data-del="f1"]').click(); t.$('[data-del="r0"]').click();
  assert.deepEqual(t.data(), { fence: [poly(TRI), ret([2, 2])], rally: [{ lat: 2, lon: 2, alt: 6 }] });
});
test("show on map", async () => {
  const t = await page({ fence: [poly(TRI), circle([1, 2], 9)], rally: [{ lat: 3, lon: 4, alt: 5 }] });
  for (const z of ["f0", "f1", "r0"]) t.$(`[data-zoom="${z}"]`).click();
  assert.deepEqual(t.map.calls.map((c) => c.slice(0, 2)), [["fitBounds", TRI], ["setView", [1, 2]], ["setView", [3, 4]]]);
});
for (const yes of [true, false]) test(`clear, answer ${yes}`, async () => {
  const t = await page({ fence: [poly(TRI)], rally: [{ lat: 1, lon: 1, alt: 5 }], confirm: yes });
  t.$("#geo-clear").click(); await tick();
  assert.equal(t.rows(), yes ? 0 : 2);
  assert.equal(t.calls.length, 0);
});

// ------------------------------------------------------------------ vehicle
test("write: fence and rally items, SI values", async () => {
  const t = await page({ fence: [poly(TRI, false), circle([1, 2], 55.5)], rally: [{ lat: 3, lon: 4, alt: 25.5 }], storage: { "gcs-units": { alt: "ft", dist: "ft" } } });
  await t.press("#geo-write");
  assert.deepEqual(t.sent("POST", "/api/flight/fence").map((c) => c.body.items), [[...TRI.map(([lat, lon]) => ({ command: OUT, lat, lon, p1: 3 })), { command: CIN, lat: 1, lon: 2, p1: 55.5 }]]);
  assert.deepEqual(t.sent("POST", "/api/flight/rally").map((c) => c.body.items), [[{ command: RALLY, lat: 3, lon: 4, alt: 25.5, p1: 0, frame: 3 }]]);
  assert.equal(t.toasts.at(-1).cls, "ok");
});
test("empty lists are written (deleted on the vehicle) only after the question", async () => {
  const no = await page({ confirm: false });
  await no.press("#geo-write");
  assert.equal(no.calls.length, 0);
  assert.match(no.asked[0], /DELETED/);
  const yes = await page();
  await yes.press("#geo-write");
  assert.deepEqual(yes.calls.map((c) => [c.url, c.body.items]), [["/api/flight/fence", []], ["/api/flight/rally", []]]);
});
for (const which of ["fence", "rally"]) {
  test(`${which} that reads back differently is an error`, async () => {
    const t = await page({ fence: [poly(TRI)], routes: { [`POST /api/flight/${which}`]: { ...ok, verified: false } } });
    await t.press("#geo-write");
    assert.equal(t.errors().length, 1);
    assert.equal(t.toasts.some((x) => x.cls === "ok"), false);
  });
  test(`warnings about the ${which} are shown`, async () => {
    const t = await page({ fence: [poly(TRI)], routes: { [`POST /api/flight/${which}`]: { ...ok, warnings: ["home is OUTSIDE"] } } });
    await t.press("#geo-write");
    assert.match(t.toasts.at(-1).text, /home is OUTSIDE/);
  });
}
for (const [frame, word] of [[0, "MSL"], [3, "Relative"], [10, "Terrain"]]) test(`a rally point read with frame ${frame} keeps its reference`, async () => {
  const t = await page({ routes: { "GET /api/flight/fence": { result: { items: [] } }, "GET /api/flight/rally": { result: { items: [{ seq: 0, command: RALLY, frame, lat: 3, lon: 4, alt: 110 }] } } } });
  t.$("#geo-read").click(); await t.settle();
  assert.match(t.$("#geo-list").textContent, new RegExp(word));
  assert.match(t.layers("marker", "rally-icon")[0].tooltip, new RegExp(`110 m ${word}`));
  t.$("#geo-write").click(); await t.settle();
  assert.deepEqual(t.sent("POST", "/api/flight/rally").at(-1).body.items.map((i) => [i.alt, i.frame]), [[110, frame]]);
});
test("a rally point is drawn with the altitude reference of the box", async () => {
  const t = await page();
  t.type("#def-alt", "968"); t.type("#def-frame", "0");
  t.draw("rally", [1, 2]);
  assert.deepEqual(t.data().rally, [{ lat: 1, lon: 2, alt: 968, frame: 0 }]);
});
test("a refused fence stops: rally is not written, no success is shown", async () => {
  const t = await page({ fence: [poly(TRI)], routes: { "POST /api/flight/fence": reply({ detail: "refused" }, { status: 409 }) } });
  await t.press("#geo-write");
  assert.deepEqual(t.errors(), ["refused"]);
  assert.equal(t.sent("POST", "/api/flight/rally").length, 0);
});
const fromVehicle = { "GET /api/flight/fence": { result: { items: [...TRI.map(([lat, lon]) => ({ command: OUT, lat, lon, p1: 3, alt: 0 })), { command: CIN, lat: 1, lon: 2, p1: 50 }] } },
  "GET /api/flight/rally": { result: { items: [{ seq: 0, command: RALLY, frame: 3, lat: 3, lon: 4, alt: 25 }] } } };
test("read replaces the shapes; writing them back sends the same items", async () => {
  const t = await page({ fence: [ret([9, 9])], routes: fromVehicle, st });
  await t.press("#geo-read");
  assert.deepEqual(t.data(), { fence: [poly(TRI, false), circle([1, 2], 50)], rally: [{ lat: 3, lon: 4, alt: 25 }] });
  await t.press("#geo-write");
  assert.deepEqual(t.sent("POST", "/api/flight/fence")[0].body.items.map(({ command, lat, lon, p1 }) => [command, lat, lon, p1]),
    fromVehicle["GET /api/flight/fence"].result.items.map(({ command, lat, lon, p1 }) => [command, lat, lon, p1]));
});
for (const which of ["fence", "rally"]) test(`a failed read of the ${which} keeps everything`, async () => {
  const t = await page({ fence: [ret([9, 9])], routes: { ...fromVehicle, [`GET /api/flight/${which}`]: reply({ detail: "timeout" }, { status: 409 }) } });
  await t.press("#geo-read");
  assert.deepEqual(t.errors(), ["timeout"]);
  assert.match(t.$("#geo-list").textContent, /Return point/);
  assert.equal(t.rows(), 1);
});
test("after reading, a switched-off fence is mentioned when writing", async () => {
  const t = await page({ routes: { ...fromVehicle, "GET /api/vehicle/params": paramList({ ...PARAMS, FENCE_ENABLE: 0 }) }, st });
  await t.press("#geo-read"); await t.press("#geo-write");
  assert.match(t.toasts.at(-1).text, /FENCE_ENABLE is off/);
});
test("a fence that the vehicle switches on by itself is not called switched off", async () => {
  const t = await page({ fence: [poly(TRI)], routes: { "GET /api/vehicle/params": paramList({ ...PARAMS, FENCE_ENABLE: 0, FENCE_AUTOENABLE: 3 }) }, st });
  await t.press("#geo-write");
  assert.doesNotMatch(t.toasts.at(-1).text, /FENCE_ENABLE/);
});
for (const [name, lo, margin, ok] of [["below", "20", "2", true], ["above", "130", "2", false], ["too near for the margin", "97", "2", false], ["the margin takes it all", "50", "25", false]])
  test(`min altitude ${name}: ${ok ? "written" : "refused, the vehicle would not arm"}`, async () => {
    const t = await page({ st }); await t.settings();
    t.type('[data-fp="FENCE_ALT_MIN"]', lo); t.type('[data-fp="FENCE_MARGIN"]', margin); await t.press("#geo-params-write");
    assert.equal("FENCE_ALT_MIN" in t.params(), ok); if (!ok) assert.match(t.toasts.at(-1).text, /would not arm/);
  });
test("the settings say from where an altitude is counted", async () => {
  const label = async (p) => { const t = await page({ st, routes: { "GET /api/vehicle/params": paramList({ ...PARAMS, ...p }) } }); await t.settings(); return t.$('[data-fp="FENCE_ALT_MAX"]').closest("label").textContent; };
  assert.match(await label({ FENCE_ALT_MAX_TP: 0 }), /Max altitude, above sea level \(m\)/); assert.match(await label({ FENCE_ALT_MAX_TP: 1 }), /^Max altitude \(m\)/); assert.match(await label({}), /^Max altitude \(m\)/);
});
test("a switched-off fence is mentioned also when the settings were never opened", async () => {
  const t = await page({ fence: [poly(TRI)], routes: { "GET /api/vehicle/params": paramList({ ...PARAMS, FENCE_ENABLE: 0 }) }, st });
  await t.press("#geo-write");
  assert.match(t.toasts.at(-1).text, /FENCE_ENABLE/);
});

// ------------------------------------------------------------------ fence parameters
test("settings show the values of the vehicle", async () => {
  const t = await page({ st, routes: { "GET /api/vehicle/params": paramList({ ...PARAMS, FENCE_TYPE: 9 }) } });
  await t.settings();
  assert.equal(t.$('[data-fp="FENCE_ENABLE"]').checked, true);
  assert.deepEqual(t.$$("[data-bit]").map((e) => [e.dataset.bit, e.checked]), [["1", true], ["2", false], ["4", false], ["8", true]]);
  assert.equal(t.$('[data-fp="FENCE_ACTION"]').value, "1");
  assert.deepEqual(["RADIUS", "ALT_MAX", "ALT_MIN", "MARGIN"].map((n) => t.$(`[data-fp="FENCE_${n}"]`).value), ["300", "100", "-10", "2"]);
});
test("only changed parameters are written, after the question", async () => {
  const t = await page({ st, fence: [poly(TRI)] });
  await t.settings();
  t.type('[data-fp="FENCE_ALT_MAX"]', "80"); t.type('[data-fp="FENCE_ACTION"]', "2");
  t.$('[data-bit="8"]').checked = true; t.$('[data-bit="2"]').checked = false;
  await t.press("#geo-params-write");
  assert.deepEqual(t.params(), { FENCE_ALT_MAX: 80, FENCE_ACTION: 2, FENCE_TYPE: 1 + 4 + 8 });
  assert.match(t.asked[0], /FENCE_ALT_MAX: 100 → 80/);
});
test("a fence type the vehicle does not watch yet is not shown as success", async () => {
  const t = await page({ st, fence: [poly(TRI)], routes: { "POST /api/vehicle/param": (b) => ({ value: b.value, warning: "FENCE_TYPE: not watched" }) } });
  await t.settings();
  t.$('[data-bit="8"]').checked = true;
  await t.press("#geo-params-write");
  assert.match(t.toasts.at(-1).text, /1 fence parameters written — Warning: FENCE_TYPE: not watched/);
  assert.equal(t.toasts.at(-1).cls, "err");
});
test("nothing changed, or the question refused: nothing is written", async () => {
  const t = await page({ st, confirm: false });
  await t.settings();
  await t.press("#geo-params-write");
  assert.equal(t.asked.length, 0);
  t.$('[data-fp="FENCE_ENABLE"]').checked = false;
  await t.press("#geo-params-write");
  assert.equal(t.asked.length, 1);
  assert.deepEqual(t.params(), {});
});
test("altitude in feet is written in metres", async () => {
  const t = await page({ st, storage: { "gcs-units": { alt: "ft" } } });
  await t.settings();
  t.type('[data-fp="FENCE_ALT_MAX"]', "400");
  await t.press("#geo-params-write");
  near(t.params().FENCE_ALT_MAX, 121.92, 1e-5);
});
for (const [name, p, units] of [["shown in feet", PARAMS, { alt: "ft", dist: "ft" }], ["with two decimals", { ...PARAMS, FENCE_MARGIN: 2.25 }, {}]]) {
  test(`parameters the operator did not touch are not written: ${name}`, async () => {
    const t = await page({ st, storage: { "gcs-units": units }, routes: { "GET /api/vehicle/params": paramList(p) } });
    await t.settings();
    t.type('[data-fp="FENCE_ACTION"]', "2");
    await t.press("#geo-params-write");
    assert.deepEqual(t.params(), { FENCE_ACTION: 2 });
  });
}
for (const [name, v, action] of [["no value list", null, 1], ["a value that is not in the list", ACTIONS, 4]]) {
  test(`FENCE_ACTION stays when there is ${name}`, async () => {
    const t = await page({ st, routes: { "GET /api/vehicle/params": paramList({ ...PARAMS, FENCE_ACTION: action }, v) } });
    await t.settings();
    t.type('[data-fp="FENCE_ALT_MAX"]', "80");
    await t.press("#geo-params-write");
    assert.deepEqual(t.params(), { FENCE_ALT_MAX: 80 });
  });
}
test("an emptied limit is not written as 0", async () => {
  const t = await page({ st });
  await t.settings();
  t.type('[data-fp="FENCE_ALT_MAX"]', "");
  await t.press("#geo-params-write");
  assert.equal(t.params().FENCE_ALT_MAX, undefined);
});
test("polygon type without a shape gives a warning", async () => {
  const t = await page({ st, fence: [ret([1, 1])] });
  await t.settings();
  t.type('[data-fp="FENCE_ALT_MAX"]', "80");
  await t.press("#geo-params-write");
  assert.equal(t.errors().length, 1);
});
test("an error stops the writing", async () => {
  const t = await page({ st, fence: [poly(TRI)], routes: { "POST /api/vehicle/param": reply({ detail: "Vehicle is ARMED" }, { status: 409 }) } });
  await t.settings();
  t.type('[data-fp="FENCE_ALT_MAX"]', "80"); t.type('[data-fp="FENCE_RADIUS"]', "100");
  await t.press("#geo-params-write");
  assert.equal(t.sent("POST", "/api/vehicle/param").length, 1);
  assert.deepEqual(t.errors(), ["Vehicle is ARMED"]);
});
test("only the parameters this vehicle has", async () => {
  const t = await page({ st, routes: { "GET /api/vehicle/params": paramList({ FENCE_ENABLE: 0, FENCE_ALT_MAX: 100 }) } });
  await t.settings();
  assert.equal(t.$('[data-fp="FENCE_RADIUS"]'), null);
  t.$('[data-fp="FENCE_ENABLE"]').checked = true;
  await t.press("#geo-params-write");
  assert.deepEqual(t.params(), { FENCE_ENABLE: 1 });
});
for (const [name, o] of [["not connected", { st: { connected: false } }], ["parameters incomplete", { st: { connected: true, params_complete: false } }], ["no fence parameters", { st, routes: { "GET /api/vehicle/params": [] } }]]) {
  test(`settings cannot be written: ${name}`, async () => {
    const t = await page(o);
    await t.settings();
    assert.equal(t.$("#geo-params-write"), null);
    assert.ok(t.$("#geo-params .help"));
  });
}
test("action names from the vehicle description are escaped", async () => {
  const t = await page({ st, routes: { "GET /api/vehicle/params": paramList(PARAMS, { 1: "<img src=x>" }) } });
  await t.settings();
  assert.equal(t.$("#geo-params img"), null);
  assert.equal(t.$('[data-fp="FENCE_ACTION"]').textContent, "<img src=x>");
});
test("Turkish page: same items", async () => {
  const t = await page({ fence: [poly(TRI)], language: "tr" });
  assert.doesNotMatch(t.$("#geo-list").textContent, /Allowed/);
  await t.press("#geo-write");
  assert.equal(t.sent("POST", "/api/flight/fence")[0].body.items.length, 3);
});
test("settings: an unreadable parameter list is reported", async () => {
  const t = await page({ st, routes: { "GET /api/vehicle/params": reply({ detail: "no" }, { status: 500 }) } });
  await t.settings();
  assert.deepEqual(t.errors(), ["no"]);
});
test("drawing from another screen opens the plan screen", async () => {
  const t = await page({ planView: false });
  let n = 0; t.$('#tabs [data-view="plan"]').onclick = () => n++;
  t.draw("rally");
  assert.equal(n, 1);
});

// ------------------------------------------------------------------ regressions of the corrections
test("changing the unit while the settings are open converts the boxes", async () => {
  const t = await page({ st });
  await t.settings();
  t.units.setUnits({ alt: "ft" });
  assert.equal(t.$('[data-fp="FENCE_ALT_MAX"]').value, "328.1");
  t.type('[data-fp="FENCE_ALT_MAX"]', "400");
  await t.press("#geo-params-write");
  assert.deepEqual(Object.keys(t.params()), ["FENCE_ALT_MAX"]);
  near(t.params().FENCE_ALT_MAX, 121.92, 1e-5);
});
test("an emptied limit: nothing at all is written and the box is named", async () => {
  const t = await page({ st });
  await t.settings();
  t.type('[data-fp="FENCE_ALT_MAX"]', ""); t.type('[data-fp="FENCE_RADIUS"]', "50");
  await t.press("#geo-params-write");
  assert.deepEqual(t.params(), {});
  assert.match(t.errors()[0], /FENCE_ALT_MAX/);
});
test("the state of the fence is asked from the vehicle at every write, not remembered", async () => {
  let enable = 1;
  const t = await page({ fence: [poly(TRI)], st, routes: { "GET /api/vehicle/params": () => paramList({ ...PARAMS, FENCE_ENABLE: enable }) } });
  await t.press("#geo-write"); assert.doesNotMatch(t.toasts.at(-1).text, /FENCE_ENABLE/);
  enable = 0;
  await t.press("#geo-write"); assert.match(t.toasts.at(-1).text, /FENCE_ENABLE is off/);
});
test("a written fence stays a success when the parameters cannot be read", async () => {
  const t = await page({ fence: [poly(TRI)], st, routes: { "GET /api/vehicle/params": reply({ detail: "x" }, { status: 500 }) } });
  await t.press("#geo-write");
  assert.equal(t.toasts.at(-1).cls, "ok");
});
