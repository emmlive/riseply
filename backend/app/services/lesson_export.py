"""Lesson notes as a file to keep: everything the coach taught in one session,
laid out for studying later (PDF, Word or plain markdown).

Built as the small markdown subset app/services/doc_export.py already turns
into files, so there is one renderer for every download in the app. Only what
the coach said is included, plus the learner's own notepad and the module
recap -- never the learner's side of the chat.
"""
import re
from datetime import datetime

from app.services import doc_export

_AT = re.compile(r"[ \t]*\[\[at:\d{1,2}(?:\.\d{1,2})?\]\]")   # follow-along tags for the picture; not part of the words
_CUE = re.compile(r"^[ \t]*\[\[cue:([a-z]+)\]\][ \t]*(.*)$", re.IGNORECASE)
_CUE_LABELS = {"remember": "Remember", "write": "Write this down", "watch": "Watch out", "try": "Try this"}
_SWAPS = {
    "→": "->", "⇒": "->", "←": "<-", "✓": "yes", "✔": "yes", "✗": "no",
    "•": "-", "●": "-", "…": "...", " ": " ", "‑": "-", "−": "-",
}


def printable(text: str) -> str:
    """The PDF's built-in font only has Western European letters, so arrows are
    spelled out and emoji and other symbols are dropped rather than printed as
    empty boxes. Curly quotes and dashes are kept (the font has them)."""
    for a, b in _SWAPS.items():
        text = text.replace(a, b)
    keep = []
    for ch in text:
        o = ord(ch)
        if ch in "\n\t" or 32 <= o < 127 or 160 <= o <= 255 or ch in "‘’“”–—•":
            keep.append(ch)
    return "".join(keep)


def _lines_of(text: str) -> list[str]:
    out = []
    for line in _AT.sub("", text or "").split("\n"):
        m = _CUE.match(line)
        if m:
            label = _CUE_LABELS.get(m.group(1).lower(), "Note")
            if m.group(2).strip():
                out.append(f"- **{label}:** {m.group(2).strip()}")
            continue
        out.append(line.rstrip())
    return out


def visual_lines(v) -> list[str]:
    """A diagram the coach drew, as plain bullets (the picture itself is in the app)."""
    if not v:
        return []
    head = f"**Diagram: {v.title}**" if getattr(v, "title", "") else "**Diagram**"
    items: list[str] = []
    kind = v.kind
    if kind in ("flow", "cycle", "layers"):
        items = [f"{s.label}" + (f": {s.detail}" if s.detail else "") for s in v.steps]
    elif kind == "compare":
        items = [" | ".join([r.label] + list(r.cells)) for r in v.rows]
        if v.columns:
            items.insert(0, "Columns: " + " | ".join(v.columns))
    elif kind == "map":
        items = [f"{v.center}"] + [f"{b.label}: {', '.join(b.items)}" for b in v.branches]
    elif kind == "matrix":
        items = [f"{r.label}: {', '.join(r.cells)}" for r in v.rows]
    elif kind == "chart":
        items = [f"{b.label}: {b.value}{v.unit}" for b in v.bars]
    elif kind == "network":
        items = [f"{z.label}: {', '.join(n.label for n in z.nodes)}" for z in v.zones]
        items += [f"{l.from_} -> {l.to}" + (f" ({l.label})" if l.label else "") for l in v.links]
    elif kind == "sequence":
        names = {a.id: a.label for a in v.actors}
        items = [f"{i}. {names.get(m.from_, m.from_)} -> {names.get(m.to, m.to)}: {m.label}" for i, m in enumerate(v.messages, 1)]
    return [head] + [f"- {i}" for i in items if i.strip()]


def lesson_markdown(session, messages, note: str = "", recap: dict | None = None, type_label: str = "Lesson") -> str:
    """`messages` are CareerCoachMessageOut (already resolved: markers removed,
    library items and screenshots attached)."""
    md: list[str] = [f"# {session.topic or 'Lesson notes'}"]
    when = session.created_at.strftime("%B %d, %Y") if isinstance(session.created_at, datetime) else ""
    meta = " · ".join(x for x in (type_label, session.target_role, when) if x)
    if meta:
        md += ["", meta]

    if recap and (recap.get("summary") or recap.get("key_points") or recap.get("terms")):
        md += ["", "## Recap"]
        if recap.get("summary"):
            md += ["", str(recap["summary"])]
        if recap.get("key_points"):
            md += ["", "### Key points", ""] + [f"- {p}" for p in recap["key_points"]]
        if recap.get("terms"):
            md += ["", "### Terms to know", ""] + [f"- **{t.get('term', '')}:** {t.get('meaning', '')}" for t in recap["terms"]]

    coach = [m for m in messages if m.role == "assistant" and (m.content or "").strip()]
    md += ["", "## What the coach covered"]
    resources: list = []
    for i, m in enumerate(coach):
        if i:
            md += ["", "---"]
        md += [""] + _lines_of(m.content)
        extra = visual_lines(m.visual)
        if m.screenshot:
            extra.append(f"*Screenshot in the lesson: {m.screenshot.title}" + (f" ({m.screenshot.application})" if m.screenshot.application else "") + "*")
        if extra:
            md += [""] + extra
        for r in m.resources or []:
            if all(r.id != x.id for x in resources):
                resources.append(r)

    if (note or "").strip():
        md += ["", "## My notes", ""] + [ln.rstrip() for ln in note.strip().split("\n")]
    if resources:
        md += ["", "## Further study", ""] + [f"- **{r.title}** ({r.resource_type}, {r.cost}) {r.url}" for r in resources]
    return printable("\n".join(md)).strip() + "\n"


def render(md: str, fmt: str, title: str) -> bytes | str:
    if fmt == "md":
        return md
    blocks = doc_export.parse(md)
    return {"docx": doc_export.to_docx, "pdf": doc_export.to_pdf}[fmt](blocks, title)
