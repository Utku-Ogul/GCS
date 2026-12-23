// Flight screen: which request every button and menu entry sends, and what is asked before.
import test, { describe, before, beforeEach } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { HOLD } from "./helpers.mjs";
import { clock, openFly, state, refuse, need, advance, TELEMETRY } from "./leaflet_fly.mjs";

const cmd = (command, params) => [["POST", "/api/flight/command", { command, params }]];
let F;
const reset = async (st = state()) => {
  F.dialogs.confirm = true; F.dialogs.prompt = null; F.dialogs.asked = []; F.dialogs.prompts = [];
  F.server.routes = { ...F.base };
  await F.show(st);
  F.server.clear();
};

describe("emergency buttons", () => {
  before(async () => { F = await openFly({}); });
  test("they stay in view while the Actions panel is scrolled", () => {
    const css = readFileSync(new URL("../../web/fly.css", import.meta.url), "utf8"), box = F.$(".p-actions .act-emergency");
    assert.equal(box, F.$(".p-actions").firstElementChild);
    for (const s of ['[data-mode="RTL"]', '[data-mode="LAND"]', '[data-mode="QRTL"]', '[data-mode="QLAND"]', "#btn-arm", "#btn-estop"]) { assert.ok(box.querySelector(s), s); assert.equal(F.$$(s).length, 1, s); }
    assert.match(css, /\.act-emergency \{ position: sticky; top: 0;/); assert.match(css, /\.wbody > \.p-actions \{ height: auto; min-height: 100%;/);
  });
});

describe("action buttons", () => {
  before(async () => { F = await openFly(); F.base = { ...F.server.routes }; });
  beforeEach(() => reset());

  for (const mode of ["LOITER", "ALT_HOLD", "POSHOLD", "GUIDED", "AUTO", "BRAKE", "QLOITER", "QHOVER", "QRTL", "QLAND", "RTL", "LAND", "SMART_RTL"]) {
    test(`${mode} button asks for exactly this mode, without a question`, async () => {
      await F.click(`button[data-mode="${mode}"]`);
      assert.deepEqual(F.server.log, [["POST", "/api/flight/mode", { mode }]]);
      assert.deepEqual(F.dialogs.asked, []);
      assert.deepEqual(F.toast(), { text: `Mode: ${mode}`, cls: "toast ok" });
    });
  }

  test("every command carries the mode the operator sees and the age of the telemetry", async () => {
    await F.show(state({ mode: "AUTO" })); F.server.clear();
    await F.click("#btn-mission-restart");
    const h = F.server.sent()[0].headers;
    assert.equal(h["X-GCS-Seen-Mode"], "AUTO");
    assert.ok(Number(h["X-GCS-Seen-Age-Ms"]) >= 0 && Number(h["X-GCS-Seen-Age-Ms"]) < 200);
    assert.equal(h["X-GCS-Request"], "1");
    assert.match(h["X-GCS-Client"], /^[\w-]{16,64}$/);
  });

  test("ARM on the ground", async () => {
    assert.equal(F.text("#btn-arm"), "ARM");
    await F.click("#btn-arm");
    assert.deepEqual(F.server.log, [["POST", "/api/flight/arm", { arm: true }]]);
    assert.equal(F.toast().text, "ARMED");
  });
  for (const [alt, asks] of [[0, false], [1, false], [1.01, true], [50, true], [null, false], [undefined, false]]) {
    test(`DISARM at ${alt} m ${asks ? "asks first" : "does not ask"}`, async () => {
      await reset(state({ armed: true }, { alt }));
      assert.equal(F.text("#btn-arm"), "DISARM");
      await F.click("#btn-arm");
      assert.equal(F.dialogs.asked.length, asks ? 1 : 0);
      assert.deepEqual(F.server.log, [["POST", "/api/flight/arm", { arm: false }]]);
      assert.equal(F.toast().text, "DISARMED");
    });
  }
  test("DISARM in the air is not sent if the operator says no", async () => {
    await reset(state({ armed: true }, { alt: 30 }));
    F.dialogs.confirm = false;
    await F.click("#btn-arm");
    assert.deepEqual(F.server.log, []);
  });
  test("a refused DISARM is never turned into an emergency stop", async () => {
    await reset(state({ armed: true }, { alt: 0 }));
    F.server.routes["POST /api/flight/arm"] = () => refuse(409, "The vehicle refused (DENIED): <b>flying</b>");
    await F.click("#btn-arm");
    assert.deepEqual(F.server.log, [["POST", "/api/flight/arm", { arm: false }]]);
    assert.deepEqual(F.toast(), { text: "The vehicle refused (DENIED): <b>flying</b>", cls: "toast err" });
    assert.equal(F.$("#toast b"), null, "server text must not be HTML");
  });

  test("emergency stop: question, then the typed phrase", async () => {
    F.dialogs.prompt = " STOP MOTORS ";
    await F.click("#btn-estop");
    assert.equal(F.dialogs.asked.length, 1);
    assert.match(F.dialogs.asked[0], /EVEN IN THE AIR/);
    assert.match(F.dialogs.prompts[0][0], /STOP MOTORS/);
    assert.equal(F.dialogs.prompts[0][1], "", "the phrase must not be filled in beforehand");
    assert.deepEqual(F.server.log, [["POST", "/api/flight/emergency-stop", { confirm: "STOP MOTORS" }]]);
  });
  test("emergency stop: no at the question", async () => {
    F.dialogs.confirm = false; F.dialogs.prompt = "STOP MOTORS";
    await F.click("#btn-estop");
    assert.deepEqual([F.server.log, F.dialogs.prompts], [[], []]);
  });
  test("emergency stop: phrase prompt cancelled", async () => {
    await F.click("#btn-estop");
    assert.deepEqual(F.server.log, []);
  });
  for (const typed of ["", "stop motors", "STOP", "STOP  MOTORS", "yes"]) {
    test(`emergency stop: "${typed}" is passed on as typed and never corrected`, async () => {
      F.dialogs.prompt = typed;
      F.server.routes["POST /api/flight/emergency-stop"] = () => refuse(422, "phrase needed");
      await F.click("#btn-estop");
      for (const c of F.server.sent()) assert.notEqual(c.body.confirm, "STOP MOTORS");
      assert.equal(F.toast().cls, "toast err");
    });
  }

  for (const [typed, alt] of [["10", 10], ["1", 1], ["25.5", 25.5]]) {
    test(`take off to ${typed} m`, async () => {
      F.$("#to-alt").value = typed;
      await F.click("#btn-takeoff");
      assert.deepEqual(F.server.log, [["POST", "/api/flight/takeoff", { alt }]]);
      assert.equal(F.toast().text, `Takeoff: ${typed} m`);
    });
  }
  for (const box of ["#to-alt", "#chg-alt"]) {
    test(`an empty ${box} never becomes a flyable altitude`, async () => {
      await reset(state({ mode: "GUIDED" }));
      const old = F.$(box).value;
      F.$(box).value = "";
      await F.click(box === "#to-alt" ? "#btn-takeoff" : "#btn-chg-alt");
      for (const c of F.server.sent()) assert.ok(!(c.body.alt >= 1), `sent ${c.body.alt}`);       // the server refuses < 1 m
      F.$(box).value = old;
    });
  }

  test("mission start / restart / go to WP", async () => {
    await F.click("#btn-mission-start");
    await F.click("#btn-mission-restart");
    F.$("#act-wp").innerHTML = '<option value="3">3</option>';
    await F.click("#btn-set-wp");
    assert.deepEqual(F.server.log, [["POST", "/api/flight/mission/start", undefined], ["POST", "/api/flight/mission/current", { seq: 1 }],
      ["POST", "/api/flight/mission/current", { seq: 3 }]]);
  });
  for (const v of ["", "0", "-1", "abc"]) {
    test(`go to WP "${v}" sends nothing`, async () => {
      F.$("#act-wp").innerHTML = `<option value="${v}">x</option>`;
      await F.click("#btn-set-wp");
      assert.deepEqual(F.server.log, []);
      assert.equal(F.toast().cls, "toast err");
    });
  }

  test("change altitude sends the altitude alone and is only possible in Guided", async () => {
    await F.click("#btn-chg-alt");
    assert.deepEqual(F.server.log, []);
    assert.match(F.toast().text, /only be changed in Guided/);
    await reset(state({ mode: "GUIDED" }));
    F.$("#chg-alt").value = "35";
    await F.click("#btn-chg-alt");
    assert.deepEqual(F.server.log, [["POST", "/api/flight/altitude", { alt: 35 }]]);
  });
  test("change speed sends the speed, the server knows how the vehicle takes it", async () => {
    F.$("#chg-spd").value = "7.5";
    await F.click("#btn-chg-spd");
    assert.deepEqual(F.server.log, [["POST", "/api/flight/speed", { speed: 7.5 }]]);
  });
  test("set home to the current position asks first", async () => {
    F.dialogs.confirm = false; await F.click("#btn-home-here");
    assert.deepEqual(F.server.log, []);
    F.dialogs.confirm = true; await F.click("#btn-home-here");
    assert.deepEqual(F.server.log, cmd(179, [1]));
  });
  test("reboot asks, and is not possible while armed", async () => {
    F.dialogs.confirm = false; await F.click("#btn-reboot");
    F.dialogs.confirm = true; await reset(state({ armed: true })); await F.click("#btn-reboot");
    assert.deepEqual([F.server.log, F.dialogs.asked], [[], []]);
    assert.equal(F.toast().text, "Cannot reboot while ARMED");
    await reset(); await F.click("#btn-reboot");
    assert.deepEqual(F.server.log, [["POST", "/api/vehicle/reboot", undefined]]);
  });

  test("the server wants a confirmation: yes sends the same command once more with confirm", async () => {
    F.server.routes["POST /api/flight/takeoff"] = (b) => (b.confirm ? { ok: true } : need("Takeoff altitude 200 m, limit 120 m"));
    F.$("#to-alt").value = "200";
    await F.click("#btn-takeoff");
    assert.match(F.dialogs.asked[0], /limit 120 m/);
    assert.deepEqual(F.server.log.map((x) => x[2]), [{ alt: 200 }, { alt: 200, confirm: true }]);
    assert.equal(F.toast().cls, "toast ok");
  });
  test("the server wants a confirmation: no sends nothing more", async () => {
    F.server.routes["POST /api/flight/takeoff"] = () => need("too high");
    F.dialogs.confirm = false;
    await F.click("#btn-takeoff");
    assert.equal(F.server.sent().length, 1);
    assert.deepEqual(F.toast(), { text: "Cancelled: too high", cls: "toast err" });
  });
  test("a confirmed command that needs confirmation again does not loop", async () => {
    F.server.routes["POST /api/flight/takeoff"] = () => need("again");
    await F.click("#btn-takeoff");
    assert.equal(F.server.sent().length, 2);
    assert.equal(F.toast().cls, "toast err");
  });
  test("an unreachable server is reported and the command is not repeated later", async () => {
    F.server.routes["POST /api/flight/mode"] = () => { throw new TypeError("fetch failed"); };
    await F.click('button[data-mode="RTL"]');
    assert.equal(F.toast().cls, "toast err");
    await advance(1000);
    assert.equal(F.server.sent().length, 1);
  });

  test("mode list: the choice is sent while the list has the focus", async () => {
    F.$("#mode-select").focus(); F.$("#mode-select").value = "AUTO";
    await F.poll(); F.server.clear();
    await F.click("#btn-mode");
    assert.deepEqual(F.server.log, [["POST", "/api/flight/mode", { mode: "AUTO" }]]);
  });
  test("mode list: the choice is still sent after the focus moved to the button", async () => {
    F.$("#mode-select").focus(); F.$("#mode-select").value = "AUTO"; F.fire("#mode-select", "change");
    F.$("#btn-mode").focus();                     // mouse button pressed (or Tab)
    await F.poll(); F.server.clear();
    await F.click("#btn-mode");                   // released
    assert.deepEqual(F.server.log, [["POST", "/api/flight/mode", { mode: "AUTO" }]]);
  });
  test("mode list: follows the vehicle when its mode changes", async () => {
    await F.show(state({ mode: "RTL" })); assert.equal(F.$("#mode-select").value, "RTL");
    F.$("#mode-select").value = "AUTO"; await F.show(state({ mode: "LAND" })); assert.equal(F.$("#mode-select").value, "LAND");
  });
});

describe("a question that is read slowly", () => {
  beforeEach(async () => { await reset(state({ mode: "AUTO" })); });
  const seen = () => { const h = F.server.sent().at(-1).headers; return [h["X-GCS-Seen-Mode"], Number(h["X-GCS-Seen-Age-Ms"])]; };
  const ok = () => F.click(".ask button.primary");
  const read = async () => {          // ten seconds with the question on the screen
    const before = F.server.gets("/api/flight").length;
    await advance(10000);
    assert.ok(F.server.gets("/api/flight").length > before + 30, "telemetry and the heartbeat for the failsafe go on");
  };
  test("the page goes on: the command has the real age and the mode of the question", async () => {
    F.dialogs.confirm = HOLD; await F.click("#btn-home-here"); await read(); await ok();
    assert.equal(seen()[0], "AUTO"); assert.ok(seen()[1] < 400, String(seen()[1]));
    assert.equal(F.$(".ask"), null);
  });
  test("a question of the server (200 m: sure?)", async () => {
    F.server.routes["POST /api/flight/takeoff"] = (b) => (b.confirm ? { ok: true } : need("high"));
    F.dialogs.confirm = HOLD; await F.click("#btn-takeoff"); await read(); await ok();
    assert.equal(F.server.sent().length, 2); assert.ok(seen()[1] < 400, String(seen()[1]));
  });
  test("a typed altitude", async () => {
    F.dialogs.prompt = HOLD; await F.menu(39.9, 32.8); await F.click('#ctx [data-a="gotoalt"]'); await read();
    F.$(".ask input").value = "30"; await ok();
    assert.equal(F.server.sent("/api/flight/goto").length, 1); assert.ok(seen()[1] < 400, String(seen()[1]));
  });
  test("cancelling the altitude is not an error", async () => {
    F.$("#toast").className = "toast hidden";
    F.dialogs.prompt = null; await F.menu(39.9, 32.8); await F.click('#ctx [data-a="gotoalt"]');
    assert.deepEqual(F.server.log, []); assert.equal(F.$("#toast").className, "toast hidden");
  });
  test("the vehicle changed the mode while the question was open: the mode of the question is sent, the server refuses", async () => {
    F.dialogs.confirm = HOLD; await F.click("#btn-home-here");
    await F.show(state({ mode: "RTL" })); await advance(1000); await ok();
    assert.equal(seen()[0], "AUTO"); assert.ok(seen()[1] < 400, String(seen()[1]));
    F.dialogs.confirm = true; await F.click("#btn-home-here");
    assert.equal(seen()[0], "RTL", "only for the answer of that question");
  });
  test("the emergency stop needs no answer from the server before", async () => {
    F.dialogs.confirm = true; F.dialogs.prompt = "STOP MOTORS";
    F.server.routes["GET /api/flight"] = () => new Promise(() => {});          // no answer
    await F.click("#btn-estop");
    assert.equal(F.server.sent("/api/flight/emergency-stop").length, 1);
    F.server.routes["GET /api/flight"] = () => F.st; await advance(1200);
  });
  test("without a link the real age is sent", async () => {
    F.server.routes["GET /api/flight"] = () => { throw new TypeError("fetch failed"); };
    F.dialogs.confirm = HOLD; await F.click("#btn-home-here"); await advance(3000); await ok();
    assert.ok(seen()[1] >= 2900, String(seen()[1]));
    F.server.routes["GET /api/flight"] = () => F.st; await F.poll();
  });
  test("Escape and Cancel mean no", async () => {
    F.dialogs.confirm = HOLD; await F.click("#btn-home-here");
    F.fire(".ask", "cancel"); F.$(".ask").close(); await advance(100);
    await F.click("#btn-home-here"); await F.click(".ask button.ghost");
    assert.deepEqual(F.server.log, []); assert.equal(F.$(".ask"), null);
  });
});

describe("map menu", () => {
  const at = [39.93, 32.84];
  const pick = async (a) => { await F.menu(...at); await F.click(`#ctx [data-a="${a}"]`); };
  before(async () => { F = await openFly(); F.base = { ...F.server.routes }; });
  beforeEach(async () => { await reset(); F.$("#to-alt").value = "10"; });

  for (const [alt, want] of [[2.01, 2.01], [55, 55], [2, 10], [0, 10], [-3, 10], [null, 10], [undefined, 10]]) {
    test(`fly here at ${alt} m keeps the altitude above 2 m, else takes the takeoff altitude`, async () => {
      await reset(state({}, { alt }));
      await pick("goto");
      assert.deepEqual(F.server.log, [["POST", "/api/flight/goto", { lat: at[0], lon: at[1], alt: want }]]);
    });
  }
  for (const [typed, sent] of [["40", 40], ["0.5", 0.5], ["1000", 1000], ["1000.1", null], ["0", null], ["-5", null], ["abc", null], ["", null], [null, null], ["Infinity", null]]) {
    test(`fly here with altitude ${typed}: ${sent === null ? "nothing sent" : "sent"}`, async () => {
      F.dialogs.prompt = typed;
      await pick("gotoalt");
      assert.deepEqual(F.server.log, sent === null ? [] : [["POST", "/api/flight/goto", { lat: at[0], lon: at[1], alt: sent }]]);
    });
  }
  for (const [name, tel] of [["no position", { lat: null, lon: null }], ["no latitude", { lat: null }], ["no longitude", { lon: null }]]) {
    test(`fly here is refused with ${name}`, async () => {
      await reset(state({}, tel));
      await pick("goto");
      assert.deepEqual(F.server.log, []);
      assert.match(F.toast().text, /position unknown/);
    });
  }
  test("point of interest: DO_SET_ROI_LOCATION, latitude before longitude", async () => {
    await pick("roi");
    assert.deepEqual(F.server.log, cmd(195, [0, 0, 0, 0, ...at, 0]));
  });
  test("point of interest in a mode that does not turn the nose: it says so", async () => {
    for (const [mode, st, want] of [["LOITER", {}, /only in Guided and Auto/], ["GUIDED", {}, /^ROI set$/], ["LOITER", { autopilot: "ArduPlane" }, /^ROI set$/]]) {
      await reset(state({ mode, ...st })); await pick("roi"); assert.match(F.toast().text, want);
    }
  });
  test("copied coordinates are confirmed, and shown when the browser refuses", async () => {
    const got = []; Object.defineProperty(F.window.navigator, "clipboard", { configurable: true, value: { writeText: async (t) => got.push(t) } });
    await pick("copy"); assert.deepEqual(F.toast(), { text: `Copied: ${got[0]}`, cls: "toast ok" });
    Object.defineProperty(F.window.navigator, "clipboard", { configurable: true, value: undefined });
    await pick("copy"); assert.match(F.toast().text, /does not allow copying: \d/);
  });
  test("set home here asks and keeps the altitude of the present home (MSL)", async () => {
    F.dialogs.confirm = false; await pick("home");
    assert.deepEqual(F.server.log, []);
    F.dialogs.confirm = true; await pick("home");
    assert.deepEqual(F.server.log, cmd(179, [0, 0, 0, 0, ...at, 938]));
  });
  test("set home here without a known home does not send 0 m MSL", async () => {
    await reset(state({ home: null }, { alt_amsl: 950, alt: 0 }));
    await pick("home");
    assert.deepEqual([F.server.log, F.dialogs.asked], [[], []]);
    assert.match(F.toast().text, /home altitude is not known/);
    await reset(state({ home: { lat: 1, lon: 2, alt: 0 } })); await pick("home");
    assert.equal(F.server.sent()[0].body.params[6], 0, "a home at sea level is a known one");
  });
  test("measuring, copying and clearing the trail send nothing", async () => {
    for (const a of ["measure", "copy", "cleartrail"]) await pick(a);
    F.fire(F.document, "keydown", { key: "Escape" });
    assert.deepEqual(F.server.log, []);
  });
  test("a click on the menu title does nothing but close it", async () => {
    await F.menu(...at);
    assert.ok(!F.$("#ctx").classList.contains("hidden"));
    await F.click("#ctx .h");
    assert.ok(F.$("#ctx").classList.contains("hidden"));
    assert.deepEqual(F.server.log, []);
  });
  test("a click on the map closes the menu without a command", async () => {
    await F.menu(...at);
    F.L.theMap.fire("click", { latlng: { lat: 1, lng: 2 } });
    assert.ok(F.$("#ctx").classList.contains("hidden"));
    assert.deepEqual(F.server.log, []);
  });
  test("measuring shows distance and bearing and ends with Esc", async () => {
    await F.menu(39, 32); await F.click('#ctx [data-a="measure"]');
    F.L.theMap.fire("mousemove", { latlng: { lat: 39.01, lng: 32 } });
    const tip = F.L.layers.filter((l) => l.type === "tooltip").at(-1);
    assert.match(tip.content, /^1\.11 km · 0°$/);
    F.L.theMap.fire("mousemove", { latlng: { lat: 39, lng: 32.001 } });
    assert.match(tip.content, /^86\.\d m · 90°$/);
    F.L.theMap.fire("click", { latlng: { lat: 38.99, lng: 32 } });                                  // fixed
    F.L.theMap.fire("mousemove", { latlng: { lat: 10, lng: 32 } });
    assert.match(tip.content, /^1\.11 km · 180°$/);
    F.fire(F.document, "keydown", { key: "Escape" });
    assert.equal(tip.parent, null);
  });
});

describe("units: feet and knots on screen, SI to the vehicle", () => {
  const near = (a, b) => assert.ok(Math.abs(a - b) < 0.01, `${a} != ${b}`);
  before(async () => { F = await openFly({ storage: { "gcs-units": { alt: "ft", dist: "ft", speed: "kn", vs: "fpm" } } }); F.base = { ...F.server.routes }; });
  beforeEach(() => reset(state({ mode: "GUIDED" }, { alt: 0 })));
  test("defaults are converted, not reinterpreted", () => {
    assert.equal(F.$("#to-alt").value, "32.81");
    assert.equal(F.$("#btn-takeoff").previousElementSibling.querySelector("[data-ul]").textContent, "ft");
  });
  test("take off, altitude, speed, fly here", async () => {
    await F.click("#btn-takeoff");
    F.$("#chg-alt").value = "100"; await F.click("#btn-chg-alt");
    F.$("#chg-spd").value = "10"; await F.click("#btn-chg-spd");
    F.dialogs.prompt = "328.084"; await F.menu(1, 2); await F.click('#ctx [data-a="gotoalt"]');
    const [a, b, c, d] = F.server.sent().map((x) => x.body);
    near(a.alt, 10); near(b.alt, 30.48); near(c.speed, 5.1444); near(d.alt, 100);
    assert.match(F.dialogs.prompts[0][0], /ft/);
  });
});

test("on the plan screen the map menu edits the plan and offers no flight command", async () => {
  F = await openFly();
  await F.click('[data-view="plan"]'); F.server.clear();
  await F.menu(39.9, 32.8);
  assert.ok(!F.$("#ctx").classList.contains("hidden"));
  for (const a of ["goto", "gotoalt"]) assert.equal(F.$(`#ctx [data-a="${a}"]`), null, a);
  assert.match(F.text("#ctx .h"), /^39\.9000000, 32\.8000000$/);
  const entries = F.$$("#ctx [data-a]").map((x) => x.dataset.a);
  assert.ok(entries.length > 0);
  for (const a of entries) {                     // e.g. "roi" adds a mission item here: nothing goes to the vehicle
    await F.menu(39.9, 32.8);
    const el = F.$(`#ctx [data-a="${a}"]`);
    if (el) await F.click(el);
  }
  assert.deepEqual(F.server.log, []);
});

test("the third click removes a measurement, the signing badge opens the security settings", async () => {
  F = await openFly({ routes: { "GET /api/settings": { values: { observers: false }, warnings: [] } } });
  await F.menu(39, 32); await F.click('#ctx [data-a="measure"]');
  const tip = F.L.layers.filter((l) => l.type === "tooltip").at(-1);
  for (const parent of [F.L.theMap, null]) { F.L.theMap.fire("click", { latlng: { lat: 39.1, lng: 32 } }); assert.equal(tip.parent, parent); }
  await F.click("#sig-pill");
  assert.equal(F.$("#settings").open, true);
  assert.equal(F.$(".set-tabs .on").dataset.tab, "security");
  assert.deepEqual(F.server.log, []);
});

test("the emergency phrase is the same in Turkish, the rest is translated", async () => {
  F = await openFly({ storage: { "gcs-lang": "tr" } });
  F.dialogs.prompt = "STOP MOTORS";
  await F.click("#btn-estop");
  assert.match(F.dialogs.prompts[0][0], /STOP MOTORS/);
  assert.doesNotMatch(F.dialogs.asked[0], /EMERGENCY STOP/);
  assert.deepEqual(F.server.log, [["POST", "/api/flight/emergency-stop", { confirm: "STOP MOTORS" }]]);
  assert.equal(F.server.sent()[0].headers["X-GCS-Lang"], "tr");
});

test("an observer gets no map menu and sees the operator's mission", async () => {
  F = await openFly({ observer: true, routes: { "GET /api/flight/mission": { items: [{ lat: 1, lon: 2 }, { lat: 0, lon: 0 }, { lat: 3, lon: 4 }] } } });
  await F.menu(1, 2);
  assert.ok(F.$("#ctx").classList.contains("hidden"));
  assert.ok(F.L.layers.some((l) => l.type === "polyline" && JSON.stringify(l.pos) === "[[1,2],[3,4]]"));
  assert.equal(F.server.gets("/api/operator").length, 0);
});
