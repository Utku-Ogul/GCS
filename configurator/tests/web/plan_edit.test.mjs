// Mission editor: stored plan, table, map, toolbar, keyboard, context menu.
import test, { describe } from "node:test";
import assert from "node:assert/strict";
import { planPage, item, rtl, jump, haversine } from "./leaflet_plan.mjs";
const tick = async () => { for (let i = 0; i < 4; i++) await new Promise((r) => setImmediate(r)); };

const HOME = { lat: 39.9, lon: 32.8, alt: 900 };
const st = (more = {}) => ({ connected: false, mode: "STABILIZE", telemetry: {}, home: HOME, ...more });
const A = item(39.901, 32.8, 10), B = item(39.902, 32.801, 20), C = item(39.903, 32.802, 40);
const alts = (t) => t.items().map((i) => i.alt);
const near = (a, b, tol = 1e-9) => assert.ok(Math.abs(a - b) <= tol, `${a} != ${b}`);

// ------------------------------------------------------------------ plan stored in the browser
for (const [name, stored, want] of [
  ["not a list", { a: 1 }, []], ["text", "x", []], ["number", 5, []], ["null entries", [null, 5, "x", undefined], []],
  ["text in a coordinate", [{ ...A, lat: "<img src=x>" }], []], ["text in the command", [{ ...A, command: "16<b>" }], []],
  ["unknown fields are dropped", [{ ...A, evil: "<script>", __x: 1 }], [A]], ["numbers written as text", [{ ...A, alt: "10", command: "16" }], [A]],
  ["the good points around a bad one stay", [A, { ...B, alt: "high" }, C], [A, C]],
]) test(`stored plan: ${name}`, async () => {
  const t = await planPage(stored);
  t.$("#btn-wp-rtl").click();               // saves the plan
  assert.deepEqual(t.items().slice(0, -1), want);
});
test("stored plan: text that is not JSON gives an empty plan", async () => {
  const t = await planPage(null);
  assert.equal(t.$$("#wp-body tr[data-i]").length, 0);
  assert.ok(t.$("#wp-body .empty"));
});
test("stored point without an altitude is not sent as a point at 0 m", async () => {
  const { alt, ...noAlt } = A;
  const t = await planPage([noAlt], { routes: { "POST /api/flight/mission": { ok: true, result: 1, verified: true, warnings: [] } } });
  const sent = await t.write();
  assert.ok(!sent || sent.every((i) => Number.isFinite(i.alt)), JSON.stringify(sent));
});
const other = (t, items) => {          // the other window of this browser stores its plan
  t.window.localStorage.setItem("gcs-plan", JSON.stringify(items));
  t.window.dispatchEvent(new t.window.StorageEvent("storage", { key: "gcs-plan" }));
};
test("two windows: the selection stays on its point", async () => {
  const t = await planPage([A, B, C]); t.select(1);
  other(t, [item(39.9, 32.7), A, B, C]); assert.deepEqual(t.selected(), [2]);
  other(t, [A, { ...B, alt: 99 }, C]); assert.deepEqual(t.selected(), [], "deleted and changed there: it is not known which one it is");
  t.select(1); other(t, [A, { ...B, alt: 50 }, C]); assert.deepEqual(t.selected(), [1], "only changed");
  assert.deepEqual(t.errors(), []);
});
test("two windows: what was being typed is lost, and that is said", async () => {
  const t = await planPage([A, B]); const box = t.cell(0, "alt"); box.focus(); box.value = "77";
  other(t, [A, B, C]); assert.match(t.errors()[0], /changed in the other window/);
});
test("home that moves only in longitude is drawn again", async () => {
  const t = await planPage([A], { st: st() }), from = () => t.layers("polyline").find((l) => l.at.length && !l.opts.dashArray).at[0];
  t.plan.onTelemetry(); t.S.st = st({ home: { ...HOME, lon: 32.9 } }); t.plan.onTelemetry(); assert.deepEqual(from(), [HOME.lat, 32.9]);
});
test("a full browser storage is reported to the operator", async () => {
  const t = await planPage([]);
  globalThis.localStorage = { getItem: () => null, setItem() { throw Object.assign(new Error(), { name: "QuotaExceededError" }); } };
  t.map.click(39.9, 32.8);
  assert.equal(t.errors().length, 1);
  assert.match(t.errors()[0], /NOT BE SAVED/);
  assert.equal(t.$$("#wp-body tr[data-i]").length, 1);
});

// ------------------------------------------------------------------ adding by map click
test("map click adds a waypoint with the default altitude and reference", async () => {
  const t = await planPage([]);
  t.map.click(39.95, 32.85);
  assert.deepEqual(t.items(), [item(39.95, 32.85, 30)]);
  assert.deepEqual(t.selected(), [0]);
});
for (const frame of [3, 10, 0]) test(`new points take the selected reference ${frame}`, async () => {
  const t = await planPage([]);
  t.type("#def-frame", String(frame)); t.type("#def-alt", "55");
  t.map.click(39.95, 32.85);
  assert.deepEqual([t.items()[0].frame, t.items()[0].alt], [frame, 55]);
});
test("altitude typed in feet is stored in metres", async () => {
  const t = await planPage([], { storage: { "gcs-units": { alt: "ft" } } });
  t.type("#def-alt", "400");
  t.map.click(39.95, 32.85);
  near(t.items()[0].alt, 121.92, 1e-6);
});
for (const v of ["", "0", "abc"]) test(`default altitude "${v}" is not used, 30 m instead`, async () => {
  const t = await planPage([]);
  t.type("#def-alt", v);
  t.map.click(39.95, 32.85);
  assert.equal(t.items()[0].alt, 30);
});
test("spline points", async () => {
  const t = await planPage([]);
  t.$("#def-spline").checked = true;
  t.map.click(39.95, 32.85);
  assert.equal(t.items()[0].command, 82);
});
test("click goes to the end, or after the selection when asked", async () => {
  const t = await planPage([A, B, C]);
  t.select(0);
  t.map.click(1, 1);
  assert.equal(t.items()[3].lat, 1);
  t.$("#ins-after").checked = true;
  t.select(0);
  t.map.click(2, 2); t.map.click(3, 3);
  assert.deepEqual(t.items().map((i) => i.lat), [A.lat, 2, 3, B.lat, C.lat, 1]);
  assert.deepEqual(t.selected(), [2]);
});
for (const [name, set] of [["not the plan screen", (S) => { S.view = "data"; }], ["measuring", (S) => { S.measure = true; }], ["the click closed a menu", (S) => { S.ctxClosed = true; }], ["fence drawing", (S) => { S.geoDraw = true; }]]) {
  test(`map click adds nothing: ${name}`, async () => {
    const t = await planPage([A]);
    set(t.S);
    t.map.click(39.95, 32.85);
    assert.equal(t.$$("#wp-body tr[data-i]").length, 1);
  });
}

