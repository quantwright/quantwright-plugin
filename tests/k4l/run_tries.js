// SPDX-License-Identifier: MIT
// Runs the template's script on a joined report with a tiny fake DOM holding only the tries tree's box and data block.
const fs = require("fs");
const [, , htmlPath, cardPath] = process.argv;
const html = fs.readFileSync(htmlPath, "utf8");
const script = /<script id="qw-render">([\s\S]*?)<\/script>/.exec(html)[1];
const data = /<script id="qw-tries" type="application\/json">([\s\S]*?)<\/script>/.exec(html);
const box = { innerHTML: "" };
const body = { setAttribute() {} };
const doc = {
  body,
  querySelectorAll: (s) => (s === "[data-qw-tries]" ? [box] : []),
  getElementById: (id) => (id === "qw-tries" && data ? { textContent: data[1] } : null),
};
const g = {};
new Function("globalThis", script.replace("typeof window!==\"undefined\"?window:globalThis", "globalThis"))(g);
const out = g.QW.render(JSON.parse(fs.readFileSync(cardPath, "utf8")), doc);
console.log(JSON.stringify({ tries: out.tries, html: box.innerHTML }));
