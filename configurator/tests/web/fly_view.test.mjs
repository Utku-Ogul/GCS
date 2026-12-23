// Flight screen: horizon, gauges, messages, map, connection box, tabs and layouts.
import test, { describe, before, beforeEach } from "node:test";
import assert from "node:assert/strict";
import { openFly, state, advance, clock, refuse, flush, TELEMETRY, MODES } from "./leaflet_fly.mjs";

let F;
const RED = "#ff6b6b", WHITE = "#fff", AMBER = "#f2b84b", GREEN = "#3ecf8e";
const hud = async (over, tel) => {
  await F.show(state(over, tel));
  clock.now = Math.floor(clock.now / 1200) * 1200 + 1200;          // the warnings blink: visible half of the period
  return F.hud();
};
const has = (c, t) => c.texts.find((x) => (t instanceof RegExp ? t.test(x.text) : x.text === t));

describe("HUD", () => {
  before(async () => { F = await openFly(); });
  for (const [over, text, color] of [[{ armed: true }, "ARMED", RED], [{ armed: false }, "DISARMED", GREEN], [{ connected: false }, "NO CONNECTION", RED], [{ mode: "RTL" }, "RTL", WHITE], [{ mode: null }, "—", WHITE]]) {
    test(`${JSON.stringify(over)} shows ${text}`, async () => assert.equal(has(await hud(over), text)?.color, color));
  }
  for (const [b, warn, color] of [[100, false, WHITE], [25, false, WHITE], [24, false, RED], [20, false, RED], [19, true, RED], [0, true, RED], [null, false, WHITE]]) {
    test(`battery ${b}%: warning ${warn}`, async () => {
      const c = await hud({}, { battery: b });
      assert.equal(!!has(c, /LOW BATTERY/), warn);
      const t = has(c, /15\.80 V/);
      assert.equal(t.color, color);
      assert.ok(t.text.endsWith(b === null ? "—%" : `${b}%`));
    });
  }
  for (const [att, pos, batt, age] of [[100, 100, 90, 0], [100, 95, 89.9, 10], [95, 101, 89, 12], [null, 100, 80, 20], [100, 100, null, 0], [null, null, 50, 0], [100, 100, 130, 0]]) {
    test(`battery values of ${batt}, attitude ${att}, position ${pos}: ${age ? `${age} s old` : "current"}`, async () => {
      const t = { att_time: att, pos_time: pos, batt_time: batt }, c = await hud({}, t), b = has(c, /15\.80 V/);
      assert.equal(/ · (\d+) s old/.exec(b.text)?.[1], age ? String(age) : undefined); assert.equal(b.color, age ? AMBER : WHITE);
      const low = await hud({}, { ...t, battery: 10 });
      assert.equal(has(low, /15\.80 V/).color, RED); assert.ok(has(low, /LOW BATTERY/), "an old value still warns");
      const q = F.$$("#quick .q").filter((x) => / s old/.test(x.textContent)).map((x) => [x.querySelector(".l").textContent.split(" · ")[0], x.className]);
      assert.deepEqual(q, age ? [["Voltage", "q warn"], ["Current", "q warn"], ["Battery", "q err"]] : []);
    });
  }
  test("no battery monitor: dash, not 0 V", async () => {
    const c = await hud({}, { voltage: null, current: null, battery: null });
    assert.ok(has(c, "Battery —"));
    assert.ok(!has(c, /\d V/));
    assert.ok(has(await hud({}, { current: null }), /15\.80 V {2}— A/));
  });
  for (const [fix, name, warn, color] of [[0, "None", true, AMBER], [1, "None", true, AMBER], [2, "2D", true, AMBER], [3, "3D", false, WHITE], [4, "DGPS", false, WHITE], [5, "RTK Float", false, WHITE], [6, "RTK Fixed", false, WHITE], [9, "?", false, WHITE]]) {
    test(`GPS fix type ${fix} = ${name}`, async () => {
      const c = await hud({}, { fix, sats: null, hdop: null });
      assert.equal(!!has(c, /NO GPS/), warn);
      assert.equal(has(c, `GPS ${name}  — sats  HDOP —`)?.color, color);
    });
  }
  for (const [ok, warn] of [[false, true], [true, false], [null, false], [undefined, false]]) {
    test(`EKF ${ok}: warning ${warn}`, async () => assert.equal(!!has(await hud({}, { ekf_ok: ok }), /EKF ERROR/), warn));
  }
  for (const [age, warn] of [[2, false], [2.1, true]]) {
    test(`last packet ${age} s ago: delayed ${warn}`, async () => assert.equal(!!has(await hud({ link_age_s: age }), /TELEMETRY DELAYED/), warn));
  }
  for (const [silent, warn] of [[{}, false], [{ gps: null }, false], [{ attitude: 6 }, true], [{ battery: 7 }, true]]) {
    test(`silent ${JSON.stringify(silent)}: old data ${warn}`, async () => assert.equal(!!has(await hud({ silent }), /OLD DATA/), warn));
  }
  test("a narrow, low HUD: the warning is not over the battery and the GPS", async () => {
    const c = F.$("#hud"), size = (w, h) => { for (const [k, v] of [["clientWidth", w], ["clientHeight", h]]) Object.defineProperty(c, k, { configurable: true, value: v }); };
    try {
      for (const [w, h] of [[260, 200], [260, 270], [280, 400], [600, 170]]) {
        size(w, h); const d = await hud({}, { battery: 10 }), y = (re) => has(d, re).y;
        const rows = [y(/15\.80 V/), y(/^GPS /)];
        for (const row of rows) assert.ok(Math.abs(y(/LOW BATTERY/) - row) > 18, `${w}x${h}: ${y(/LOW BATTERY/)} ${rows}`);
      }
    } finally { delete c.clientWidth; delete c.clientHeight; }
  });
  test("all warnings together, blinking, and none of them without a vehicle", async () => {
    const bad = { ekf_ok: false, fix: 0, battery: 3 };
    const c = await hud({ link_age_s: 3 }, bad);
    assert.ok(has(c, "EKF ERROR · NO GPS · LOW BATTERY · TELEMETRY DELAYED"));
    clock.now += 600;
    assert.ok(!has(F.hud(), /EKF ERROR/));
    clock.now += 600;
    assert.ok(has(F.hud(), /EKF ERROR/));
    assert.ok(!has(await hud({ connected: false }, bad), /EKF ERROR/));
  });
  for (const [h, text] of [[0, "000"], [7.4, "007"], [90, "090"], [359, "359"]]) {
    test(`heading ${h} reads ${text}`, async () => assert.ok(has(await hud({}, { heading: h, yaw: 200 }), text)));
  }
  test("heading falls back to the yaw angle", async () => assert.ok(has(await hud({}, { heading: null, yaw: 123 }), "123")));
  test("no heading at all is a dash", async () =>
{
    const c = await hud({ mode: "AUTO" }, { heading: null, yaw: null });
    assert.ok(!has(c, "000") && has(c, "—")); assert.ok(!c.moves.some((m) => m[2] === GREEN && m[1] === 26), "no direction to the target either");
  });
  test("no attitude: the horizon is not drawn level", async () => {
    const level = await hud({}, { roll: 0, pitch: 0 }), a = JSON.stringify([level.rects, level.texts]);
    const none = await hud({}, { roll: null, pitch: null });
    assert.ok(JSON.stringify([none.rects, none.texts]) !== a, "same picture as level flight");
    assert.ok(has(none, "NO ATTITUDE DATA")); assert.deepEqual(none.rotations, []);
    assert.ok(!has(await hud({}, { roll: 0, pitch: 0 }), "NO ATTITUDE DATA")); assert.ok(!has(await hud({ connected: false }, { roll: null, pitch: null }), "NO ATTITUDE DATA"));
  });
  test("the horizon turns against the roll angle", async () => {
    const c = await hud({}, { roll: 30 });
    assert.ok(Math.abs(c.rotations[0] + Math.PI / 6) < 1e-9, "right wing down: the horizon turns left");
  });
  for (const [h, letters] of [[0, "N"], [90, "E"], [180, "S"], [270, "W"]]) {
    test(`compass letter at ${h}° in English`, async () => {
      const c = await hud({}, { heading: h });
      assert.ok(c.texts.some((t) => t.y === 9 && t.text === letters && Math.abs(t.x - 500) < 1));
    });
  }
  for (const [hdg, target, dx] of [[90, 100, 10], [100, 90, -10], [355, 5, 10], [5, 355, -10], [0, 180, -180]]) {
    test(`target bearing ${target}° at heading ${hdg}° lies ${dx}° beside the centre`, async () => {
      const c = await hud({ mode: "AUTO" }, { heading: hdg, target_bearing: target });
      const p = c.moves.find((m) => m[2] === GREEN && m[1] === 26);
      assert.ok(Math.abs(p[0] - (500 + dx * 1000 / 90)) < 1e-6, String(p));
    });
  }
  test("target mark and waypoint distance only in AUTO", async () => {
    let c = await hud({ mode: "LOITER" });
    assert.ok(!has(c, /^WP/) && !c.moves.some((m) => m[2] === GREEN));
    c = await hud({ mode: "AUTO" });
    assert.ok(has(c, "WP2 55 m"));
  });
  test("speed, altitude and climb rate; dashes when missing", async () => {
    let c = await hud();
    for (const t of ["5.0", "12.3", "↕ 1.2 m/s"]) assert.ok(has(c, t), t);
    c = await hud({}, { groundspeed: null, alt: undefined, climb: null });
    assert.equal(c.texts.filter((t) => t.text === "—").length, 2);
    assert.ok(has(c, "↕ — m/s"));
  });
});

