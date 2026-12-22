import test from "node:test";
import assert from "node:assert/strict";
import { loadPage } from "./helpers.mjs";

const open = async (units, opts = {}) => {
  const p = loadPage({ storage: units === undefined ? {} : { "gcs-units": units }, ...opts });
  return { ...p, u: await p.mod("units.js") };
};
const near = (a, b, tol = 1e-6) => assert.ok(Math.abs(a - b) <= tol * Math.max(1, Math.abs(b)), `${a} != ${b}`);
// Exact definitions: 1 ft = 0.3048 m, 1 nautical mile = 1852 m, 1 mile = 1609.344 m
const SI = { alt: { m: 1, ft: 0.3048 }, dist: { m: 1, ft: 0.3048 }, speed: { ms: 1, kmh: 1 / 3.6, kn: 1852 / 3600, mph: 1609.344 / 3600 }, vs: { ms: 1, fpm: 0.3048 / 60 } };
const all = Object.entries(SI).flatMap(([kind, o]) => Object.entries(o).map(([unit, si]) => [kind, unit, si]));

test("every offered unit is checked here", async () => {
  const { u } = await open();
  assert.deepEqual(Object.entries(u.UNIT_OPTS).map(([k, o]) => [k, Object.keys(o.opts)]), Object.entries(SI).map(([k, o]) => [k, Object.keys(o)]));
});
for (const [kind, unit, si] of all) {
  test(`${kind} in ${unit}: size of the unit and round trip`, async () => {
    const { u } = await open({ [kind]: unit });
    near(u.toSI(kind, 1), si);
    near(u.toDisp(kind, 1), 1 / si);
    for (const v of [0, 0.1, 1, 30, 119.9, 120, -12.5, 4500, 1e6]) {
      near(u.toSI(kind, u.toDisp(kind, v)), v, 1e-12);
      near(u.toSI(kind, String(u.toDisp(kind, v))), v, 1e-12);
    }
  });
  test(`${kind} in ${unit}: the other quantities stay as they are`, async () => {
    const { u } = await open({ [kind]: unit });
    for (const k of Object.keys(SI)) if (k !== kind) assert.equal(u.toSI(k, 10), 10);
  });
}
test("400 ft typed by the operator is 121.92 m for the vehicle", async () => {
  const { u, document } = await open({ alt: "ft" }, { html: '<input data-u="alt" value="400">' });
  near(u.readSI(document.querySelector("input")), 121.92);
});
test("defaults are SI", async () => assert.deepEqual((await open()).u.U, { alt: "m", dist: "m", speed: "ms", vs: "ms" }));
for (const bad of ["ft", 5, [], ["ft"], { alt: "yard", speed: 7, dist: null, x: "ft" }, true]) {
  test(`corrupt stored units ${JSON.stringify(bad)} are ignored`, async () => {
    const { u } = await open(bad);
    assert.deepEqual(u.U, { alt: "m", dist: "m", speed: "ms", vs: "ms" });
  });
}
test("text that is not JSON in the storage", async () => {
  const p = loadPage(); p.window.localStorage.setItem("gcs-units", "{alt:ft");
  assert.equal((await p.mod("units.js")).U.alt, "m");
});
test("one valid stored unit is used although another is not", async () => {
  assert.deepEqual((await open({ alt: "ft", speed: "warp" })).u.U, { alt: "ft", dist: "m", speed: "ms", vs: "ms" });
});
test("names of object methods are not units", async () => {
  assert.equal((await open({ alt: "constructor" })).u.toSI("alt", 30), 30);
});

test("missing values are shown as a dash, never as 0", async () => {
  const { u } = await open();
  for (const v of [null, undefined, NaN, Infinity, -Infinity, "abc"]) {
    assert.equal(u.toDisp("alt", v), null);
    assert.equal(u.fmtU("alt", v), "—");
    assert.equal(u.fmtDist(v), "—");
  }
  assert.equal(u.fmtU("alt", 0), "0.0");
});
test("fmtU rounds the converted value", async () => {
  const { u } = await open({ alt: "ft", speed: "kmh" });
  assert.equal(u.fmtU("alt", 100, 0), "328");
  assert.equal(u.fmtU("alt", 100, 2), "328.08");
  assert.equal(u.fmtU("speed", 10), "36.0");
  assert.equal(u.fmtU("speed", -10, 0), "-36");
});
for (const [unit, si, d, out] of [["m", 0, 0, "0 m"], ["m", 12.34, 1, "12.3 m"], ["m", 999, 0, "999 m"], ["m", 1000, 0, "1.00 km"], ["m", 12345, 0, "12.35 km"], ["m", "500", 0, "500 m"],
  ["ft", 100, 0, "328 ft"], ["ft", 1609, 0, "5279 ft"], ["ft", 1609.344, 0, "1.00 mi"], ["ft", 16093.44, 0, "10.00 mi"]]) {
  test(`fmtDist(${si}) in ${unit}`, async () => assert.equal((await open({ dist: unit })).u.fmtDist(si, d), out));
}
test("distance format follows the distance unit, not the altitude unit", async () => assert.equal((await open({ alt: "ft" })).u.fmtDist(100), "100 m"));

