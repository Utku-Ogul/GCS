// PARAMETRELER sekmesi (Mission Planner "Full Parameter List" karşılığı), sahada elle parametre değiştirmek için.
// Değişiklikler hemen yazılmaz: önce bekleyen listeye girer (sarı), "Değişiklikleri yaz" ile eski → yeni gözden
// geçirilip tek seferde yazılır. Dosyadan yüklenen değerler de yalnız bekleyen değişiklik olur.
import { $, esc, loadJSON, saveJSON } from "./util.js";

export function initParams(C) {
  const { S, api, toast } = C;
  const P = {
    list: [],                 // [{name, value, h, u, r, v}]
    byName: new Map(),
    pending: new Map(),       // name -> yeni değer
    favs: new Set((() => { const f = loadJSON("gcs-param-favs", []); return Array.isArray(f) ? f.filter((x) => typeof x === "string") : []; })()),
    writing: false,
    group: "",
    loadedKey: null,
  };
  const fmt = (v) => String(+Number(v).toPrecision(7));
  const range = (p) => (Array.isArray(p.r) && p.r.length >= 2 ? [Number(p.r[0]), Number(p.r[1])] : null);
  const outOfRange = (p, v) => { const r = range(p); return r && (v < r[0] || v > r[1]); };
  const groupOf = (n) => n.split("_")[0].replace(/\d+$/, "") || n;

  async function load(force = false) {
    if (!S.st?.connected) { P.list = []; render(); return; }
    try {
      P.list = await api("/api/vehicle/params");
      P.byName = new Map(P.list.map((p) => [p.name, p]));
      for (const n of [...P.pending.keys()]) if (!P.byName.has(n)) P.pending.delete(n);
      render();
      if (force) toast(`${P.list.length} parametre okundu`, "ok");
    } catch (e) { toast(e.message, "err"); }
  }

  function filtered() {
    const q = $("#pv-q").value.trim().toUpperCase();
    const onlyMod = $("#pv-mod").checked, onlyFav = $("#pv-fav").checked;
    return P.list.filter((p) =>
      (!P.group || groupOf(p.name) === P.group) &&
      (!onlyMod || P.pending.has(p.name)) &&
      (!onlyFav || P.favs.has(p.name)) &&
      (!q || p.name.includes(q) || (p.h || "").toUpperCase().includes(q)));
  }

  function renderGroups() {
    const counts = new Map();
    for (const p of P.list) { const g = groupOf(p.name); counts.set(g, (counts.get(g) || 0) + 1); }
    const pend = new Set([...P.pending.keys()].map(groupOf));
    $("#pv-groups").innerHTML = `<button data-g="" class="${P.group ? "" : "on"}">Tümü <span>${P.list.length}</span></button>` +
      [...counts.entries()].sort().map(([g, n]) =>
        `<button data-g="${esc(g)}" class="${P.group === g ? "on" : ""} ${pend.has(g) ? "pend" : ""}">${esc(g)} <span>${n}</span></button>`).join("");
  }

  function valueCell(p) {
    const v = P.pending.has(p.name) ? P.pending.get(p.name) : p.value;
    if (p.v && typeof p.v === "object" && Object.keys(p.v).length) {
      const keys = Object.keys(p.v).sort((a, b) => Number(a) - Number(b));
      const known = keys.some((k) => Number(k) === Number(v));
      if (known) return `<select data-p="${esc(p.name)}">` +
        keys.map((k) => `<option value="${esc(k)}" ${Number(k) === Number(v) ? "selected" : ""}>${esc(k)}: ${esc(p.v[k])}</option>`).join("") + `</select>`;
      // değer listede yoksa (liste yalnız öneri): serbest sayı + öneriler
      const dl = `dl-${p.name}`;
      return `<input type="number" step="any" data-p="${esc(p.name)}" value="${esc(fmt(v))}" list="${esc(dl)}"><datalist id="${esc(dl)}">` +
        keys.map((k) => `<option value="${esc(k)}">${esc(p.v[k])}</option>`).join("") + `</datalist>`;
    }
    return `<input type="number" step="any" data-p="${esc(p.name)}" value="${esc(fmt(v))}">`;
  }

  function render() {
    renderGroups();
    const rows = filtered();
    const LIMIT = 500;
    const armed = !!S.st?.armed;
    $("#pv-info").innerHTML = !S.st?.connected ? "Araç bağlı değil."
      : !S.st?.params_complete ? "Parametre listesi araçtan okunuyor… (tamamlanınca yazma açılır)"
      : armed ? `<span class="warn">Araç ARM durumda: gövde/motor/sensör parametreleri yazılamaz, diğerleri onay ister.</span>`
      : `${rows.length} / ${P.list.length} parametre`;
    $("#pv-body").innerHTML = rows.slice(0, LIMIT).map((p) => {
      const pend = P.pending.has(p.name);
      const nv = pend ? P.pending.get(p.name) : p.value;
      const r = range(p);
      const bad = outOfRange(p, nv);
      return `<tr class="${pend ? "pend" : ""} ${bad ? "bad" : ""}">
        <td class="fav"><button data-fav="${esc(p.name)}" class="${P.favs.has(p.name) ? "on" : ""}" title="Favori">★</button></td>
        <td class="nm">${esc(p.name)}</td>
        <td class="val">${valueCell(p)}${pend ? `<div class="old">eski: ${esc(fmt(p.value))}</div>` : ""}</td>
        <td class="un">${esc(p.u || "")}</td>
        <td class="rg">${r ? `${fmt(r[0])} … ${fmt(r[1])}` : ""}</td>
        <td class="ds">${esc(p.h || "")}${bad ? ` <b class="warn">· aralık dışı</b>` : ""}</td></tr>`;
    }).join("") + (rows.length > LIMIT ? `<tr><td colspan="6" class="help">İlk ${LIMIT} sonuç — grup seçin ya da arayın.</td></tr>` : "")
      + (!rows.length ? `<tr><td colspan="6" class="help">${P.list.length ? "Eşleşen parametre yok." : "Parametre yok — araca bağlanın."}</td></tr>` : "");
    const n = P.pending.size;
    $("#pv-write").textContent = `Değişiklikleri yaz (${n})`;
    if (!P.writing) $("#pv-write").disabled = !n || !S.st?.connected || !S.st?.params_complete;   // yazarken ikinci tık yok (#24)
    $("#pv-undo").disabled = !n;
  }

  function setPending(name, raw) {
    const p = P.byName.get(name); if (!p) return;
    const v = Number(raw);
    if (raw === "" || !Number.isFinite(v)) { toast(`${name}: geçerli bir sayı girin`, "err"); return render(); }
    if (Math.abs(v - p.value) < 1e-7 * Math.max(1, Math.abs(p.value))) P.pending.delete(name);
    else P.pending.set(name, v);
    render();
  }

  // ---------------------------------------------------------------- olaylar
  $("#pv-q").addEventListener("input", render);
  $("#pv-mod").addEventListener("change", render);
  $("#pv-fav").addEventListener("change", render);
  $("#pv-groups").addEventListener("click", (e) => {
    const b = e.target.closest("button"); if (!b) return;
    P.group = b.dataset.g; render();
  });
  $("#pv-body").addEventListener("change", (e) => { const n = e.target.dataset.p; if (n) setPending(n, e.target.value); });
  $("#pv-body").addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target.dataset.p) e.target.blur(); });
  $("#pv-body").addEventListener("click", (e) => {
    const f = e.target.closest("[data-fav]")?.dataset.fav; if (!f) return;
    P.favs.has(f) ? P.favs.delete(f) : P.favs.add(f);
    saveJSON("gcs-param-favs", [...P.favs]); render();
  });
  $("#pv-undo").onclick = () => { if (confirm(`${P.pending.size} bekleyen değişiklik geri alınsın mı?`)) { P.pending.clear(); render(); } };
  $("#pv-reload").onclick = async () => {
    if (P.pending.size && !confirm("Bekleyen değişiklikler korunur; araçtaki değerler yeniden okunsun mu?")) return;
    try { await api("/api/vehicle/refresh", { method: "POST" }); toast("Parametreler araçtan yeniden okunuyor…", "ok"); P.loadedKey = null; }
    catch (e) { toast(e.message, "err"); }
  };

  $("#pv-write").onclick = async () => {
    const items = [...P.pending.entries()];
    if (!items.length) return;
    const lines = items.slice(0, 25).map(([n, v]) => `${n}: ${fmt(P.byName.get(n)?.value)} → ${fmt(v)}${outOfRange(P.byName.get(n), v) ? "  (ARALIK DIŞI)" : ""}`);
    const more = items.length > 25 ? `\n… ve ${items.length - 25} tane daha` : "";
    if (!confirm(`${items.length} parametre araca yazılacak:\n\n${lines.join("\n")}${more}\n\nOnaylıyor musunuz?`)) return;
    const btn = $("#pv-write"); btn.disabled = true; P.writing = true;
    let ok = 0; const fail = [];
    for (const [name, value] of items) {
      btn.textContent = `Yazılıyor… ${ok + fail.length + 1}/${items.length}`;
      try {
        const r = await api("/api/vehicle/param", { method: "POST", body: { name, value } });
        const p = P.byName.get(name); if (p) p.value = r.value;
        P.pending.delete(name); ok++;
      } catch (e) { fail.push(`${name}: ${e.message}`); }
    }
    P.writing = false;
    render();
    if (fail.length) toast(`${ok} yazıldı, ${fail.length} yazılamadı — ${fail.slice(0, 3).join(" · ")}`, "err");
    else toast(`${ok} parametre yazıldı ve araçtan doğrulandı`, "ok");
    if (["FRAME_CLASS", "FRAME_TYPE", "SERIAL", "CAN_", "GPS_TYPE", "BRD_", "INS_"].some((k) => items.some(([n]) => n.startsWith(k))))
      toast("Bazı değişiklikler otopilot yeniden başlatılınca etkin olur", "ok");
  };

  // ---------------------------------------------------------------- dosya (.param: AD,DEĞER — Mission Planner biçimi)
  $("#pv-save").onclick = () => {
    if (!P.list.length) return toast("Kaydedilecek parametre yok", "err");
    const text = `# GCS parametre dökümü ${new Date().toISOString()} · ${S.st?.firmware || ""}\n` +
      P.list.map((p) => `${p.name},${fmt(p.value)}`).join("\n") + "\n";
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([text], { type: "text/plain" }));
    a.download = `parametreler_${new Date().toISOString().slice(0, 16).replace(/[:T]/g, "")}.param`; a.click();
  };
  $("#pv-file").onchange = async (e) => {
    const f = e.target.files[0]; e.target.value = ""; if (!f) return;
    if (f.size > 2_000_000) return toast("Dosya çok büyük", "err");
    let changed = 0, same = 0; const unknown = [];
    for (const line of (await f.text()).split(/\r?\n/)) {
      const t = line.trim(); if (!t || t.startsWith("#")) continue;
      const m = t.match(/^([A-Za-z][A-Za-z0-9_]{0,15})[\s,=]+(-?[\d.eE+-]+)/); if (!m) continue;
      const name = m[1].toUpperCase(), v = Number(m[2]);
      const p = P.byName.get(name);
      if (!p) { unknown.push(name); continue; }
      if (!Number.isFinite(v)) continue;
      if (Math.abs(v - p.value) < 1e-7 * Math.max(1, Math.abs(p.value))) { same++; continue; }
      P.pending.set(name, v); changed++;
    }
    $("#pv-mod").checked = changed > 0; render();
    toast(`Dosya: ${changed} farklı değer bekleyen listeye alındı (henüz YAZILMADI), ${same} aynı` +
      (unknown.length ? `, ${unknown.length} bu araçta yok (${unknown.slice(0, 4).join(", ")}…)` : ""), changed ? "ok" : "err");
  };

  return {
    show() { const key = `${S.st?.firmware}|${S.st?.params_complete}`; if (key !== P.loadedKey) { P.loadedKey = key; load(); } else render(); },
    onTelemetry() {   // parametre listesi tamamlanınca / yeniden bağlanınca tazele
      if (!S.st?.connected && P.pending.size && P.list.length) {   // bağlantı koptu: başka araca bekleyenler gitmesin (#24)
        P.pending.clear(); P.list = []; toast("Bağlantı koptu — yazılmamış parametre değişiklikleri silindi", "err");
      }
      const key = `${S.st?.firmware}|${S.st?.params_complete}`;
      if (key !== P.loadedKey) { P.loadedKey = key; load(); }
    },
    pendingCount: () => P.pending.size,
  };
}
