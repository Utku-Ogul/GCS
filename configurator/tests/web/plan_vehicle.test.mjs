// Mission editor: exchange with the vehicle, .waypoints files, radii, survey grid.
import test from "node:test";
import assert from "node:assert/strict";
import { reply } from "./helpers.mjs";
import { planPage, item, rtl, jump, haversine } from "./leaflet_plan.mjs";

const HOME = { lat: 39.9, lon: 32.8, alt: 900.5 };
const st = (more = {}) => ({ connected: true, params_complete: false, firmware: "4.6.0", mode: "STABILIZE", telemetry: {}, home: HOME, ...more });
const TAKEOFF = item(0, 0, 10, { command: 22 });
const A = item(39.901, 32.8, 10), B = item(39.902, 32.801, 20), C = item(39.903, 32.802, 40);
const written = (more = {}) => ({ ok: true, result: 3, verified: true, warnings: [], ...more });
const POST = "POST /api/flight/mission";
const rows = (t) => t.$$("#wp-body tr[data-i]").length;
const near = (a, b, tol = 1e-9) => assert.ok(Math.abs(a - b) <= tol, `${a} != ${b}`);

// ------------------------------------------------------------------ write
test("write sends every item in order with all fields, in SI", async () => {
  const items = [TAKEOFF, { ...A, frame: 0, alt: 950.25, p1: 3, p4: 90 }, { ...B, frame: 10 }, item(39.95, 32.9, 15, { command: 18, p1: 2, p3: -30 }), jump(2, -1), item(1.5, -170.25, 0, { command: 21 })];
  const t = await planPage(items, { storage: { "gcs-units": { alt: "ft", dist: "ft", speed: "kn" } }, routes: { [POST]: written() } });
  assert.deepEqual(await t.write(), items);
  assert.equal(t.sent("POST", "/api/flight/mission").length, 1);
  assert.equal(t.toasts.at(-1).cls, "ok");
});
test("write after editing sends what the table shows", async () => {
  const t = await planPage([A, B, C], { routes: { [POST]: written() } });
  t.op(2, "up"); t.op(0, "del"); t.type(t.cell(0, "alt"), "55"); t.$("#btn-wp-takeoff").click(); t.$("#btn-wp-rtl").click();
  assert.deepEqual(await t.write(), [item(0, 0, 30, { command: 22 }), { ...C, alt: 55 }, B, rtl()]);
});
for (const [name, items] of [["empty plan", []], ["waypoint at 0,0", [A, item(0, 0)]], ["ROI at 0,0", [item(0, 0, 0, { command: 201 })]]]) {
  test(`write refuses: ${name}`, async () => {
    const t = await planPage(items, { routes: { [POST]: written() } });
    assert.equal(await t.write(), undefined);
    assert.equal(t.errors().length, 1);
  });
}
test("the refused item is named by its number in the table", async () => {
  const t = await planPage([A, rtl(), item(0, 0)]);
  await t.write();
  assert.match(t.errors()[0], /Item 3 /);
});
test("a point on the equator or the zero meridian can be written", async () => {
  const items = [item(0, 32.8), item(39.9, 0)];
  const t = await planPage(items, { routes: { [POST]: written() } });
  assert.deepEqual(await t.write(), items);
});
test("a mission that reads back differently is an error", async () => {
  const t = await planPage([TAKEOFF, A], { routes: { [POST]: written({ verified: false }) } });
  await t.write();
  assert.match(t.errors()[0], /DIFFERENT/);
  assert.equal(t.toasts.filter((x) => x.cls === "ok").length, 0);
});
test("server warnings and a missing takeoff are shown", async () => {
  const t = await planPage([A], { routes: { [POST]: written({ warnings: ["Item 1 is far"] }) } });
  await t.write();
  assert.match(t.toasts.at(-1).text, /Item 1 is far · .*TAKEOFF/);
});
test("a mission with takeoff gives no warning", async () => {
  const t = await planPage([TAKEOFF, A], { routes: { [POST]: written() } });
  await t.write();
  assert.doesNotMatch(t.toasts.at(-1).text, /Warning/);
});
for (const yes of [true, false]) test(`altitude above the limit, operator answers ${yes}`, async () => {
  const t = await planPage([TAKEOFF, { ...A, alt: 500 }], { confirm: yes, routes: {
    [POST]: (b) => (b.confirm ? written() : reply({ detail: { msg: "Item 2: altitude 500 m", need_confirm: true } }, { status: 409 })) } });
  await t.write();
  const sent = t.sent("POST", "/api/flight/mission");
  assert.equal(sent.length, yes ? 2 : 1);
  assert.deepEqual(sent.at(-1).body.items, [TAKEOFF, { ...A, alt: 500 }]);
  assert.equal(t.toasts.at(-1).cls, yes ? "ok" : "err");
});
test("refusal of the vehicle is shown, the plan stays", async () => {
  const t = await planPage([A], { routes: { [POST]: reply({ detail: "The vehicle refused the mission" }, { status: 409 }) } });
  await t.write();
  assert.deepEqual(t.errors(), ["The vehicle refused the mission"]);
  assert.equal(rows(t), 1);
});

