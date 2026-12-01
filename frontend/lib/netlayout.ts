import type { CareerCoachVisual } from "@/lib/api";

// Where everything goes in the coach's network and sequence pictures.
// Pure numbers in, numbers out (so it can be tested without a browser);
// components/NetworkDiagram.tsx turns these into SVG.

export const NODE_R = 26;                 // radius of an icon badge

/** Words wrapped to at most two lines of ~`max` characters (the rest is cut with an ellipsis). */
export function wrapLabel(text: string, max: number): string[] {
  const words = (text || "").trim().split(/\s+/).filter(Boolean);
  const lines: string[] = [];
  let cur = "";
  for (const w of words) {
    if (!cur) cur = w;
    else if ((cur + " " + w).length <= max) cur += " " + w;
    else { lines.push(cur); cur = w; }
  }
  if (cur) lines.push(cur);
  if (lines.length > 2) {
    const rest = lines.slice(1).join(" ");
    return [lines[0], rest.length > max ? rest.slice(0, Math.max(1, max - 1)).trimEnd() + "…" : rest];
  }
  return lines.length ? lines : [""];
}

export interface NetNode { id: string; label: string; type: string; boundary: boolean; zone: number; x: number; y: number }
export interface NetZone { label: string; trust: string; x: number; y: number; w: number; h: number }
export interface NetLink {
  x1: number; y1: number; x2: number; y2: number; mx: number; my: number; angle: number;
  label: string; direction: string; style: string;
}
export interface NetLayout { width: number; height: number; zones: NetZone[]; nodes: NetNode[]; links: NetLink[] }

const PAD = 14, HEAD = 40, ROW = 120;

export function networkLayout(v: CareerCoachVisual): NetLayout {
  const zs = v.zones ?? [];
  const n = Math.max(1, zs.length);
  const COLW = n >= 4 ? 124 : 150;
  const GAP = n >= 4 ? 70 : 100;
  const normals = zs.map((z) => z.nodes.filter((d) => !d.boundary));
  const edges = zs.map((z) => z.nodes.filter((d) => d.boundary));
  const rows = Math.max(1, ...normals.map((a) => a.length), ...edges.map((a) => a.length));
  const zoneH = HEAD + rows * ROW + 8;
  const midY = PAD + HEAD + (rows * ROW) / 2 - 12;       // labels hang below the badge, so lift the block a little

  const zones: NetZone[] = zs.map((z, i) => ({ label: z.label, trust: z.trust || "", x: PAD + i * (COLW + GAP), y: PAD, w: COLW, h: zoneH }));
  const placed = new Map<string, NetNode>();
  const nodes: NetNode[] = [];
  zs.forEach((z, i) => {
    const spot = (list: typeof z.nodes, d: (typeof z.nodes)[number], edge: boolean) => {
      const k = list.indexOf(d);
      const y = midY + (k - (list.length - 1) / 2) * ROW;
      const x = edge ? (i > 0 ? zones[i].x : zones[i].x + COLW) : zones[i].x + COLW / 2;
      return { x, y };
    };
    z.nodes.forEach((d) => {
      const p = spot(d.boundary ? edges[i] : normals[i], d, d.boundary);
      const node: NetNode = { id: d.id, label: d.label, type: d.type, boundary: d.boundary, zone: i, ...p };
      placed.set(d.id, node);
      nodes.push(node);
    });
  });

  // Where a link meets a node. Labels hang below the badge, so a link that
  // heads downward leaves from the side of the badge (or from under the label
  // when it runs straight down) instead of cutting through the words.
  const anchor = (node: NetNode, ux: number, uy: number) => {
    const cut = NODE_R + 4;
    if (uy > 0.35) {
      if (Math.abs(ux) < 0.3) return { x: node.x, y: node.y + NODE_R + 16 + 15 * wrapLabel(node.label, 16).length };
      const k = Math.hypot(ux, 0.35);
      return { x: node.x + (ux / k) * cut, y: node.y + (0.35 / k) * cut };
    }
    return { x: node.x + ux * cut, y: node.y + uy * cut };
  };
  const links: NetLink[] = [];
  for (const l of v.links ?? []) {
    const a = placed.get(l.from), b = placed.get(l.to);
    if (!a || !b) continue;
    const dx = b.x - a.x, dy = b.y - a.y, dist = Math.hypot(dx, dy);
    if (dist < 2 * NODE_R + 10) continue;
    const ux = dx / dist, uy = dy / dist;
    const p1 = anchor(a, ux, uy), p2 = anchor(b, -ux, -uy);
    if (Math.hypot(p2.x - p1.x, p2.y - p1.y) < 14) continue;
    links.push({
      x1: p1.x, y1: p1.y, x2: p2.x, y2: p2.y, mx: (p1.x + p2.x) / 2, my: (p1.y + p2.y) / 2,
      angle: Math.atan2(p2.y - p1.y, p2.x - p1.x), label: l.label, direction: l.direction, style: l.style,
    });
  }
  return { width: PAD * 2 + n * COLW + (n - 1) * GAP, height: PAD * 2 + zoneH, zones, nodes, links };
}

export interface SeqActor { id: string; label: string; type: string; x: number; y: number }
export interface SeqMessage {
  x1: number; x2: number; y: number; cx: number; lines: string[]; style: string; self: boolean;
  top: number; h: number;
}
export interface SeqLayout { width: number; height: number; actors: SeqActor[]; messages: SeqMessage[] }

/** "1. Hello" -> "Hello": the picture numbers the messages itself. */
export const stripNumber = (s: string) => s.replace(/^\s*\(?\d+[.):]\s*/, "");

export function sequenceLayout(v: CareerCoachVisual): SeqLayout {
  const acts = v.actors ?? [];
  const n = Math.max(1, acts.length);
  const SP = n <= 3 ? 240 : n === 4 ? 200 : 170;
  const side = PAD + 72;
  const actors: SeqActor[] = acts.map((a, i) => ({ id: a.id, label: a.label, type: a.type, x: side + i * SP, y: PAD + NODE_R + 2 }));
  const byId = new Map(actors.map((a) => [a.id, a]));
  const messages: SeqMessage[] = [];
  let cursor = actors[0] ? actors[0].y + NODE_R + 26 + 18 : 80;
  for (const m of v.messages ?? []) {
    const a = byId.get(m.from), b = byId.get(m.to);
    if (!a || !b) continue;
    const self = a === b;
    const span = self ? 150 : Math.abs(b.x - a.x);
    const lines = wrapLabel(stripNumber(m.label), Math.max(12, Math.floor((span - 36) / 6.8)));
    const y = cursor + 14 * lines.length + 14;
    const cx = self ? a.x + 34 + 60 : (a.x + b.x) / 2;
    messages.push({
      x1: a.x, x2: self ? a.x : b.x, y, cx, lines, style: m.style, self,
      top: y - 14 * lines.length - 18, h: 14 * lines.length + 34 + (self ? 18 : 0),
    });
    cursor = y + (self ? 40 : 22);
  }
  return { width: side * 2 + (n - 1) * SP, height: cursor + 16, actors, messages };
}
