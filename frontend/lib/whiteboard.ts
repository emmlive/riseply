import type { CareerCoachVisual } from "@/lib/api";
import type { DiagramCue } from "@/lib/diagramcues";

// Which part of the drawing the coach is talking about right now.
//
// The board is read as a list of parts (steps, rows, branches, bars, quadrants).
// Each part is matched to the first moment the spoken words mention it, using
// the longest word of its label (4+ letters). As the voice moves on, the board
// points at the last part that has been mentioned. If the coach never names any
// part, the pointer simply follows progress through the words.

function parts(v: CareerCoachVisual): string[] {
  switch (v.kind) {
    case "flow": case "cycle": case "layers": return v.steps.map((s) => s.label);
    case "compare": return v.rows.map((r) => r.label);
    case "map": return [v.center, ...v.branches.map((b) => b.label)];
    case "matrix": return (v.quadrants ?? []).map((q) => q.label);
    case "chart": return (v.bars ?? []).map((b) => b.label);
    case "network": return (v.zones ?? []).flatMap((z) => z.nodes.map((n) => n.label));
    case "sequence": return (v.messages ?? []).map((m) => m.label.replace(/^\s*\(?\d+[.):]\s*/, ""));
  }
  return [];
}

const norm = (w: string) => w.toLowerCase().replace(/[^\p{L}\p{N}]/gu, "");

const SKIP = new Set(["with", "from", "that", "this", "your", "into", "about", "over", "have", "what", "when", "they", "them", "their", "each", "and", "the"]);

/** The words of a phrase worth listening for: 4+ letters, shortened a little so "loops" finds "loop". */
function stems(text: string): string[] {
  const out = text.split(/\s+/).map(norm).filter((w) => w.length >= 4 && !SKIP.has(w)).map((w) => (w.length > 5 ? w.slice(0, w.length - 1) : w));
  return Array.from(new Set(out));
}

/** Lines of detail under each part (bullets, cells, a step's detail), used to recognise the part when its label is not said. */
function details(v: CareerCoachVisual): string[][] {
  switch (v.kind) {
    case "flow": case "cycle": case "layers": return v.steps.map((s) => (s.detail ? [s.detail] : []));
    case "compare": return v.rows.map((r) => r.cells ?? []);
    case "map": return [[], ...v.branches.map((b) => b.items ?? [])];
    case "matrix": return (v.quadrants ?? []).map((q) => q.items ?? []);
  }
  return [];
}

/**
 * The most recent spoken word, at or before `upTo`, that completes a mention: `need` different
 * keys heard within `win` words of each other (one key is enough when `need` is 1). Asking for
 * two words ("access" + "reviews") is what stops one common word from pulling the pointer around.
 */
const FILLER = new Set(["and", "of", "the", "a", "an", "to", "for", "in", "on", "or"]);

function strongHit(words: string[], keys: string[], upTo: number, need: number, win: number, phrase = false): number {
  if (!keys.length) return -1;
  const want = Math.min(need, keys.length);
  for (let i = Math.min(upTo, words.length - 1); i >= 0; i--) {
    const k = keys.find((x) => words[i].startsWith(x));
    if (!k) continue;
    if (want <= 1) return i;
    const seen = new Set<string>([k]);
    if (phrase) {
      // A name said as a name: its words one right after another ("access reviews", "audit and reporting"),
      // not just near each other ("access ... be reviewed").
      for (let j = i - 1; j >= 0; j--) {
        if (FILLER.has(words[j])) continue;
        const kk = keys.find((x) => words[j].startsWith(x));
        if (!kk) break;
        seen.add(kk);
      }
    } else {
      for (let j = Math.max(0, i - win); j < i; j++) {
        const kk = keys.find((x) => words[j].startsWith(x));
        if (kk) seen.add(kk);
      }
    }
    if (seen.size >= want) return i;
  }
  return -1;
}

/** Drops keys the coach says all the time (they say nothing about where we are), unless nothing else is left. */
function rare(words: string[], keys: string[]): string[] {
  const limit = Math.max(5, Math.round(words.length * 0.04));
  const kept = keys.filter((k) => words.filter((w) => w.startsWith(k)).length <= limit);
  return kept.length ? kept : keys;
}

