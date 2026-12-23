// Window area of the flight screen: placing, dragging, closing, presets, damaged saved layouts.
import test, { describe, beforeEach } from "node:test";
import assert from "node:assert/strict";
import { page } from "./leaflet_fly.mjs";

const KEY = "gcs-fly-layout-v1", IDS = ["map", "hud", "quick", "actions", "camera", "msgs"];
let F, ws, PRESETS, changed;
async function open(o = {}) {
  F = page({ html: `<main id="ws"></main>`, ...o }); changed = [];
  const m = await F.mod("widgets.js"); PRESETS = m.PRESETS;
  const defs = Object.fromEntries([...IDS, "extra"].map((id) => [id, { title: `<b>${id}</b>`, el: F.document.createElement("section") }]));
  ws = new m.Workspace(F.$("#ws"), defs, (id) => changed.push(id));
}
const win = (id) => ws.wins[id];
const box = (id) => ["left", "top", "width", "height"].map((k) => Math.round(parseFloat(win(id).style[k])));
const saved = () => JSON.parse(F.window.localStorage.getItem(KEY));
const drag = (id, part, from, to) => {
  F.fire(win(id).querySelector(part), "pointerdown", { clientX: from[0], clientY: from[1], pointerId: 1 });
  F.fire(win(id), "pointermove", { clientX: to[0], clientY: to[1], pointerId: 1 });
  F.fire(win(id), "pointerup");
};
beforeEach(() => open());

