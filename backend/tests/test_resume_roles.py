"""Find roles from the resume: titles the resume really supports, picked by the person."""
import json
import uuid
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app import models
from app.database import SessionLocal
from app.main import app
from app.security import get_current_user
from app.services import resume_roles as rr, usage

RES = ("Jane Doe\nIT Auditor, Discover Financial Services 2018 - 2024\n- Tested SOX controls and ITGC\n- Reviewed access\n"
       "Senior Analyst, Federal Reserve Bank of Chicago 2014 - 2017\nLed ITGC improvements. CISA certified.\n" + "Risk and compliance work. " * 12)


def _reply(d):
    return SimpleNamespace(content=[SimpleNamespace(text=json.dumps(d))])


GOOD = {"roles": [
    {"title": "IT Audit Manager", "fit": "strong", "level": "senior", "why": "Ran ITGC and SOX testing.", "evidence": ["Tested SOX controls", "CISA certified"]},
    {"title": "GRC Analyst", "fit": "strong", "level": "mid", "why": "Compliance work.", "evidence": ["made up phrase not on the resume"]},
    {"title": "it audit manager", "fit": "strong", "evidence": ["Reviewed access"]},
    {"title": "Security Architect", "fit": "stretch", "level": "senior", "why": "Next step.", "evidence": []},
], "keywords": ["SOX", "CISA", "Kubernetes"]}


def test_evidence_is_checked_against_the_resume():
    out = rr.clean(GOOD, RES, [])
    by = {r["title"]: r for r in out["roles"]}
    assert by["IT Audit Manager"]["fit"] == "strong" and by["IT Audit Manager"]["evidence"] == ["Tested SOX controls", "CISA certified"]
    assert by["GRC Analyst"]["fit"] == "stretch" and by["GRC Analyst"]["evidence"] == []   # unproven evidence downgrades it
    assert len(out["roles"]) == 3                                                          # duplicate title dropped
    assert [r["fit"] for r in out["roles"]][0] == "strong"
    assert out["keywords"] == ["SOX", "CISA"]                                              # Kubernetes isn't on the resume
    assert not rr.clean(GOOD, RES, ["IT Audit Manager"])["roles"][0]["title"] == "IT Audit Manager"


@pytest.fixture()
def client_user(monkeypatch):
    monkeypatch.setitem(usage.FREE_LIMITS, "resume_roles", 2)
    db = SessionLocal()
    u = models.User(email=f"roles-{uuid.uuid4().hex[:8]}@example.com", hashed_password="x", location="Plainfield, IL", resume_text=RES)
    db.add(u); db.commit(); db.refresh(u)
    app.dependency_overrides[get_current_user] = lambda: u
    yield TestClient(app), u, db
    app.dependency_overrides.clear(); db.close()


def test_endpoint_meters_refunds_and_skips_titles_already_searched(client_user):
    client, u, db = client_user
    db.add(models.SearchProfile(user_id=u.id, name="x", titles=json.dumps(["GRC Analyst"]))); db.commit()
    with patch.object(rr.client.messages, "create", return_value=_reply(GOOD)):
        r = client.post("/profiles/from-resume", json={})
    assert r.status_code == 200 and r.json()["location"] == "Plainfield, IL"
    assert "GRC Analyst" not in [x["title"] for x in r.json()["roles"]]
    db.expire_all(); assert usage.get_usage(db, u.id, "resume_roles") == 1
    with patch.object(rr.client.messages, "create", side_effect=RuntimeError("boom")):
        assert client.post("/profiles/from-resume", json={}).status_code == 502
    db.expire_all(); assert usage.get_usage(db, u.id, "resume_roles") == 1                 # refunded


def test_needs_a_resume_first(client_user):
    client, u, db = client_user
    u.resume_text = "short"; db.commit()
    r = client.post("/profiles/from-resume", json={})
    assert r.status_code == 400 and "resume" in r.json()["detail"].lower()
    db.expire_all(); assert usage.get_usage(db, u.id, "resume_roles") == 0
