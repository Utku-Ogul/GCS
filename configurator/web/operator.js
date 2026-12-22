// Who is in control: one browser controls the vehicle, others wait here until control is handed over or free.
// The same page opened through the observer door (another port) is read only and asks for the access code instead.
import { tt } from "./i18n.js";
import { $, api, esc, loadJSON, saveJSON, OBSERVER, setObserverSession, operatorName, tell } from "./util.js";

const NAME_KEY = "gcs-name";
const box = document.createElement("div");
box.className = "gate"; box.hidden = true;
const show = (html) => {
  if (box.dataset.html !== html) { box.innerHTML = `<div class="gate-card">${html}</div>`; box.dataset.html = html; }
  box.hidden = false;
};
const setName = (v) => saveJSON(NAME_KEY, v.trim().slice(0, 40).replace(/\p{Surrogate}/gu, ""));

export const operator = { st: null, onChange: null };

async function refresh() {
  try { operator.st = await api("/api/operator", { timeout: 3000 }); } catch { return; }      // no server: the link banner tells it
  render();
  operator.onChange?.(operator.st);
}

function render() {
  const o = operator.st;
  if (!o || o.you === "operator") { box.hidden = true; return; }
  show(`<h2>${o.free ? tt("Control is free") : tt("Someone else is in control")}</h2>
    <p>${o.free ? tt("Nobody is controlling the vehicle from this ground station right now.")
      : tt("{holder} controls the vehicle. You can take over after they hand over or release control.", { holder: `<b>${esc(o.holder || tt("Another browser"))}</b>` })}</p>
    <label>${tt("Your name (the operator sees it)")} <input id="gate-name" maxlength="40" value="${esc(loadJSON(NAME_KEY, ""))}"></label>
    <div class="gate-act"><button class="primary" id="gate-take" ${o.free ? "" : "disabled"}>${tt("Take control")}</button></div>
    <p class="help">${tt("To only watch from another computer, the operator can open the observer view under Settings > Security.")}</p>`);
}

box.addEventListener("change", (e) => { if (e.target.id === "gate-name") setName(e.target.value); });
box.addEventListener("click", async (e) => {
  if (e.target.id !== "gate-take") return;
  try { await api("/api/operator/take", { method: "POST", body: {} }); } catch (err) { tell(err.message); }
  refresh();
});

// ---------------------------------------------------------------- observer page
function askCode(msg = "") {
  if (!box.hidden) return;
  show(`<h2>${tt("Watch the flight")}</h2><p>${tt("Read only: nothing you do here reaches the vehicle.")}</p>
    <form id="gate-join"><label>${tt("Your name (the operator sees it)")} <input name="name" maxlength="40" value="${esc(operatorName())}"></label>
    <label>${tt("Access code (ask the operator)")} <input name="code" maxlength="12" autocomplete="off" required></label>
    <p class="bad" id="gate-err">${esc(msg)}</p>
    <div class="gate-act"><button class="primary">${tt("Watch")}</button></div></form>`);
}
box.addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = new FormData(e.target);
  setName(String(f.get("name")));
  try {
    const r = await api("/api/observe/join", { headers: { "X-GCS-Observer-Code": String(f.get("code")).trim().toUpperCase() } });
    setObserverSession(r.session);
    box.hidden = true;
  } catch (err) { $("#gate-err").textContent = err.message; }
});

export function initOperator() {
  document.body.append(box);
  if (OBSERVER) {
    window.addEventListener("gcs-refused", (e) => { if (e.detail === 401) askCode(); });
    return;
  }
  window.addEventListener("gcs-refused", (e) => { if (e.detail === 423 && (!operator.st || operator.st.you === "operator")) refresh(); });
  refresh();
  setInterval(refresh, 2000);
}