// ------------------------------------------------------------------ read / delete
test("read replaces the plan; writing it back sends the same mission", async () => {
  const back = [TAKEOFF, { ...A, frame: 0, alt: 950 }, jump(2, 5), { ...B, frame: 10, p1: 1.5, p2: 2, p3: 3, p4: -45 }];
  const t = await planPage([C], { routes: { "GET /api/flight/mission": { ok: true, result: { home: HOME, items: back.map((x, i) => ({ seq: i + 1, ...x })) } }, [POST]: written() } });
  t.$("#btn-wp-read").click(); await t.settle();
  assert.deepEqual(t.items(), back);
  assert.equal(t.map.calls.at(-1)[0], "fitBounds");
  assert.deepEqual(await t.write(), back);
});
test("a failed read keeps the plan", async () => {
  const t = await planPage([A, B], { routes: { "GET /api/flight/mission": reply({ detail: "Mission item 3 could not be read" }, { status: 409 }) } });
  t.$("#btn-wp-read").click(); await t.settle();
  assert.equal(rows(t), 2);
  assert.equal(t.errors()[0], "Mission item 3 could not be read");
});
test("reading an empty mission", async () => {
  const t = await planPage([A], { routes: { "GET /api/flight/mission": { result: { home: null, items: [] } } } });
  t.$("#btn-wp-read").click(); await t.settle();
  assert.equal(rows(t), 0);
  assert.equal(t.map.calls.length, 0);
});
for (const yes of [true, false]) test(`delete the mission on the vehicle, answer ${yes}`, async () => {
  const t = await planPage([A], { confirm: yes, routes: { "DELETE /api/flight/mission": { ok: true } } });
  t.$("#btn-wp-clear-veh").click(); await t.settle();
  assert.equal(t.sent("DELETE", "/api/flight/mission").length, yes ? 1 : 0);
  assert.equal(rows(t), 1);
});

// ------------------------------------------------------------------ files
const line = (seq, i) => [seq, 0, i.frame, i.command, i.p1, i.p2, i.p3, i.p4, i.lat, i.lon, i.alt, 1].join("\t");
const HOMELINE = "0\t1\t0\t16\t0\t0\t0\t0\t39.9\t32.8\t900.5\t1";
const file = (...lines) => ["QGC WPL 110", HOMELINE, ...lines, ""].join("\n");

