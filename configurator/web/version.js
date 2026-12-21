// Shows the application version (VERSION file + git build info from /api/version) in the header.
import { tt } from "./i18n.js";
export async function showVersion() {
  try {
    const r = await fetch("/api/version", { signal: AbortSignal.timeout(5000) });
    const v = await r.json();
    for (const el of document.querySelectorAll("[data-version]")) {
      el.textContent = `v${v.version}`;
      el.title = `${v.build}${v.branch ? ` · ${v.branch}` : ""}${v.release ? "" : tt(" (development build)")}`;
      el.classList.toggle("dev", !v.release);
    }
  } catch { /* version is informational only */ }
}
