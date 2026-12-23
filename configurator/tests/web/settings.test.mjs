// Settings window: layout profiles, units, damaged saved profiles.
import test, { describe, beforeEach } from "node:test";
import assert from "node:assert/strict";
import { page, flush } from "./leaflet_fly.mjs";

const PRESETS = { "Main map": {}, "Side by side": {} };
let F, s, ws, view, toasts, securityCalls;
async function open({ saved, ...o } = {}) {
  F = page({ storage: saved === undefined ? {} : { "gcs-profiles-v1": saved }, ...o });
  view = "plan"; toasts = []; securityCalls = [];
  const win = () => F.document.createElement("div");
  ws = { undoable(_text, change) { change(); }, wins: { hud: win(), msgs: win() }, layout: { hud: { x: 0.5 } }, calls: [], preset(n) { this.calls.push(["preset", n]); }, save() { this.calls.push(["save"]); }, apply() { this.calls.push(["apply"]); } };
  s = (await F.mod("settings.js")).initSettings({ ws, defs: { map: { title: "Map" }, hud: { title: "HUD<b>" }, msgs: { title: "Messages" } }, PRESETS, map: { invalidateSize() {} },
    toast: (t, c) => toasts.push([t, c]), view: () => view, pages: { security: (el) => securityCalls.push(el) } });
}
const saved = () => JSON.parse(F.window.localStorage.getItem("gcs-profiles-v1"));
const cssVar = (n) => F.$("#ws").style.getPropertyValue(n);
const cls = (c) => F.$("#ws").classList.contains(c);

describe("plan layout", () => {
  beforeEach(() => open());
  test("default", () => {
    assert.equal(s.planProfiles().active, "Mission Planner (classic)");
    assert.deepEqual([cssVar("--side-w"), cssVar("--bot-h"), cls("side-left"), cls("side-hidden"), cls("no-table")], ["270px", "230px", false, false, false]);
  });
  test("map only", () => { s.usePlan("Map only"); assert.deepEqual([cssVar("--side-w"), cssVar("--bot-h"), cls("side-hidden"), cls("no-table")], ["0px", "0px", true, true]); });
  test("box on the left", () => { s.usePlan("Vehicle box on the left"); assert.equal(cls("side-left"), true); });
  test("extra windows only on the plan screen", () => {
    s.usePlan("Plan while watching the flight");
    assert.ok(ws.wins.hud.classList.contains("plan-keep") && ws.wins.msgs.classList.contains("plan-keep"));
    view = "data"; s.applyPlan();
    assert.ok(!ws.wins.hud.classList.contains("plan-keep"));
  });
  test("the table never covers more than 70 % of the window", async () => {
    await open({ size: [1000, 300], saved: { plan: { active: "Wide map", cfg: { botH: 600, table: true } } } });
    assert.equal(cssVar("--bot-h"), "210px");
  });
  test("dragging the grip changes the height within limits", () => {
    F.$("#plan-bottom")._px = { offsetHeight: 230 };
    F.fire("#plan-grip", "pointerdown", { clientY: 500, pointerId: 1 });
    F.fire("#plan-grip", "pointermove", { clientY: 450 }); assert.equal(cssVar("--bot-h"), "280px");
    F.fire("#plan-grip", "pointermove", { clientY: 900 }); assert.equal(cssVar("--bot-h"), "110px");
    F.fire("#plan-grip", "pointermove", { clientY: -900 }); assert.equal(cssVar("--bot-h"), "560px");
    F.fire("#plan-grip", "pointerup");
    assert.equal(saved().plan.cfg.botH, 560);
    F.fire("#plan-grip", "pointermove", { clientY: 500 }); assert.equal(cssVar("--bot-h"), "560px");
  });
});

