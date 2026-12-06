"""What the person has studied with the Career Coach, offered to the resume rewrite.

The rewrite may show it, but only as what it is: coursework and self-study, never
job experience. Everything here is read from the person's own courses and lessons
(a course counts only for the modules they finished), and the person picks what
goes in. Nothing is sent to the model that they did not tick.
"""
import json
import re

from sqlalchemy.orm import Session

from app import models

MAX_PICKED = 10


def _line(v, n: int) -> str:
    return re.sub(r"\s+", " ", str(v or "")).strip()[:n]


def _json(raw, default):
    try:
        v = json.loads(raw or "")
        return v if isinstance(v, type(default)) else default
    except Exception:
        return default


def _course_entry(c: models.CoachCourse) -> dict | None:
    data = _json(c.data, {})
    mods = [m for m in (data.get("modules") or []) if isinstance(m, dict)]
    done_ids = {str(i) for i in _json(c.done, [])}
    done = [m for m in mods if m.get("id") in done_ids]
    if not done:
        return None
    title = _line(c.title or data.get("title") or c.topic, 120)
    short = _short(title)
    status = "completed" if len(done) >= len(mods) else "in progress"
    goals = [_line(g, 140) for m in done for g in (m.get("objectives") or [])][:8]
    text = (f"Course: {title} ({status}, {len(done)} of {len(mods)} modules finished). "
            f"Finished modules: {'; '.join(_line(m.get('title'), 90) for m in done)}."
            + (f" What the finished modules taught: {'; '.join(goals)}." if goals else ""))
    return {"id": f"course:{c.id}", "title": short, "detail": f"{status.capitalize()}: {len(done)} of {len(mods)} modules", "text": text}


def _short(t: str, n: int = 60) -> str:
    return t if len(t) <= n else t[: n - 1].rsplit(" ", 1)[0].rstrip(",;: ") + "…"


def _session_entry(s: models.CareerCoachSession) -> dict | None:
    """A lesson counts only for the goals the coach marked as covered; one that was opened and not taught is left out."""
    topic = _line(s.topic, 160)
    plan = _json(s.plan, {})
    goals = [_line(g, 140) for g in (plan.get("goals") or [])] if isinstance(plan, dict) else []
    covered = sorted({int(i) for i in (plan.get("covered") or []) if str(i).isdigit() and 1 <= int(i) <= len(goals)}) if isinstance(plan, dict) else []
    if not topic or not covered:
        return None
    recap = _json(s.recap, {})
    points = [_line(p, 140) for p in (recap.get("key_points") or [])][:3] if isinstance(recap, dict) else []
    status = "completed" if len(covered) >= len(goals) else "in progress"
    text = (f"Lesson: {topic} ({_line(s.target_role, 80)}; {status}, {len(covered)} of {len(goals)} goals covered). "
            f"Goals covered: {'; '.join(goals[i - 1] for i in covered[:5])}."
            + (f" Key points: {'; '.join(points)}." if points else ""))
    return {"id": f"session:{s.id}", "title": _short(topic), "detail": f"Lesson, {len(covered)} of {len(goals)} goals covered", "text": text}


def entries(db: Session, user_id: int) -> list[dict]:
    out: list[dict] = []
    courses = (db.query(models.CoachCourse).filter_by(user_id=user_id).filter(models.CoachCourse.archived_at.is_(None))
               .order_by(models.CoachCourse.id.desc()).limit(20).all())
    for c in courses:
        e = _course_entry(c)
        if e:
            out.append(e)
    sessions = (db.query(models.CareerCoachSession).filter_by(user_id=user_id).filter(models.CareerCoachSession.course_id.is_(None))
                .filter(models.CareerCoachSession.session_type.in_(["upskill", "drill", "walkthrough"]))
                .order_by(models.CareerCoachSession.id.desc()).limit(30).all())
    seen = set()
    for s in sessions:
        e = _session_entry(s)
        if e and e["title"].lower() not in seen:
            seen.add(e["title"].lower())
            out.append(e)
        if len(seen) >= 12:
            break
    return out


def options(db: Session, user_id: int) -> list[dict]:
    return [{"id": e["id"], "title": e["title"], "detail": e["detail"]} for e in entries(db, user_id)]


def lines(db: Session, user_id: int, ids: list[str]) -> list[str]:
    """The text for the ticked items only, and only items that are this person's."""
    want = list(dict.fromkeys(i for i in ids if isinstance(i, str)))[:MAX_PICKED]
    by_id = {e["id"]: e["text"] for e in entries(db, user_id)}
    return [by_id[i] for i in want if i in by_id]
