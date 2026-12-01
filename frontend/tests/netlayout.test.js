// Run: node frontend/tests/netlayout.test.js
const ts = require("typescript"), fs = require("fs"), assert = require("assert");
const load = (f) => { const m = { exports: {} };
  new Function("module", "exports", ts.transpileModule(fs.readFileSync(__dirname + "/../lib/" + f, "utf8"), { compilerOptions: { module: "commonjs" } }).outputText)(m, m.exports); return m.exports; };
const { networkLayout, sequenceLayout, wrapLabel, stripNumber, NODE_R } = load("netlayout.ts");
const { focusIndex } = load("whiteboard.ts");

assert.deepStrictEqual(wrapLabel("Web server", 16), ["Web server"]);
assert.deepStrictEqual(wrapLabel("Customer relationship database", 16), ["Customer", "relationship da\u2026"], "a long second line is cut with an ellipsis");
assert.strictEqual(wrapLabel("a b c d e f g h i j k l m n o p q r s t", 8).length, 2, "never more than two lines");
assert.strictEqual(stripNumber("3. Check it"), "Check it");

const node = (id, label, type, boundary = false) => ({ id, label, type, boundary });
const net = { kind: "network", title: "t", steps: [], columns: [], rows: [], center: "", branches: [], zones: [
  { label: "Internet", trust: "untrusted", nodes: [node("u", "Users", "user")] },
  { label: "DMZ", trust: "dmz", nodes: [node("fw", "Firewall", "firewall", true), node("web", "Web", "server")] },
  { label: "Internal", trust: "trusted", nodes: [node("db", "DB", "database")] },
], links: [
  { from: "u", to: "fw", label: "HTTPS", direction: "one", style: "solid" },
  { from: "web", to: "db", label: "", direction: "both", style: "dashed" },
  { from: "u", to: "ghost", label: "", direction: "one", style: "solid" },
] };
const L = networkLayout(net);
assert.strictEqual(L.zones.length, 3);
assert(L.zones[0].x < L.zones[1].x && L.zones[1].x < L.zones[2].x, "zones run left to right");
assert.strictEqual(L.nodes.length, 4);
const by = Object.fromEntries(L.nodes.map((n) => [n.id, n]));
assert.strictEqual(by.fw.x, L.zones[1].x, "a boundary device sits on the left edge of its zone");
assert(by.web.x > L.zones[1].x && by.web.x < L.zones[1].x + L.zones[1].w, "other devices sit inside it");
assert.strictEqual(L.links.length, 2, "a link to something not drawn is skipped");
assert(L.links.every((l) => Number.isFinite(l.x1 + l.y1 + l.x2 + l.y2)));
assert(L.width > 0 && L.height > L.zones[0].h);
for (const n of L.nodes) assert(n.y > L.zones[0].y && n.y < L.zones[0].y + L.zones[0].h, "devices stay inside the zone height");
assert.deepStrictEqual(L.nodes.map((n) => n.id), ["u", "fw", "web", "db"], "node order matches the focus order");

// the coach's words point at the right device while reading aloud
assert.strictEqual(focusIndex(net, "the firewall filters traffic".split(" "), 1), 1);

const seq = { kind: "sequence", title: "", steps: [], columns: [], rows: [], center: "", branches: [], actors: [
  { id: "c", label: "Browser", type: "laptop" }, { id: "s", label: "Server", type: "server" }],
  messages: [{ from: "c", to: "s", label: "1. Hello there", style: "solid" }, { from: "s", to: "s", label: "Think", style: "solid" },
             { from: "s", to: "c", label: "Reply", style: "dashed" }, { from: "x", to: "c", label: "bad", style: "solid" }] };
const S = sequenceLayout(seq);
assert.strictEqual(S.actors.length, 2);
assert.strictEqual(S.messages.length, 3, "messages from unknown actors are skipped");
assert(S.messages[0].y < S.messages[1].y && S.messages[1].y < S.messages[2].y, "messages run top to bottom in order");
assert.strictEqual(S.messages[0].lines[0], "Hello there", "the leading number is stripped (the picture numbers them)");
assert(S.messages[1].self && S.messages[2].x1 > S.messages[2].x2, "a reply points back toward the first actor");
assert(S.height > S.messages[2].y);
console.log("netlayout ok");