// ------------------------------------------------------------------ editing in the table
for (const [k, v] of [["lat", 40.1234567], ["lon", -71.7654321], ["alt", 77.5], ["p1", 5]]) {
  test(`table: ${k} changes only that field of that row`, async () => {
    const t = await planPage([A, B, C]);
    t.type(t.cell(1, k), String(v));
    assert.deepEqual(t.items(), [A, { ...B, [k]: v }, C]);
  });
}
for (const f of [0, 3, 10]) test(`table: altitude reference ${f}`, async () => {
  const t = await planPage([{ ...A, frame: f === 3 ? 0 : 3 }, B]);
  t.type(t.cell(0, "frame"), String(f));
  assert.strictEqual(t.items()[0].frame, f);
  assert.equal(t.cell(0, "frame").value, String(f));
  assert.equal(t.items()[1].frame, 3);
});
test("table in feet: shown in feet, stored in metres", async () => {
  const t = await planPage([item(39.9, 32.8, 100)], { storage: { "gcs-units": { alt: "ft" } } });
  assert.equal(t.cell(0, "alt").value, "328.08");
  t.type(t.cell(0, "alt"), "200");
  near(t.items()[0].alt, 60.96, 1e-6);
  assert.equal(t.cell(0, "alt").value, "200");
});
test("coordinates are shown with 7 decimals (1 cm)", async () => {
  const t = await planPage([item(39.12345678, -32.00000004)]);
  assert.deepEqual([t.cell(0, "lat").value, t.cell(0, "lon").value], ["39.1234568", "-32.0000000"]);
});
test("an emptied altitude cell does not become 0 m", async () => {
  const t = await planPage([A, B]);
  t.type(t.cell(1, "alt"), "");
  assert.equal(t.items()[1].alt, B.alt);
});
test("an emptied coordinate cell does not move the point to latitude 0", async () => {
  const t = await planPage([A, B]);
  t.type(t.cell(1, "lat"), "");
  assert.equal(t.items()[1].lat, B.lat);
});

test("command change: parameters the new command does not have are cleared", async () => {
  const t = await planPage([item(39.9, 32.8, 30, { command: 18, p1: 4, p3: -25 })]);
  t.type(t.cell(0, "command"), "19");
  assert.deepEqual(t.items()[0], item(39.9, 32.8, 30, { command: 19, p1: 4 }));
});
test("command change to one without a position removes the coordinates", async () => {
  const t = await planPage([A]);
  t.type(t.cell(0, "command"), "20");
  assert.deepEqual([t.items()[0].command, t.items()[0].lat, t.items()[0].lon], [20, 0, 0]);
  assert.equal(t.cell(0, "lat"), null);
  assert.equal(t.cell(0, "alt").disabled, true);
});
for (const [name, items, state, want] of [
  ["the previous point", [A, jump(1)], st({ telemetry: { lat: 1, lon: 2 } }), [A.lat, A.lon]],
  ["the vehicle", [jump(1), jump(1)], st({ telemetry: { lat: 1, lon: 2 } }), [1, 2]],
  ["the map centre", [jump(1), jump(1)], null, [39.9, 32.8]],
]) test(`command change to a waypoint takes the position of ${name}`, async () => {
  const t = await planPage(items, { st: state });
  t.type(t.cell(1, "command"), "16");
  assert.deepEqual([t.items()[1].lat, t.items()[1].lon], want);
});
test("change event outside the fields is ignored", async () => {
  const t = await planPage([A]);
  t.$("#wp-body td.n").dispatchEvent(new t.window.Event("change", { bubbles: true }));
  assert.equal(t.$$("#wp-body tr[data-i]").length, 1);
});