test("first start: map in the background, instruments and actions visible, titles are text", () => {
  assert.deepEqual(IDS.concat("extra").map((id) => ws.isVisible(id)), [true, true, true, true, true, false, false]);
  assert.deepEqual(box("map"), [0, 0, 1000, 800]);
  assert.deepEqual(box("hud"), [10, 16, 280, 288]);
  assert.equal(win("map").querySelector(".wtitle").textContent, "<b>map</b>");
  assert.ok(win("msgs").classList.contains("hidden"));
});
describe("presets", () => {
  for (const name of ["Main map", "Main camera", "Side by side"]) {
    test(`${name}: one background window at most, map and actions always visible and inside the area`, () => {
      ws.preset(name);
      assert.ok(IDS.filter((id) => win(id).classList.contains("bg")).length <= 1);
      for (const id of ["map", "hud", "actions"]) {
        assert.ok(ws.isVisible(id), id);
        const [l, t, w, h] = box(id);
        assert.ok(l >= 0 && t >= 0 && l + w <= 1001 && t + h <= 801, `${id} ${[l, t, w, h]}`);
      }
      assert.deepEqual(saved(), JSON.parse(JSON.stringify(ws.layout)));
    });
  }
  test("a preset is not changed by using it, and other windows keep their state", () => {
    const before = JSON.stringify(PRESETS);
    ws.setVisible("extra", true); ws.preset("Side by side"); ws.setVisible("hud", false); ws.cfg("map").w = 0.1;
    assert.equal(JSON.stringify(PRESETS), before);
    assert.equal(ws.isVisible("extra"), true);
  });
});
test("only one background window: the previous one becomes a free window", () => {
  ws.dock("camera", "bg");
  assert.ok(win("camera").classList.contains("bg") && !win("map").classList.contains("bg"));
  assert.deepEqual(box("map"), [740, 560, 260, 240]);
  assert.equal(win("camera").style.zIndex, "1");
});
for (const [where, want] of [["tl", [0, 0, 260, 240]], ["tr", [740, 0, 260, 240]], ["bl", [0, 560, 260, 240]], ["br", [740, 560, 260, 240]], ["left", [0, 0, 300, 800]], ["right", [700, 0, 300, 800]]]) {
  test(`placing ${where}`, () => { ws.dock("msgs", where); assert.deepEqual(box("msgs"), want); assert.equal(ws.isVisible("msgs"), true); assert.equal(saved().msgs.hidden, false); });
}
test("placement menu of a window", async () => {
  await F.click(win("hud").querySelector("[data-wmenu]"));
  await F.click('.wmenu [data-dock="tr"]');
  assert.equal(F.$(".wmenu"), null);
  assert.deepEqual(box("hud"), [740, 0, 260, 240]);
  await F.click(win("hud").querySelector("[data-wmenu]")); F.fire(win("map"), "pointerdown");
  assert.equal(F.$(".wmenu"), null);
});
describe("moving and resizing", () => {
  test("move", () => { drag("hud", ".whead", [100, 100], [200, 150]); assert.deepEqual(box("hud").slice(0, 2), [110, 66]); assert.ok(Math.abs(saved().hud.x - 0.11) < 1e-9); });
  test("snaps to the edges", () => { drag("hud", ".whead", [100, 100], [95, 95]); assert.deepEqual(box("hud").slice(0, 2), [0, 0]); drag("hud", ".whead", [100, 100], [810, 600]); assert.deepEqual(box("hud").slice(0, 2), [720, 512]); });
  test("resize with a minimum", () => { drag("hud", ".wresize", [290, 304], [390, 354]); assert.deepEqual(box("hud").slice(2), [380, 338]); drag("hud", ".wresize", [0, 0], [-900, -900]); assert.deepEqual(box("hud").slice(2), [160, 90]); });
  test("a window cannot leave the area", () => { ws.cfg("hud").x = 5; ws.cfg("hud").y = -3; ws.apply(); assert.deepEqual(box("hud").slice(0, 2), [940, 0]); ws.cfg("hud").y = 9; ws.apply(); assert.equal(box("hud")[1], 770); });
  test("buttons in the head do not start a move", () => { F.fire(win("hud").querySelector("button"), "pointerdown", { clientX: 0, clientY: 0, pointerId: 1 }); F.fire(win("hud"), "pointermove", { clientX: 500, clientY: 500 }); assert.equal(box("hud")[0], 10); });
  test("the background window can be pulled out, but not resized", () => { drag("map", ".wresize", [0, 0], [50, 50]); assert.ok(win("map").classList.contains("bg")); drag("map", ".whead", [0, 0], [30, 30]); assert.ok(!win("map").classList.contains("bg")); });
  test("a click on the title of the background window changes nothing", () => { drag("map", ".whead", [0, 0], [3, 3]); assert.ok(win("map").classList.contains("bg")); F.fire(win("map"), "pointermove", { clientX: 400, clientY: 400, pointerId: 1 }); assert.ok(win("map").classList.contains("bg")); });
  for (const end of ["pointercancel", "lostpointercapture"]) test(`a drag ends with ${end}`, () => {
    F.fire(win("hud").querySelector(".whead"), "pointerdown", { clientX: 100, clientY: 100, pointerId: 1 });
    F.fire(win("hud"), "pointermove", { clientX: 200, clientY: 150, pointerId: 1 }); F.fire(win("hud"), end);
    F.fire(win("hud"), "pointermove", { clientX: 900, clientY: 700, pointerId: 1 });
    assert.deepEqual(box("hud").slice(0, 2), [110, 66]); assert.ok(!win("hud").classList.contains("dragging"));
  });
  test("a window dragged out of the area is saved where it can be reached", () => {
    drag("hud", ".whead", [100, 100], [5000, 5000]);
    assert.deepEqual(box("hud").slice(0, 2), [940, 770]); assert.ok(saved().hud.x < 1 && saved().hud.y < 1);
    drag("hud", ".whead", [100, 100], [-5000, -5000]); assert.deepEqual([saved().hud.x, saved().hud.y], [0, 0]);
  });
  test("dropping on the place of a closed window takes its size", () => {
    ws.setVisible("camera", false);
    F.fire(win("quick").querySelector(".whead"), "pointerdown", { clientX: 50, clientY: 350, pointerId: 1 });
    F.fire(win("quick"), "pointermove", { clientX: 800, clientY: 100 });
    assert.ok(F.$(".slot-hint"));
    F.fire(win("quick"), "pointerup");
    assert.equal(F.$(".slot-hint"), null);
    assert.deepEqual(box("quick"), [700, 16, 290, 240]);
  });
  for (const name of ["Main map", "Main camera", "Side by side"]) test(`the Actions panel of "${name}" has room for the emergency buttons on a small screen`, () => {
    const p = PRESETS[name];
    assert.ok(p.actions.h * 600 >= 28 + 100, "1280x720 leaves about 600 px below the bar; title 28 px, two rows of buttons 100 px"); assert.ok(p.actions.y + p.actions.h <= 1);
    for (const o of ["hud", "quick", "camera", "map"]) { const a = p.actions, b = p[o]; if (b?.w && !b.hidden) assert.ok(a.x + a.w <= b.x + .001 || b.x + b.w <= a.x + .001 || a.y + a.h <= b.y + .001 || b.y + b.h <= a.y + .001, `${o} overlaps`); }
  });
  test("an occupied place is no slot", () => { ws.setVisible("camera", false); Object.assign(ws.cfg("quick"), { x: 0.7, y: 0.02, w: 0.29, h: 0.3 }); assert.deepEqual(ws.freeSlots("hud"), []); assert.equal(ws.freeSlots("quick").length, 1); });
});
test("close, opacity and overlay buttons", async () => {
  const b = (a) => win("hud").querySelector(`[data-wact="${a}"]`);
  await F.set(b("op"), "0.4", "input"); assert.equal(saved().hud.op, 0.4); assert.equal(win("hud").style.getPropertyValue("--op"), "0.4");
  await F.click(b("clear")); assert.ok(win("hud").classList.contains("clear")); await F.click(b("clear")); assert.equal(saved().hud.clear, false);
  await F.click(b("hide")); assert.equal(ws.isVisible("hud"), false); assert.equal(saved().hud.hidden, true);
  win("hud").classList.add("plan-keep"); assert.equal(ws.isVisible("hud"), true, "drawn when the plan screen shows it");
});
describe("nothing disappears by accident", () => {
  let notes;
  beforeEach(() => { notes = []; ws.notify = (text, undo) => notes.push([text, undo]); });
  test("a closed panel can be brought back", async () => {
    await F.click(win("hud").querySelector('[data-wact="hide"]'));
    assert.equal(ws.isVisible("hud"), false); assert.equal(notes.length, 1);
    notes[0][1](); assert.equal(ws.isVisible("hud"), true); assert.deepEqual(box("hud"), [10, 16, 280, 288]); assert.ok(!saved().hud.hidden);
  });
  test("a panel sent to the background can be taken back", async () => {
    await F.click(win("actions").querySelector("[data-wmenu]")); await F.click('.wmenu [data-dock="bg"]');
    assert.ok(win("actions").classList.contains("bg")); notes[0][1]();
    assert.ok(!win("actions").classList.contains("bg") && win("map").classList.contains("bg"));
  });
  test("the map pulled out of the background can be put back", () => { drag("map", ".whead", [0, 0], [30, 30]); assert.equal(notes.length, 1); notes[0][1](); assert.ok(win("map").classList.contains("bg")); });
  test("locked: no move, no resize, no click to the front; it stays locked after a restart", async () => {
    const before = [box("quick"), win("quick").style.zIndex];
    ws.setLock(true); assert.ok(F.$("#ws").classList.contains("locked"));
    drag("quick", ".whead", [100, 100], [400, 400]); drag("quick", ".wresize", [100, 100], [400, 400]);
    assert.deepEqual([box("quick"), win("quick").style.zIndex], before);
    await open({ storage: { "gcs-layout-lock": true } }); assert.equal(ws.locked, true);
    ws.setLock(false); drag("quick", ".whead", [100, 100], [200, 100]); assert.equal(box("quick")[0], before[0][0] + 100);
  });
});
test("a clicked window comes to the front, the background stays behind", () => {
  F.fire(win("quick"), "pointerdown");
  assert.ok(IDS.every((id) => ["quick", "hud"].includes(id) || Number(win(id).style.zIndex) < Number(win("quick").style.zIndex)));
  F.fire(win("map"), "pointerdown"); assert.equal(win("map").style.zIndex, "1");
});
describe("saved layout", () => {
  test("comes back", async () => { await open({ storage: { [KEY]: { hud: { x: 0.5, y: 0.5, w: 0.2, h: 0.2, op: 1 } } } }); assert.deepEqual(box("hud"), [500, 400, 200, 160]); assert.ok(win("map").classList.contains("bg")); });
  for (const raw of ["{", "null", "[]", "5", '"x"', "[1,2]", '{"hud":5,"map":null,"quick":[1],"actions":{"x":"1"},"camera":{"w":null}}']) {
    test(`damaged: ${raw}`, async () => { await open({ raw: { [KEY]: raw } }); assert.deepEqual(box("hud"), [10, 16, 280, 288]); assert.equal(ws.isVisible("actions"), true); assert.ok(win("map").classList.contains("bg")); });
  }
  test("two background windows are reduced to one", async () => { await open({ storage: { [KEY]: { map: { mode: "bg" }, camera: { mode: "bg", x: 0, y: 0, w: 0.3, h: 0.3 } } } }); assert.equal(IDS.filter((id) => win(id).classList.contains("bg")).length, 1); });
  test("a hidden area changes nothing until it has a size", () => { const el = F.$("#ws"); el._px = { clientWidth: 0 }; changed = []; ws.apply(); assert.deepEqual(changed, []); el._px = { clientWidth: 500, clientHeight: 400 }; F.observed[0][1](); assert.deepEqual(box("map"), [0, 0, 500, 400]); });
});