describe("quick gauges", () => {
  before(async () => { F = await openFly({ storage: { "gcs-quick": ["alt", "groundspeed", "climb", "battery", "sats", "hdop", "voltage", "home_dist", "yaw", "X.<b>y</b>"] } }); });
  const cell = (i) => { const q = F.$(`#quick .q[data-i="${i}"]`); return [q.querySelector(".v").textContent, q.className.replace("q ", "").trim()]; };
  for (const [b, cls] of [[100, "ok"], [35, "ok"], [34, "warn"], [20, "warn"], [19, "err"], [0, "err"]]) {
    test(`battery ${b}% is ${cls}`, async () => { await F.show(state({}, { battery: b })); assert.deepEqual(cell(3), [`${b}%`, cls]); });
  }
  for (const [fix, cls] of [[0, "warn"], [2, "warn"], [3, "ok"], [6, "ok"], [null, "warn"]]) {
    test(`satellites with fix ${fix} are ${cls}`, async () => { await F.show(state({}, { fix })); assert.equal(cell(4)[1], cls); });
  }
  for (const [hdop, cls] of [[0.8, ""], [2, ""], [2.01, "warn"], [99, "warn"]]) {
    test(`HDOP ${hdop}`, async () => { await F.show(state({}, { hdop })); assert.deepEqual(cell(5), [hdop.toFixed(2), cls]); });
  }
  test("missing values are dashes, zero stays zero", async () => {
    await F.show(state({}, Object.fromEntries(Object.keys(TELEMETRY).map((k) => [k, null]))));
    for (let i = 0; i < 10; i++) assert.match(cell(i)[0], /^—/, `field ${i}`);
    assert.equal(cell(3)[1], "", "no colour without a battery value");
    await F.show(state({}, { alt: 0, battery: 0, groundspeed: 0 }));
    assert.deepEqual([cell(0)[0], cell(1)[0], cell(3)[0]], ["0.0m", "0.0m/s", "0%"]);
  });
  test("negative altitude keeps its sign", async () => { await F.show(state({}, { alt: -2.5 })); assert.equal(cell(0)[0], "-2.5m"); });
  test("names are text, not HTML", () => { assert.equal(F.$("#quick b"), null); assert.match(F.text("#quick"), /X\.<b>y<\/b>/); });
  test("changing, refusing and removing a field", async () => {
    const dbl = async (i) => { F.fire(F.$(`#quick .q[data-i="${i}"]`), "dblclick"); await advance(0); };
    F.dialogs.prompt = "throttle"; await dbl(0);
    assert.equal(cell(0)[0], "45%");
    F.dialogs.prompt = "nonsense"; await dbl(0);
    assert.deepEqual([F.toast().cls, cell(0)[0]], ["toast err", "45%"]);
    F.dialogs.prompt = null; await dbl(0);
    assert.equal(cell(0)[0], "45%");
    F.dialogs.prompt = " "; await dbl(0);
    assert.equal(cell(0)[0], "5.0m/s");
    assert.equal(JSON.parse(F.window.localStorage.getItem("gcs-quick")).length, 9);
  });
});

