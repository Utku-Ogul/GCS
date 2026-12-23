// Alarms of a flight: a strip below the toolbar on every tab, a tone and a voice. Only for an ARMED vehicle: on the ground "no GPS yet" is
// normal, and an alarm that is usually wrong gets switched off.
import { LANG, N_, tt } from "./i18n.js";
import { $, esc, loadJSON, oldValues, patch, saveJSON } from "./util.js";
import { POPUP } from "./windows.js";

const KEY = "gcs-alarms-v1";
const REPEAT_MS = 4000;          // tone of a critical alarm, until it is acknowledged or over
const SAY_MS = 12000;            // its voice
const EVENT_MS = 30000;          // something that happened: tone at most this long; a notice then also leaves the strip
const SAME_MS = 5000;            // a condition that comes back this soon is still the same alarm
const LANDED_MS = 10000;         // "Crash: Disarming" arrives when the vehicle is no longer armed
const SERVER_S = 3;

const number = (v, lo, hi, def) => (Number.isFinite(v) && v >= lo && v <= hi ? v : def);
function readConfig() {
  const c = loadJSON(KEY, {});
  const low = number(c.low, 10, 90, 30);
  return { sound: c.sound !== false, voice: c.voice !== false, low, critical: Math.min(number(c.critical, 5, 85, 20), low) };
}

const SOMETHING = N_("Critical message from the vehicle");          // when nothing better is known

/** What a message of the vehicle means: null, or [critical, words for the voice]. The severity alone is not enough: ArduPilot sends
    "Circle fence breached" as a notice, "Radio Failsafe" as a warning, and "EKF Failsafe Cleared" as critical. */
export function classify({ sev, text }) {
  if (/^PreArm|cleared|failsafe off|compensation off/i.test(text)) return null;
  if (/failsafe/i.test(text)) return [true, N_("Failsafe")];
  if (/breach/i.test(text)) return [true, N_("Geofence breached")];
  if (/^battery \d+ is critical/i.test(text)) return [true, N_("Battery critical")];
  if (/^battery \d+ is low/i.test(text)) return [false, N_("Battery low")];
  if (["EMERG", "ALERT", "CRIT"].includes(sev)) return [true, SOMETHING];
  return sev === "ERR" ? [false, N_("Message from the vehicle")] : null;
}

// ---------------------------------------------------------------- sound
const TONES = { critical: [[880, 0], [660, 0.18], [880, 0.36]], notice: [[660, 0], [660, 0.25]] };
function initSound(cfg) {
  let ctx = null, wokenAt = -Infinity;
  const running = () => ctx?.state === "running";
  /** A browser plays nothing before the first click or key on the page. */
  async function wake() {
    const Ctx = globalThis.AudioContext;
    if (Ctx && !running()) try { ctx ??= new Ctx(); await ctx.resume(); } catch {}
  }
  for (const k of ["pointerdown", "keydown"]) addEventListener(k, () => { if (!running()) { wokenAt = performance.now(); wake(); } }, true);

  /** Voices on this computer first: the others need the internet. Without a Turkish one an English voice says it in English. */
  function voice() {
    const all = globalThis.speechSynthesis?.getVoices() || [];
    const find = (lang, local) => all.find((v) => v.lang.toLowerCase().startsWith(lang) && !!v.localService === local);
    return find(LANG, true) || (navigator.onLine !== false && find(LANG, false)) || find("en", true) || find("en", false) || null;
  }
  voice();          // the browser loads the list when it is asked for the first time

  return {
    voice, wake,
    blocked: () => !running(),
    justWoken: () => performance.now() - wokenAt < 1000,
    tone(kind) {
      if (!cfg.sound) return;
      wake();
      if (!running()) return;
      for (const [hz, at] of TONES[kind]) {
        const o = ctx.createOscillator(), g = ctx.createGain(), t = ctx.currentTime + at;
        o.type = "square"; o.frequency.value = hz;
        g.gain.setValueAtTime(0.0001, t); g.gain.linearRampToValueAtTime(0.25, t + 0.01); g.gain.linearRampToValueAtTime(0.0001, t + 0.15);
        o.connect(g).connect(ctx.destination); o.start(t); o.stop(t + 0.16);
      }
    },
    /** phrases: [English source, params]. urgent: interrupts what is being said. */
    say(phrases, urgent) {
      const v = cfg.sound && cfg.voice && phrases.length ? voice() : null;
      if (!v) return;
      const own = v.lang.toLowerCase().startsWith(LANG);
      const words = phrases.map(([s, p = {}]) => (own ? tt(s, p) : s.replace(/\{(\w+)\}/g, (_m, k) => p[k])));
      const u = new SpeechSynthesisUtterance(words.join(". "));
      u.voice = v; u.lang = v.lang;
      if (urgent) speechSynthesis.cancel();
      speechSynthesis.speak(u);
    },
  };
}

