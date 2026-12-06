"""The Screenshot Library and the coach's protocol for showing one.

Same shape as services/library.py: the prompt lists the few screenshots that
fit the lesson, by id; the coach marks the spot with [[shot:ID]] right after
the sentence that introduces it; the backend (a) keeps only an id it was
offered and only the first one, (b) resolves the marker into a real,
active row at read time and works out which line of the reply it follows.
The coach never writes an image address, so it cannot show a picture that is
not in the library, and a hidden or deleted screenshot just stops appearing.

When nothing fits, the coach may add [[want-shot: ...]]. That is stripped
from what the learner sees and counted in screenshot_wishes, so the admin
knows which screenshot to capture next.
"""
import io
import re
from datetime import datetime

from app import models
from app.services.kb import _score_items
from app.services import visuals

MARKER_RE = re.compile(r"\[\[shot:(\d+)\]\]")
WANT_RE = re.compile(r"\[\[want-shot:\s*([^\[\]\n]{3,160}?)\s*\]\]", re.IGNORECASE)
_MARKER_WITH_SPACE_RE = re.compile(r"[ \t]*\[\[shot:\d+\]\]")
_ANY_MARKER = re.compile(r"[ \t]*(\[\[shot:\d+\]\]|\[\[want-shot:[^\]]*\]\])")

MAX_BYTES = 6 * 1024 * 1024        # raw upload
MAX_PIXELS = 40_000_000            # refuse decompression bombs
MAX_WIDTH = 1800                   # stored width cap (screens are read, so keep text sharp)


def tags(item: models.Screenshot) -> list[str]:
    return [t for t in (item.fields or "").split(",") if t]


def retrieve(items: list[models.Screenshot], query: str, limit: int = 4) -> list[models.Screenshot]:
    active = [i for i in items if i.active]
    scored = _score_items(
        query,
        [(f"{i.title} {i.application} {' '.join(tags(i))}", i.caption or "") for i in active],
        min_score=1,
    )
    return [active[idx] for idx, _ in scored[:limit]]


def prompt_block(offered: list[models.Screenshot]) -> str:
    """The screenshot section of a coach prompt. Deliberately omits any address."""
    rules = """SCREENSHOTS -- SEEING THE REAL TOOL:
When the lesson is about how something looks or is done in a real application
(an admin console, a settings screen, a dashboard, a log viewer) and a listed
screenshot truly shows it, you may show it. Rules:
- Show ONLY a screenshot from the list below, at most ONE per message, and only
  when it clearly fits what you are explaining right now.
- Write one short sentence that introduces it (for example "Here's what that
  looks like in Active Directory Users and Computers:"), then put its marker
  exactly like [[shot:ID]] on its OWN line right after that sentence. Then
  explain what to notice in words below it, using the caption as your guide.
  Do not describe the screen in detail before it appears.
- Never invent or guess what a screen looks like, never write an image
  address, and never claim a picture shows something its caption does not say.
- If a real screenshot would clearly help and none is listed, do not pretend:
  explain in words, say plainly that you do not have a screenshot of that yet,
  and add [[want-shot: application and screen, under 100 characters]] once
  (for example [[want-shot: Microsoft Entra admin center, Conditional Access policy]]).
  It is hidden from the learner. Do not add it for generic diagrams or small talk.
- Most messages need no screenshot. Never use one in a mock interview or negotiation role-play."""
    if not offered:
        return rules + "\n\nAvailable screenshots: (none relevant right now -- do not show any)"
    lines = [
        f"[ID {i.id}] {i.title}" + (f" -- {i.application}" if i.application else "")
        + f". Shows: {(i.caption or 'no caption').strip()} (topics: {', '.join(tags(i)) or 'general'})"
        for i in offered
    ]
    return rules + "\n\nAvailable screenshots:\n" + "\n".join(lines)


