"""Download the lesson notes (PDF / Word / text)."""
import io
import json
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app import models
from app.database import SessionLocal
from app.main import app
from app.security import get_current_user
from app.services import lesson_export

client = TestClient(app)
SVC = "app.routers.career_coach.career_coach_service"
_n = [0]


@pytest.fixture()
def db():
    s = SessionLocal()
    yield s
    s.close()


@pytest.fixture(autouse=True)
def _clear():
    yield
    app.dependency_overrides.clear()


def _user(db):
    _n[0] += 1
    u = models.User(email=f"dl{_n[0]}@x.com", hashed_password="x", full_name="T", resume_text="Help desk, 2 years.")
    db.add(u); db.commit(); db.refresh(u)
    app.dependency_overrides[get_current_user] = lambda: u
    return u


def _session(db, u, reply=None):
    with patch(f"{SVC}.start_session", return_value={"topic": "What IAM is", "opening_message": "Welcome to IAM → let's go \U0001F680"}):
        sid = client.post("/career-coach/sessions", json={"session_type": "upskill", "target_role": "IAM associate"}).json()["session"]["id"]
    if reply:
        with patch(f"{SVC}.reply", return_value=reply):
            client.post(f"/career-coach/sessions/{sid}/messages", json={"message": "explain it"})
    return sid


def test_pdf_docx_and_markdown_downloads(db):
    u = _user(db)
    lib = models.LibraryItem(title="IAM Fundamentals", url="https://example.com/iam", description="d", resource_type="course",
                             fields="iam", level="all", cost="free")
    db.add(lib); db.commit(); db.refresh(lib)
    sid = _session(db, u, f"**Identity** comes first.\n[[cue:remember]] Authentication proves who you are.\n- Authorization decides what you may do\nRead more. [[lib:{lib.id}]]")
    db.add(models.CareerCoachNote(session_id=sid, user_id=u.id, content="My own note about MFA"))
    db.commit()

    r = client.get(f"/career-coach/sessions/{sid}/download?format=pdf")
    assert r.status_code == 200 and r.content[:4] == b"%PDF" and "attachment" in r.headers["content-disposition"]
    assert r.headers["content-disposition"].endswith('.pdf"')
    d = client.get(f"/career-coach/sessions/{sid}/download?format=docx")
    assert d.status_code == 200 and d.content[:2] == b"PK"
    m = client.get(f"/career-coach/sessions/{sid}/download?format=md")
    text = m.text
    assert text.startswith("# What IAM is")
    assert "**Remember:** Authentication proves who you are." in text and "[[" not in text
    assert "## My notes" in text and "My own note about MFA" in text
    assert "## Further study" in text and "IAM Fundamentals" in text and "https://example.com/iam" in text
    assert "->" in text and "\U0001F680" not in text          # arrows spelled out, emoji dropped


def test_only_the_owner_can_download_and_bad_format_is_refused(db):
    u = _user(db)
    sid = _session(db, u, "A short explanation.")
    assert client.get(f"/career-coach/sessions/{sid}/download?format=exe").status_code == 400
    _user(db)                                             # someone else
    assert client.get(f"/career-coach/sessions/{sid}/download?format=pdf").status_code == 404


def test_recap_and_diagrams_are_included():
    class S:  # a minimal session
        topic = "Networks"; target_role = "Analyst"; created_at = None
    from app import schemas
    v = schemas.VisualOut(kind="flow", title="Request path", steps=[schemas.VisualStep(label="Browser", detail="sends request"),
                                                                    schemas.VisualStep(label="Server", detail="replies")])
    m = schemas.CareerCoachMessageOut(id=1, role="assistant", content="Here it is.", created_at=__import__("datetime").datetime.utcnow(), visual=v)
    md = lesson_export.lesson_markdown(S, [m], "", {"summary": "Short recap.", "key_points": ["One"], "terms": [{"term": "DNS", "meaning": "names"}]})
    assert "## Recap" in md and "Short recap." in md and "**DNS:** names" in md
    assert "**Diagram: Request path**" in md and "- Browser: sends request" in md