// ------------------------------------------------------------------ row buttons
test("up / down swap neighbours and the selection follows", async () => {
  const t = await planPage([A, B, C]);
  t.op(2, "up"); assert.deepEqual([alts(t), t.selected()], [[10, 40, 20], [1]]);
  t.op(1, "up"); assert.deepEqual([alts(t), t.selected()], [[40, 10, 20], [0]]);
  t.op(0, "down"); assert.deepEqual([alts(t), t.selected()], [[10, 40, 20], [1]]);
});
test("first row up and last row down change nothing", async () => {
  const t = await planPage([A, B]);
  t.op(0, "up"); t.op(1, "down");
  assert.deepEqual(t.$$("#wp-body [data-k=alt]").map((e) => e.value), ["10", "20"]);
});
for (const [row, want] of [[0, [20, 40]], [1, [10, 40]], [2, [10, 20]]]) test(`delete row ${row + 1}`, async () => {
  const t = await planPage([A, B, C]);
  t.op(row, "del");
  assert.deepEqual(alts(t), want);
});
test("deleting the last remaining point empties the plan and the selection", async () => {
  const t = await planPage([A]);
  t.select(0); t.op(0, "del");
  assert.deepEqual([t.items(), t.selected()], [[], []]);
  t.$("#ins-after").checked = true;
  t.map.click(1, 1);
  assert.equal(t.items().length, 1);
});
test("deleting a point above the selection keeps the same point selected", async () => {
  const t = await planPage([A, B, C]);
  t.select(1); t.op(0, "del");
  assert.deepEqual(t.selected(), [0]);
});
test("add below: half way, with the altitude AND the reference of the point above", async () => {
  const t = await planPage([{ ...A, frame: 0, alt: 950 }, B]);
  t.op(0, "below");
  const n = t.items()[1];
  assert.equal(t.items().length, 3);
  near(n.lat, 39.9015); near(n.lon, 32.8005);
  assert.deepEqual([n.alt, n.frame, n.command], [950, 0, 16]);
  assert.deepEqual(t.selected(), [1]);
});
test("add below the last point: about 20 m away", async () => {
  const t = await planPage([A]);
  t.op(0, "below");
  const n = t.items()[1], d = haversine([A.lat, A.lon], [n.lat, n.lon]);
  assert.ok(d > 5 && d < 50, `${d}`);
  assert.equal(n.alt, A.alt);
});
test("add below a spline gives a spline; below an item without a position the map centre", async () => {
  const t = await planPage([{ ...A, command: 82 }, rtl()]);
  t.op(0, "below");
  assert.equal(t.items()[1].command, 82);
  t.op(2, "below");
  assert.deepEqual([t.items()[3].lat, t.items()[3].lon, t.items()[3].alt], [39.9, 32.8, 30]);
});
test("selection: number cell pans, a field only marks the row", async () => {
  const t = await planPage([A, B, C]);
  t.select(1);
  assert.deepEqual(t.map.calls, [["panTo", [B.lat, B.lon]]]);
  t.cell(2, "alt").click();
  assert.deepEqual([t.selected(), t.map.calls.length], [[2], 1]);
});
test("column titles belong to the command of the selected row", async () => {
  const t = await planPage([A, item(39.9, 32.8, 30, { command: 18 })], { st: { ...st(), connected: true, autopilot: "ArduCopter" } });
  const heads = () => t.$$("#wp-head th").map((h) => h.textContent).slice(2, 6);
  assert.deepEqual(heads(), ["Hold (s)", "P2", "P3", "P4"]);
  t.select(1);
  assert.deepEqual(heads(), ["Turns", "P2", "Radius (m)", "P4"]);
});

// ------------------------------------------------------------------ keyboard
test("Delete and the arrows work on the plan screen; Backspace never deletes", async () => {
  const t = await planPage([A, B, C]);
  t.select(1);
  t.key("Backspace"); assert.equal(t.$$("#wp-body tr[data-i]").length, 3);
  t.key("ArrowDown"); t.key("ArrowDown"); assert.deepEqual(t.selected(), [2]);
  t.key("Delete"); assert.deepEqual([alts(t), t.selected()], [[10, 20], [1]]);
  t.key("ArrowUp"); t.key("ArrowUp"); assert.deepEqual(t.selected(), [0]);
});
test("keys do nothing in a field, in a dialog, on another screen or without a selection", async () => {
  const t = await planPage([A, B]);
  const rows = () => t.$$("#wp-body tr[data-i]").length;
  t.key("Delete"); assert.equal(rows(), 2);
  t.select(0);
  t.key("Delete", t.cell(0, "alt")); t.key("Delete", t.$("#btn-wp-save")); assert.equal(rows(), 2);
  const d = t.document.createElement("dialog"); d.setAttribute("open", ""); t.document.body.append(d);
  t.key("Delete"); assert.equal(rows(), 2);
  d.remove(); t.S.view = "data"; t.key("Delete"); assert.equal(rows(), 2);
  t.S.view = "plan"; t.key("Delete"); assert.equal(rows(), 1);
});

