"use client";

import { CareerCoachVisual } from "@/lib/api";
import { networkLayout, sequenceLayout, NODE_R, wrapLabel } from "@/lib/netlayout";

// The "network" and "sequence" pictures: drawn to LOOK like the subject.
// A network shows areas (Internet / DMZ / Internal ...) as tinted regions with
// real device icons -- user, firewall, server, database -- joined by arrows
// that may point both ways or be dashed. A sequence shows who talks to whom,
// in order, down lifelines. Data in, SVG out; labels are plain text nodes, so
// markup in a label is shown inertly.

const INK = "#1c2330";
const MUTED = "#4a5568";
const RED = "#d1342f";
const ACCENT = "#2457c5";

// Zone tint by how much the area is trusted.
const TRUST: Record<string, { fill: string; stroke: string; name: string }> = {
  untrusted: { fill: "rgba(209,52,47,0.07)", stroke: "#d1342f", name: "Untrusted" },
  dmz: { fill: "rgba(217,142,4,0.09)", stroke: "#c27803", name: "DMZ" },
  trusted: { fill: "rgba(31,138,76,0.08)", stroke: "#1f8a4c", name: "Trusted" },
  restricted: { fill: "rgba(109,60,190,0.08)", stroke: "#6d3cbe", name: "Restricted" },
  "": { fill: "rgba(45,55,72,0.04)", stroke: "#718096", name: "" },
};

const halo: React.CSSProperties = { paintOrder: "stroke", stroke: "#fdfdfb", strokeWidth: 5, strokeLinejoin: "round" };

// Little line drawings, centred on (0,0) inside a 24-unit box.
function Glyph({ type }: { type: string }) {
  switch (type) {
    case "user": return <><circle cx="0" cy="-5" r="4.2" /><path d="M-8.5 10 a8.5 7.5 0 0 1 17 0" /></>;
    case "mobile": return <><rect x="-5.5" y="-10" width="11" height="20" rx="2.2" /><path d="M-2 7 H2" /></>;
    case "laptop": return <><rect x="-8" y="-8" width="16" height="11" rx="1.5" /><path d="M-11.5 7.5 H11.5" /></>;
    case "internet": return <><circle r="9.5" /><ellipse rx="4.2" ry="9.5" /><path d="M-9.5 0 H9.5" /></>;
    case "cloud": return <path d="M-6.5 7 h11.5 a4.6 4.6 0 0 0 .5 -9.2 A7 7 0 0 0 -7.8 -3.2 A5 5 0 0 0 -6.5 7 z" />;
    case "firewall": return <><rect x="-10.5" y="-8.5" width="21" height="17" rx="1" /><path d="M-10.5 -2.8 H10.5 M-10.5 2.8 H10.5 M0 -8.5 V-2.8 M-5 -2.8 V2.8 M5 -2.8 V2.8 M0 2.8 V8.5" /></>;
    case "waf": return <><path d="M0 -10.5 L9 -6.5 V1 C9 6 5 9.5 0 11.5 C-5 9.5 -9 6 -9 1 V-6.5 Z" /><path d="M-4.5 -1 H4.5 M0 -5.5 V3 M-4.5 3.5 H4.5" /></>;
    case "identity": return <><circle cx="-4.5" cy="0" r="4.5" /><path d="M0 0 H11 M7.5 0 V4 M11 0 V3" /></>;
    case "vpn": return <><rect x="-7.5" y="-1" width="15" height="10.5" rx="2" /><path d="M-4 -1 V-4 a4 4 0 0 1 8 0 V-1" /><circle cy="4.2" r="1.2" /></>;
    case "router": return <><rect x="-10.5" y="1" width="21" height="8.5" rx="2" /><path d="M-5.5 1 V-6.5 M5.5 1 V-6.5 M-5.5 5.2 H-4 M0 5.2 H1.5" /></>;
    case "switch": return <><rect x="-11.5" y="-5" width="23" height="10" rx="2" /><path d="M-6.5 -1.5 V2 M-2.2 -1.5 V2 M2.2 -1.5 V2 M6.5 -1.5 V2" /></>;
    case "loadbalancer": return <><circle cy="-8" r="2.6" /><circle cx="-8.5" cy="8" r="2.6" /><circle cy="8" r="2.6" /><circle cx="8.5" cy="8" r="2.6" /><path d="M0 -5.4 V5.4 M-1.5 -5.6 L-7.4 5.7 M1.5 -5.6 L7.4 5.7" /></>;
    case "gateway": return <><path d="M-9 10 V-1.5 a9 9 0 0 1 18 0 V10" /><path d="M-9 10 H9 M0 -10 V10 M-4 1 H-2 M2 1 H4" /></>;
    case "api": return <path d="M-4.5 -6.5 L-10 0 L-4.5 6.5 M4.5 -6.5 L10 0 L4.5 6.5 M2.2 -8.5 L-2.2 8.5" />;
    case "server": return <><rect x="-9.5" y="-10" width="19" height="8" rx="1.6" /><rect x="-9.5" y="2" width="19" height="8" rx="1.6" /><circle cx="-5.5" cy="-6" r="1" /><circle cx="-5.5" cy="6" r="1" /><path d="M0 -6 H6 M0 6 H6" /></>;
    case "database": return <><ellipse cy="-6.5" rx="8.5" ry="3.2" /><path d="M-8.5 -6.5 V6.5 a8.5 3.2 0 0 0 17 0 V-6.5 M-8.5 0 a8.5 3.2 0 0 0 17 0" /></>;
    case "storage": return <><rect x="-9.5" y="-2.5" width="19" height="12.5" rx="1.5" /><path d="M-9.5 -2.5 L-6 -8.5 H6 L9.5 -2.5 M-3 3.5 H3" /></>;
    case "monitor": return <><rect x="-10.5" y="-9" width="21" height="14" rx="1.6" /><path d="M-6.5 -2 H-3 L-1 -6 L2.5 2 L4.5 -2 H7 M-3.5 9.5 H3.5 M0 5 V9.5" /></>;
    case "app": return <><rect x="-9" y="-9" width="18" height="18" rx="3.5" /><rect x="-5" y="-5" width="4.2" height="4.2" rx="0.8" /><rect x="0.8" y="-5" width="4.2" height="4.2" rx="0.8" /><rect x="-5" y="0.8" width="4.2" height="4.2" rx="0.8" /><rect x="0.8" y="0.8" width="4.2" height="4.2" rx="0.8" /></>;
    default: return <><rect x="-8.5" y="-8.5" width="17" height="17" rx="3" /><circle r="2" /></>;
  }
}