describe("vehicle texts and status", () => {
  before(async () => { F = await openFly({ storage: { "gcs-fly-layout-v1": { msgs: { x: 0, y: 0, w: 0.5, h: 0.5 } } } }); });
  test("messages: newest first, severity as class, never HTML", async () => {
    await F.show(state({ messages: [{ t: 1e9, sev: "INFO", text: "first" }, { t: 1e9 + 1, sev: "CRIT", text: '<img src=x onerror="alert(1)">' }] }));
    const rows = F.$$("#msgs > div");
    assert.deepEqual(rows.map((r) => r.className), ["CRIT", "INFO"]);
    assert.ok(rows[0].textContent.endsWith('<img src=x onerror="alert(1)">'));
    assert.equal(F.$("#msgs img"), null);
  });
  test("mode names and firmware are never HTML", async () => {
    await F.show(state({ mode: "<b>M</b>", modes: ["<b>M</b>", "RTL"], firmware: "<i>4</i>" }));
    assert.equal(F.$("#mode-select b, #veh-pill i, #veh-pill b"), null);
    assert.equal(F.$("#mode-select").value, "<b>M</b>");
  });
  test("mode buttons follow the modes of the vehicle", async () => {
    const shown = () => F.$$("button[data-mode]").filter((b) => !b.hidden).map((b) => b.dataset.mode).sort();
    await F.show(state());
    assert.deepEqual(shown(), MODES.filter((m) => m !== "STABILIZE").sort());
    await F.show(state({ modes: ["QRTL", "AUTO", "RTL"] }));
    assert.deepEqual(shown(), ["AUTO", "QRTL", "RTL"]);
    assert.deepEqual(F.$$("#mode-select option").map((o) => o.value), ["QRTL", "AUTO", "RTL"]);
  });
  test("the mode list follows the vehicle while it is not in use", async () => {
    await F.show(state({ mode: "RTL" })); assert.equal(F.$("#mode-select").value, "RTL");
    await F.show(state({ mode: "LAND" })); assert.equal(F.$("#mode-select").value, "LAND");
  });
  test("the connection cannot be edited while connected", async () => {
    for (const on of [true, false]) {
      await F.show(state({ connected: on }));
      for (const id of ["type", "port", "refresh", "baud", "host", "url"]) assert.equal(F.$(`#conn-${id}`).disabled, on, id);
      assert.equal(F.text("#btn-connect"), on ? "Disconnect" : "Connect");
    }
  });
});