// ------------------------------------------------------------------ toolbar
test("+ Takeoff goes to the start without coordinates (vertical, from where the vehicle is)", async () => {
  const t = await planPage([A], { st: st({ telemetry: { lat: 1, lon: 2 } }) });
  t.type("#def-alt", "15");
  t.$("#btn-wp-takeoff").click();
  assert.deepEqual(t.items(), [item(0, 0, 15, { command: 22 }), A]);
  assert.equal(t.cell(0, "lat"), null);
  assert.equal(t.cell(0, "alt").disabled, false);
});
test("+ RTL goes to the end", async () => {
  const t = await planPage([A]);
  t.$("#btn-wp-rtl").click();
  assert.deepEqual(t.items(), [A, rtl()]);
});
test("+ Land at the last point, on the ground", async () => {
  const t = await planPage([A, B, jump(1)]);
  t.$("#btn-wp-land").click();
  assert.deepEqual(t.items()[3], item(B.lat, B.lon, 0, { command: 21 }));
});
test("+ Land lands at the last flown point, not at the camera target (ROI)", async () => {
  const t = await planPage([A, B, item(39.95, 32.9, 0, { command: 201 })]);
  t.$("#btn-wp-land").click();
  assert.deepEqual([t.items()[3].lat, t.items()[3].lon], [B.lat, B.lon]);
});
test("apply altitude to all: flown points only, landing stays at 0", async () => {
  const land = item(39.9, 32.8, 0, { command: 21 }), take = item(0, 0, 5, { command: 22 });
  const t = await planPage([take, A, { ...B, frame: 0, alt: 950 }, land, rtl()]);
  t.type("#def-alt", "60"); t.type("#def-frame", "10");
  t.$("#btn-wp-alt-all").click();
  assert.deepEqual(t.items(), [{ ...take, alt: 60, frame: 10 }, { ...A, alt: 60, frame: 10 }, { ...B, alt: 60, frame: 10 }, land, rtl()]);
});
test("apply altitude to all leaves home, camera targets and every kind of landing alone", async () => {
  // found by flying: home jumped 20 m up in the middle of the mission, and the vehicle waited at the next point for ever
  const others = [179, 201, 195, 21, 85, 94, 189].map((command) => item(39.9, 32.8, 0, { command }));
  const t = await planPage([A, ...others, item(39.9, 32.8, 5, { command: 84 })]);
  t.type("#def-alt", "60");
  t.$("#btn-wp-alt-all").click();
  assert.deepEqual(t.items(), [{ ...A, alt: 60 }, ...others, item(39.9, 32.8, 60, { command: 84 })]);
});
describe("the ground of a landing in a plan made above sea level", () => {
  // found by flying: LAND was stored at 0 m above SEA LEVEL, and the plane hit the ground 650 m before the landing point
  const plan = () => planPage([{ ...A, frame: 0, alt: 960 }, { ...B, frame: 0, alt: 960 }], { prompt: [] }).then((t) => { t.type("#def-frame", "0"); t.type("#def-alt", "960"); return t; });
  test("+ Land", async () => { const t = await plan(); t.$("#btn-wp-land").click(); assert.deepEqual(t.items()[2], item(B.lat, B.lon, 0, { command: 21, frame: 3 })); });
  test("Land here", async () => { const t = await plan(); t.menu(39.95, 32.85, "land"); await tick(); assert.deepEqual(t.items()[2], item(39.95, 32.85, 0, { command: 21, frame: 3 })); });
  for (const command of [21, 179]) test(`a waypoint that becomes ${command} is at home level, and flies again when it is changed back`, async () => {
    const t = await plan();
    t.type(t.cell(1, "command"), String(command)); assert.deepEqual([t.items()[1].alt, t.items()[1].frame, t.items()[1].lat], [0, 3, B.lat]);
    t.type(t.cell(1, "command"), "16"); assert.deepEqual([t.items()[1].alt, t.items()[1].frame], [960, 0]);
  });
  test("a height that was typed for the landing stays when something else is changed", async () => {
    const t = await plan(); t.$("#btn-wp-land").click();
    t.type(t.cell(2, "alt"), "12"); t.type(t.cell(2, "lat"), "39.91"); assert.equal(t.items()[2].alt, 12);
  });
});
test("apply altitude to all converts feet", async () => {
  const t = await planPage([A, B], { storage: { "gcs-units": { alt: "ft" } } });
  t.type("#def-alt", "100");
  t.$("#btn-wp-alt-all").click();
  for (const a of alts(t)) near(a, 30.48, 1e-6);
});
test("apply altitude to all with an empty box does not bring every point to 0 m", async () => {
  const t = await planPage([A, B]);
  t.type("#def-alt", "");
  t.$("#btn-wp-alt-all").click();
  assert.ok(alts(t).every((a) => a > 0), String(alts(t)));
});
for (const [name, before, after] of [
  ["plain", [A, B, C], [C, B, A]], ["takeoff and RTL stay", [item(0, 0, 9, { command: 22 }), A, B, rtl()], [item(0, 0, 9, { command: 22 }), B, A, rtl()]],
  ["landing stays", [A, B, item(1, 1, 0, { command: 21 })], [B, A, item(1, 1, 0, { command: 21 })]], ["empty", [], []],
  ["only a takeoff", [item(0, 0, 9, { command: 22 })], [item(0, 0, 9, { command: 22 })]], ["only an RTL", [rtl()], [rtl()]],
]) test(`reverse order: ${name}`, async () => {
  const t = await planPage(before);
  t.$("#btn-wp-reverse").click();
  assert.deepEqual(t.items(), after);
});
for (const yes of [true, false]) test(`clear the plan, answer ${yes}`, async () => {
  const t = await planPage([A], { confirm: yes });
  t.$("#btn-wp-clear").click(); await tick();
  assert.equal(t.asked.length, 1);
  assert.equal(t.$$("#wp-body tr[data-i]").length, yes ? 0 : 1);
  assert.equal(t.calls.filter((c) => c.method !== "GET").length, 0);     // the vehicle keeps its mission
});

// ------------------------------------------------------------------ undo
test("undo: button and Ctrl+Z take the changes back one by one", async () => {
  const t = await planPage([A, B]), b = t.$("#btn-wp-undo");
  assert.equal(b.disabled, true);
  t.op(0, "del"); t.map.click(1, 1);
  assert.equal(t.items().length, 2); assert.equal(b.disabled, false);
  b.click(); assert.deepEqual(t.items(), [B]);
  t.document.body.dispatchEvent(new t.window.KeyboardEvent("keydown", { key: "z", ctrlKey: true, bubbles: true }));
  assert.deepEqual(t.items(), [A, B]); assert.equal(b.disabled, true);
  b.onclick(); assert.deepEqual(t.items(), [A, B]);
});
test("undo brings a cleared plan back", async () => {
  const t = await planPage([A, B]);
  t.$("#btn-wp-clear").click(); await tick(); assert.deepEqual(t.items(), []);
  t.$("#btn-wp-undo").click(); assert.deepEqual(t.items(), [A, B]);
});

// ------------------------------------------------------------------ DO_JUMP targets
// the jump must still lead to point B
for (const [name, run] of [
  ["insert before it", (t) => { t.$("#ins-after").checked = true; t.select(0); t.map.click(39.95, 32.85); }],
  ["add below the first", (t) => t.op(0, "below")], ["delete before it", (t) => t.op(0, "del")], ["move it up", (t) => t.op(1, "up")],
  ["takeoff at the start", (t) => t.$("#btn-wp-takeoff").click()], ["insert on the map", (t) => t.layers("marker", "wp-mid")[0].fire("click")],
]) test(`jump target after: ${name}`, async () => {
  const t = await planPage([A, B, C, jump(2, 3)]);
  run(t);
  const items = t.items(), j = items.find((i) => i.command === 177);
  assert.deepEqual(items[j.p1 - 1], B);
  assert.equal(j.p2, 3);
});
test("jump target stays when items are added or deleted after it", async () => {
  const t = await planPage([A, B, jump(1, 3), C]);
  t.op(3, "del"); t.map.click(1, 1); t.$("#btn-wp-rtl").click();
  assert.deepEqual(t.items()[2], jump(1, 3));
});

