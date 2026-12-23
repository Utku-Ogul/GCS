// Air traffic from an ADS-B receiver on the vehicle (Settings > Security > Air traffic). Information only.
import { tt } from "./i18n.js";
import { $, esc } from "./util.js";
import { fmtDist, fmtU, label as uLabel } from "./units.js";

export function initTraffic({ S, map }) {
  const layer = L.layerGroup().addTo(map), marks = new Map();
  const icon = (a) => L.divIcon({ className: "", iconSize: [26, 26], iconAnchor: [13, 13],
    html: `<svg class="ac ${a.alert || ""} ${a.stale ? "stale" : ""}" width="26" height="26" viewBox="-13 -13 26 26">` +
      (a.heading === null ? `<circle r="6"/>` : `<path transform="rotate(${Number(a.heading)})" d="M0,-11 L2,-3 L11,3 L11,5 L2,2 L1.5,8 L4,10 L4,11 L0,10 L-4,11 L-4,10 L-1.5,8 L-2,2 L-11,5 L-11,3 L-2,-3 Z"/>`) + "</svg>" });
  const text = (a) => `<b>${esc(a.callsign || a.icao.toString(16).toUpperCase().padStart(6, "0"))}</b>${a.simulated ? ` (${tt("simulated")})` : ""}<br>
    ${a.alt === null ? tt("altitude unknown") : `${fmtU("alt", a.alt, 0)} ${uLabel("alt")} MSL`}${a.speed === null ? "" : ` · ${fmtU("speed", a.speed, 0)} ${uLabel("speed")}`}
    ${a.dist === null ? "" : ` · ${fmtDist(a.dist)}`}<br>${tt("{age} s old", { age: a.age.toFixed(0) })}`;

  return {
    onTelemetry() {
      const t = S.st?.traffic, chip = $("#traffic-chip");
      const seen = new Set();
      for (const a of t?.aircraft || []) {
        if (a.lat === null) continue;
        seen.add(a.icao);
        let m = marks.get(a.icao);
        if (!m) { m = L.marker([a.lat, a.lon], { icon: icon(a), zIndexOffset: 500 }).bindTooltip("", { direction: "top" }).addTo(layer); marks.set(a.icao, m); }
        const key = `${a.heading}|${a.alert}|${a.stale}`;
        if (m._key !== key) { m.setIcon(icon(a)); m._key = key; }
        m.setLatLng([a.lat, a.lon]).setTooltipContent(text(a));
      }
      for (const [k, m] of marks) if (!seen.has(k)) { m.remove(); marks.delete(k); }
      chip.hidden = !t;
      if (!t) return;
      const near = t.aircraft.filter((a) => a.alert).sort((a, b) => a.dist - b.dist)[0];
      chip.className = `traffic-chip ${near?.alert || ""}`;
      chip.textContent = near ? tt("TRAFFIC {name} at {dist}", { name: near.callsign || near.icao.toString(16).toUpperCase().padStart(6, "0"), dist: fmtDist(near.dist) })
        : t.receiving ? tt("ADS-B: {n} aircraft received", { n: t.aircraft.length }) : tt("No ADS-B data");
    },
  };
}