// ---------------------------------------------------------------- alarms
export function initAlarms({ S }) {
  const button = $("#btn-sound"), strip = $("#alarm-strip");
  if (POPUP) { button.hidden = true; return { update() {}, settings() {} }; }          // the main screen speaks for all windows
  const cfg = readConfig(), sound = initSound(cfg);
  const alarms = new Map();          // id -> { critical, text, say, banner, event, since, seen, acked, toneAt, sayAt }
  let mem = {}, messages = null, foreign, speech = null, now = 0;          // now: time of the last answer or attempt
  const forget = () => { alarms.clear(); mem = {}; };

  /** What is wrong right now: [id, critical, text, words, options] */
  function conditions(st, age) {
    const t = st.telemetry || {}, out = [];
    const known = (id) => alarms.has(id);
    const add = (id, critical, text, say, o = {}) => out.push({ id, critical, text, say, ...o });
    if (age > SERVER_S) add("server", true, "", [N_("Ground station server is not answering")], { banner: true });
    else if (mem.down && !st.connected) add("restart", true, tt("The ground station was restarted: NOT CONNECTED to the vehicle"), [N_("Not connected to the vehicle")]);
    else if (!st.connected) add("link", true, "", [N_("Vehicle link lost")], { banner: true });
    else if (oldValues(st)) add("old", true, "", [N_("No new data from the vehicle")], { banner: true });
    if (t.system_status >= 5) add("failsafe", true, "FAILSAFE", [N_("Failsafe")]);
    // Lost since the page was opened, or already before that: home is only known to a vehicle that had a position. Flying indoors is no alarm
    const flying = t.system_status === 4 && !!st.home?.lat;
    if ((mem.gps || flying) && t.fix != null && t.fix < 3) add("gps", true, tt("GPS LOST"), [N_("GPS lost")], { after: 1000 });
    if ((mem.ekf || flying) && t.ekf_ok === false) add("ekf", true, tt("EKF ERROR"), [N_("Position estimate is bad")], { after: 2000 });
    const b = t.battery, below = (id, limit) => b != null && b < limit + (known(id) ? 2 : 0);          // at the limit it would come and go
    if (below("critical", cfg.critical)) add("critical", true, tt("BATTERY CRITICAL: {n} %", { n: b }), [N_("Battery critical, {n} percent"), { n: b }]);
    else if (below("low", cfg.low)) add("low", false, tt("Battery low: {n} %", { n: b }), [N_("Battery low, {n} percent"), { n: b }]);
    return out;
  }

  /** What has happened since the last answer of the server */
  function events(st) {
    const key = (m) => `${m.t}|${m.text}`, list = st.messages || [];
    const fresh = messages ? list.filter((m) => !messages.has(key(m))) : [];          // after loading the page: nothing old
    messages = new Set(list.map(key));
    const n = st.foreign_mode?.n ?? 0, mode = foreign !== undefined && n > foreign ? st.foreign_mode : null;
    foreign = n;
    if (!(now - mem.armedAt < LANDED_MS)) return [];
    const out = fresh.map((m) => [m, classify(m)]).filter(([, c]) => c)
      .map(([m, [critical, say]]) => ({ id: `msg:${m.text}`, critical, text: m.text, say: [say] }));
    if (mode) out.push({ id: "mode", critical: false, renew: true, text: tt("Mode changed: {from} → {to} (not from this screen)", mode),
      say: [N_("Mode {to}"), { to: mode.to.replace(/_/g, " ") }] });
    return out;
  }

  function update() {
    now = performance.now();
    const st = S.st, age = S.lastOk ? (now - S.lastOk) / 1000 : 0;
    if (!st || st.replay) { forget(); messages = null; foreign = undefined; return render(); }
    if (age > SERVER_S) mem.down = true;
    else if (st.connected) {
      const t = st.telemetry || {};
      mem.down = false; mem.armed = !!st.armed;
      if (st.armed) mem.armedAt = now;
      mem.gps ||= t.fix >= 3; mem.ekf ||= t.ekf_ok === true;
    } else if (st.link_age_s == null && !(mem.down && mem.armed)) forget();          // disconnected on purpose

    for (const e of events(st)) {
      const old = alarms.get(e.id);
      if (old && !e.renew && now - old.seen < EVENT_MS) old.seen = now;          // the vehicle repeats itself
      else alarms.set(e.id, { ...e, event: true, since: now, seen: now });
    }
    for (const c of mem.armed ? conditions(st, age) : []) {
      const old = alarms.get(c.id);
      alarms.set(c.id, { since: now, ...old, ...c, seen: now });
    }
    for (const [id, a] of alarms) if (now - a.seen > (a.event ? (a.critical && !a.acked ? Infinity : EVENT_MS) : mem.armed ? SAME_MS : 0)) alarms.delete(id);
    const past = [...alarms].filter(([, a]) => a.event && !a.acked);
    for (const [id] of past.filter(([, a]) => !a.critical).slice(0, -4)) alarms.delete(id);
    for (const [id] of past.slice(0, -12)) alarms.delete(id);          // critical ones wait for the operator, but the map must stay visible

    announce();
    render();
  }

  const lasting = (a) => now - a.since >= (a.after ?? 0);          // a short glitch is no alarm
  function announce() {
    const loud = [...alarms.values()].filter((a) => !a.acked && lasting(a) && (a.event ? now - a.seen < EVENT_MS : a.seen === now));
    const due = (a, field, ms) => a[field] === undefined || (a.critical && now - a[field] >= ms);
    const tone = loud.filter((a) => due(a, "toneAt", REPEAT_MS)), say = loud.filter((a) => due(a, "sayAt", SAY_MS));
    if (tone.length) {
      sound.tone(loud.some((a) => a.critical) ? "critical" : "notice");
      for (const a of loud) a.toneAt = now;
    }
    if (say.length) {
      speech ??= { at: now + 600, phrases: [], urgent: false };          // after the tone
      for (const { say: s } of say.sort((a, b) => b.critical - a.critical || (a.say[0] === SOMETHING) - (b.say[0] === SOMETHING))) if (!speech.phrases.some(([known]) => known === s[0])) speech.phrases.push(s);
      speech.urgent ||= say.some((a) => a.critical);
      for (const a of say) a.sayAt = now;
    }
    if (speech && now >= speech.at) { sound.say(speech.phrases, speech.urgent); speech = null; }          // no timer: a page in the background gets none
  }

  function render() {
    const shown = [...alarms.values()].filter((a) => lasting(a) && !(a.event && a.acked) && !(a.banner && a.seen !== now)).sort((a, b) => b.critical - a.critical || a.since - b.since);
    const open = shown.some((a) => !a.acked), silent = !cfg.sound || sound.blocked();
    const named = shown.some((a) => a.event && /failsafe/i.test(a.text));          // "Battery Failsafe" says more than "FAILSAFE"
    const chips = shown.filter((a) => !a.banner && !(named && a.id === "failsafe"));
    strip.hidden = !open && !chips.length;
    patch(strip, chips.map((a) => `<span class="al ${a.critical ? "crit" : "warn"} ${a.acked ? "acked" : ""}">${esc(a.text)}</span>`).join("")
      + (open && silent ? `<span class="al-note">🔇 ${cfg.sound ? tt("click anywhere to turn the sound on") : tt("sound is off")}</span>` : "")
      + (open ? `<button type="button" class="small">${tt("Acknowledge")}</button>` : ""));
    button.textContent = silent ? "🔇" : "🔊";
    button.classList.toggle("warn", silent);
    button.title = !cfg.sound ? tt("The alarm sound is off. Click to turn it on") : silent ? tt("The browser plays no sound before the first click on this page")
      : tt("The alarm sound is on. Click to turn it off");
  }

  strip.addEventListener("click", (e) => {
    if (!e.target.closest("button")) return;
    if (alarms.has("restart")) forget();
    for (const a of alarms.values()) if (lasting(a)) a.acked = true;
    speech = null; globalThis.speechSynthesis?.cancel();
    render();
  });
  const store = () => { saveJSON(KEY, cfg); render(); };
  button.onclick = async () => {
    if (!cfg.sound || !sound.justWoken()) cfg.sound = !cfg.sound;          // else: this click has just made the browser play sounds
    store();
    if (!cfg.sound) return globalThis.speechSynthesis?.cancel();
    await sound.wake(); sound.tone("notice"); render();
  };

  /** Settings > Alarms */
  function settings(el) {
    const v = sound.voice();
    const note = !v ? tt("This browser has no voice: only the tones are played.")
      : !v.lang.toLowerCase().startsWith(LANG) ? tt("This browser has no voice for this language: the alarms are spoken in English.") : tt("Voice: {name}", { name: v.name });
    const box = (k, text) => `<label class="chk"><input type="checkbox" data-al="${k}" ${cfg[k] ? "checked" : ""}> ${text}</label>`;
    const limit = (k, text) => `<label>${text}</label><input type="number" data-al="${k}" min="5" max="90" value="${cfg[k]}">`;
    el.innerHTML = `<p class="help">${tt("Alarms sound while the vehicle is ARMED: link lost, failsafe, geofence, GPS, EKF, battery, critical messages and mode changes that did not come from this screen.")}</p>
      ${box("sound", tt("Alarm sound"))}${box("voice", tt("Also speak the alarm"))}<p class="help">${esc(note)}</p>
      <div class="set-grid">${limit("low", tt("Battery low below (%)"))}${limit("critical", tt("Battery critical below (%)"))}</div>
      <button type="button" class="ghost" id="al-test">${tt("Test the sound")}</button>`;
    el.onclick = (e) => { if (e.target.id === "al-test") sound.wake().then(() => { sound.tone("critical"); speech = { at: performance.now() + 600, phrases: [[N_("Alarm test")]], urgent: true }; }); };
    el.onchange = (e) => {
      const k = e.target.dataset.al;
      if (!k) return;
      cfg[k] = e.target.type === "checkbox" ? e.target.checked : Number(e.target.value);
      saveJSON(KEY, cfg); Object.assign(cfg, readConfig());          // out of range: back to the default
      store(); settings(el);
    };
  }
  render();
  return { update, settings };
}
