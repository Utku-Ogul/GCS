// Flight screen: lost, stale and refused links are shown as such; polling that hangs, fails or overlaps.
import test, { describe, before, beforeEach } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import { WEB } from "./helpers.mjs";
import { openFly, state, advance, deferred, refuse, DOWN, HANG } from "./leaflet_fly.mjs";

let F;
const banner = () => { const b = F.$("#link-banner"); return { text: b.hidden ? "" : F.text("#link-banner"), cls: b.hidden ? "" : b.className.replace("link-banner ", "") }; };
const stale = () => F.document.body.classList.contains("stale");
const pill = (id = "#veh-pill") => [F.$(id).className, F.text(id)];
const flight = (r) => { F.server.routes["GET /api/flight"] = r; };

test("the last values of a lost link are marked", async () => {
  const lost = () => F.document.body.classList.contains("lost");
  F = await openFly({ st: { connected: false, link_age_s: 5 } }); assert.equal(lost(), true);
  F = await openFly({ st: { connected: false, link_age_s: null } }); assert.equal(lost(), false, "nothing was ever shown");
  F = await openFly(); assert.equal(lost(), false);
  await F.show(state({ connected: false, link_age_s: null })); assert.equal(lost(), true, "after Disconnect they are not the present either");
  await F.show(state()); assert.equal(lost(), false);
});

test("packets with a bad signature are reported while they come, not until the next connection", async () => {
  const sg = (n) => state({ signing: { active: true, vehicle_signed: true, key_stored: true, bad_signatures: n, rejected: 0 } });
  F = await openFly({ st: sg(0) });
  await F.show(sg(3)); assert.match(banner().text, /^3 packets with a bad signature/);
  await advance(25000); assert.match(banner().text, /^3 packets/); await advance(8000); assert.equal(banner().text, "");
  await F.show(sg(4)); assert.match(banner().text, /^4 packets/);
  await F.show({ ...sg(5), other_gcs: [250] }); assert.match(banner().text, /Another GCS/); assert.match(banner().text, /5 packets/);
});

test("a picture that stands still is grey and says so, although the vehicle is connected", async () => {
  const lost = () => F.document.body.classList.contains("lost");
  F = await openFly({ st: { armed: true, silent: {} } }); assert.equal(lost(), false);
  await F.show(state({ armed: true, silent: { attitude: 6 } })); assert.equal(lost(), true);
  assert.deepEqual(pill(), ["pill armed", "ARM · LOITER · ArduCopter 4.6.3"], "commands still go through");
  await F.show(state({ armed: true, silent: { gps: 6 } })); assert.equal(lost(), false, "the picture itself is live");
  await F.show(state({ armed: true, silent: {} })); assert.equal(lost(), false);
});

