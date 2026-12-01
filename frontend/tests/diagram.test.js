// Run: node frontend/tests/diagram.test.js
const ts = require("typescript"), fs = require("fs"), assert = require("assert");
const src = fs.readFileSync(__dirname + "/../lib/diagram.ts", "utf8");
const m = { exports: {} };
new Function("module", "exports", ts.transpileModule(src, { compilerOptions: { module: "commonjs" } }).outputText)(m, m.exports);
const { describeDiagram } = m.exports;

const items = [
  { id: "z1", kind: "zone", x: 0, y: 0, w: 300, h: 300, label: "Internal Network", note: "Trusted side", color: "green" },
  { id: "z2", kind: "zone", x: 400, y: 0, w: 300, h: 300, label: "Internet" },
  { id: "b1", kind: "box", x: 40, y: 100, w: 128, h: 46, label: "Bank Data Server", note: "Holds balances" },
  { id: "b2", kind: "box", x: 450, y: 100, w: 128, h: 46, label: "Mobile App" },
];
const out = describeDiagram(items, [
  { id: "l1", from: "b2", to: "b1", label: "HTTPS", note: "Only port 443", dir: "both", style: "dashed" },
  { id: "l2", from: "b1", to: "b2", label: "" },                         // an old link: no new fields
  { id: "l3", from: "b1", to: "b2", label: "", dir: "none" },
]);
assert(out.includes("Bank Data Server ↔ Mobile App") === false, "arrow runs from the first box named");
assert(out.includes('Mobile App ↔ Bank Data Server (HTTPS) [two-way, dashed]'), out);
assert(out.includes("Note: Only port 443"), out);
assert(out.includes('crosses between "Internet" and "Internal Network"'), out);
assert(out.includes("Bank Data Server → Mobile App"), "old links default to a one-way arrow");
assert(out.includes("Bank Data Server — Mobile App") && out.includes("no direction"), out);
assert(out.includes('My notes on the shapes:') && out.includes('Box "Bank Data Server": Holds balances') && out.includes('Zone "Internal Network": Trusted side'), out);
assert(out.includes('Zone "Internal Network" [marked green]'), out);
// nothing extra appears when there are no notes
const plain = describeDiagram([{ id: "b1", kind: "box", x: 0, y: 0, w: 128, h: 46, label: "A" }], []);
assert(!plain.includes("My notes") && !plain.includes("marked"));
console.log("ok");