const BOXES = `<b data-ul="alt">m</b><b data-ul="speed"></b><input id="a" data-u="alt" value="30"><input id="s" data-u="speed" value="5">
  <input id="d" data-u="dist" value=""><input id="n" value="30"><input id="z" data-u="alt" value="0">`;
test("start-up converts the SI defaults of the page once and writes the labels", async () => {
  const { u, document } = await open({ alt: "ft", speed: "kmh" }, { html: BOXES });
  u.initUnits();
  assert.deepEqual([...document.querySelectorAll("input")].map((e) => e.value), ["98.43", "18", "", "30", "0"]);
  assert.deepEqual([...document.querySelectorAll("b")].map((e) => e.textContent), ["ft", "km/h"]);
});
test("changing the unit converts the boxes: the value for the vehicle is the same", async () => {
  const { u, document, window } = await open(undefined, { html: BOXES });
  let events = 0; window.addEventListener("gcs-units", () => events++);
  const a = document.querySelector("#a"), s = document.querySelector("#s");
  for (const patch of [{ alt: "ft" }, { speed: "kn" }, { alt: "m", speed: "mph" }, { alt: "ft", speed: "ms" }, { alt: "m" }]) {
    u.setUnits(patch);
    assert.ok(Math.abs(u.readSI(a) - 30) < 0.01, `alt ${a.value} ${u.U.alt}`);
    assert.ok(Math.abs(u.readSI(s) - 5) < 0.01, `speed ${s.value} ${u.U.speed}`);
  }
  assert.equal(events, 5);
  assert.equal(a.value, "30");
  assert.deepEqual([document.querySelector("#d").value, document.querySelector("#n").value, document.querySelector("#z").value], ["", "30", "0"]);
  assert.deepEqual(JSON.parse(window.localStorage.getItem("gcs-units")), { alt: "m", dist: "m", speed: "ms", vs: "ms" });
});
test("changing units back and forth does not make the altitude drift", async () => {
  const { u, document } = await open(undefined, { html: '<input data-u="alt" value="120">' });
  for (let i = 0; i < 50; i++) { u.setUnits({ alt: "ft" }); u.setUnits({ alt: "m" }); }
  assert.equal(document.querySelector("input").value, "120");
});
test("unknown units and quantities are refused, the boxes stay", async () => {
  const { u, document } = await open({ alt: "ft" }, { html: '<input data-u="alt" value="98.43">' });
  u.setUnits({ alt: "yard", mass: "kg" });
  assert.equal(u.U.alt, "ft");
  assert.equal("mass" in u.U, false);
  assert.equal(document.querySelector("input").value, "98.43");
});
test("applyLabels works on one part of the page", async () => {
  const { u, document } = await open({ alt: "ft" }, { html: '<b data-ul="alt">x</b><p><b data-ul="alt">x</b></p>' });
  u.applyLabels(document.querySelector("p"));
  assert.deepEqual([...document.querySelectorAll("b")].map((b) => b.textContent), ["x", "ft"]);
});
test("Turkish labels, the same factors", async () => {
  const en = (await open({ vs: "fpm", speed: "kmh" })).u, a = [en.toSI("vs", 100), en.toSI("speed", 36)], l = en.label("vs");
  const p = loadPage({ storage: { "gcs-lang": "tr", "gcs-units": { vs: "fpm", speed: "kmh" } } }), tr = await p.mod("units.js");
  assert.deepEqual([tr.toSI("vs", 100), tr.toSI("speed", 36)], a);
  assert.notEqual(tr.label("vs"), l);
});
test("setUnits refuses inherited names too", async () => {
  const { u } = await open();
  u.setUnits({ alt: "constructor", toString: "x" });
  assert.equal(u.U.alt, "m");
});