describe("map", () => {
  beforeEach(async () => { F = await openFly({ st: state({}, { lat: null, lon: null }) }); });
  const marks = () => [...F.L.theMap.children].filter((l) => l.type === "marker");
  const veh = () => marks().find((m) => m.icon.className === "veh-icon");
  const home = () => marks().find((m) => m.icon.html.includes("home-icon"));
  test("no position: no vehicle on the map, no coordinates", () => { assert.equal(veh(), undefined); assert.equal(F.$("#map-overlay").innerHTML, ""); });
  test("0,0 is not a position", async () => { await F.show(state({}, { lat: 0, lon: 0 })); assert.equal(veh(), undefined); });
  test("on the equator or the zero meridian it is a position", async () => { await F.show(state({}, { lat: 0, lon: 32 })); assert.deepEqual(veh().pos, [0, 32]); });
  test("position, heading, overlay", async () => {
    await F.show(state({}, { yaw: 123.4 }));
    assert.deepEqual(veh().pos, [TELEMETRY.lat, TELEMETRY.lon]);
    assert.match(veh().icon.html, /rotate\(123deg\)/);
    assert.match(F.text("#map-overlay"), /39\.9250000, 32\.8360000.*Home 120 m.*12\.3 m · 5\.0 m\/s/);
    assert.deepEqual(F.L.theMap.view, [TELEMETRY.lat, TELEMETRY.lon]);
  });
  test("home appears and is dropped with another vehicle", async () => {
    assert.deepEqual(home().pos, [39.924, 32.835]);
    await F.show(state({ home: null }));
    assert.equal(home(), undefined);
  });
  test("the trail grows only when the vehicle moves, and can be cleared", async () => {
    const trail = () => F.L.layers.find((l) => l.opts?.color === "#c792ff").pos;
    await F.show(state()); await F.poll();
    assert.equal(trail().length, 1);
    await F.show(state({}, { lat: 39.926 }));
    assert.equal(trail().length, 2);
    await F.click("#btn-clear-trail");
    assert.equal(trail().length, 0);
  });
  test("following stops when the map is dragged and starts again on request", async () => {
    F.L.theMap.inside = false;
    await F.show(state());
    assert.ok(F.L.theMap.pans.length > 0);
    F.L.theMap.fire("dragstart"); F.L.theMap.pans.length = 0;
    await F.poll();
    assert.equal(F.L.theMap.pans.length, 0);
    await F.click("#follow");
    assert.ok(F.L.theMap.pans.length > 0);
  });
});