describe("resizing from every edge", () => {
  const edge = (dir, dx, dy) => drag("hud", `[data-dir="${dir}"]`, [500, 500], [500 + dx, 500 + dy]);
  for (const [dir, want] of [["e", [10, 16, 320, 288]], ["s", [10, 16, 280, 338]], ["w", [50, 16, 240, 288]], ["n", [10, 66, 280, 238]], ["nw", [50, 66, 240, 238]], ["ne", [10, 66, 320, 238]], ["sw", [50, 16, 240, 338]], ["se", [10, 16, 320, 338]]]) {
    test(dir, () => { edge(dir, 40, 50); assert.deepEqual(box("hud"), want); });
  }
  test("the opposite edge stays when the minimum is reached", () => { edge("nw", 900, 900); assert.deepEqual(box("hud"), [130, 214, 160, 90]); });
  test("snaps to the left and upper border", () => { edge("nw", -4, -8); assert.deepEqual(box("hud"), [0, 0, 290, 304]); edge("nw", -300, -300); assert.deepEqual(box("hud"), [0, 0, 290, 304]); });
});
describe("layers", () => {
  const z = (id) => Number(win(id).style.zIndex), click = (id) => F.fire(win(id), "pointerdown");
  const choose = async (id, sel) => { await F.click(win(id).querySelector("[data-wmenu]")); await F.click(`.wmenu ${sel}`); };
  test("a window kept on top stays above a clicked one", async () => {
    await choose("hud", '[data-pin="1"]'); click("quick");
    assert.ok(z("hud") > z("quick")); assert.equal(saved().hud.pin, 1); assert.equal(win("hud").querySelector(".wpin").textContent, "⤒");
  });
  test("a window kept at the bottom stays below, but above the background", async () => {
    await choose("quick", '[data-pin="-1"]'); click("quick");
    assert.ok(z("quick") < z("hud") && z("quick") > z("map"));
  });
  test("back to normal", async () => { assert.equal(ws.cfg("hud").pin, 1, "the HUD starts on top"); await choose("hud", '[data-pin="0"]'); click("quick"); assert.ok(z("hud") < z("quick")); assert.equal(win("hud").querySelector(".wpin").textContent, ""); });
  test("order of pinned windows: a click keeps it, the menu changes it, closed windows are skipped", async () => {
    for (const id of ["hud", "msgs", "quick"]) { ws.pin(id, 0); ws.pin(id, 1); }
    click("hud"); assert.ok(z("hud") < z("quick"));
    await choose("hud", '[data-shift="1"]'); assert.ok(z("hud") > z("quick"));
    assert.equal(ws.neighbour("hud", 1), undefined);
    await F.click(win("hud").querySelector("[data-wmenu]")); assert.ok(F.$('.wmenu [data-shift="1"]').disabled && !F.$('.wmenu [data-shift="-1"]').disabled);
    ws.shift("hud", -1); assert.ok(z("hud") < z("quick"));
  });
  test("the order survives a restart", async () => {
    ws.pin("hud", 1); click("actions"); click("quick");
    const storage = { [KEY]: saved() }; await open({ storage }); click("actions");
    assert.ok(z("hud") > z("actions") && z("actions") > z("quick"));
  });
  test("many clicks do not lift a window above the menu", () => { for (let i = 0; i < 50; i++) click(i % 2 ? "actions" : "quick"); assert.ok(z("actions") < 30); });
  test("the background window has no layer choice", async () => { await F.click(win("map").querySelector("[data-wmenu]")); assert.equal(F.$(".wmenu [data-pin]"), null); });
  test("a background window pulled out comes to the front", () => { drag("map", ".whead", [0, 0], [30, 30]); assert.ok(IDS.every((id) => ["map", "hud"].includes(id) || z(id) < z("map"))); assert.ok(z("hud") > z("map"), "the HUD is never covered"); });
});