// ------------------------------------------------------------------ context menu
for (const [a, prompts, want] of [
  ["wp", [], { command: 16 }], ["spline", [], { command: 82 }], ["loiter_unlim", [], { command: 17 }], ["loiter_turns", ["5"], { command: 18, p1: 5 }],
  ["loiter_time", ["45"], { command: 19, p1: 45 }], ["land", [], { command: 21, alt: 0 }], ["roi", [], { command: 201, alt: 0, frame: 3 }],
]) test(`menu ${a}`, async () => {
  const t = await planPage([A], { prompt: prompts });
  t.menu(39.95, 32.85, a); await tick();
  assert.deepEqual(t.items(), [A, item(39.95, 32.85, 30, want)]);
});
for (const a of ["loiter_turns", "loiter_time"]) for (const p of [null, "", "0", "-2", "abc"]) test(`menu ${a} with "${p}" adds nothing`, async () => {
  const t = await planPage([A], { prompt: [p] });
  t.menu(39.95, 32.85, a); await tick();
  assert.equal(t.$$("#wp-body tr[data-i]").length, 1);
});
for (const [to, rep] of [["1", "1"], ["2", "-1"], ["2", "0"]]) test(`menu jump to ${to}, ${rep} times`, async () => {
  const t = await planPage([A, B], { prompt: [to, rep] });
  t.menu(1, 1, "jump"); await tick();
  assert.deepEqual(t.items()[2], jump(Number(to), Number(rep)));
});
test("cancelling the first question adds no jump and is no error", async () => {
  const t = await planPage([A, B], { prompt: [null] });
  t.menu(1, 1, "jump"); await tick();
  assert.deepEqual([t.$$("#wp-body tr[data-i]").length, t.errors().length], [2, 0]);
});
for (const p of [["0"], ["3"], ["-1"], ["x"], ["1", "-2"], ["1", "1.5"], ["1", "x"]]) test(`menu jump refuses ${JSON.stringify(p)}`, async () => {
  const t = await planPage([A, B], { prompt: p });
  t.menu(1, 1, "jump"); await tick();
  assert.equal(t.$$("#wp-body tr[data-i]").length, 2);
  assert.equal(t.errors().length, 1);
});
test("menu jump refuses a fractional point number", async () => {
  const t = await planPage([A, B], { prompt: ["1.5", "1"] });
  t.menu(1, 1, "jump"); await tick();
  assert.equal(t.$$("#wp-body tr[data-i]").length, 2);
});
test("cancelling the repeat question adds no jump", async () => {
  const t = await planPage([A, B], { prompt: ["1", null] });
  t.menu(1, 1, "jump"); await tick();
  assert.equal(t.$$("#wp-body tr[data-i]").length, 2);
});
test("menu: takeoff, RTL, clear and measure", async () => {
  const t = await planPage([A]);
  t.menu(1, 1, "takeoff"); t.menu(1, 1, "rtl");
  assert.deepEqual(t.items().map((i) => i.command), [22, 16, 20]);
  t.menu(1, 1, "clear"); await tick(); assert.deepEqual(t.items(), []);
  t.menu(1, 2, "measure"); assert.deepEqual(t.asked.at(-1), ["measure", { lat: 1, lng: 2 }]);
});
test("every menu entry has an action", async () => {
  const t = await planPage([A], { prompt: Array(10).fill("1") });
  const el = t.document.createElement("div"); el.innerHTML = t.plan.ctxMenu({ lat: 1, lng: 2 }).html;
  for (const b of el.querySelectorAll("button")) {
    const before = JSON.stringify([t.items(), t.asked.length]);
    t.menu(1, 2, b.dataset.a); await tick();
    assert.notEqual(JSON.stringify([t.items(), t.asked.length]), before, b.dataset.a);
  }
});

// ------------------------------------------------------------------ map
test("dragging a point moves it and is saved", async () => {
  const t = await planPage([A, B], { st: st() });
  t.layers("marker", "wp-icon")[1].dragTo(39.99, 32.99);
  assert.deepEqual(t.items(), [A, { ...B, lat: 39.99, lon: 32.99 }]);
});
test("outside the plan screen points cannot be dragged or inserted", async () => {
  const t = await planPage([A, B], { st: st(), planView: false });
  assert.deepEqual(t.layers("marker", "wp-icon").map((m) => m.opts.draggable), [false, false]);
  assert.equal(t.layers("marker", "wp-mid").length, 0);
});
test("the route goes from home through the points; ROI, RTL and items without a position are not on it", async () => {
  const roi = item(39.95, 32.9, 0, { command: 201 });
  const t = await planPage([item(0, 0, 9, { command: 22 }), A, roi, B, rtl()], { st: st() });
  const lines = t.layers("polyline").filter((l) => l.at.length), route = lines.find((l) => !l.opts.dashArray), home = lines.find((l) => l.opts.dashArray);
  assert.equal(lines.length, 2);
  assert.deepEqual(route.at, [[HOME.lat, HOME.lon], [A.lat, A.lon], [B.lat, B.lon]]);
  assert.deepEqual(home.at, [[B.lat, B.lon], [HOME.lat, HOME.lon]]);          // dashed: return
  assert.deepEqual(t.layers("marker", "wp-icon").map((m) => m.html.replace(/<[^>]+>/g, "")), ["2", "3", "4"]);
});
test("insert handle: between the two points, before the second one", async () => {
  const speed = item(0, 0, 0, { command: 178, p2: 5 });
  const t = await planPage([A, speed, B], { st: null });
  const mids = t.layers("marker", "wp-mid");
  assert.equal(mids.length, 1);
  mids[0].fire("click");
  const n = t.items()[2];
  near(n.lat, 39.9015); near(n.lon, 32.8005);
  assert.deepEqual([n.alt, n.frame], [B.alt, 3]);
  assert.deepEqual(t.items().filter((_, i) => i !== 2), [A, speed, B]);
  assert.deepEqual(t.selected(), [2]);
});
for (const [name, frame, alt, def] of [["MSL point, default relative", 0, 950, 3], ["relative point, default MSL", 3, 30, 0], ["terrain point, default relative", 10, 30, 3]]) {
  test(`insert handle keeps altitude and reference together: ${name}`, async () => {
    const t = await planPage([{ ...A, frame, alt }, { ...B, frame, alt }]);
    t.type("#def-frame", String(def));
    t.layers("marker", "wp-mid")[0].fire("click");
    assert.deepEqual([t.items()[1].alt, t.items()[1].frame], [alt, frame]);
  });
}
test("insert handle before a landing does not create a waypoint at 0 m", async () => {
  const t = await planPage([A, item(39.905, 32.8, 0, { command: 21 })]);
  t.layers("marker", "wp-mid")[0].fire("click");
  assert.equal(t.items()[1].command, 16);
  assert.ok(t.items()[1].alt > 0);
});
test("click on a marker selects its row", async () => {
  const t = await planPage([A, B]);
  t.layers("marker", "wp-icon")[1].fire("click");
  assert.deepEqual(t.selected(), [1]);
  assert.match(t.layers("marker", "wp-icon")[1].html, /sel/);
});
test("loiter radius is drawn, also a counter-clockwise (negative) one", async () => {
  const t = await planPage([item(1, 1, 30, { command: 18, p3: -25 }), item(1, 2, 30, { command: 18 }), item(1, 2, 30, { p3: 7 })]);
  assert.deepEqual(t.layers("circle").map((c) => c.opts.radius), [25]);
});
test("tooltip tells altitude, unit and reference", async () => {
  const t = await planPage([{ ...A, alt: 100, frame: 0 }], { storage: { "gcs-units": { alt: "ft" } } });
  assert.equal(t.layers("marker", "wp-icon")[0].tooltip, "1: WAYPOINT · 328 ft MSL");
});