describe("banner", () => {
  before(async () => { F = await openFly(); });
  const fs = { enabled: true, watches_us: true, watched_sysid: 255, our_sysid: 255 };
  const sg = { active: true, vehicle_signed: true, key_stored: true, bad_signatures: 0, rejected: 0 };
  for (const [name, st, want, cls = "warn"] of [
    ["healthy", {}, ""],
    ["healthy with everything reported", { gcs_failsafe: fs, signing: sg, link: { flooding: false }, recording: { error: null } }, ""],
    ["never connected", { connected: false, link_age_s: null }, ""],
    ["vehicle link lost", { connected: false, link_age_s: 7.4 }, /^VEHICLE LINK LOST — last data 7 s ago$/, "crit"],
    ["vehicle link lost just now", { connected: false, link_age_s: 0 }, /^VEHICLE LINK LOST — last data 0 s ago$/, "crit"],
    ["lost link before all other warnings", { connected: false, link_age_s: 9, other_gcs: [250], params_complete: false }, /^VEHICLE LINK LOST/, "crit"],
    ["the horizon stands still while heartbeats go on", { link_age_s: 0.3, silent: { attitude: 12.4, position: 11 } }, /^OLD DATA: attitude, position and altitude — .* 12 s$/, "crit"],
    ["lost because the key does not fit", { connected: false, link_age_s: 9, signing: { ...sg, mismatch: "unsigned" } }, /^VEHICLE LINK LOST.*not signed with the key stored here.*Settings > Security/, "crit"],
    ["old data before the warnings that can wait", { silent: { gps: 6 }, other_gcs: [250], params_complete: false }, /^OLD DATA: GPS —/, "crit"],
    ["GPS and EKF never came", { silent: { gps: null, ekf: null } }, /^Not received from the vehicle so far: GPS, EKF\./],
    ["something that never came does not hide the next warning", { silent: { gps: null }, params_complete: false, params_loading: false }, /so far: GPS\..*list is incomplete/],
    ["what is old counts before what never came", { silent: { gps: null, speed: 7 } }, /^OLD DATA: speed —/, "crit"],
    ["lost link before old data", { connected: false, link_age_s: 9, silent: { attitude: 9 } }, /^VEHICLE LINK LOST/, "crit"],
    ["a name this page does not know", { silent: { weather: 9 } }, ""],
    ["vehicle signs, no key here", { signing: { ...sg, active: false, key_stored: false } }, /no key.*rejected/, "crit"],
    ["key here, vehicle does not sign", { signing: { ...sg, vehicle_signed: false } }, /unsigned packets/],
    ["bad signatures", { signing: { ...sg, bad_signatures: 3 } }, /^3 packets with a bad signature/],
    ["flood", { link: { flooding: true } }, /Packet flood/],
    ["recording failed", { recording: { error: "<i>disk full</i>" } }, /recording stopped: <i>disk full<\/i>/],
    ["another ground station", { other_gcs: [250, 252] }, /Another GCS.*250, 252/],
    ["a second copy of this program", { other_gcs: [254] }, /Another GCS.*254.*second copy of this program/],
    ["two vehicles on one link", { system_id: 1, other_vehicles: [2, 5] }, /controls the vehicle with ID 1, not 2, 5/],
    ["parameters loading", { params_complete: false, params_loading: true }, /Loading parameters/],
    ["parameters incomplete for good", { params_complete: false, params_loading: false }, /list is incomplete/],
    ["another ground station does not hide a failsafe that is off", { other_gcs: [250], gcs_failsafe: { ...fs, enabled: false } }, /Another GCS.*failsafe is OFF/],
    ["parameter state unknown", { params_complete: null }, ""],
    ["GCS failsafe off", { gcs_failsafe: { ...fs, enabled: false } }, /failsafe is OFF/],
    ["GCS failsafe watches somebody else", { gcs_failsafe: { ...fs, watches_us: false, watched_sysid: 200 } }, /ID 200, this GCS is 255/],
    ["GCS failsafe watches a range without us", { gcs_failsafe: { ...fs, watches_us: false, watched_sysid: 200, watched_last: 210 } }, /ID 200–210, this GCS is 255/],
  ]) {
    test(name, async () => {
      await F.show(state(st));
      if (want === "") assert.deepEqual(banner(), { text: "", cls: "" });
      else { assert.match(banner().text, want); assert.equal(banner().cls, cls); }
      assert.equal(F.$("#link-banner i"), null);
      assert.equal(stale(), false);
    });
  }
  test("a lost link is never shown as connected", async () => {
    await F.show(state({ armed: true }));
    assert.deepEqual(pill(), ["pill armed", "ARM · LOITER · ArduCopter 4.6.3"]);
    await F.show(state({ armed: true, connected: false, link_age_s: 5 }));
    assert.deepEqual(pill(), ["pill off", "Not connected"]);
    const texts = F.hud().texts.map((t) => t.text);
    assert.ok(texts.includes("NO CONNECTION"));
    assert.ok(!texts.includes("ARMED") && !texts.includes("DISARMED"));
    assert.equal(F.$("#sig-pill").hidden, true);
  });
  test("recovery removes the warning with the next answer", async () => {
    await F.show(state());
    assert.equal(banner().text, "");
    assert.equal(pill()[0], "pill on");
  });
});

describe("server unreachable", () => {
  beforeEach(async () => { F = await openFly({ st: state({ armed: true, mode: "AUTO" }) }); });
  for (const [name, route] of [["connection refused", DOWN], ["server hangs", HANG], ["error 500", () => refuse(500, "boom")]]) {
    test(`${name}: banner and grey screen, commands blocked, back at once`, async () => {
      assert.equal(stale(), false);
      flight(route);
      await advance(1300);
      assert.equal(stale(), false, "short hiccups are not an alarm");
      await advance(1900);
      assert.equal(stale(), true);
      assert.match(banner().text, /^GCS SERVER UNREACHABLE — the data is \d s old\. Commands are disabled\.$/);
      assert.equal(banner().cls, "crit");
      flight(() => F.st);
      await advance(1200);
      assert.equal(stale(), false);
      assert.equal(banner().text, "");
    });
  }
  test("the age in the banner grows", async () => {
    flight(DOWN);
    await advance(3000); assert.match(banner().text, /is 3 s old/);
    await advance(9000); assert.match(banner().text, /is 12 s old/);
  });
  test("a command given on the frozen screen tells the server how old the view is", async () => {
    flight(DOWN);
    await advance(4000);
    await F.click('button[data-mode="GUIDED"]');
    const h = F.server.sent("/api/flight/mode")[0].headers;
    assert.equal(h["X-GCS-Seen-Mode"], "AUTO");
    assert.ok(Number(h["X-GCS-Seen-Age-Ms"]) >= 3900, h["X-GCS-Seen-Age-Ms"]);
  });
  test("no answer ever: nothing is shown as live", async () => {
    F = await openFly({ routes: { "GET /api/flight": DOWN } });
    await F.poll();
    assert.match(banner().text, /SERVER UNREACHABLE/);
    assert.deepEqual(pill(), ["pill off", "Not connected"]);
    assert.ok([...F.$$("#quick .v")].every((v) => v.textContent.startsWith("—")), F.text("#quick"));
    assert.equal(F.$("#map-overlay").textContent, "");
    await F.click("#btn-arm");
    assert.equal(F.server.sent()[0].headers["X-GCS-Seen-Age-Ms"], undefined, "no view: the server refuses a command without an age");
  });
});

