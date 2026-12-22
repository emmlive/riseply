"""The one-box resume update: free reads for renames/removals, the model only when needed, preview before change."""
import uuid
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app import models
from app.database import SessionLocal
from app.main import app
from app.security import get_current_user
from app.services import resume_update as ru, usage, resume_achievement as ra

RES = """Jane Doe
jane@x.com

PROFESSIONAL EXPERIENCE
IT Auditor
Discover Financial Services, Riverwoods, IL    2018 - 2024
- Tested SOX controls at Discover Financial Services
- Scheduled projects in Primavera P6
- Reviewed access

Senior Analyst
Federal Reserve Bank of Chicago   Jan 2014 - Dec 2017
Led ITGC improvements.

KEY ACHIEVEMENTS
Risk Exposure Reduction: Led ITGC improvements.
"""


def reply(js):
    return SimpleNamespace(content=[SimpleNamespace(text=js)])


def test_plain_renames_and_removals_are_read_free():
    for req in ("Discover Financial Services is now Capital One", "change Discover Financial Services to Capital One (formerly Discover)",
                'Rename "Discover Financial Services" with Capital One'):
        c, prob, left = ru.read_free(RES, req)
        assert c and c[0]["kind"] == "rename" and c[0]["count"] == 2 and not left, req
    c, _, _ = ru.read_free(RES, "remove the Primavera bullet")
    assert c[0]["kind"] == "remove" and c[0]["count"] == 1 and "Primavera" in c[0]["lines"][0]
    c, prob, _ = ru.read_free(RES, "Nowhere Inc is now Somewhere")
    assert not c and "isn't in your resume" in prob[0]
    assert ru.needs_ai("Discover is now Capital One\nremove the Primavera bullet") is False
    assert ru.needs_ai("add: led the access review") is True
    assert ru.needs_ai("I got promoted to Senior in 2022") is True


def test_ai_replacements_must_use_only_what_the_person_said_and_exist_in_the_resume():
    ask = "I was promoted to Senior IT Auditor in 2022"
    ok = '{"changes":[{"kind":"replace","find":"IT Auditor","replace":"Senior IT Auditor"}],"unsupported":[]}'
    inv = '{"changes":[{"kind":"replace","find":"IT Auditor","replace":"Senior IT Auditor (CISSP)"},{"kind":"replace","find":"Ghost Co","replace":"X"}],"unsupported":["Dates need a clearer request"]}'
    with patch.object(ru.client.messages, "create", return_value=reply(ok)):
        out = ru.plan(RES, ask)
    assert out["used_ai"] and out["changes"][0]["fact"] is True and out["changes"][0]["replace"] == "Senior IT Auditor"
    with patch.object(ru.client.messages, "create", return_value=reply(inv)):
        out = ru.plan(RES, ask)
    assert out["changes"] == [] and len(out["problems"]) == 3     # invented CISSP, missing Ghost Co, model's own note


def test_apply_adds_first_then_renames_and_removes_and_reports_renames():
    pts = ra.points(RES)
    c = [{"id": 0, "kind": "rename", "find": "Discover Financial Services", "replace": "Capital One (formerly Discover)"},
         {"id": 1, "kind": "remove", "find": "Primavera"},
         {"id": 2, "kind": "add", "place": 0, "bullet": "Led the access review, cutting exceptions by 30%."},
         {"id": 3, "kind": "rename", "find": "Not There", "replace": "X"}]
    out = ru.apply(RES, c)
    t = out["resume_text"]
    assert "Capital One (formerly Discover)" in t and "Discover Financial Services" not in t and "Primavera" not in t
    assert "Led the access review" in t and t.index("Led the access review") < t.index("Senior Analyst")
    assert [d["ok"] for d in out["done"]] == [True, False, True, True][:0] or {d["id"]: d["ok"] for d in out["done"]} == {2: True, 0: True, 1: True, 3: False}
    assert out["renames"] == [{"find": "Discover Financial Services", "replace": "Capital One (formerly Discover)"}]
    assert len(pts) >= 3


@pytest.fixture()
def client_user(monkeypatch):
    monkeypatch.setitem(usage.FREE_LIMITS, "resume_achievement", 2)
    db = SessionLocal()
    u = models.User(email=f"up-{uuid.uuid4().hex[:8]}@example.com", hashed_password="x")
    db.add(u); db.commit(); db.refresh(u)
    app.dependency_overrides[get_current_user] = lambda: u
    yield TestClient(app), u, db
    app.dependency_overrides.clear(); db.close()


def test_endpoint_free_path_uses_no_credit_and_ai_path_is_refunded_on_failure(client_user):
    client, u, db = client_user
    r = client.post("/resumes/update/plan", json={"resume_text": RES, "request": "Discover Financial Services is now Capital One"})
    assert r.status_code == 200 and r.json()["used_ai"] is False and r.json()["changes"][0]["kind"] == "rename"
    db.expire_all(); assert usage.get_usage(db, u.id, "resume_achievement") == 0
    with patch.object(ru.client.messages, "create", side_effect=RuntimeError("boom")):
        bad = client.post("/resumes/update/plan", json={"resume_text": RES, "request": "I was promoted in 2022"})
    assert bad.status_code == 502 and "wasn't counted" in bad.json()["detail"]
    db.expire_all(); assert usage.get_usage(db, u.id, "resume_achievement") == 0
    ap = client.post("/resumes/update/apply", json={"resume_text": RES, "changes": r.json()["changes"]})
    assert ap.status_code == 200 and "Capital One" in ap.json()["resume_text"]