test("saved file: QGC WPL 110 with home as item 0", async () => {
  const t = await planPage([TAKEOFF, { ...A, p1: 2.5 }], { st: st() });
  t.$("#btn-wp-save").click();
  const lines = (await t.fileText()).split("\n");
  assert.equal(lines[0], "QGC WPL 110");
  assert.deepEqual(lines[1].split("\t").map(Number), [0, 1, 0, 16, 0, 0, 0, 0, 39.9, 32.8, 900.5, 1]);
  assert.deepEqual(lines[2].split("\t").map(Number), [1, 0, 3, 22, 0, 0, 0, 0, 0, 0, 10, 1]);
  assert.deepEqual(lines[3].split("\t").map(Number), [2, 0, 3, 16, 2.5, 0, 0, 0, 39.901, 32.8, 10, 1]);
  assert.equal(lines.length, 5);
  assert.match(t.files[0].name, /\.waypoints$/);
});
test("saved without a home: the first point is used as home", async () => {
  const t = await planPage([TAKEOFF, A]);
  t.$("#btn-wp-save").click();
  assert.deepEqual((await t.fileText()).split("\n")[1].split("\t").map(Number).slice(8, 11), [39.901, 32.8, 0]);
});
test("save and load give the same mission", async () => {
  const items = [TAKEOFF, { ...A, lat: -33.12345678, lon: 151.98765432, frame: 0, alt: 950.123, p1: 0.5, p4: -90 }, { ...B, frame: 10 }, jump(2, -1), item(0, 0, 0, { command: 178, p1: 1, p2: 12.5 }), rtl()];
  const t = await planPage(items, { st: st(), storage: { "gcs-units": { alt: "ft" } } });
  t.$("#btn-wp-save").click();
  const text = await t.fileText();
  t.$("#btn-wp-clear").click();
  await t.load("#wp-file", text);
  assert.deepEqual(t.items(), items);
});
for (const [name, text] of [
  ["Windows line ends and empty lines", file(line(1, A), "", line(2, B)).replaceAll("\n", "\r\n")], ["spaces instead of tabs", file(line(1, A), line(2, B)).replaceAll("\t", "   ")],
  ["exponents and signs", file(line(1, A).replace("\t10\t", "\t+1.0e1\t"), line(2, B))], ["no line end at the end", file(line(1, A), line(2, B)).trimEnd()],
  ["a further column", file(`${line(1, A)}\tnote`, line(2, B))],
]) test(`load: ${name}`, async () => {
  const t = await planPage([C]);
  await t.load("#wp-file", text);
  assert.deepEqual(t.items(), [A, B]);
  assert.equal(t.toasts.at(-1).cls, "ok");
});
for (const [name, text] of [["empty file", ""], ["another format", '{"fileType":"Plan"}'], ["CSV", "1,2,3"], ["header not at the start", `x QGC WPL 110\n${line(1, A)}`]]) {
  test(`load refuses ${name} and keeps the plan`, async () => {
    const t = await planPage([A, B]);
    await t.load("#wp-file", text);
    assert.equal(rows(t), 2);
    assert.equal(t.errors().length, 1);
  });
}
test("no file chosen", async () => {
  const t = await planPage([A]);
  await t.$("#wp-file").onchange({ target: { files: [] } });
  assert.deepEqual([rows(t), t.toasts.length], [1, 0]);
});
for (const [name, text] of [["cut-off line in the middle", file(line(1, A), line(2, B).slice(0, 25), line(3, C))], ["text in a coordinate", file(line(1, A), line(2, B).replace("39.902", "39,902"), line(3, C))],
  ["only the header", "QGC WPL 110\n"]]) {
  test(`damaged file is reported and does not replace the plan: ${name}`, async () => {
    const t = await planPage([TAKEOFF]);
    await t.load("#wp-file", text);
    assert.equal(t.errors().length, 1);
    assert.deepEqual(t.$$("#wp-body tr[data-i]").length, 1);
  });
}
for (const [frame, want] of [[5, 0], [6, 3], [11, 10]]) {
  // MAV_FRAME: 5 GLOBAL_INT, 6 GLOBAL_RELATIVE_ALT_INT, 11 GLOBAL_TERRAIN_ALT_INT have the altitude reference of 0, 3, 10
  test(`load: frame ${frame} is shown with its real altitude reference`, async () => {
    const t = await planPage([]);
    await t.load("#wp-file", file(line(1, { ...A, frame, alt: 950 })));
    assert.equal(t.cell(0, "frame").value, String(want));
  });
}

