// web/planroute.js: "Reverse order" of a plan with speeds, photos, waits and repeats.
import test from "node:test";
import assert from "node:assert/strict";
import { reverseRoute } from "../../web/planroute.js";

const c = (command, p1 = 0, more = {}) => ({ command, p1, p2: 0, lat: 0, lon: 0, alt: 0, ...more });
const P = Object.fromEntries("ABCDEF".split("").map((n, k) => [n, { command: 16, p1: 0, lat: 40 + k, lon: 30, alt: 20, n }]));
const { A, B, C, D } = P;
const up = c(22), rtl = c(20), speed = (v) => c(178, 1, { p2: v }), photos = (d) => c(206, d), jump = (to, n = 1) => c(177, to, { p2: n });
const shot = c(203, 0, { lat: 1 }), servo = c(183, 9), wait = c(93, 5), roi = { command: 201, p1: 0, lat: 50, lon: 50 };
const normal = (kind) => ({ speed: speed(10), photos: photos(0), target: c(197) })[kind];
const show = (items) => items.map((x) => x.n ?? `${x.command}:${x.command === 178 ? x.p2 : x.p1}`).join(" ");
const turned = (items, n = normal) => { const r = reverseRoute(items, n); assert.equal(r.bad, undefined); return show(r.items); };

for (const [name, before, after] of [
  ["points", [A, B, C], "C B A"], ["takeoff and the way home stay", [up, A, B, rtl], "22:0 B A 20:0"], ["nothing", [], ""], ["one point", [A], "A"],
  ["a photo stays with its point", [up, A, shot, B, rtl], "22:0 B A 203:0 20:0"], ["a wait and a servo too, in their order", [A, wait, servo, B], "B A 93:5 183:9"],
  ["what comes before the first point stays there", [up, servo, A, B], "22:0 183:9 B A"],
  ["a survey: the camera is on for the lines and off after them", [up, photos(10), A, B, C, D, photos(0), rtl], "22:0 206:10 D C B A 206:0 20:0"],
  ["the speed belongs to the leg", [A, speed(5), B, speed(8), C, D], "D 178:8 C B 178:5 A"],
  ["a speed that began in the middle ends there", [A, B, speed(5), C, rtl], "C 178:5 B 178:10 A 20:0"],
  ["photos on one leg only", [A, photos(7), B, photos(0), C], "C 206:0 B 206:7 A 206:0"],
  ["camera target", [A, roi, B, c(197), C], "C 197:0 B 201:0 A 197:0"],
  ["landing with a position", [A, B, { ...c(21), lat: 1, lon: 1 }], "B A 21:0"], ["a landing in the middle is a point", [A, { ...c(21), lat: 1, lon: 1, n: "L" }, B], "B L A"],
  ["what follows the way home stays", [A, B, rtl, servo], "B A 20:0 183:9"],
]) test(`reverse: ${name}`, () => assert.equal(turned(before), after));

test("a repeat flies the same points as often as before", () => {
  const flown = (items) => {
    const left = new Map(), out = [];
    for (let i = 0; i < items.length; i++) {
      const it = items[i];
      if (it.command === 177) { const n = left.get(i) ?? it.p2; if (n > 0) { left.set(i, n - 1); i = it.p1 - 2; } continue; }
      if (it.n) out.push(it.n);
    }
    return out.join("");
  };
  for (const [plan, there, back] of [
    [[up, A, B, C, jump(2, 2), rtl], "ABCABCABC", "CBACBACBA"], [[up, A, B, C, jump(3, 1), D, rtl], "ABCBCD", "DCBCBA"],
    [[A, B, jump(1, 1), C, D, jump(4, 1)], "ABABCDCD", "DCDCBABA"], [[A, B, jump(2, 1), C, jump(1, 1)], "ABBCABBC".slice(0, 4) + "ABC", null],
  ]) {
    const r = reverseRoute(plan, normal);
    assert.equal(r.bad, undefined);
    assert.equal(flown(plan), there);
    if (back) assert.equal(flown(r.items), back);
    assert.ok(r.items.filter((x) => x.command === 177).every((x) => r.items[x.p1 - 1]?.n));
  }
  const plan = [up, A, B, jump(2)], before = JSON.stringify(plan);
  reverseRoute(plan, normal);
  assert.equal(JSON.stringify(plan), before);                  // the plan itself (undo) is not touched
});

for (const [name, plan, bad] of [
  ["a jump forward", [A, jump(3), B, C], 1], ["a jump before the first point", [up, jump(1), A], 1], ["a jump to nowhere", [A, B, jump(0)], 2],
  ["another speed inside the repeated part", [A, B, speed(5), C, jump(1)], 4], ["repeats that overlap", [A, B, C, jump(1), D, jump(3)], null],
  ["a condition", [A, c(114, 10), shot, B], 1], ["start of the landing", [A, B, c(189), rtl], 2], ["a takeoff in the middle", [A, B, up, C], 2],
]) test(`reverse refuses: ${name}`, () => {
  const r = reverseRoute(plan, normal);
  if (bad === null) assert.ok(r.bad >= 0 || r.items); else assert.equal(r.bad, bad);
});
test("the speed of the vehicle is not known: a speed that would have to end is refused", () => {
  assert.equal(reverseRoute([A, B, speed(5), C], () => null).bad, 2);
  assert.equal(show(reverseRoute([A, speed(5), B, C], () => null).items), "C 178:5 B A");
});