function Badge({ type, x, y, focus, alert }: { type: string; x: number; y: number; focus?: boolean; alert?: boolean }) {
  return (
    <g transform={`translate(${x} ${y})`} className="nd-badge">
      {focus && <circle r={NODE_R + 7} fill="rgba(242,182,0,0.28)" stroke="#f2b600" strokeWidth="3" />}
      <circle r={NODE_R} fill={alert ? "#fdecea" : "#fff"} stroke={alert ? RED : INK} strokeWidth="2" />
      <g transform="scale(1.1)" fill="none" stroke={alert ? RED : INK} strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">
        <Glyph type={type} />
      </g>
    </g>
  );
}

function Label({ text, x, y, max, size = 13, bold = false }: { text: string; x: number; y: number; max: number; size?: number; bold?: boolean }) {
  const lines = wrapLabel(text, max);
  return (
    <text x={x} y={y} textAnchor="middle" fontSize={size} fontWeight={bold ? 700 : 500} fill={INK} style={halo}>
      {lines.map((ln, i) => <tspan key={i} x={x} dy={i === 0 ? 0 : size + 2}>{ln}</tspan>)}
    </text>
  );
}

// An arrow head at (x,y) pointing along angle `a` (radians).
function Head({ x, y, a, color }: { x: number; y: number; a: number; color: string }) {
  const L = 11, W = 5.5;
  const bx = x - Math.cos(a) * L, by = y - Math.sin(a) * L;
  const px = -Math.sin(a) * W, py = Math.cos(a) * W;
  return <polygon points={`${x},${y} ${bx + px},${by + py} ${bx - px},${by - py}`} fill={color} />;
}

export function NetworkPicture({ visual, focus = -1 }: { visual: CareerCoachVisual; focus?: number }) {
  const L = networkLayout(visual);
  return (
    <div style={{ overflowX: "auto" }}>
      <svg viewBox={`0 0 ${L.width} ${L.height}`} role="img" aria-label={visual.title || "Network diagram"}
        style={{ width: "100%", minWidth: Math.min(L.width, 520), height: "auto", display: "block" }}>
        {L.zones.map((z, zi) => {
          const t = TRUST[z.trust] ?? TRUST[""];
          return (
            <g key={zi} className="wb-draw" style={{ ["--i" as string]: zi * 2 } as React.CSSProperties}>
              <rect x={z.x} y={z.y} width={z.w} height={z.h} rx="16" fill={t.fill} stroke={t.stroke} strokeWidth="2" strokeDasharray="8 6" />
              <text x={z.x + z.w / 2} y={z.y + 22} textAnchor="middle" fontSize="14" fontWeight="700" fill={t.stroke}>{z.label}</text>
            </g>
          );
        })}

        {L.links.map((l, i) => {
          const color = l.style === "dashed" ? MUTED : INK;
          return (
            <g key={i} className="wb-fade" style={{ ["--i" as string]: L.nodes.length + i } as React.CSSProperties}>
              <line x1={l.x1} y1={l.y1} x2={l.x2} y2={l.y2} stroke={color} strokeWidth="2.2" strokeLinecap="round"
                strokeDasharray={l.style === "dashed" ? "7 6" : undefined} />
              {l.direction !== "none" && <Head x={l.x2} y={l.y2} a={l.angle} color={color} />}
              {l.direction === "both" && <Head x={l.x1} y={l.y1} a={l.angle + Math.PI} color={color} />}
              {l.label && (
                <text x={l.mx} y={l.my - 7} textAnchor="middle" fontSize="12" fontWeight={600} fill={ACCENT} style={halo}>{l.label}</text>
              )}
            </g>
          );
        })}

        {L.nodes.map((n, i) => (
          <g key={n.id} className="wb-draw" style={{ ["--i" as string]: i + 1 } as React.CSSProperties}>
            <Badge type={n.type} x={n.x} y={n.y} focus={focus === i} alert={n.boundary} />
            <Label text={n.label} x={n.x} y={n.y + NODE_R + 17} max={16} bold={n.boundary} />
          </g>
        ))}
      </svg>
      <Legend zones={L.zones.map((z) => z.trust)} />
    </div>
  );
}

