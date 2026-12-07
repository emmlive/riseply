// Run: node frontend/tests/followalong.test.js
// The coach's [[at:N]] / [[at:N.M]] tags: found in the text, never shown or spoken, and used to pick the box.
const ts = require("typescript"), fs = require("fs"), assert = require("assert");
const cache = {};
const load = (f) => {
  if (cache[f]) return cache[f];
  const m = { exports: {} };
  const req = (name) => name.startsWith("@/lib/") ? load(name.slice(6) + ".ts") : require(name);
  new Function("module", "exports", "require", ts.transpileModule(fs.readFileSync(__dirname + "/../lib/" + f, "utf8"), { compilerOptions: { module: "commonjs" } }).outputText)(m, m.exports, req);
  return (cache[f] = m.exports);
};
const { layoutCoachText } = load("readalong.ts");
const { cleanForSpeech } = load("speech.ts");
const { cueFocus } = load("whiteboard.ts");
const { stripCues, parseCueTag } = load("diagramcues.ts");

assert.deepStrictEqual(parseCueTag("[[at:2.3]]"), { part: 1, item: 2 });
assert.deepStrictEqual(parseCueTag("[[at:4]]"), { part: 3, item: -1 });
assert.strictEqual(parseCueTag("[[at:0]]"), null);
assert.strictEqual(stripCues("a [[at:1]] b [[at:1.2]] c"), "a b c");

const text = "Here is the picture.\n[[at:1]] Start with **policy** first. [[at:1.2]] Approval is who says yes.\nThen [[at:2]] access reviews.";
const L = layoutCoachText(text);
assert.deepStrictEqual(L.words.join(" "), "here is the picture start with policy first approval is who says yes then access reviews");
assert.deepStrictEqual(L.cues, [{ word: 4, part: 0, item: -1 }, { word: 8, part: 0, item: 1 }, { word: 14, part: 1, item: -1 }]);
const shownText = L.lines.filter((l) => l.kind === "text").map((l) => l.parts.map((p) => p.toks.map((t) => t.s).join("")).join("")).join("|");
assert(!shownText.includes("[[") && !shownText.includes("  "), "tags leave no trace and no double spaces: " + shownText);
assert(shownText.startsWith("Here is the picture.|Start with policy first."), shownText);
assert(!/\[\[|\bat:/.test(cleanForSpeech(text)), "tags are not read aloud");
assert.strictEqual(cleanForSpeech(text), cleanForSpeech(stripCues(text)));

const v = { kind: "matrix", title: "g", steps: [], columns: [], rows: [], center: "", branches: [], axes: ["a", "b"], quadrants: [
  { label: "Policy", items: ["owns", "approval", "age"] }, { label: "Reviews", items: ["campaigns"] } ] };
assert.deepStrictEqual(cueFocus(v, L.cues, 0), { part: -1, item: -1 }, "before the first tag nothing is lit");
assert.deepStrictEqual(cueFocus(v, L.cues, 5), { part: 0, item: -1 });
assert.deepStrictEqual(cueFocus(v, L.cues, 9), { part: 0, item: 1 }, "the bullet being discussed");
assert.deepStrictEqual(cueFocus(v, L.cues, 15), { part: 1, item: -1 });
assert.strictEqual(cueFocus(v, [], 3), null, "no tags: the caller listens for words instead");
assert.strictEqual(cueFocus(v, [{ word: 1, part: 9, item: -1 }], 3), null, "a tag pointing past the drawing is ignored");
assert.deepStrictEqual(cueFocus(v, [{ word: 1, part: 1, item: 5 }], 3), { part: 1, item: -1 }, "a bullet that does not exist lights the box only");
console.log("follow-along ok");