// ------------------------------------------------------------------ vehicle parameters: speed, radii
const P46 = [{ name: "WPNAV_SPEED", value: 750 }, { name: "WPNAV_RADIUS", value: 200 }, { name: "CIRCLE_RADIUS", value: 1500 }];
const P47 = [{ name: "WP_SPD", value: 7.5 }, { name: "WP_RADIUS_M", value: 2 }, { name: "CIRCLE_RADIUS_M", value: 15 }];
const withParams = async (list, opts = {}) => {
  const t = await planPage([A], { st: st({ params_complete: true }), ...opts, routes: { "GET /api/vehicle/params": () => list, "POST /api/vehicle/param": (b) => ({ value: b.value }), ...opts.routes } });
  t.plan.onTelemetry(); await t.settle();
  return t;
};
for (const [name, list, want] of [["4.6 (cm)", P46, [["WPNAV_RADIUS", 350], ["CIRCLE_RADIUS", 2000]]], ["4.7 (m)", P47, [["WP_RADIUS_M", 3.5], ["CIRCLE_RADIUS_M", 20]]]]) {
  test(`radii of ArduPilot ${name} are shown in metres and written in the unit of the parameter`, async () => {
    const t = await withParams(list);
    assert.deepEqual([t.$("#wp-radius").value, t.$("#loiter-radius").value], ["2", "15"]);
    assert.match(t.$("#plan-stats").textContent, /WP speed7\.5 m\/s/);
    t.type("#wp-radius", "3.5"); t.type("#loiter-radius", "20");
    t.$("#btn-radius-write").click(); await t.settle();
    assert.deepEqual(t.sent("POST", "/api/vehicle/param").map((c) => [c.body.name, c.body.value]), want);
  });
}
test("radii in feet", async () => {
  const t = await withParams(P46, { storage: { "gcs-units": { dist: "ft" } } });
  assert.equal(t.$("#wp-radius").value, "6.56");
  t.type("#wp-radius", "10"); t.type("#loiter-radius", "100");
  t.$("#btn-radius-write").click(); await t.settle();
  const v = t.sent("POST", "/api/vehicle/param").map((c) => c.body.value);
  near(v[0], 304.8, 1e-4); near(v[1], 3048, 1e-3);
});
test("a vehicle without these parameters: the boxes are disabled, nothing is written", async () => {
  const t = await withParams([]);
  assert.deepEqual(["#wp-radius", "#loiter-radius", "#btn-radius-write"].map((s) => t.$(s).disabled), [true, true, true]);
});
test("only one of the radii exists", async () => {
  const t = await withParams([P46[1]]);
  assert.deepEqual(["#wp-radius", "#loiter-radius", "#btn-radius-write"].map((s) => t.$(s).disabled), [false, true, false]);
  t.$("#btn-radius-write").click(); await t.settle();
  assert.deepEqual(t.sent("POST", "/api/vehicle/param").map((c) => c.body.name), ["WPNAV_RADIUS"]);
});
test("a negative radius is refused", async () => {
  const t = await withParams(P46);
  t.type("#wp-radius", "-1");
  t.$("#btn-radius-write").click(); await t.settle();
  assert.deepEqual([t.sent("POST", "/api/vehicle/param").length, t.errors().length], [0, 1]);
});
test("an emptied radius box is not written as 0", async () => {
  const t = await withParams(P46);
  t.type("#loiter-radius", "");
  t.$("#btn-radius-write").click(); await t.settle();
  assert.deepEqual(t.sent("POST", "/api/vehicle/param").filter((c) => c.body.value === 0), []);
});
test("parameters are read once when the list is complete, and again after a new connection", async () => {
  const t = await withParams(P46, {});
  const n = () => t.sent("GET", "/api/vehicle/params").length;
  t.plan.onTelemetry(); t.plan.onTelemetry(); await t.settle();
  assert.equal(n(), 1);
  t.S.st.connected = false; t.plan.onTelemetry();
  assert.equal(t.$("#wp-radius").disabled, true);              // values of the old vehicle must not stay
  assert.equal(t.$("#wp-radius").value, "");
  t.S.st.connected = true; t.plan.onTelemetry(); await t.settle();
  assert.equal(n(), 2);
});
test("an incomplete parameter list is not used", async () => {
  const t = await planPage([A], { st: st(), routes: { "GET /api/vehicle/params": [] } });
  t.plan.onTelemetry(); await t.settle();
  assert.equal(t.sent("GET", "/api/vehicle/params").length, 0);
});
test("a failed read of the parameters is tried again", async () => {
  let n = 0;
  const t = await withParams(null, { routes: { "GET /api/vehicle/params": () => (n++ ? P46 : reply({ detail: "x" }, { status: 409 })) } });
  t.plan.onTelemetry(); await t.settle();
  assert.equal(t.$("#wp-radius").value, "2");
});
test("time estimate uses the speed of the vehicle", async () => {
  const t = await planPage([item(39.9, 32.8), item(39.9 + 0.040465, 32.8)], { st: st({ home: null, params_complete: true }), routes: { "GET /api/vehicle/params": P46 } });   // 4.5 km
  assert.match(t.$("#plan-stats").textContent, /~7\.7 /);              // 450 s, and 12 s for the climb to 30 m
  t.plan.onTelemetry(); await t.settle();
  assert.match(t.$("#plan-stats").textContent, /~10\.2 /);
});
test("a plane: its own radii and speed; a circle to the left is negative", async () => {
  const t = await withParams([{ name: "AIRSPEED_CRUISE", value: 22 }, { name: "WP_RADIUS", value: 50 }, { name: "WP_LOITER_RAD", value: -80 }, { name: "Q_WP_SPD", value: 5 }],
    { st: { ...st({ params_complete: true }), autopilot: "ArduPlane" } });
  assert.deepEqual([t.$("#wp-radius").value, t.$("#loiter-radius").value, t.$("#btn-radius-write").disabled], ["50", "-80", false]);
  assert.match(t.$("#plan-stats").textContent, /WP speed22/);
  t.$("#btn-radius-write").click(); await t.settle();
  assert.deepEqual(t.sent("POST", "/api/vehicle/param").map((c) => [c.body.name, c.body.value]), [["WP_RADIUS", 50], ["WP_LOITER_RAD", -80]]);
});