describe("stylesheet of the stale state", () => {
  const css = readFileSync(path.join(WEB, "fly.css"), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
  const rules = [...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)].flatMap(([, s, body]) => s.split(",").map((x) => [x.trim(), body])).filter(([s]) => s.startsWith("body.stale"));
  before(async () => { F = await openFly(); F.document.body.classList.add("stale"); });
  const hit = (sel, prop) => { for (let el = F.$(sel); el; el = el.parentElement) if (rules.some(([s, b]) => b.includes(prop) && el.matches(s))) return true; return false; };
  test("buttons are blocked, except connecting, the emergency stop and the alarm sound", () => {
    const blocked = (b) => rules.some(([s, body]) => /pointer-events:\s*none/.test(body) && b.matches(s));
    for (const b of F.$$("button")) assert.equal(blocked(b), !["btn-connect", "btn-estop", "btn-sound"].includes(b.id) && !b.closest("dialog, .wtools"), b.outerHTML.slice(0, 80));
  });
  test("the map is greyed", () => assert.ok(hit("#map", "grayscale")));
  test("HUD and gauges are greyed too", () => {
    for (const s of ["#hud", "#quick"]) assert.ok(hit(s, "grayscale"), s);
    assert.ok(!hit("#btn-estop", "grayscale"), "the emergency stop keeps its red");
  });
});

describe("polling", () => {
  beforeEach(async () => { F = await openFly(); });
  test("the parameters are read when they are complete, whatever tab is open; an observer does not ask for them", async () => {
    await F.show(state({ params_complete: false })); F.server.clear();
    await F.show(state()); await advance(600);
    assert.equal(F.server.gets("/api/vehicle/params").length, 1);
    F = await openFly({ observer: true }); await F.show(state({ params_complete: false }));
    assert.equal(F.server.gets("/api/vehicle/params").length, 0);
  });
  test("a slow answer is waited for, requests never overlap", async () => {
    const d = deferred();
    flight(() => d.promise);
    await advance(900);
    assert.equal(F.server.gets("/api/flight").length, 1);
    flight(() => F.st);
    d.resolve(state({ mode: "RTL" }));
    await advance(100);
    assert.match(pill()[1], /RTL|LOITER/);
    await advance(450);
    assert.ok(F.server.gets("/api/flight").length >= 3, "goes on after the slow answer");
    assert.match(pill()[1], /LOITER/);
  });
  test("an answer after the timeout is ignored", async () => {
    let late;
    flight((_, c) => new Promise((res) => { late ??= res; }));                       // the fake network does not end by itself...
    F.server.routes["GET /api/flight"] = HANG;                                         // ...the timeout of 1 s does
    await advance(1100);
    flight(() => F.st);
    await advance(300);
    assert.equal(stale(), false);
    assert.match(pill()[1], /LOITER/);
  });
  test("the page asks at once when it comes back from the background", async () => {
    F.fire(F.document, "visibilitychange");
    await advance(1);
    assert.equal(F.server.gets("/api/flight").length, 1);
  });
  test("all values are read every third round, on the radio screen every round", async () => {
    await advance(900);
    assert.equal(F.server.gets("/api/flight/status").length, 2);
    await F.click('[data-view="rc"]'); F.server.clear();
    await advance(900);
    assert.equal(F.server.gets("/api/flight/status").length, 6);
  });
  test("a hanging status request does not stop the flight data", async () => {
    F.server.routes["GET /api/flight/status"] = HANG;
    await advance(600); F.server.clear();
    F.st = state({ mode: "LAND" });
    await advance(600);
    assert.equal(F.server.gets("/api/flight/status").length, 0, "one at a time");
    assert.ok(F.server.gets("/api/flight").length >= 4);
    assert.match(pill()[1], /LAND/);
  });
});

