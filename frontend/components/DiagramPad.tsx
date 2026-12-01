"use client";

import { useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";
import { BOX_H, BOX_W, CANVAS_H, CANVAS_W, COLORS, DColor, DDir, DItem, DLink, MAX_ITEMS, NOTE_MAX, describeDiagram, edgePoint } from "@/lib/diagram";

// A drawing area inside a coach session. Add zones and boxes, drag them,
// connect them with one-way, two-way or plain lines, label and comment on
// everything, then send it to the coach as text. Undo and redo, duplicate,
// colors and dashed lines are there too. Works with a mouse, touch or the
// keyboard (arrow keys move the selected shape).
let uid = 0;
const nid = (p: string) => `${p}${++uid}`;
const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v));

export default function DiagramPad({ sessionId, onSend, onUseInReply, onSaveStudy, disabled }: {
  sessionId: number;
  onSend: (text: string) => void;
  onUseInReply: (text: string) => void;
  onSaveStudy: (text: string) => void;
  disabled?: boolean;
}) {
  const [items, setItems] = useState<DItem[]>([]);
  const [links, setLinks] = useState<DLink[]>([]);
  const [sel, setSel] = useState<{ type: "item" | "link"; id: string } | null>(null);
  const [connecting, setConnecting] = useState<string | null | false>(false); // false = off, null = pick source, id = pick target
  const [note, setNote] = useState("");
  const svg = useRef<SVGSVGElement>(null);
  const drag = useRef<{ id: string; mode: "move" | "size"; dx: number; dy: number } | null>(null);
  const labelEl = useRef<HTMLInputElement>(null);
  const [loaded, setLoaded] = useState(false);
  const [saveState, setSaveState] = useState<"" | "saving" | "saved" | "error">("");
  const dirty = useRef(false);
  // Undo / redo: a snapshot goes on the stack before each change. Typing in a
  // field counts as one change until the field loses focus.
  type Snap = { items: DItem[]; links: DLink[] };
  const past = useRef<Snap[]>([]);
  const future = useRef<Snap[]>([]);
  const typing = useRef(false);
  const dragFrom = useRef("");
  const [, bump] = useState(0);
  function snap() {
    past.current.push({ items, links });
    if (past.current.length > 60) past.current.shift();
    future.current = [];
    bump((n) => n + 1);
  }
  function snapTyping() { if (!typing.current) { snap(); typing.current = true; } }
  function undo() {
    const prev = past.current.pop();
    if (!prev) return;
    future.current.push({ items, links });
    setItems(prev.items); setLinks(prev.links); setSel(null); bump((n) => n + 1);
  }
  function redo() {
    const next = future.current.pop();
    if (!next) return;
    past.current.push({ items, links });
    setItems(next.items); setLinks(next.links); setSel(null); bump((n) => n + 1);
  }

  // The diagram belongs to the session: load it when the pad mounts, save it as it changes.
  useEffect(() => {
    let cancelled = false;
    api<{ items: DItem[]; links: DLink[]; note: string }>(`/career-coach/sessions/${sessionId}/diagram`)
      .then((d) => {
        if (cancelled) return;
        const nums = [...d.items, ...d.links].map((x) => Number(x.id.slice(1))).filter((n) => Number.isFinite(n));
        uid = Math.max(uid, ...nums, 0);
        setItems(d.items); setLinks(d.links); setNote(d.note || "");
      })
      .catch(() => {})
      .finally(() => { if (!cancelled) setLoaded(true); });
    return () => { cancelled = true; };
  }, [sessionId]);

  useEffect(() => {
    if (!loaded) return;
    if (!dirty.current) { dirty.current = true; return; }   // the first run is the load itself
    setSaveState("saving");
    const t = setTimeout(() => {
      api(`/career-coach/sessions/${sessionId}/diagram`, { method: "PUT", body: JSON.stringify({ items, links, note }) })
        .then(() => setSaveState("saved")).catch(() => setSaveState("error"));
    }, 1200);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [items, links, note]);

  const selItem = sel?.type === "item" ? items.find((i) => i.id === sel.id) : undefined;
  const selLink = sel?.type === "link" ? links.find((l) => l.id === sel.id) : undefined;

  function point(e: React.PointerEvent) {
    const m = svg.current!.getScreenCTM()!.inverse();
    const p = new DOMPoint(e.clientX, e.clientY).matrixTransform(m);
    return { x: p.x, y: p.y };
  }

  function add(kind: "zone" | "box") {
    if (items.length >= MAX_ITEMS) return;
    snap();
    const n = items.filter((i) => i.kind === kind).length;
    const w = kind === "zone" ? 300 : BOX_W, h = kind === "zone" ? 300 : BOX_H;
    const it: DItem = {
      id: nid(kind[0]), kind, w, h, label: "",
      x: clamp(kind === "zone" ? 20 + n * 340 : 60 + (n % 4) * 30, 0, CANVAS_W - w),
      y: clamp(kind === "zone" ? 50 : 100 + (n % 5) * 56, 0, CANVAS_H - h),
    };
    if (kind === "zone") { it.h = 330; }
    setItems((s) => (kind === "zone" ? [it, ...s] : [...s, it]));   // zones sit behind boxes
    setSel({ type: "item", id: it.id });
    setConnecting(false);
    setTimeout(() => labelEl.current?.focus(), 0);
  }

  function onDown(e: React.PointerEvent, it: DItem, mode: "move" | "size") {
    e.stopPropagation();
    if (connecting !== false && it.kind === "box" && mode === "move") {
      if (connecting === null) { setConnecting(it.id); setSel({ type: "item", id: it.id }); }
      else if (connecting !== it.id) {
        const id = nid("l");
        snap();
        setLinks((s) => [...s, { id, from: connecting, to: it.id, label: "", note: "", dir: "one", style: "solid" }]);
        setSel({ type: "link", id });
        setConnecting(false);
      }
      return;
    }
    (e.target as Element).setPointerCapture(e.pointerId);
    snap(); dragFrom.current = JSON.stringify(items);
    const p = point(e);
    drag.current = { id: it.id, mode, dx: p.x - (mode === "move" ? it.x : it.x + it.w), dy: p.y - (mode === "move" ? it.y : it.y + it.h) };
    setSel({ type: "item", id: it.id });
  }

  function onMove(e: React.PointerEvent) {
    const d = drag.current;
    if (!d) return;
    const p = point(e);
    setItems((s) => s.map((i) => {
      if (i.id !== d.id) return i;
      if (d.mode === "move") return { ...i, x: clamp(p.x - d.dx, 0, CANVAS_W - i.w), y: clamp(p.y - d.dy, 0, CANVAS_H - i.h) };
      return { ...i, w: clamp(p.x - d.dx - i.x, 90, CANVAS_W - i.x), h: clamp(p.y - d.dy - i.y, 70, CANVAS_H - i.y) };
    }));
  }

  // A click that moved nothing should not leave an empty step on the undo stack.
  function endDrag() {
    if (drag.current && JSON.stringify(items) === dragFrom.current) { past.current.pop(); bump((n) => n + 1); }
    drag.current = null;
  }

  function onKey(e: React.KeyboardEvent, it: DItem) {
    const step = e.shiftKey ? 30 : 10;
    const mv: Record<string, [number, number]> = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] };
    if (mv[e.key]) {
      e.preventDefault();
      const [dx, dy] = mv[e.key];
      snap();
      setItems((s) => s.map((i) => (i.id === it.id ? { ...i, x: clamp(i.x + dx, 0, CANVAS_W - i.w), y: clamp(i.y + dy, 0, CANVAS_H - i.h) } : i)));
    } else if (e.key === "Delete" || e.key === "Backspace") { e.preventDefault(); remove(); }
    else if (e.key === "Enter" || e.key === " ") { e.preventDefault(); setSel({ type: "item", id: it.id }); labelEl.current?.focus(); }
  }

  function remove() {
    if (!sel) return;
    snap();
    if (sel.type === "link") setLinks((s) => s.filter((l) => l.id !== sel.id));
    else { setItems((s) => s.filter((i) => i.id !== sel.id)); setLinks((s) => s.filter((l) => l.from !== sel.id && l.to !== sel.id)); }
    setSel(null);
  }

  function setLabel(v: string) {
    snapTyping();
    if (selItem) setItems((s) => s.map((i) => (i.id === selItem.id ? { ...i, label: v.slice(0, 60) } : i)));
    else if (selLink) setLinks((s) => s.map((l) => (l.id === selLink.id ? { ...l, label: v.slice(0, 60) } : l)));
  }

  function setShapeNote(v: string) {
    snapTyping();
    const note = v.slice(0, NOTE_MAX);
    if (selItem) setItems((s) => s.map((i) => (i.id === selItem.id ? { ...i, note } : i)));
    else if (selLink) setLinks((s) => s.map((l) => (l.id === selLink.id ? { ...l, note } : l)));
  }

  function setColor(color: DColor) {
    if (!selItem) return;
    snap();
    setItems((s) => s.map((i) => (i.id === selItem.id ? { ...i, color } : i)));
  }

  function patchLink(patch: Partial<DLink>) {
    if (!selLink) return;
    snap();
    setLinks((s) => s.map((l) => (l.id === selLink.id ? { ...l, ...patch } : l)));
  }

  function reverseLink() {
    if (!selLink) return;
    snap();
    setLinks((s) => s.map((l) => (l.id === selLink.id ? { ...l, from: l.to, to: l.from } : l)));
  }

  function duplicate() {
    if (!selItem || items.length >= MAX_ITEMS) return;
    snap();
    const copy: DItem = {
      ...selItem, id: nid(selItem.kind[0]),
      x: clamp(selItem.x + 24, 0, CANVAS_W - selItem.w), y: clamp(selItem.y + 24, 0, CANVAS_H - selItem.h),
      label: selItem.label ? `${selItem.label} copy`.slice(0, 60) : "",
    };
    setItems((s) => (copy.kind === "zone" ? [copy, ...s] : [...s, copy]));
    setSel({ type: "item", id: copy.id });
  }

  function onPadKey(e: React.KeyboardEvent) {
    const tag = (e.target as HTMLElement).tagName;
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;   // fields keep their own undo
    if (!(e.ctrlKey || e.metaKey)) return;
    const k = e.key.toLowerCase();
    if (k === "z" && !e.shiftKey) { e.preventDefault(); undo(); }
    else if (k === "y" || (k === "z" && e.shiftKey)) { e.preventDefault(); redo(); }
  }

  const text = describeDiagram(items, links, note);
  const boxCount = items.filter((i) => i.kind === "box").length;
  const byId = new Map(items.map((i) => [i.id, i] as const));

  return (
    <div className="dp" onKeyDown={onPadKey}>
      <div className="dp-bar" role="toolbar" aria-label="Diagram tools">
        <button className="btn btn-ghost btn-sm" onClick={() => add("zone")}>+ Zone</button>
        <button className="btn btn-ghost btn-sm" onClick={() => add("box")}>+ Box</button>
        <button className={`btn btn-sm ${connecting === false ? "btn-ghost" : "btn-primary"}`} aria-pressed={connecting !== false}
                onClick={() => setConnecting(connecting === false ? null : false)} disabled={boxCount < 2}>
          {connecting === false ? "Connect two boxes" : connecting === null ? "Pick the first box…" : "Now pick the second box…"}
        </button>
        <button className="btn btn-ghost btn-sm" onClick={duplicate} disabled={!selItem || items.length >= MAX_ITEMS}>Duplicate</button>
        <button className="btn btn-ghost btn-sm" onClick={undo} disabled={!past.current.length} title="Undo (Ctrl+Z)">Undo</button>
        <button className="btn btn-ghost btn-sm" onClick={redo} disabled={!future.current.length} title="Redo (Ctrl+Y)">Redo</button>
        <button className="btn btn-ghost btn-sm" onClick={remove} disabled={!sel}>Delete selected</button>
        <button className="btn btn-ghost btn-sm" onClick={() => { snap(); setItems([]); setLinks([]); setSel(null); setNote(""); }} disabled={!items.length}>Clear</button>
      </div>

      <svg ref={svg} className="dp-canvas" viewBox={`0 0 ${CANVAS_W} ${CANVAS_H}`} role="group"
           aria-label="Drawing area. Select a shape and use the arrow keys to move it."
           onPointerMove={onMove} onPointerUp={endDrag} onPointerCancel={endDrag}
           onPointerDown={() => { if (connecting === false) setSel(null); }}>
        <defs>
          <marker id="dp-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
            <path d="M0 0 L10 5 L0 10 z" fill="currentColor" />
          </marker>
        </defs>
        {items.length === 0 && (
          <text x={CANVAS_W / 2} y={CANVAS_H / 2} textAnchor="middle" className="dp-empty">Add a zone or a box to start drawing</text>
        )}
        {items.filter((i) => i.kind === "zone").map((z) => (
          <g key={z.id} className={`dp-zone ${sel?.id === z.id ? "is-sel" : ""} ${z.color ? `c-${z.color}` : ""}`}>
            <rect x={z.x} y={z.y} width={z.w} height={z.h} rx={10} tabIndex={0} role="button"
                  aria-label={`Zone ${z.label || "unnamed"}`} onPointerDown={(e) => onDown(e, z, "move")} onKeyDown={(e) => onKey(e, z)} />
            <text x={z.x + 12} y={z.y + 20} className="dp-zone-label">{z.label || "Unnamed zone"}</text>
            <rect x={z.x + z.w - 14} y={z.y + z.h - 14} width={14} height={14} className="dp-grip" aria-hidden
                  onPointerDown={(e) => onDown(e, z, "size")} />
            {z.note?.trim() && <NoteDot x={z.x + z.w - 12} y={z.y + 12} text={z.note} />}
          </g>
        ))}
        {links.map((l) => {
          const a = byId.get(l.from), b = byId.get(l.to);
          if (!a || !b) return null;
          const p = edgePoint(a, b), q = edgePoint(b, a);
          const dir = l.dir ?? "one";
          const mx = (p.x + q.x) / 2, my = (p.y + q.y) / 2;
          return (
            <g key={l.id} className={`dp-link ${sel?.id === l.id ? "is-sel" : ""}`}>
              <line x1={p.x} y1={p.y} x2={q.x} y2={q.y} strokeDasharray={l.style === "dashed" ? "7 5" : undefined}
                    markerEnd={dir === "none" ? undefined : "url(#dp-arrow)"} markerStart={dir === "both" ? "url(#dp-arrow)" : undefined} />
              <line x1={p.x} y1={p.y} x2={q.x} y2={q.y} className="dp-hit" onPointerDown={(e) => { e.stopPropagation(); setSel({ type: "link", id: l.id }); }} />
              {l.label && <text x={mx} y={my - 6} textAnchor="middle">{l.label}</text>}
              {l.note?.trim() && <NoteDot x={mx} y={my + 12} text={l.note} />}
            </g>
          );
        })}
        {items.filter((i) => i.kind === "box").map((b) => (
          <g key={b.id} className={`dp-box ${sel?.id === b.id ? "is-sel" : ""} ${connecting === b.id ? "is-source" : ""} ${b.color ? `c-${b.color}` : ""}`}>
            <rect x={b.x} y={b.y} width={b.w} height={b.h} rx={8} tabIndex={0} role="button"
                  aria-label={`Box ${b.label || "unnamed"}`} onPointerDown={(e) => onDown(e, b, "move")} onKeyDown={(e) => onKey(e, b)} />
            <text x={b.x + b.w / 2} y={b.y + b.h / 2 + 5} textAnchor="middle" pointerEvents="none">{(b.label || "Unnamed box").slice(0, 18)}</text>
            {b.note?.trim() && <NoteDot x={b.x + b.w - 6} y={b.y + 6} text={b.note} />}
          </g>
        ))}
      </svg>

      <div className="dp-edit">
        {(selItem || selLink) ? (
          <>
            <label className="dp-field">
              <span>{selItem ? (selItem.kind === "zone" ? "Zone name" : "Box name") : "What travels along this arrow (optional)"}</span>
              <input ref={labelEl} className="cc-input" value={selItem ? selItem.label : selLink!.label} maxLength={60}
                     onChange={(e) => setLabel(e.target.value)} onBlur={() => { typing.current = false; }}
                     placeholder={selItem?.kind === "zone" ? "For example: Internet" : selItem ? "For example: Web server" : "For example: HTTPS requests"} />
            </label>
            <label className="dp-field">
              <span>{selItem ? "Comment on this shape (optional)" : "Comment on this connection (optional)"}</span>
              <textarea className="cc-input" rows={2} value={(selItem ? selItem.note : selLink!.note) || ""} maxLength={NOTE_MAX}
                        onChange={(e) => setShapeNote(e.target.value)} onBlur={() => { typing.current = false; }}
                        placeholder={selItem ? "For example: holds customer records, only reachable through the firewall" : "For example: encrypted with TLS, only port 443 is open"} />
            </label>
            {selItem && (
              <div className="dp-field">
                <span>Color</span>
                <div className="dp-swatches" role="radiogroup" aria-label="Shape color">
                  {COLORS.map((c) => (
                    <button key={c || "none"} type="button" role="radio" aria-checked={(selItem.color || "") === c}
                            aria-label={c || "No color"} title={c || "No color"}
                            className={`dp-swatch s-${c || "none"} ${(selItem.color || "") === c ? "is-on" : ""}`} onClick={() => setColor(c)} />
                  ))}
                </div>
              </div>
            )}
            {selLink && (
              <div className="dp-linkopts">
                <label className="dp-field">
                  <span>Arrow</span>
                  <select className="cc-input" value={selLink.dir ?? "one"} onChange={(e) => patchLink({ dir: e.target.value as DDir })}>
                    <option value="one">One way →</option>
                    <option value="both">Two way ↔</option>
                    <option value="none">No arrow —</option>
                  </select>
                </label>
                <label className="dp-field">
                  <span>Line</span>
                  <select className="cc-input" value={selLink.style ?? "solid"} onChange={(e) => patchLink({ style: e.target.value as "solid" | "dashed" })}>
                    <option value="solid">Solid</option>
                    <option value="dashed">Dashed</option>
                  </select>
                </label>
                <button className="btn btn-ghost btn-sm" onClick={reverseLink} disabled={(selLink.dir ?? "one") !== "one"}
                        title="Swap which end the arrow points to">Reverse direction</button>
              </div>
            )}
          </>
        ) : <p className="muted dp-hint">Click a shape or an arrow to name it, comment on it, or change how it looks. Drag to move. Drag the corner of a zone to resize it.</p>}
      </div>

      <label className="dp-field">
        <span>Your explanation (optional, goes with the diagram)</span>
        <textarea className="cc-input" rows={3} value={note} maxLength={2000} onChange={(e) => setNote(e.target.value)}
                  placeholder="For example: one sentence on why each zone exists, and what the boundary protects against." />
      </label>
      <div className="dp-actions">
        <button className="btn btn-primary btn-sm" disabled={!items.length || disabled} onClick={() => onSend(text)}>Send diagram to the coach</button>
        <button className="btn btn-ghost btn-sm" disabled={!items.length} onClick={() => onUseInReply(text)}>Put it in my reply box</button>
        <button className="btn btn-ghost btn-sm" disabled={!items.length} onClick={() => onSaveStudy(text)}>Save to study folder</button>
        <span className="muted dp-hint" role="status">{saveState === "saving" ? "Saving…" : saveState === "saved" ? "Saved with this session" : saveState === "error" ? "Couldn't save. Your drawing is still here." : ""}</span>
      </div>
    </div>
  );
}

// A small marker on a shape or arrow that has a comment; hover (or long-press) to read it.
function NoteDot({ x, y, text }: { x: number; y: number; text: string }) {
  return (
    <g className="dp-notedot" pointerEvents="none">
      <title>{text}</title>
      <circle cx={x} cy={y} r={7} />
      <text x={x} y={y + 3.5} textAnchor="middle">i</text>
    </g>
  );
}