describe("connection box", () => {
  const off = state({ connected: false, link_age_s: null });
  const open = (o) => openFly({ st: off, ...o }).then((f) => (F = f));
  const connect = async () => { F.server.clear(); await F.click("#btn-connect"); return F.server.sent("/api/vehicle/connect").map((c) => c.body); };
  for (const [type, host, want] of [["udpin", "0.0.0.0:14550", "udpin:0.0.0.0:14550"], ["udpout", "10.0.0.2:14550", "udpout:10.0.0.2:14550"], ["tcp", "sim-host.local:5760", "tcp:sim-host.local:5760"]]) {
    test(`${type} ${host}`, async () => {
      await open();
      await F.set("#conn-type", type); F.$("#conn-host").value = ` ${host} `;
      assert.deepEqual(await connect(), [{ url: want, baud: 115200 }]);
      assert.equal(F.toast().text, "Connected");
      const saved = JSON.parse(F.window.localStorage.getItem("gcs-conn"));
      assert.deepEqual([saved.type, saved.host[type]], [type, host]);
    });
  }
  test("invalid addresses are refused before anything is sent", async () => {
    await open();
    for (const h of ["", "127.0.0.1", ":14550", "a b:1", "host:", "host:123456", "host:14550/x", "udp:1.2.3.4:1", "h;ls:1"]) {
      F.$("#conn-host").value = h;
      assert.deepEqual(await connect(), [], h);
      assert.equal(F.toast().cls, "toast err");
    }
    assert.equal(F.window.localStorage.getItem("gcs-conn"), null);
    assert.equal(F.$("#btn-connect").disabled, false);
  });
  test("serial port: list, suggested speed, target", async () => {
    await open({ routes: { "GET /api/vehicle/ports": [{ device: "/dev/ttyACM0", hint: "autopilot", description: "<b>Pixhawk</b>" }, { device: "/dev/ttyUSB0", hint: "telemetry", description: "SiK" }] } });
    await F.set("#conn-type", "serial");
    assert.equal(F.$("#conn-port b"), null);
    assert.ok(F.$("#conn-host").classList.contains("hidden") && !F.$("#conn-port").classList.contains("hidden"));
    await F.set("#conn-port", "/dev/ttyUSB0"); assert.equal(F.$("#conn-baud").value, "57600");
    await F.set("#conn-port", "/dev/ttyACM0"); assert.equal(F.$("#conn-baud").value, "115200");
    assert.deepEqual(await connect(), [{ url: "/dev/ttyACM0", baud: 115200 }]);
  });
  test("no serial port: nothing sent", async () => {
    await open();
    await F.set("#conn-type", "serial");
    assert.equal(F.text("#conn-port"), "No port found");
    assert.deepEqual(await connect(), []);
    assert.match(F.toast().text, /Select a serial port/);
  });
  test("custom address, and the older saved address", async () => {
    await open({ raw: { "gcs-conn-url": "tcp:1.2.3.4:5" } });
    assert.equal(F.$("#conn-type").value, "url");
    assert.deepEqual(await connect(), [{ url: "tcp:1.2.3.4:5", baud: 57600 }]);
  });
  test("the last connection comes back", async () => {
    await open({ storage: { "gcs-conn": { type: "tcp", baud: 921600, host: { tcp: "9.9.9.9:1" } } } });
    assert.deepEqual([F.$("#conn-type").value, F.$("#conn-host").value, F.$("#conn-baud").value], ["tcp", "9.9.9.9:1", "921600"]);
  });
  test("a failed connection is reported and not saved", async () => {
    await open({ routes: { "POST /api/vehicle/connect": () => refuse(409, "No heartbeat") } });
    await connect();
    assert.deepEqual(F.toast(), { text: "No heartbeat", cls: "toast err" });
    assert.equal(F.window.localStorage.getItem("gcs-conn"), null);
    assert.equal(F.$("#btn-connect").disabled, false);
  });
  test("disconnect sends exactly that", async () => {
    await open(); await F.show(state()); F.server.clear();
    await F.click("#btn-connect");
    assert.deepEqual(F.server.log, [["POST", "/api/vehicle/disconnect", undefined]]);
  });
  test("a refused disconnect is reported", async () => {
    await open({ routes: { "POST /api/vehicle/disconnect": () => refuse(409, "The vehicle is ARMED") } });
    await F.show(state());
    await F.$("#btn-connect").onclick().catch(() => {});
    assert.equal(F.toast().text, "The vehicle is ARMED");
  });
});