// ------------------------------------------------------------------ distances, statistics, target point
test("distance, bearing and gradient from the previous point; total and time", async () => {
  const m = 1 / 111194.9266;              // one metre in degrees of latitude (R = 6371 km)
  const t = await planPage([item(0.5 + 100 * m, 10, 20), item(0.5 + 100 * m, 10 - 100 * m, 10)], { st: st({ home: { lat: 0.5, lon: 10, alt: 0 } }) });
  const row = (i) => t.$$(`#wp-body tr[data-i="${i}"] td.d`).map((d) => d.textContent);
  assert.deepEqual(row(0), ["20.0", "100 m", "0°"]);
  assert.deepEqual(row(1), ["-10.0", "100 m", "270°"]);
  const s = t.$("#plan-stats").textContent;
  assert.match(s, /Route200 m/);
  assert.match(s, /Highest20 m/);
  assert.match(s, /~0\.3 min/);          // 200 m at the default 10 m/s
});
test("points below the warning altitude are marked, landings and exact values are not", async () => {
  const t = await planPage([A, B, item(1, 1, 0, { command: 21 }), rtl()]);
  assert.equal(t.$$("#wp-body tr.low").length, 0);
  t.type("#alt-warn", "20", "input");
  assert.deepEqual(t.$$("#wp-body tr.low").map((r) => r.dataset.i), ["0"]);
  assert.match(t.$("#plan-stats").textContent, /1 points < 20 m/);
});
test("the point the vehicle flies to is marked only in AUTO", async () => {
  const t = await planPage([A, B], { st: st({ mode: "AUTO", telemetry: { wp_current: 2 } }) });
  assert.deepEqual(t.layers("marker", "wp-icon").map((m) => / cur /.test(m.html)), [false, true]);
  t.S.st.mode = "LOITER"; t.plan.onTelemetry();
  assert.deepEqual(t.layers("marker", "wp-icon").map((m) => / cur /.test(m.html)), [false, false]);
});
test("telemetry does not redraw the table while a field is being edited", async () => {
  const t = await planPage([A, B], { st: st() });
  const el = t.cell(0, "alt"); el.focus(); el.value = "77";
  t.S.st.telemetry.wp_current = 1; t.plan.onTelemetry();
  assert.equal(t.cell(0, "alt"), el);
  assert.equal(el.value, "77");
});
test("list for 'Go to this WP': the value is the number the vehicle uses (home is 0)", async () => {
  const vehicle = { total: 3, commands: [22, 16, 20] };
  const t = await planPage([A], { st: { ...st(), connected: true, mission: { n: 1, total: 3 } }, routes: { "GET /api/flight/mission/known": () => vehicle } });
  const list = async () => { t.plan.onTelemetry(); await t.settle(); return [...t.$("#act-wp").options].map((o) => [o.value, o.textContent]); };
  // the mission of the vehicle: the plan on the screen has one item and was not written
  assert.deepEqual(await list(), [["1", "1: TAKEOFF"], ["2", "2: WAYPOINT"], ["3", "3: RETURN_TO_LAUNCH"]]);
  t.$("#act-wp").value = "2";
  t.op(0, "del");
  assert.equal((await list()).length, 3);
  await list();
  assert.equal(t.sent("GET", "/api/flight/mission/known").length, 1);      // not with every telemetry
  Object.assign(vehicle, { total: 2, commands: null });                      // written by somebody else: only the length is known
  t.S.st.mission = { n: 2, total: 2 };
  assert.deepEqual(await list(), [["1", "1"], ["2", "2"]]);
  assert.equal(t.$("#act-wp").value, "2");
  t.S.st.mission = { n: 3, total: 0 };
  assert.deepEqual(await list(), []);
});
test("a command the program does not know is not shown as WAYPOINT", async () => {
  const t = await planPage([item(39.9, 32.8, 0, { command: 85 })]);
  assert.notEqual(t.cell(0, "command").selectedOptions[0]?.textContent, "WAYPOINT");
});
test("names from the server are escaped", async () => {
  const x = '"><img src=x onerror=1>';
  const t = await planPage([A], { routes: { "GET /api/flight/commands": { 16: { name: x, params: { p1: x }, pos: true } } } });
  assert.equal(t.$("#wp-head img, #wp-body img, #act-wp img"), null);
  assert.equal(t.cell(0, "p1").title, x);
  assert.equal(t.cell(0, "command").textContent.trim(), x);
});
test("the page works when the command list cannot be read; nothing without a position is sent", async () => {
  const t = await planPage([A, rtl()], { routes: { "GET /api/flight/commands": () => { throw new TypeError("network"); } } });
  assert.equal(t.$$("#wp-body tr[data-i]").length, 2);
  assert.deepEqual(await t.write(), [A, rtl()]);                 // the way home needs no position; the server knows the commands and checks them
  t.op(1, "del"); t.type(t.cell(0, "lat"), "0"); t.type(t.cell(0, "lon"), "0");
  t.calls.length = 0;
  await t.write();
  assert.ok(t.sent("POST", "/api/flight/mission").every((c) => c.body.items[0].command === 16));
});
test("the command list was refused while another browser had control: it is read again", async () => {
  let n = 0;
  const t = await planPage([A], { st: st(), routes: { "GET /api/flight/commands": () => { if (!n++) throw new TypeError("423"); return { 16: { name: "WAYPOINT", params: {}, pos: true } }; } } });
  assert.match(t.cell(0, "command").textContent, /MAV_CMD 16/);
  t.plan.onTelemetry(); t.plan.onTelemetry(); await t.settle();
  assert.equal(n, 1);                                            // not with every telemetry
  await new Promise((r) => setTimeout(r, 2050));
  t.plan.onTelemetry(); t.plan.onTelemetry(); await t.settle();
  assert.equal(n, 2);
  assert.match(t.cell(0, "command").textContent, /WAYPOINT/);
});
for (const [name, state, shown, titles] of [["copter", { connected: true, autopilot: "ArduCopter" }, [true, false], ["Hold (s)", null, null]],
  ["plane", { connected: true, autopilot: "ArduPlane" }, [false, true], [null, "Reached within (m)", "Fly past at (m)"]],
  ["no vehicle", {}, [true, true], ["Hold (s)", "Reached within (m)", "Fly past at (m)"]]]) test(`commands and fields for: ${name}`, async () => {
  const t = await planPage([A], { st: { ...st(), connected: false, ...state } });
  const ids = [...t.cell(0, "command").options].map((o) => o.value);
  assert.deepEqual([ids.includes("82"), ids.includes("84")], shown);
  assert.deepEqual(["p1", "p2", "p3"].map((k) => t.cell(0, k)?.title ?? null), titles);
  assert.equal(t.cell(0, "p4"), null);                           // the vehicle keeps no heading for a waypoint
});
test("a command of the other vehicle that is in the plan stays visible", async () => {
  const t = await planPage([item(39.9, 32.8, 20, { command: 82 })], { st: { ...st(), connected: true, autopilot: "ArduPlane" } });
  assert.equal(t.cell(0, "command").selectedOptions[0].textContent, "SPLINE_WAYPOINT");
});
test("a new photo command takes a photo, and its number is not a latitude", async () => {
  const t = await planPage([A, B]);
  t.type(t.cell(1, "command"), "203");
  assert.deepEqual([t.items()[1].lat, t.items()[1].lon], [1, 0]);
  assert.equal(t.cell(1, "lat").value, "1");
  assert.equal(t.layers("marker", "wp-icon").length, 1);
  assert.equal((await t.write())[1].lat, 1);
});
test("commands without a position are written: here, and those that are not in the list", async () => {
  const plan = [item(0, 0, 9, { command: 22 }), item(0, 0, 0, { command: 21 }), item(0, 0, 0, { command: 19, p1: 5 }), item(0, 0, 0, { command: 207, p1: 1 }), item(0, 0, 0, { command: 189 })];
  const t = await planPage(plan, { routes: { "POST /api/flight/mission": { result: 5, verified: true } } });
  assert.deepEqual(await t.write(), plan);
  assert.equal(t.cell(1, "lat"), null);
  assert.deepEqual(t.errors(), []);
});
test("altitudes above sea level are compared above home", async () => {
  const m = 1 / 111194.9266, home = { lat: 0.5, lon: 10, alt: 938 };
  const t = await planPage([item(0.5 + 100 * m, 10, 30), item(0.5 + 200 * m, 10, 968, { frame: 0 })], { st: st({ home }) });
  t.type("#alt-warn", "50", "input");
  assert.deepEqual(t.$$("#wp-body tr.low").map((r) => r.dataset.i), ["0", "1"]);
  assert.match(t.$("#plan-stats").textContent, /Highest30 m[^]*2 points < 50 m/);
  assert.equal(t.$$(`#wp-body tr[data-i="1"] td.d`)[0].textContent, "0.0");
  t.S.st.home = null; t.plan.onTelemetry();
  assert.deepEqual(t.$$("#wp-body tr.low").map((r) => r.dataset.i), ["0"]);
  assert.match(t.$("#plan-stats").textContent, /cannot be compared/);
});
test("changing a point into a camera target puts it on the ground", async () => {
  const t = await planPage([{ ...A, alt: 950, frame: 0 }]);
  t.type(t.cell(0, "command"), "201");
  assert.deepEqual([t.items()[0].alt, t.items()[0].frame], [0, 3]);
});
test("Turkish page: same data, translated texts", async () => {
  const t = await planPage([A], { language: "tr" });
  t.map.click(39.95, 32.85);
  assert.deepEqual(t.items(), [A, item(39.95, 32.85, 30)]);
  assert.ok(!t.$("#wp-head").textContent.includes("Latitude"));
});
test("English page has no Turkish words", async () => {
  const t = await planPage([A]);
  assert.match(t.$("#plan-stats").textContent, /1 \(1 with a position\)[^]*\(default\)/);
  t.$("#btn-wp-save").click();
  assert.match(t.files[0].name, /^mission_/);
});
test("a takeoff with coordinates is on the map as T, a landing as L", async () => {
  const t = await planPage([{ ...A, command: 22 }, { ...B, command: 21, alt: 0 }]);
  assert.deepEqual(t.layers("marker", "wp-icon").map((m) => m.html.replace(/<[^>]+>/g, "")), ["T", "L"]);
});

