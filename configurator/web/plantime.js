// How long a mission takes: legs at the speed that holds there, climbs, waiting times, circles, repeats and the way home.
// Everything in metres and seconds. No wind and no terrain: an estimate, not a promise.
const JUMP_LIMIT = 5000;            // items flown; an endless repeat is recognised before that

/** items: the plan. env: {home: {lat, lon, alt} | null, dist(a, b), height(item) above home, hasPos(item), plane,
 *  speed, up, down, land, landFrom, accel, radius, rtlAlt}. -> seconds, Infinity for an endless repeat */
export function missionTime(items, env) {
  let speed = env.speed, t = 0, alt = 0, at = env.home ? [env.home.lat, env.home.lon] : null, steps = 0;
  const left = new Map();
  const climb = (to) => Math.abs(to - alt) / (to > alt ? env.up : env.down);
  const fly = (to, height) => {
    const d = at ? env.dist(at, to) : 0;
    t += Math.max(d / speed, climb(height)); at = to; alt = height;
  };
  const stop = () => { t += env.plane ? 0 : speed / env.accel; };             // slowing down and speeding up again
  const land = () => { const low = Math.min(alt, env.landFrom); t += (alt - low) / env.down + low / env.land; alt = 0; };
  for (let i = 0; i < items.length; i++) {
    if (++steps > JUMP_LIMIT) return Infinity;
    const it = items[i], cmd = Number(it.command), p1 = Number(it.p1) || 0;
    const to = env.hasPos(it) && (it.lat || it.lon) ? [it.lat, it.lon] : null;
    const height = env.height(it);
    if (cmd === 177) {
      if (!Number.isInteger(p1)) return NaN;                                    // such a plan is not written either
      const n = left.get(i) ?? Number(it.p2);
      if (n < 0) return Infinity;
      if (n > 0) { left.set(i, n - 1); i = p1 - 2; if (i < -1) return NaN; }
      continue;
    }
    if (cmd === 178) { if (Number(it.p2) > 0) speed = Number(it.p2); continue; }
    if (cmd === 93 || cmd === 112) { if (p1 > 0) t += p1; continue; }
    if (cmd === 22 || cmd === 84) { t += climb(height); alt = height; continue; }
    if (cmd === 20) {
      if (env.home) fly([env.home.lat, env.home.lon], Math.max(alt, env.rtlAlt ?? 0));
      if (!env.plane) land();
      return t;                                                                 // nothing after it is flown
    }
    if (cmd === 21 || cmd === 85) { if (to) fly(to, env.plane ? 0 : alt); if (!env.plane || cmd === 85) land(); continue; }
    if (![16, 17, 18, 19, 31, 82, 94].includes(cmd)) continue;
    if (to) fly(to, height);
    if (cmd === 17) return Infinity;
    if (cmd === 18) { const r = Math.abs(Number(it.p3)) || env.radius; t += p1 * 2 * Math.PI * r / speed; }
    if (cmd === 19 || ((cmd === 16 || cmd === 82) && !env.plane)) { if (p1 > 0) { t += p1; stop(); } }
  }
  return t;
}
