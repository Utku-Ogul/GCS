// web/plantime.js: how long the mission takes.
import test from "node:test";
import assert from "node:assert/strict";
import { missionTime } from "../../web/plantime.js";

const M = 1e5;                              // "metres" per degree in this flat world
const env = { home: { lat: 40, lon: 30, alt: 900 }, dist: (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1]) * M, hasPos: (i) => ![20, 93, 112, 177, 178].includes(i.command),
  height: (i) => i.alt, plane: false, speed: 10, up: 2.5, down: 1.5, land: 0.5, landFrom: 10, accel: 2.5, radius: 10, rtlAlt: 15 };
const at = (m, alt = 25, command = 16, more = {}) => ({ command, p1: 0, p2: 0, p3: 0, lat: 40 + m / M, lon: 30, alt, ...more });
const c = (command, p1 = 0, p2 = 0) => ({ command, p1, p2, p3: 0, lat: 0, lon: 0, alt: 0 });
const time = (items, more = {}) => missionTime(items, { ...env, ...more });
const near = (a, b) => assert.ok(Math.abs(a - b) < 1e-6 * Math.max(1, Math.abs(b)), `${a} != ${b}`);
const UP = 10, up = at(0, 25, 22);           // 25 m at 2.5 m/s

for (const [name, items, s, more] of [
  ["nothing", [], 0], ["takeoff", [up], UP], ["one leg", [up, at(500)], UP + 50], ["there and back", [up, at(500), at(0)], UP + 100],
  ["a slow speed from there on", [up, at(500), c(178, 1, 5), at(0)], UP + 50 + 100], ["speed 0 is none", [up, c(178, 1, 0), at(500)], UP + 50],
  ["waiting", [up, c(93, 30), at(500)], UP + 30 + 50], ["holding: stops and speeds up again", [up, at(500, 25, 16, { p1: 8 })], UP + 50 + 8 + 4],
  ["a plane does not hold", [up, at(500, 25, 16, { p1: 8 })], UP + 50, { plane: true }],
  ["a steep climb takes longer than the way", [up, at(100, 75)], UP + 20], ["a steep descent", [up, at(100, 10)], UP + 10],
  ["circles", [up, at(0, 25, 18, { p1: 3, p3: -20 })], UP + 3 * 2 * Math.PI * 20 / 10], ["circles with the radius of the vehicle", [up, at(0, 25, 18, { p1: 1 })], UP + 2 * Math.PI],
  ["repeat", [up, at(100), at(0), c(177, 2, 2)], UP + 10 + 10 + 20 + 20], ["way home and landing", [up, at(500), c(20)], UP + 50 + 50 + 15 / 1.5 + 10 / 0.5],
  ["RTL climbs first", [at(0, 5, 22), at(500, 5), c(20)], 2 + 50 + 50 + 5 / 1.5 + 20], ["nothing is flown after the way home", [up, c(20), at(5000)], UP + 10 + 20],
  ["landing there", [up, at(500, 0, 21)], UP + 50 + 10 + 20], ["landing at the spot", [up, c(21)], UP + 10 + 20],
  ["without home the first point costs nothing", [at(500, 0), at(1000, 0)], 50, { home: null }],
]) test(`time: ${name}`, () => near(time(items, more), s));
for (const [name, items] of [["an endless repeat", [up, at(100), c(177, 2, -1)]], ["circling for ever", [up, at(0, 25, 17)]], ["repeats in repeats without a sensible end", [at(1), c(177, 1, 9999)]]])
  test(`time: ${name} has no end`, () => assert.equal(time(items), Infinity));
for (const p1 of [1.5, 0, -3]) test(`time: a jump to ${p1} gives no number`, () => assert.ok(!Number.isFinite(time([up, at(100), c(177, p1, 1)]))));