/** Records the points drawn on the altitude profile (300 x 100 px). */
async function profile(items, warn) {
  const t = await planPage(items), cv = t.$("#alt-profile"), texts = [], dots = [], dashed = [];
  let dash = false;
  const g = new Proxy({}, { set: () => true, get: (_, k) => (...a) => {
    if (k === "fillText") texts.push(a[0]);
    if (k === "arc") dots.push([a[0], a[1]]);
    if (k === "setLineDash") dash = a[0].length > 0;
    if (k === "lineTo" && dash) dashed.push(a[1]);
  } });
  Object.defineProperty(cv, "clientWidth", { value: 300 }); Object.defineProperty(cv, "clientHeight", { value: 100 });
  cv.getContext = () => g;
  if (warn) t.$("#alt-warn").value = String(warn);
  t.plan.render();
  return { texts, dots, dashed };
}
test("altitude profile: higher points are drawn higher, along the distance, inside the picture", async () => {
  const { dots, texts, dashed } = await profile([A, B, C], 20);
  assert.equal(dots.length, 3);
  assert.ok(dots[0][1] > dots[1][1] && dots[1][1] > dots[2][1]);
  assert.ok(dots[0][0] < dots[1][0] && dots[1][0] < dots[2][0]);
  assert.ok(dots.flat().every((v) => v >= 0) && dots.every(([x, y]) => x <= 300 && y <= 100));
  assert.equal(texts[0], "40 m");
  assert.deepEqual(dashed, [dots[1][1]]);              // warning line at 20 m, the height of the second point
});
test("altitude profile without a route", async () => assert.deepEqual(await profile([rtl()]), { texts: ["No route"], dots: [], dashed: [] }));