def guard(text: str, offered_ids: set[int]) -> tuple[str, list[str]]:
    """Write-time: keep the first marker whose id was offered, drop every other
    one (a stale or invented id, or a second picture), and lift the
    [[want-shot: ...]] requests out of the text. Returns (text, wants)."""
    wants = [w.strip() for w in WANT_RE.findall(text or "")]
    text = WANT_RE.sub("", text or "")
    kept = {"done": False}

    def keep(m: re.Match) -> str:
        if not kept["done"] and int(m.group(1)) in offered_ids:
            kept["done"] = True
            return m.group(0)
        return ""
    text = MARKER_RE.sub(keep, text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    return text, wants


def strip_markers(text: str) -> str:
    """Plain-text places (scoring transcripts, voice) never show markers."""
    return _ANY_MARKER.sub("", text or "")


def extract_placed(text: str, by_id: dict[int, models.Screenshot]):
    """Read-time: (text without markers, the screenshot, index of the line it
    follows). The index counts lines of the final cleaned text, so the
    frontend can put the picture right after "Here's what that looks like".
    A marker whose screenshot is gone or hidden just disappears; a marker
    with nothing before it (or already at the end) places at the end (None)."""
    hit, shot = None, None
    for m in MARKER_RE.finditer(text or ""):
        item = by_id.get(int(m.group(1)))
        if item and item.active:
            hit, shot = m, item
            break
    if not shot:
        return _MARKER_WITH_SPACE_RE.sub("", text or "").strip(), None, None
    before = text[:hit.start()]
    prefix = visuals._tidy(visuals._OPEN_TAIL_RE.sub("", visuals.BLOCK_RE.sub("", _MARKER_WITH_SPACE_RE.sub("", before))))
    clean = _MARKER_WITH_SPACE_RE.sub("", text).strip()
    after = len(prefix.split("\n")) - 1 if prefix else None
    return clean, shot, after


def _key(wanted: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", wanted.lower()).strip()[:160]


def record_wants(db, wants: list[str], topic: str = "") -> None:
    """Count each distinct request once per reply. Never raises: a failed
    note must not break a coaching reply."""
    try:
        seen: dict[str, str] = {}
        for w in wants[:3]:
            key = _key(w)
            if len(key) >= 3:
                seen.setdefault(key, w)       # the same request twice in one reply counts once
        for key, w in seen.items():
            row = db.query(models.ScreenshotWish).filter_by(key=key).first()
            now = datetime.utcnow()
            if row:
                row.count = (row.count or 0) + 1
                row.last_seen = now
            else:
                db.add(models.ScreenshotWish(key=key, wanted=w[:120], topic=(topic or "")[:120], count=1))
        db.commit()
    except Exception as e:  # pragma: no cover - defensive
        db.rollback()
        print(f"[screenshots] couldn't record a wanted screenshot: {e}")


def encode(raw: bytes) -> tuple[bytes, str, int, int]:
    """Validate an upload and re-encode it: the real format is sniffed (not
    trusted from the file name), huge images are refused, wide ones are scaled
    down, and re-saving drops any embedded metadata. Raises ValueError with a
    message fit for the admin to read."""
    from PIL import Image, UnidentifiedImageError

    if not raw:
        raise ValueError("That file is empty.")
    if len(raw) > MAX_BYTES:
        raise ValueError("That image is over 6 MB. Crop it or save it smaller.")
    try:
        img = Image.open(io.BytesIO(raw))
        fmt = (img.format or "").upper()
        if fmt not in ("PNG", "JPEG", "WEBP"):
            raise ValueError("Upload a PNG, JPEG or WebP screenshot.")
        if img.width * img.height > MAX_PIXELS:
            raise ValueError("That image is too large in pixels. Capture a smaller window.")
        if getattr(img, "is_animated", False):
            img.seek(0)
        img.load()
    except UnidentifiedImageError:
        raise ValueError("That doesn't look like an image file.")
    except (OSError, Image.DecompressionBombError):
        raise ValueError("That image couldn't be read.")

    if img.width > MAX_WIDTH:
        h = max(1, round(img.height * MAX_WIDTH / img.width))
        img = img.resize((MAX_WIDTH, h), Image.LANCZOS)
    has_alpha = img.mode in ("RGBA", "LA") or "transparency" in img.info
    img = img.convert("RGBA" if has_alpha else "RGB")
    out = io.BytesIO()
    img.save(out, "WEBP", quality=90, method=4)
    data = out.getvalue()
    return data, "image/webp", img.width, img.height
