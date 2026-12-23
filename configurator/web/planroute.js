// Turns the route of a mission around. A command between two points belongs either to the point before it (a photo, a servo, a wait: done
// on arrival there) or to the legs that follow it (speed, camera trigger, camera target): turned over like the points, a survey switched
// its camera on after the last line, and a repeat jumped over points.
const TAKEOFF = [22, 84], END = [20, 21, 85], POINTS = [16, 17, 18, 19, 31, 36, 82, 94], NOT_POSSIBLE = [112, 114, 188, 189, 600, 601];
const KIND = { 178: "speed", 206: "photos", 201: "target", 195: "target", 197: "target" };

const same = (a, b) => a === b || JSON.stringify(a) === JSON.stringify(b);

/** normal(kind): the item that ends a speed, trigger or target; null if it is not known. -> {items} or {bad: index of the item that cannot be turned} */
export function reverseRoute(items, normal) {
  const cmd = (it) => Number(it.command);
  const located = (it) => Boolean(it.lat || it.lon);
  const isPoint = (it) => (POINTS.includes(cmd(it)) || END.includes(cmd(it))) && located(it);
  let end = items.findLastIndex((it) => END.includes(cmd(it)));
  if (end < 0 || items.slice(end + 1).some(isPoint)) end = items.length;
  const tail = items.slice(end), head = [], points = [], jumps = [];
  let state = {}, first = {};
  for (let i = 0; i < end; i++) {
    const it = items[i], last = points.at(-1);
    if (NOT_POSSIBLE.includes(cmd(it)) || (TAKEOFF.includes(cmd(it)) && last)) return { bad: i };
    if (isPoint(it)) { if (!last) first = state; points.push({ it, i, after: [], state }); continue; }
    if (cmd(it) === 177) {
      if (!last) return { bad: i };
      jumps.push({ it, i, to: Number(it.p1) - 1, e: points.length - 1 });
    } else if (KIND[cmd(it)]) {
      state = { ...state, [KIND[cmd(it)]]: it };
      if (last) last.state = state;
    } else (last ? last.after : head).push(it);
  }
  for (const j of jumps) {
    j.s = points.findIndex((p) => p.i >= j.to);
    const legs = points.slice(Math.max(j.s - 1, 0), j.e + 1).map((p) => p.state);
    if (j.to < 0 || j.s < 0 || j.s > j.e || legs.some((x) => !same(x, legs[0]))
      || jumps.some((k) => k !== j && k.s < j.s && j.s <= k.e && k.e < j.e)) return { bad: j.i };
  }
  const out = [...head];
  let now = {}, bad = -1;
  const set = (want, kinds = ["speed", "photos", "target"]) => {
    for (const kind of kinds) {
      if (same(want[kind], now[kind])) continue;
      const it = want[kind] ?? normal(kind);
      if (!it) { bad = items.indexOf(now[kind]); return; }
      out.push({ ...it });
      now = { ...now, [kind]: want[kind] };
    }
  };
  const target = new Map();
  if (points.length) set(first);
  for (let k = points.length - 1; k >= 0; k--) {
    if (k < points.length - 1) set(points[k].state);
    out.push(points[k].it, ...points[k].after);
    for (const j of jumps.filter((x) => x.s === k).sort((a, b) => a.e - b.e)) { const copy = { ...j.it }; target.set(copy, points[j.e].it); out.push(copy); }
  }
  if (points.length) set(points.at(-1).state, ["photos", "target", ...(tail.length && cmd(tail[0]) !== 20 ? ["speed"] : [])]);
  if (bad >= 0) return { bad };
  out.push(...tail);
  for (const [jump, it] of target) jump.p1 = out.indexOf(it) + 1;
  return { items: out };
}