// ------------------------------------------------------------------ regressions of the corrections
test("damaged stored items are left out and reported, a good plan is not", async () => {
  assert.equal((await planPage([A, { ...B, alt: null }, C])).errors().length, 1);
  assert.equal((await planPage([A, B, rtl()])).errors().length, 0);
});
test("deleting the target of a jump: reported, and not written until a new target is entered", async () => {
  const t = await planPage([A, B, C, jump(2, 3)], { routes: { "POST /api/flight/mission": { ok: true, result: 3, verified: true, warnings: [] } } });
  t.op(1, "del");
  assert.equal(t.errors().length, 1);
  assert.equal(await t.write(), undefined);
  assert.match(t.errors()[1], /Item 3/);
  t.type(t.cell(2, "p1"), "2");
  assert.deepEqual(await t.write(), [A, C, jump(2, 3)]);
});
for (const p1 of [0, 5, 1.5, -1]) test(`a jump to ${p1} in a plan of 3 items is not written`, async () => {
  const t = await planPage([A, B, jump(p1)]);
  assert.equal(await t.write(), undefined);
  assert.equal(t.errors().length, 1);
});
test("reverse order and the Delete key keep the jump target", async () => {
  const t = await planPage([A, B, C, jump(1, 3)]);
  t.$("#btn-wp-reverse").click();
  const target = () => { const i = t.items(); return i[i.find((x) => x.command === 177).p1 - 1]; };
  assert.deepEqual(t.items(), [C, B, A, jump(1, 3)]);              // the repeated part begins with C now
  t.select(1); t.key("Delete");
  assert.deepEqual(target(), C);
});
test("reverse order that would change what is flown is refused, and the plan stays", async () => {
  const plan = [A, item(0, 0, 0, { command: 112, p1: 5 }), B];
  const t = await planPage(plan);
  t.$("#btn-wp-reverse").click();
  assert.deepEqual(t.items(), plan);
  assert.match(t.errors()[0], /item 2/);
});
test("RTL changed to a waypoint gets the default altitude and reference, not 0 m", async () => {
  const t = await planPage([A, rtl()]);
  t.type("#def-alt", "45"); t.type("#def-frame", "10");
  t.type(t.cell(1, "command"), "16");
  assert.deepEqual(t.items()[1], { ...A, alt: 45, frame: 10 });
});
test("RTL changed to a landing stays at 0 m", async () => {
  const t = await planPage([A, rtl()]);
  t.type(t.cell(1, "command"), "21");
  assert.equal(t.items()[1].alt, 0);
});
test("add below a landing uses the default altitude", async () => {
  const t = await planPage([item(39.9, 32.8, 0, { command: 21, frame: 0 })]);
  t.op(0, "below");
  assert.deepEqual([t.items()[1].alt, t.items()[1].frame], [30, 3]);
});
test("insert handle before a landing takes altitude and reference of the point before it", async () => {
  const t = await planPage([{ ...A, frame: 0, alt: 950 }, item(39.905, 32.8, 0, { command: 21 })]);
  t.layers("marker", "wp-mid")[0].fire("click");
  assert.deepEqual([t.items()[1].alt, t.items()[1].frame], [950, 0]);
});
for (const [v, frame, ok] of [["-5", 3, false], ["0", 10, false], ["-5", 0, true]]) test(`apply ${v} m to all with reference ${frame}: ${ok ? "allowed" : "refused"}`, async () => {
  const t = await planPage([A, B]);
  t.type("#def-alt", v); t.type("#def-frame", String(frame));
  t.$("#btn-wp-alt-all").click();
  assert.equal(t.cell(0, "alt").value, ok ? v : "10");
  assert.equal(t.errors().length, ok ? 0 : 1);
});