describe("window", () => {
  beforeEach(async () => { await open(); s.open("plan"); });
  test("opens the tab of the current screen", async () => {
    await F.click("#btn-settings"); assert.equal(F.$(".set-tabs .on").dataset.tab, "plan");
    view = "data"; await F.click("#btn-settings"); assert.equal(F.$(".set-tabs .on").dataset.tab, "data");
    await F.click('[data-a="close"]'); assert.equal(F.$("#settings").open, false);
  });
  test("changes are marked as modified and can be undone", async () => {
    assert.ok(!/modified/.test(F.text("#set-body")));
    await F.click('[data-k="side"] [data-v="hidden"]');
    assert.match(F.text("#set-body"), /modified/);
    assert.equal(cls("side-hidden"), true);
    await F.click('[data-a="reset"]');
    assert.equal(cls("side-hidden"), false);
  });
  test("sliders, table switch and extra windows", async () => {
    await F.set('[data-k="sideW"]', "300", "input"); assert.equal(cssVar("--side-w"), "300px");
    await F.set('[data-k="botH"]', "150", "input"); assert.equal(cssVar("--bot-h"), "150px");
    await F.set('[data-extra="hud"]', true); assert.ok(ws.wins.hud.classList.contains("plan-keep"));
    await F.set('[data-extra="hud"]', false); assert.ok(!ws.wins.hud.classList.contains("plan-keep"));
    await F.set('[data-k="table"]', false); assert.equal(cssVar("--bot-h"), "0px");
  });
  test("save, use and delete an own profile", async () => {
    await F.click('[data-k="side"] [data-v="left"]');
    F.dialogs.prompt = "  My <b>plan</b> "; await F.click('[data-a="save"]');
    assert.equal(s.planProfiles().active, "My <b>plan</b>");
    assert.equal(F.$("#set-body b b, .profs b"), null, "names are text");
    await F.click('[data-use="Map only"]'); assert.equal(cls("side-hidden"), true);
    s.usePlan("My <b>plan</b>"); assert.equal(cls("side-left"), true);
    s.open("plan"); F.dialogs.confirm = false; await F.click('[data-a="del"]'); assert.equal(s.planProfiles().names.length, 6);
    F.dialogs.confirm = true; await F.click('[data-a="del"]');
    assert.deepEqual([s.planProfiles().active, s.planProfiles().names.length], ["Mission Planner (classic)", 5]);
  });
  for (const [name, why] of [["Map only", "built-in"], ["__proto__", "cannot be used"], ["__x", "cannot be used"], ["constructor", "cannot be used"], ["toString", "cannot be used"]]) {
    test(`profile name ${name} is refused`, async () => {
      F.dialogs.prompt = name; await F.click('[data-a="save"]');
      assert.match(toasts[0][0], new RegExp(why));
      assert.equal(s.planProfiles().names.length, 5);
    });
  }
  for (const name of [null, "", "   "]) test(`profile name ${JSON.stringify(name)} saves nothing`, async () => { F.dialogs.prompt = name; await F.click('[data-a="save"]'); assert.equal(s.planProfiles().names.length, 5); });
  test("a long name is cut to 40 characters", async () => { F.dialogs.prompt = "x".repeat(90); await F.click('[data-a="save"]'); assert.equal(s.planProfiles().active.length, 40); });
  test("flight data profiles", async () => {
    await F.click('[data-tab="data"]'); await F.click('[data-use="Side by side"]');
    assert.deepEqual([ws.calls, s.dataActive()], [[["preset", "Side by side"]], "Side by side"]);
    F.dialogs.prompt = "Mine"; await F.click('[data-a="save"]');
    ws.layout = { hud: { x: 0.1 } };
    s.useData("Mine"); assert.equal(ws.layout.hud.x, 0.5);
    s.useData("unknown"); assert.equal(s.dataActive(), "Mine");
    await F.click('[data-a="del"]'); assert.deepEqual([s.dataActive(), s.dataCustom()], ["Main map", []]);
  });
  test("security tab is drawn by its own module and its handlers are removed afterwards", async () => {
    await F.click('[data-tab="security"]'); assert.equal(securityCalls.length, 1);
    F.$("#set-body").onclick = F.$("#set-body").onchange = () => assert.fail("old handler");
    await F.click('[data-tab="units"]'); await F.click("#set-body .help");
  });
  test("units: single and as a set", async () => {
    let changed = 0; F.window.addEventListener("gcs-units", () => changed++);
    await F.click('[data-tab="units"]');
    await F.click('[data-unit="alt"] [data-v="ft"]');
    assert.equal(F.$('[data-unit="alt"] .on').dataset.v, "ft");
    assert.equal(F.$("#to-alt").value, "32.81");
    await F.click(F.$$("[data-upre]")[3]);
    assert.deepEqual(JSON.parse(F.window.localStorage.getItem("gcs-units")), { alt: "ft", dist: "ft", speed: "mph", vs: "fpm" });
    await F.click(F.$$("[data-upre]")[0]);
    assert.equal(F.$("#to-alt").value, "10");
    assert.equal(changed, 3);
  });
});

describe("damaged saved profiles", () => {
  for (const v of [5, "x", [], [1], { plan: 5, data: "x" }, { plan: [], data: [] }, { plan: { active: "gone" }, data: { active: 3 } }, { plan: { custom: 5 }, data: { custom: 5 } }]) {
    test(JSON.stringify(v), async () => {
      await open({ saved: v });
      assert.deepEqual([s.planProfiles().active, s.dataActive(), cssVar("--side-w")], ["Mission Planner (classic)", "Main map", "270px"]);
      s.open("plan"); s.open("data");
    });
  }
  for (const [cfg, side, bottom] of [[{ sideW: 9999, botH: 9999 }, "420px", "560px"], [{ sideW: -5, botH: 0 }, "200px", "110px"], [{ sideW: "x", botH: {} }, "270px", "230px"], [{ side: "<script>", extra: "hud", table: 1 }, "270px", "230px"]]) {
    test(`limits ${JSON.stringify(cfg)}`, async () => { await open({ saved: { plan: { active: "Wide map", cfg } } }); assert.deepEqual([cssVar("--side-w"), cssVar("--bot-h")], [side, bottom]); });
  }
  test("unknown windows in a profile are dropped", async () => {
    await open({ saved: { plan: { active: "p", custom: { p: { extra: ["hud", "map", "x", null] } } } } });
    s.usePlan("p"); assert.deepEqual(saved().plan.cfg.extra, ["hud"]);
  });
  test("full storage does not break the screen", async () => {
    await open();
    F.window.Storage.prototype.setItem = () => { throw new Error("quota"); };
    s.usePlan("Map only"); await flush();
    assert.equal(cls("side-hidden"), true);
  });
});