describe("damaged saved data does not stop the flight screen", () => {
  const KEYS = ["gcs-quick", "gcs-conn", "gcs-units", "gcs-profiles-v1", "gcs-fly-layout-v1", "gcs-plan", "gcs-geo", "gcs-graph", "gcs-cam", "gcs-param-favs", "gcs-name", "gcs-client"];
  for (const v of ["{broken", "null", "5", '"text"', "[]", "[1,null]", "{}", '{"a":1}']) {
    test(`every key = ${v}`, async () => {
      F = await openFly({ raw: Object.fromEntries(KEYS.map((k) => [k, v])) });
      assert.match(F.text("#veh-pill"), /LOITER/);
      F.hud(); await F.poll();
      await F.click('button[data-mode="RTL"]');
      assert.deepEqual(F.server.log, [["POST", "/api/flight/mode", { mode: "RTL" }]]);
    });
  }
});

describe("tabs and layouts", () => {
  beforeEach(async () => { F = await openFly(); });
  test("an address typed into the open page changes the screen", () => {
    const go = (h) => { F.window.history.replaceState(null, "", h || F.window.location.pathname); F.window.dispatchEvent(new F.window.Event("hashchange")); };
    go("#rc"); assert.equal(F.$("#ws").classList.contains("rc-mode"), true);
    go("#nonsense"); assert.equal(F.$("#ws").classList.contains("rc-mode"), true);
    go(""); assert.equal(F.$("#ws").className.includes("-mode"), false);
  });
  for (const v of ["plan", "params", "rc", "logs"]) {
    test(`${v} tab and back`, async () => {
      await F.click(`[data-view="${v}"]`);
      assert.equal(F.$("#ws").classList.contains(`${v}-mode`), true);
      assert.equal(F.window.location.hash, `#${v}`);
      assert.equal(F.$("#btn-panels").disabled, true);
      await F.click('[data-view="data"]');
      assert.equal(F.$("#ws").className.includes("-mode"), false);
      assert.equal(F.window.location.hash, "");
      assert.equal(F.$("#btn-panels").disabled, false);
    });
  }
  test("the address opens a tab; unknown ones open the flight data", async () => {
    F = await openFly({ hash: "#rc" }); assert.ok(F.$("#ws").classList.contains("rc-mode"));
    F = await openFly({ hash: "#other" }); assert.equal(F.$("#tabs .on").dataset.view, "data");
  });
  test("panels can be shown and sent to the background", async () => {
    await F.click("#btn-panels");
    await F.click('#dropdown [data-p="msgs"]');
    assert.ok(!F.$('.win[data-id="msgs"]').classList.contains("hidden"));
    await F.click('#dropdown [data-bg="camera"]');
    assert.ok(F.$('.win[data-id="camera"]').classList.contains("bg"));
    assert.ok(!F.$('.win[data-id="map"]').classList.contains("bg"));
    assert.ok(F.$("#dropdown").classList.contains("hidden"));
  });
  test("preset layouts, saving and loading a layout file", async () => {
    await F.click("#btn-layouts"); await F.click('#dropdown [data-l="Side by side"]');
    assert.ok(!F.$('.win[data-id="map"]').classList.contains("bg"));
    await F.click("#btn-layouts"); await F.click('#dropdown [data-l="__save"]');
    const saved = JSON.parse(await F.downloads[0].blob.text());
    assert.equal(F.downloads[0].name, "gcs-layout.json");
    assert.equal(saved.map.w, 0.7);
    const load = async (text) => {
      const make = F.document.createElement.bind(F.document); let inp;
      F.document.createElement = (t) => { const e = make(t); if (t === "input") { inp = e; e.click = () => {}; } return e; };
      await F.click("#btn-layouts"); await F.click('#dropdown [data-l="__load"]');
      delete F.document.createElement;
      Object.defineProperty(inp, "files", { value: [{ text: async () => text }] });
      await inp.onchange(); await flush();
    };
    await load(JSON.stringify({ map: { x: 0, y: 0, w: 0.5, h: 0.5 } }));
    assert.equal(F.$('.win[data-id="map"]').style.width, "500px");
    for (const bad of ["{", "[]", "null", '"x"', '{"map":5}', '{"map":{"w":"1"}}', '{"map":null}']) {
      F.$("#toast").textContent = "";
      await load(bad);
      assert.equal(F.toast().text, "Invalid layout file", bad);
      assert.equal(F.$('.win[data-id="map"]').style.width, "500px");
    }
  });
  test("layout menu of the plan tab uses the plan profiles", async () => {
    await F.click('[data-view="plan"]'); await F.click("#btn-layouts");
    await F.click('#dropdown [data-l="Map only"]');
    assert.ok(F.$("#ws").classList.contains("side-hidden"));
    await F.click("#btn-layouts"); await F.click('#dropdown [data-l="__settings"]');
    assert.equal(F.$("#settings").open, true);
  });
  test("a toast disappears after 4.5 s and each new one starts again", async () => {
    await F.click("#btn-arm"); await advance(4000); await F.click("#btn-mission-start");
    await advance(4000); assert.ok(!F.$("#toast").classList.contains("hidden"));
    await advance(600); assert.ok(F.$("#toast").classList.contains("hidden"));
  });
});
