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

// The pointer follows the coach through a drawing: the box named most recently, and the line inside it.
const { focusAt } = load("whiteboard.ts");
const gov = { kind: "matrix", title: "g", steps: [], columns: [], rows: [], center: "", branches: [], axes: ["a", "b"], quadrants: [
  { label: "Policy", items: ["Who owns each access decision?", "What requires approval?"] },
  { label: "Access Reviews", items: ["Certification campaigns", "Rubber-stamp detection"] },
  { label: "Audit & Reporting", items: ["Control effectiveness metrics", "Board-level reporting"] },
] };
const say = (t) => t.split(" ");
const sp = say("Start with policy. Who owns each access decision matters. Access reviews come next. Certification campaigns are not enough. Rubber-stamp detection catches approvals. Back to policy for a moment.");
const at = (w) => sp.findIndex((x) => x.toLowerCase().startsWith(w));
assert.strictEqual(focusAt(gov, sp, 0).part, -1, "nothing is pointed at before anything is mentioned");
assert.deepStrictEqual(focusAt(gov, sp, at("policy.")), { part: 0, item: -1 });
assert.strictEqual(focusAt(gov, sp, at("owns")).item, -1, "one word of a bullet is not enough");
assert.strictEqual(focusAt(gov, sp, at("decision")).item, 0, "the bullet being discussed is lit once two of its words are heard");
assert.strictEqual(focusAt(gov, sp, at("reviews")).part, 1, "'access' alone does not decide; 'reviews' does");
assert.deepStrictEqual(focusAt(gov, sp, at("detection")), { part: 1, item: 1 });
assert.strictEqual(focusAt(gov, sp, sp.length - 1).part, 0, "going back to an earlier box moves the pointer back");
// A box whose label is never said is still found by its own detail words.
const sp2 = say("Reporting to the board matters, and control effectiveness metrics show whether it works");
assert.strictEqual(focusAt(gov, sp2, sp2.length - 1).part, 2);
// One common word must not move the pointer: "access" is said all the time while the coach is still on policy.
const sp3 = say("Start with policy. Governance begins with written rules. Who is allowed to approve access to a sensitive system? How quickly must access be removed? How often must access be reviewed? Without documented policy there is nothing to audit against.");
for (let i = 3; i < sp3.length; i++) assert.strictEqual(focusAt(gov, sp3, i).part, 0, `still on policy at word ${i} (${sp3[i]})`);
// A real stretch of the governance lesson: the pointer should move only when the coach moves on.
const gov5 = { kind: "matrix", title: "g", steps: [], columns: [], rows: [], center: "", branches: [], axes: ["a", "b"], quadrants: [
  { label: "Policy", items: ["Who owns each access decision?", "What requires approval?", "How long can access sit unreviewed?"] },
  { label: "Access Reviews", items: ["Certification campaigns", "Exception tracking", "Rubber-stamp detection"] },
  { label: "Audit & Reporting", items: ["Control effectiveness metrics", "Open findings tracking", "Board-level reporting"] },
  { label: "Segregation of Duties", items: ["Conflicting role detection", "SoD rule enforcement", "Compensating controls"] },
  { label: "Risk & Exceptions", items: ["Documented risk acceptance", "Remediation tracking", "Escalation paths"] } ] };
const lesson = say("Start with policy. Governance begins with written rules. Who is allowed to approve access to a sensitive system? How quickly must a terminated employee's access be removed? How often must access be reviewed? Without documented policy, there's nothing to audit against. You can't measure compliance with a rule that doesn't exist. Access reviews sit at the center of governance in practice. And here's the thing most people miss: running a certification campaign isn't enough. Governance asks whether the reviews were meaningful. A system owner who clicks approve on 200 accounts in four minutes without reading them has technically completed the review. Governance catches that pattern and flags it as a control weakness. At the Federal Reserve, when you ran certification campaigns and tracked exceptions, that was governance work, not just operational work. Segregation of duties is where governance intersects directly with SOX.");
const order = []; for (let i = 0; i < lesson.length; i++) { const p = focusAt(gov5, lesson, i).part; if (order[order.length - 1] !== p) order.push(p); }
assert.deepStrictEqual(order, [-1, 0, 1, 3], "policy, then access reviews, then segregation of duties, with no jumping in between: " + order);
// A concept map's centre names the whole lesson; saying it again must never pull the pointer back to the header.
const iam = { kind: "map", title: "m", steps: [], columns: [], rows: [], center: "IAM Governance", branches: [
  { label: "Policy", items: ["Who owns each access decision?", "What requires approval?"] },
  { label: "Access Reviews", items: ["Certification campaigns", "Exception tracking"] },
  { label: "Segregation of Duties", items: ["Conflicting role detection", "SoD rule enforcement"] } ] };
const talk = say("Governance begins with policy. Governance asks whether reviews were meaningful. Governance defines those rules. Segregation of duties is where governance intersects with SOX. The core idea is that no single person should approve. Governance defines conflicting role combinations, and governance either enforces them or needs a compensating control.");
const seen = new Set(); for (let i = 0; i < talk.length; i++) seen.add(focusAt(iam, talk, i).part);
assert(!seen.has(0), "never the centre: " + [...seen]);
assert.strictEqual(focusAt(iam, talk, talk.length - 1).part, 3, "stays on segregation of duties while governance is said again");
console.log("whiteboard focus ok");
