import test from "node:test";
import assert from "node:assert/strict";
import { loadPage, reply } from "./helpers.mjs";

const HTML = '<span data-version="1"></span>';

test("release version is shown without the development mark", async () => {
  const { document, mod } = loadPage({ html: HTML, globals: { fetch: async () => reply({ version: "1.2.3", build: "v1.2.3", branch: "", release: true }) } });
  await (await mod("version.js")).showVersion();
  const el = document.querySelector("[data-version]");
  assert.equal(el.textContent, "v1.2.3");
  assert.equal(el.title, "v1.2.3");
  assert.equal(el.classList.contains("dev"), false);
});

test("development build is marked and translated", async () => {
  const { document, mod } = loadPage({ html: HTML, storage: { "gcs-lang": "tr" },
    globals: { fetch: async () => reply({ version: "1.2.3", build: "abc", branch: "main", release: false }) } });
  await (await mod("version.js")).showVersion();
  const el = document.querySelector("[data-version]");
  assert.ok(el.classList.contains("dev"));
  assert.ok(el.title.startsWith("abc · main"));
  assert.ok(!el.title.includes("development build"));
});

test("an unreachable server leaves the page as it is", async () => {
  const { document, mod } = loadPage({ html: HTML, globals: { fetch: async () => { throw new TypeError("network"); } } });
  await (await mod("version.js")).showVersion();
  assert.equal(document.querySelector("[data-version]").textContent, "");
});