// ------------------------------------------------------------------ survey grid
const M = 1 / 111194.9266;                                   // 1 m in degrees of latitude
/** Rectangle of w x h metres (east x north) at the given latitude, as corners. */
const rect = (w, h, lat = 39.9, lon = 32.8) => { const e = M / Math.cos(lat * Math.PI / 180); return [[lat, lon], [lat, lon + w * e], [lat + h * M, lon + w * e], [lat + h * M, lon]]; };
async function survey(corners, { spacing = 20, angle = 90, trig = 0, plan = [], ...opts } = {}) {
  const t = await planPage(plan, opts);
  t.$("#btn-survey").click();
  for (const [la, lo] of corners) t.map.click(la, lo);
  t.type("#sv-spacing", String(spacing), "input"); t.type("#sv-angle", String(angle), "input"); t.type("#sv-trig", String(trig));
  t.make = () => { t.$("#sv-make").click(); return t.items(); };
  return t;
}
const len = (a, b) => haversine([a.lat, a.lon], [b.lat, b.lon]);
test("survey 200 x 100 m, 20 m: five lines, back and forth, at the right distance", async () => {
  const t = await survey(rect(200, 100));
  assert.match(t.$("#sv-info").textContent, /^5 lines · (?:1\.00 km|1000 m|99\d m) · area (1\.99|2\.00|2\.01) ha$/);
  const p = t.make();
  assert.equal(p.length, 10);
  for (let k = 0; k < 10; k += 2) {
    near(len(p[k], p[k + 1]), 200, 0.5);
    near(p[k].lat, p[k + 1].lat, 1e-9);                       // 90: lines run east-west
    if (k) { near(len(p[k - 1], p[k]), 20, 0.1); }            // the next line starts at the near end
  }
  near((p[0].lat - 39.9) / M, 10, 0.1);                       // half a spacing from the edge
  assert.ok(p.every((i) => i.command === 16 && i.frame === 3 && i.alt === 30));
});
for (const angle of [0, 180, -180, 360]) test(`survey angle ${angle}: lines run north-south`, async () => {
  const p = (await survey(rect(200, 100), { angle })).make();
  assert.equal(p.length, 20);
  for (let k = 0; k < p.length; k += 2) { near(p[k].lon, p[k + 1].lon, 1e-9); near(len(p[k], p[k + 1]), 100, 0.3); }
});
test("survey at 45°: spacing stays, every point lies in the area", async () => {
  const c = rect(200, 200), p = (await survey(c, { angle: 45, spacing: 25 })).make();
  assert.ok(p.length >= 20);
  for (const i of p) {
    assert.ok(i.lat >= c[0][0] - 2 * M && i.lat <= c[2][0] + 2 * M && i.lon >= c[0][1] - 2 * M && i.lon <= c[2][1] + 3 * M, JSON.stringify(i));
  }
  const xy = (i) => [(i.lon - 32.8) / M * Math.cos(39.9 * Math.PI / 180), (i.lat - 39.9) / M];
  const across = (i) => { const [x, y] = xy(i); return (y - x) / Math.SQRT2; };                 // distance across the lines
  for (let k = 2; k < p.length; k += 2) near(Math.abs(across(p[k]) - across(p[k - 1])), 25, 0.3);
});
test("survey on the southern and western half", async () => {
  const p = (await survey(rect(200, 100, -33.9, -70.5))).make();
  assert.equal(p.length, 10);
  assert.ok(p.every((i) => i.lat < 0 && i.lon < 0));
  near(len(p[0], p[1]), 200, 0.5);
});
test("survey altitude, reference and unit come from the defaults", async () => {
  const t = await survey(rect(100, 40), { storage: { "gcs-units": { alt: "ft" } } });
  t.type("#def-alt", "200"); t.type("#def-frame", "10");
  for (const i of t.make()) { near(i.alt, 60.96, 1e-6); assert.equal(i.frame, 10); }
});
test("survey with photos: the trigger is switched on before and OFF after the lines", async () => {
  const p = (await survey(rect(100, 40), { trig: 15, plan: [TAKEOFF] })).make();
  assert.deepEqual(p[0], TAKEOFF);
  assert.deepEqual([p[1].command, p[1].p1, p[1].lat, p[1].lon], [206, 15, 0, 0]);
  assert.deepEqual([p.at(-1).command, p.at(-1).p1, p.at(-1).lat, p.at(-1).lon], [206, 0, 0, 0]);
  assert.ok(p.slice(2, -1).every((i) => i.command === 16));
  assert.equal(p.length, 1 + 2 + 4);
});
for (const [name, corners, o] of [["no corner", [], {}], ["two corners", rect(100, 100).slice(0, 2), {}], ["spacing 0", rect(100, 100), { spacing: 0 }], ["negative spacing", rect(100, 100), { spacing: -5 }], ["no spacing", rect(100, 100), { spacing: "" }]]) {
  test(`survey refuses: ${name}`, async () => {
    const t = await survey(corners, o);
    t.$("#sv-make").click();
    assert.equal(rows(t), 0);
    assert.equal(t.errors().length, 1);
    assert.equal(t.$("#survey").classList.contains("hidden"), false);
  });
}
test("spacing larger than the area gives one line through the middle", async () => {
  const p = (await survey(rect(200, 100), { spacing: 150 })).make();
  assert.equal(p.length, 2);
  near((p[0].lat - 39.9) / M, 50, 0.2);
});
/** Points of the area (in metres from its south-west corner) and how far each is from the nearest line. */
const coverage = (items, w, h, inside = () => true) => {
  const e = Math.cos(39.9 * Math.PI / 180), xy = (i) => [(i.lon - 32.8) / M * e, (i.lat - 39.9) / M];
  const lines = []; for (let k = 0; k + 1 < items.length; k += 2) lines.push([xy(items[k]), xy(items[k + 1])]);
  let worst = 0;
  for (let x = 1; x < w; x += 7) for (let y = 1; y < h; y += 3) {
    if (!inside(x, y)) continue;
    worst = Math.max(worst, Math.min(...lines.map(([a, b]) => {
      const d = [b[0] - a[0], b[1] - a[1]], t = Math.max(0, Math.min(1, ((x - a[0]) * d[0] + (y - a[1]) * d[1]) / (d[0] ** 2 + d[1] ** 2)));
      return Math.hypot(a[0] + t * d[0] - x, a[1] + t * d[1] - y);
    })));
  }
  return worst;
};
for (const [spacing, angle] of [[70, 90], [20, 90], [33, 90], [75, 0], [60, 90]]) test(`survey ${spacing} m at ${angle}°: no strip is left out at the edge`, async () => {
  const p = (await survey(rect(200, 100), { spacing, angle })).make();
  assert.ok(coverage(p, 200, 100) <= spacing * 0.53, String(coverage(p, 200, 100)));
});
test("survey of a U-shaped area: no line crosses the gap, and no photos on the way to the other arm", async () => {
  const e = M / Math.cos(39.9 * Math.PI / 180), at = (x, y) => [39.9 + y * M, 32.8 + x * e];
  const u = [[0, 0], [200, 0], [200, 100], [140, 100], [140, 40], [60, 40], [60, 100], [0, 100]].map(([x, y]) => at(x, y));
  const p = (await survey(u, { spacing: 20, trig: 10 })).make();
  const flown = p.filter((i) => i.command === 16), x = (i) => (i.lon - 32.8) / e;
  let on = false, last = null, gaps = 0;
  for (const i of p) {
    if (i.command === 206) { on = i.p1 > 0; continue; }
    if (last && (last.lat - 39.9) / M > 41 && (i.lat - 39.9) / M > 41 && (x(last) < 61) !== (x(i) < 61)) { gaps += 1; assert.equal(on, false, "photos over the gap"); }
    last = i;
  }
  assert.ok(gaps <= 1);
  assert.equal(on, false);
  for (let k = 0; k < flown.length; k += 2) if ((flown[k].lat - 39.9) / M > 41) assert.ok(len(flown[k], flown[k + 1]) < 61);
  assert.ok(coverage(flown, 200, 100, (a, b) => b < 39 || a < 59 || a > 141) <= 11);
});
test("cancelling the survey: map clicks add waypoints again", async () => {
  const t = await survey(rect(100, 100));
  t.$("#sv-cancel").click();
  assert.equal(t.$("#survey").classList.contains("hidden"), true);
  assert.equal(t.layers("polygon").length, 0);
  t.map.click(1, 1);
  assert.deepEqual(t.items(), [item(1, 1)]);
});
test("survey corners can be dragged and removed", async () => {
  const t = await survey(rect(200, 100));
  const v = () => t.layers("marker", "sv-vertex");
  const [la, lo] = rect(200, 200)[2]; v()[2].dragTo(la, lo);
  v()[3].dragTo(...rect(200, 200)[3]);
  assert.match(t.$("#sv-info").textContent, /^10 lines/);
  v()[0].fire("contextmenu"); assert.equal(v().length, 3);
  v()[0].fire("contextmenu"); assert.match(t.$("#sv-info").textContent, /^2 corners/);
});
test("small areas are shown in m²", async () => assert.match((await survey(rect(50, 60))).$("#sv-info").textContent, /area (299\d|30[01]\d) m²/));
test("starting a survey opens the plan screen", async () => {
  const t = await planPage([], { planView: false });
  let clicked = 0; t.$('#tabs [data-view="plan"]').onclick = () => clicked++;
  t.$("#btn-survey").click();
  assert.equal(clicked, 1);
});

