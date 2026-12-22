"""Add an achievement: a bullet from the person's own rough note, placed where they choose."""
import uuid
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app import models
from app.database import SessionLocal
from app.main import app
from app.security import get_current_user
from app.services import resume_achievement as ra, usage

RES = """Jane Doe
jane@x.com

PROFESSIONAL EXPERIENCE
IT Auditor
Discover Financial Services, Riverwoods, IL    2018 - 2024
- Tested SOX controls
- Reviewed access

Senior Analyst
Federal Reserve Bank of Chicago   Jan 2014 - Dec 2017
Collaborated with owners to assess risk.
Led ITGC improvements.

KEY ACHIEVEMENTS
Risk Exposure Reduction: Led ITGC improvements.

EDUCATION
MS Cybersecurity
"""


def test_places_are_jobs_and_achievement_sections_with_titles():
    labels = [p["label"] for p in ra.points(RES)]
    assert labels[0].startswith("IT Auditor, Discover") and labels[1].startswith("Senior Analyst, Federal Reserve")
    assert "Section: KEY ACHIEVEMENTS" in labels and not any("EDUCATION" in l or "PROFESSIONAL" in l for l in labels)


def test_insert_goes_at_the_end_of_that_job_in_its_own_style():
    out = ra.insert(RES, 0, "Led the access review.").split("\n")
    k = out.index("- Led the access review.")
    assert out[k - 1] == "- Reviewed access" and out[k + 1] == ""        # after the last bullet, before the blank
    out2 = ra.insert(RES, 1, "Cut exceptions by 30%.").split("\n")
    k2 = out2.index("Cut exceptions by 30%.")
    assert out2[k2 - 1] == "Led ITGC improvements." and out2[k2 + 1] == ""   # plain lines stay plain, next job untouched
    assert out2[k2 + 2] == "KEY ACHIEVEMENTS"
    with pytest.raises(ValueError):
        ra.insert(RES, 99, "x")


def _reply(js):
    return SimpleNamespace(content=[SimpleNamespace(text=js)])


def test_draft_uses_only_what_was_said_and_retries_an_invented_number():
    note = "led the access review at Discover, cut exceptions by 30%"
    bad = '{"bullet": "Led the access review, cutting exceptions by 45% across 12 systems.", "place": 0, "tip": ""}'
    good = '{"bullet": "Led the access review, cutting exceptions by 30%.", "place": 0, "tip": "Add how many users were in scope."}'
    with patch.object(ra.client.messages, "create", side_effect=[_reply(bad), _reply(good)]) as m:
        d = ra.draft(RES, note)
    assert d["bullet"].endswith("30%.") and d["suggested"] == 0 and d["tip"] and len(d["points"]) >= 3
    assert m.call_count == 2 and "Use ONLY facts in the note" in m.call_args.kwargs["messages"][0]["content"]
    with patch.object(ra.client.messages, "create", return_value=_reply(bad)):
        with pytest.raises(ValueError):
            ra.draft(RES, note)


@pytest.fixture()
def client_user(monkeypatch):
    monkeypatch.setitem(usage.FREE_LIMITS, "resume_achievement", 2)
    db = SessionLocal()
    u = models.User(email=f"ach-{uuid.uuid4().hex[:8]}@example.com", hashed_password="x")
    db.add(u); db.commit(); db.refresh(u)
    app.dependency_overrides[get_current_user] = lambda: u
    yield TestClient(app), u, db
    app.dependency_overrides.clear(); db.close()


def test_endpoints_meter_refund_and_insert_for_free(client_user):
    client, u, db = client_user
    good = '{"bullet": "Led the access review, cutting exceptions by 30%.", "place": 0, "tip": ""}'
    with patch.object(ra.client.messages, "create", return_value=_reply(good)):
        r = client.post("/resumes/achievement/draft", json={"resume_text": RES, "note": "led access review, cut exceptions 30%"})
    assert r.status_code == 200 and r.json()["bullet"]
    db.expire_all(); assert usage.get_usage(db, u.id, "resume_achievement") == 1
    with patch.object(ra.client.messages, "create", side_effect=RuntimeError("boom")):
        assert client.post("/resumes/achievement/draft", json={"resume_text": RES, "note": "did a thing worth adding"}).status_code == 502
    db.expire_all(); assert usage.get_usage(db, u.id, "resume_achievement") == 1       # refunded
    ins = client.post("/resumes/achievement/insert", json={"resume_text": RES, "place": 0, "bullet": r.json()["bullet"]})
    assert ins.status_code == 200 and r.json()["bullet"] in ins.json()["resume_text"]
    db.expire_all(); assert usage.get_usage(db, u.id, "resume_achievement") == 1       # inserting costs nothing
    assert client.post("/resumes/achievement/insert", json={"resume_text": RES, "place": 50, "bullet": "Some bullet text"}).status_code == 400