for (const status of [423, 401]) {
  test(`refused by the server (${status}): the old vehicle data disappears, it is not called unreachable`, async () => {
    F = await openFly({ st: state({ armed: true }) });
    flight(() => refuse(status, "Someone else is in control"));
    await advance(3000);
    assert.deepEqual(banner(), { text: "", cls: "" });
    assert.equal(stale(), false);
    assert.deepEqual(pill(), ["pill off", "Not connected"]);
    assert.ok(F.$$("#quick .v").every((v) => v.textContent.startsWith("—")));
    assert.equal(F.server.gets("/api/flight/status").length, 0);
    await F.click("#btn-arm");
    assert.equal(F.server.sent()[0].headers["X-GCS-Seen-Mode"], undefined);
    flight(() => F.st); await F.poll();
    assert.equal(pill()[0], "pill armed");
  });
}

describe("signing badge", () => {
  before(async () => { F = await openFly(); });
  for (const [active, vehicle_signed, key_stored, cls, text] of [[true, true, true, "on", "Signed"], [false, true, false, "armed", "No key"],
    [true, false, true, "busy", "Vehicle unsigned"], [false, false, false, "off", "Unsigned"], [false, true, true, "off", "Unsigned"]]) {
    test(`active=${active} vehicle=${vehicle_signed} key=${key_stored}: ${text}`, async () => {
      await F.show(state({ signing: { active, vehicle_signed, key_stored, bad_signatures: 4, rejected: 9 } }));
      assert.equal(F.$("#sig-pill").hidden, false);
      assert.equal(F.$("#sig-pill").className, `pill ${cls}`);
      assert.ok(F.text("#sig-pill").endsWith(text));
      assert.match(F.$("#sig-pill").title, /rejected: 9 · bad signatures: 4/);
    });
  }
});

describe("recording and simulation are not mistaken for a real flight", () => {
  const replay = { file: "a.tlog", time: 1e9, duration: 100, position: 5, playing: true, speed: 1 };
  before(async () => { F = await openFly({ st: state({ replay }) }); });
  test("replay: marked on the page, vehicle modes gone, a connection can be made", async () => {
    await F.show(state({ replay, armed: true, link_age_s: 0 }));
    assert.ok(F.document.body.classList.contains("replay"));
    assert.equal(F.$("#replay-bar").hidden, false);
    assert.equal(F.text(".rp-mark"), "REPLAY");
    assert.equal(F.$$("#mode-select option").length, 0);
    assert.equal(F.text("#btn-connect"), "Connect");
    assert.equal(F.$("#conn-type").disabled, false);
    assert.equal(banner().text, "");
  });
  test("connecting during a replay connects, it does not disconnect", async () => {
    F.server.clear();
    await F.click("#btn-connect");
    assert.deepEqual(F.server.log.map((x) => x[1]), ["/api/vehicle/connect"]);
  });
  test("the marks go away with the live vehicle", async () => {
    await F.show(state());
    assert.ok(!F.document.body.classList.contains("replay"));
    assert.equal(F.$("#replay-bar").hidden, true);
    assert.equal(F.text("#btn-connect"), "Disconnect");
    assert.ok(F.$$("#mode-select option").length > 5);
  });
  test("simulated vehicle: permanent banner", async () => {
    await F.show(state({ simulated: true }));
    assert.equal(F.$(".sim-banner").hidden, false);
    assert.match(F.text(".sim-banner"), /no real vehicle/);
    await F.show(state());
    assert.equal(F.$(".sim-banner").hidden, true);
  });
});

describe("closing the tab", () => {
  const closing = () => F.fire(F.window, "beforeunload").defaultPrevented;
  before(async () => { F = await openFly(); });
  for (const [name, st, want] of [["armed", { armed: true }, true], ["disarmed", {}, false], ["armed in a recording", { armed: true, replay: { file: "a", time: 1, duration: 1, position: 0, playing: false, speed: 1 } }, false]]) {
    test(`${name}: ${want ? "asks" : "does not ask"}`, async () => { await F.show(state(st)); assert.equal(closing(), want); });
  }
  test("an observer can close the tab during the flight", async () => {
    F = await openFly({ observer: true, st: state({ armed: true }) });
    assert.equal(closing(), false);
  });
});

test("the operator is told once when somebody waits for control", async () => {
  F = await openFly();
  const o = { you: "operator", waiting: [], lock: true, free: false };
  F.server.routes["GET /api/operator"] = () => ({ ...o });
  await advance(2000);
  o.waiting = [{ id: "1", name: "<b>Ali</b>" }];
  await advance(2000);
  assert.equal(F.toast().text, "<b>Ali</b> is waiting for control (Settings > Security)");
  await advance(5000);
  assert.ok(F.$("#toast").classList.contains("hidden"), "not repeated");
});