// ------------------------------------------------------------------ regressions of the corrections
test("frame 2 (MISSION) of items without a position becomes a valid one", async () => {
  const t = await planPage([]);
  await t.load("#wp-file", file(line(1, A), line(2, { ...rtl(), frame: 2 })));
  assert.deepEqual(t.items(), [A, rtl()]);
});
test("an unknown frame with a position is shown as it is, never as Relative", async () => {
  const t = await planPage([]);
  await t.load("#wp-file", file(line(1, { ...A, frame: 7 })));
  assert.equal(t.cell(0, "frame").selectedOptions[0].textContent, "MAV_FRAME 7");
});
test("frames of a mission read from the vehicle are mapped too", async () => {
  const t = await planPage([], { routes: { "GET /api/flight/mission": { result: { home: HOME, items: [{ ...A, frame: 5 }, { ...B, frame: 11 }] } } } });
  t.$("#btn-wp-read").click(); await t.settle();
  assert.deepEqual(t.items().map((i) => i.frame), [0, 10]);
});
test("the damaged line is named; the same file can be chosen again", async () => {
  const t = await planPage([A]);
  const target = { files: [{ text: async () => file(line(1, A), "2 0 3 16 broken") }], value: "x" };
  await t.$("#wp-file").onchange({ target });
  assert.match(t.errors()[0], /2 0 3 16 broken/);
  assert.equal(target.value, "");
});
test("one invalid radius: neither of them is written", async () => {
  const t = await withParams(P46);
  t.type("#wp-radius", "5"); t.type("#loiter-radius", "-1");
  t.$("#btn-radius-write").click(); await t.settle();
  assert.equal(t.sent("POST", "/api/vehicle/param").length, 0);
});
test("loiter radius 0 can be written on purpose", async () => {
  const t = await withParams(P46);
  t.type("#loiter-radius", "0");
  t.$("#btn-radius-write").click(); await t.settle();
  assert.deepEqual(t.sent("POST", "/api/vehicle/param").at(-1).body, { name: "CIRCLE_RADIUS", value: 0 });
});