/**
 * Which part of the drawing the coach is on, and which line inside it.
 * A part is recognised by the words of its own label (words that other parts also use are
 * ignored, so "access" does not point at everything), or failing that by words only its
 * details use. The part pointed at is the one mentioned most recently, so going back to an
 * earlier box moves the pointer back. `item` is the bullet or cell of that part mentioned
 * since the part itself was named, or -1.
 */
export function focusAt(v: CareerCoachVisual, spoken: string[], at: number): { part: number; item: number } {
  const labels = parts(v);
  const none = { part: -1, item: -1 };
  if (!labels.length || at < 0 || !spoken.length) return none;
  const words = spoken.map(norm);
  const labelKeys = labels.map(stems);
  const count = new Map<string, number>();
  labelKeys.forEach((ks) => ks.forEach((k) => count.set(k, (count.get(k) ?? 0) + 1)));
  const own = labelKeys.map((ks) => { const u = ks.filter((k) => count.get(k) === 1); return u.length ? u : ks; });

  const det = details(v);
  const detKeys = labels.map((_, i) => stems((det[i] ?? []).join(" ")));
  const detCount = new Map<string, number>();
  detKeys.forEach((ks) => ks.forEach((k) => detCount.set(k, (detCount.get(k) ?? 0) + 1)));
  const detOwn = detKeys.map((ks, i) => ks.filter((k) => detCount.get(k) === 1 && !count.has(k) && !own[i].includes(k)));

  const ownR = own.map((k) => rare(words, k));
  const detR = detOwn.map((k) => rare(words, k));
  // A part is recognised by its own name (two of its words when the name has several) or by two of
  // the words only its details use. One stray word is not enough.
  const hit = (i: number, upTo: number) =>
    Math.max(strongHit(words, ownR[i], upTo, ownR[i].length > 1 ? 2 : 1, 6, true), strongHit(words, detR[i], upTo, 2, 10));
  // A map's centre is the topic of the whole lesson ("IAM Governance"): its words are said all the
  // time, so it is never chosen from words (that is what made the pointer fly back to the header).
  const skip = v.kind === "map" ? 0 : -1;
  const ever = labels.map((_, i) => (i === skip ? -1 : hit(i, words.length - 1)));
  if (ever.every((h) => h < 0)) {
    return { part: Math.min(labels.length - 1, Math.floor((at / Math.max(1, spoken.length)) * labels.length)), item: -1 };
  }
  let part = -1, best = -1;
  labels.forEach((_, i) => { const h = i === skip ? -1 : hit(i, at); if (h >= 0 && h >= best) { best = h; part = i; } });
  if (part < 0) return none;

  let item = -1;
  const lines = det[part] ?? [];
  if (lines.length > 1) {
    const ks = lines.map(stems);
    const c = new Map<string, number>();
    ks.forEach((k) => k.forEach((w) => c.set(w, (c.get(w) ?? 0) + 1)));
    let bestItem = -1;
    ks.forEach((k, j) => {
      const u = k.filter((w) => c.get(w) === 1);
      const h = strongHit(words, rare(words, u.length ? u : k), at, 2, 8);
      if (h >= best && h >= bestItem) { bestItem = h; item = j; }
    });
  }
  return { part, item };
}

/** Index of the part to point at, or -1 for none yet. `spoken` = words as read aloud, `at` = word number reached. */
export function focusIndex(v: CareerCoachVisual, spoken: string[], at: number): number {
  return focusAt(v, spoken, at).part;
}

/**
 * Where the coach's own follow-along tags say the explanation is, at on-screen word `cur`.
 * Returns null when there are no usable tags (the caller falls back to listening for
 * words), and {-1,-1} when tags exist but the first one has not been reached yet.
 * A tag that points past the end of the drawing is ignored.
 */
export function cueFocus(v: CareerCoachVisual, cues: DiagramCue[], cur: number): { part: number; item: number } | null {
  const n = parts(v).length;
  const det = details(v);
  const ok = cues.filter((c) => c.part < n);
  if (!ok.length) return null;
  let hit: DiagramCue | null = null;
  for (const c of ok) if (c.word <= cur) hit = c;
  if (!hit) return { part: -1, item: -1 };
  const lines = (det[hit.part] ?? []).length;
  return { part: hit.part, item: hit.item >= 0 && hit.item < lines ? hit.item : -1 };
}