function Legend({ zones }: { zones: string[] }) {
  const used = Array.from(new Set(zones)).filter((t) => t && TRUST[t]);
  if (used.length < 2) return null;
  return (
    <div style={{ display: "flex", flexWrap: "wrap", gap: "4px 14px", fontSize: 12, color: MUTED, marginTop: 4 }}>
      {used.map((t) => (
        <span key={t} style={{ display: "inline-flex", alignItems: "center", gap: 5 }}>
          <i aria-hidden style={{ width: 12, height: 12, borderRadius: 3, border: `2px dashed ${TRUST[t].stroke}`, background: TRUST[t].fill, display: "inline-block" }} />
          {TRUST[t].name}
        </span>
      ))}
    </div>
  );
}

export function SequencePicture({ visual, focus = -1 }: { visual: CareerCoachVisual; focus?: number }) {
  const L = sequenceLayout(visual);
  return (
    <div style={{ overflowX: "auto" }}>
      <svg viewBox={`0 0 ${L.width} ${L.height}`} role="img" aria-label={visual.title || "Sequence diagram"}
        style={{ width: "100%", minWidth: Math.min(L.width, 520), height: "auto", display: "block" }}>
        {L.actors.map((a, i) => (
          <g key={a.id} className="wb-draw" style={{ ["--i" as string]: i } as React.CSSProperties}>
            <line x1={a.x} y1={a.y + NODE_R + 26} x2={a.x} y2={L.height - 10} stroke="#a0aec0" strokeWidth="2" strokeDasharray="5 6" />
            <Badge type={a.type} x={a.x} y={a.y} />
            <Label text={a.label} x={a.x} y={a.y + NODE_R + 17} max={18} bold />
          </g>
        ))}
        {L.messages.map((m, i) => {
          const color = m.style === "dashed" ? MUTED : INK;
          const on = focus === i;
          return (
            <g key={i} className="wb-draw" style={{ ["--i" as string]: L.actors.length + i } as React.CSSProperties}>
              {on && <rect x={Math.min(m.x1, m.x2) - 14} y={m.top} width={Math.abs(m.x2 - m.x1) + (m.self ? 190 : 28)} height={m.h} rx="8" fill="rgba(242,182,0,0.22)" stroke="#f2b600" strokeWidth="2" />}
              {m.self ? (
                <>
                  <path d={`M${m.x1} ${m.y} h28 v18 h-28`} fill="none" stroke={color} strokeWidth="2.2" strokeDasharray={m.style === "dashed" ? "7 6" : undefined} />
                  <Head x={m.x1} y={m.y + 18} a={Math.PI} color={color} />
                </>
              ) : (
                <>
                  <line x1={m.x1} y1={m.y} x2={m.x2} y2={m.y} stroke={color} strokeWidth="2.2" strokeLinecap="round"
                    strokeDasharray={m.style === "dashed" ? "7 6" : undefined} />
                  <Head x={m.x2} y={m.y} a={m.x2 >= m.x1 ? 0 : Math.PI} color={color} />
                </>
              )}
              <circle cx={m.x1 + (m.self ? 0 : m.x2 >= m.x1 ? 14 : -14)} cy={m.y - 14} r="9" fill="#fff" stroke={RED} strokeWidth="1.8" />
              <text x={m.x1 + (m.self ? 0 : m.x2 >= m.x1 ? 14 : -14)} y={m.y - 10} textAnchor="middle" fontSize="11" fontWeight={700} fill={RED}>{i + 1}</text>
              <text x={m.cx} y={m.y - 8 - (m.lines.length - 1) * 14} textAnchor="middle" fontSize="12.5" fontWeight={500} fill={INK} style={halo}>
                {m.lines.map((ln, k) => <tspan key={k} x={m.cx} dy={k === 0 ? 0 : 14}>{ln}</tspan>)}
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}
