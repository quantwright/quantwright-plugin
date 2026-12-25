// SPDX-License-Identifier: MIT
// Runs the template's own script against a tiny fake DOM, so the test needs no browser and no network.
const fs = require("fs");
const [, , htmlPath, cardPath] = process.argv;
const html = fs.readFileSync(htmlPath, "utf8");
const card = JSON.parse(fs.readFileSync(cardPath, "utf8"));
const script = /<script id="qw-render">([\s\S]*?)<\/script>/.exec(html)[1];
function mk(attrs) {
  const el = { attrs, textContent: "", innerHTML: "", hidden: attrs.hidden !== undefined };
  el.getAttribute = (k) => (k in attrs ? attrs[k] : null);
  el.setAttribute = (k, v) => { attrs[k] = v; };
  return el;
}
const els = [];
const re = /<([a-z0-9]+)((?:\s+[a-zA-Z0-9-]+(?:="[^"]*")?)*)\s*>/g;
let m;
while ((m = re.exec(html.split("<script")[0]))) {
  const attrs = {};
  m[2].replace(/([a-zA-Z0-9-]+)(?:="([^"]*)")?/g, (_, k, v) => { attrs[k] = v === undefined ? "" : v; });
  els.push(mk(attrs));
}
const sel = (s) => {
  if (s === "[data-qw]") return els.filter((e) => "data-qw" in e.attrs);
  if (s === "[data-chart]") return els.filter((e) => "data-chart" in e.attrs);
  if (s === "[data-qw-notice]") return els.filter((e) => "data-qw-notice" in e.attrs);
  if (s === "[data-section]") return els.filter((e) => "data-section" in e.attrs);
  if (s === "[data-charts]") return els.filter((e) => "data-charts" in e.attrs);
  if (s === "[data-mode2]") return els.filter((e) => "data-mode2" in e.attrs);
  if (s === "[data-regime]") return els.filter((e) => "data-regime" in e.attrs);
  return [];
};
const body = mk({});
const doc = { body, querySelectorAll: sel };
const g = {};
new Function("globalThis", script.replace("typeof window!==\"undefined\"?window:globalThis", "globalThis"))(g);
const out = g.QW.render(card, doc);
console.log(JSON.stringify({
  out,
  slots: Object.fromEntries(els.filter((e) => "data-qw" in e.attrs).map((e) => [e.attrs["data-qw"], e.textContent])),
  charts: Object.fromEntries(els.filter((e) => "data-chart" in e.attrs).map((e) => [e.attrs["data-chart"], e.innerHTML])),
  notice: (els.find((e) => "data-qw-notice" in e.attrs) || {}).textContent,
  mode: body.attrs["data-mode"],
  mode2_hidden: (els.find((e) => "data-mode2" in e.attrs) || {}).hidden,
}));
