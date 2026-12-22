import test from "node:test";
import assert from "node:assert/strict";
import { setup } from "./leaflet_plan.mjs";

const plane = (more = {}) => ({ icao: 0x4b1234, lat: 39.9, lon: 32.8, alt: 1000, heading: 90, speed: 50, climb: 0, callsign: "THY123", squawk: 1200, simulated: false, alert: null, age: 1.4, stale: false, dist: 2500, ...more });
async function page(o = {}) {
  const t = await setup({ html: '<div id="traffic-chip" hidden></div>', ...o });
  const tr = (await t.mod("adsb.js")).initTraffic({ S: t.S, map: t.map });
  t.show = (aircraft, receiving = true) => { t.S.st = { traffic: aircraft && { aircraft, receiving } }; tr.onTelemetry(); };
  t.chip = t.$("#traffic-chip");
  t.marks = () => t.layers("marker");
  t.tr = tr;
  return t;
}

test("no telemetry, or traffic switched off: nothing is shown", async () => {
  const t = await page();
  t.tr.onTelemetry();
  assert.equal(t.chip.hidden, true);
  t.show([plane()]); assert.equal(t.chip.hidden, false);
  t.show(null);
  assert.deepEqual([t.chip.hidden, t.marks().length], [true, 0]);
});
test("chip: no data is different from no aircraft", async () => {
  const t = await page();
  t.show([], false); assert.equal(t.chip.textContent, "No ADS-B data");
  t.show([], true); assert.equal(t.chip.textContent, "ADS-B: 0 aircraft received");
  t.show([plane(), plane({ icao: 2, lat: null, lon: null, dist: null })]); assert.equal(t.chip.textContent, "ADS-B: 2 aircraft received");
});
test("aircraft appear, move and disappear; one marker each", async () => {
  const t = await page();
  t.show([plane(), plane({ icao: 7, lat: 40 })]); t.show([plane({ lat: 39.95, lon: 32.85 }), plane({ icao: 7, lat: 40 })]);
  assert.deepEqual(t.marks().map((m) => m.at), [[39.95, 32.85], [40, 32.8]]);
  t.show([plane({ icao: 7, lat: 40 })]);
  assert.deepEqual(t.marks().map((m) => m.at), [[40, 32.8]]);
  t.show([plane({ icao: 7, lat: null, lon: null })]);         // the position was lost
  assert.equal(t.marks().length, 0);
  t.show([plane()]); assert.equal(t.marks().length, 1);
});
test("an aircraft on the equator / zero meridian is shown", async () => {
  const t = await page(); t.show([plane({ lat: 0, lon: 0 })]);
  assert.deepEqual(t.marks()[0].at, [0, 0]);
});
test("symbol: heading, unknown heading, alert and stale", async () => {
  const t = await page();
  t.show([plane({ heading: 0 })]); assert.match(t.marks()[0].html, /rotate\(0\)/);
  t.show([plane({ heading: 271.5, alert: "warning" })]); assert.match(t.marks()[0].html, /class="ac warning .*rotate\(271\.5\)/);
  t.show([plane({ heading: null, stale: true, alert: "critical" })]);
  assert.match(t.marks()[0].html, /class="ac critical stale"/);
  assert.match(t.marks()[0].html, /<circle/);
  assert.doesNotMatch(t.marks()[0].html, /rotate/);
  const n = t.marks()[0].iconChanges;
  t.show([plane({ heading: null, stale: true, alert: "critical", lat: 39.91 })]);
  assert.equal(t.marks()[0].iconChanges, n);                   // moving does not build a new symbol
});
for (const [name, a, units, parts] of [
  ["metres", plane(), {}, [/THY123/, /1000 m MSL/, /50 m\/s/, /2\.50 km/, /1 s old/]], ["feet and knots", plane({ dist: 100 }), { alt: "ft", dist: "ft", speed: "kn" }, [/3281 ft MSL/, /97 knot/, /328 ft/]],
  ["altitude unknown", plane({ alt: null, speed: null, dist: null }), {}, [/altitude unknown/]], ["altitude 0 and speed 0 are values", plane({ alt: 0, speed: 0 }), {}, [/0 m MSL/, /0 m\/s/]],
  ["simulated", plane({ simulated: true }), {}, [/\(simulated\)/]], ["no callsign: ICAO address", plane({ callsign: null, icao: 0xab1 }), {}, [/<b>000AB1<\/b>/]],
]) test(`tooltip: ${name}`, async () => {
  const t = await page({ storage: { "gcs-units": units } });
  t.show([a]);
  for (const p of parts) assert.match(t.marks()[0].tooltip, p);
  if (a.alt === null) assert.doesNotMatch(t.marks()[0].tooltip, /MSL|m\/s|km|null|—/);
});
test("a callsign received by radio cannot put markup into the page", async () => {
  const t = await page(), x = "<img src=x onerror=1>";
  t.show([plane({ callsign: x, alert: "critical", dist: 100 })]);
  const el = t.document.createElement("div"); el.innerHTML = t.marks()[0].tooltip;
  assert.equal(el.querySelector("img"), null);
  assert.ok(el.textContent.includes(x));
  assert.equal(t.chip.children.length, 0);
});
test("chip: the nearest aircraft with an alert, not the nearest of all", async () => {
  const t = await page();
  t.show([plane({ callsign: "FAR", dist: 900, alert: "warning" }), plane({ icao: 2, callsign: "NEAR", dist: 300, alert: "critical" }), plane({ icao: 3, callsign: "HIGH", dist: 50 })]);
  assert.equal(t.chip.textContent, "TRAFFIC NEAR at 300 m");
  assert.equal(t.chip.className, "traffic-chip critical");
  t.show([plane({ callsign: null, dist: 900, alert: "warning" })]);
  assert.equal(t.chip.textContent, "TRAFFIC 4B1234 at 900 m");
  t.show([plane()]);
  assert.doesNotMatch(t.chip.className, /critical|warning/);
  assert.doesNotMatch(t.chip.textContent, /TRAFFIC/);
});
test("Turkish chip", async () => {
  const t = await page({ language: "tr" });
  t.show([plane({ alert: "critical", dist: 300 })]);
  assert.match(t.chip.textContent, /THY123.*300 m|300 m.*THY123/);
  assert.doesNotMatch(t.chip.textContent, /TRAFFIC/);
});
