"""Autofill profile: validation, extraction parsing, ownership and metering."""
import json
import uuid
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

import app.main
from app.main import app as fastapp
from app.database import SessionLocal
from app.security import get_current_user
from app import models
from app.services import autofill_profile as svc, admin_stats, usage

client = TestClient(fastapp)


@pytest.fixture()
def db():
    s = SessionLocal(); yield s; s.close()


@pytest.fixture(autouse=True)
def _clear():
    yield
    fastapp.dependency_overrides.clear()


def _user(db, resume="Analyst at Acme 2019-2024. BS Accounting."):
    u = models.User(email=f"af{uuid.uuid4().hex[:8]}@x.com", hashed_password="x", full_name="T", resume_text=resume)
    db.add(u); db.commit(); db.refresh(u)
    fastapp.dependency_overrides[get_current_user] = lambda: u
    return u


def test_clean_drops_bad_values_and_never_defaults_sensitive_answers():
    d = svc.clean({"work": [{"company": "A", "title": "B", "current": 1, "evil": "x"}, {"company": "", "title": ""}, "junk"],
                   "answers": {"work_authorized_us": "maybe", "needs_sponsorship": "NO", "salary_expectation": "120k"},
                   "eeo": {"gender": "Banana", "veteran": "No"}, "skills": ["SQL", "sql", " ", "Python"],
                   "saved_answers": [{"question": "Why us?", "answer": "Because."}, {"question": "x", "answer": "y"}]})
    assert len(d["work"]) == 1 and d["work"][0]["current"] is True and "evil" not in d["work"][0]
    assert d["answers"]["work_authorized_us"] == "" and d["answers"]["needs_sponsorship"] == "no"
    assert d["eeo"]["gender"] == "" and d["eeo"]["veteran"] == "No" and d["eeo"]["race"] == ""
    assert d["skills"] == ["SQL", "Python"] and len(d["saved_answers"]) == 1
    e = svc.empty()
    assert all(v == "" for v in e["answers"].values()) and all(v == "" for v in e["eeo"].values())


def test_limits_applied():
    d = svc.clean({"work": [{"company": f"C{i}", "title": "t"} for i in range(40)], "skills": [f"s{i}" for i in range(80)]})
    assert len(d["work"]) == svc.MAX_WORK and len(d["skills"]) == svc.MAX_SKILLS


def test_parse_extraction_and_rejects_empty():
    ok = svc.parse_extraction('```json\n{"work":[{"company":"Acme","title":"Analyst","start":"2019","end":"2024"}],"education":[{"school":"MSU"}],"skills":["SQL"]}\n```')
    assert ok["work"][0]["company"] == "Acme" and set(ok) == {"work", "education", "skills"}
    with pytest.raises(ValueError):
        svc.parse_extraction('{"work":[],"education":[],"skills":[]}')
    with pytest.raises(ValueError):
        svc.parse_extraction("no json")


def test_roundtrip_and_isolation(db):
    u = _user(db)
    assert client.get("/autofill-profile").json()["profile"]["work"] == []
    r = client.put("/autofill-profile", json={"profile": {"answers": {"work_authorized_us": "yes"}, "saved_answers": [{"question": "Notice period?", "answer": "Two weeks"}]}})
    assert r.json()["profile"]["answers"]["work_authorized_us"] == "yes"
    _user(db)
    assert client.get("/autofill-profile").json()["profile"]["answers"]["work_authorized_us"] == ""


def test_from_resume_keeps_answers_and_refunds_on_failure(db):
    _user(db)
    client.put("/autofill-profile", json={"profile": {"answers": {"needs_sponsorship": "no"}}})
    good = {"work": [{"company": "Acme", "title": "Analyst"}], "education": [], "skills": ["SQL"]}
    with patch("app.routers.autofill_profile.svc.extract", return_value=good):
        r = client.post("/autofill-profile/from-resume").json()["profile"]
    assert r["work"][0]["company"] == "Acme" and r["answers"]["needs_sponsorship"] == "no"
    with patch("app.routers.autofill_profile.svc.extract", side_effect=RuntimeError("x")):
        assert client.post("/autofill-profile/from-resume").status_code == 502


def test_from_resume_needs_resume(db):
    _user(db, resume="")
    assert client.post("/autofill-profile/from-resume").status_code == 400


def test_action_has_limits_and_cost():
    assert "autofill_profile" in usage.FREE_LIMITS and "autofill_profile" in usage.PRO_LIMITS
    assert "autofill_profile" in admin_stats.ESTIMATED_COST_PER_ACTION


def test_address_new_answers_and_hispanic_are_kept_and_validated():
    d = svc.clean({"contact": {"address_line1": " 1 Main St ", "city": "Plainfield", "state": "IL", "postal_code": "60585",
                               "country": "United States", "phone_type": "Pager", "evil": "x"},
                   "answers": {"over_18": "yes", "government_official": "no", "related_to_official": "maybe",
                               "referral_source": "Indeed"},
                   "eeo": {"hispanic": "No"}})
    assert d["contact"]["address_line1"] == "1 Main St" and d["contact"]["postal_code"] == "60585"
    assert d["contact"]["phone_type"] == "" and "evil" not in d["contact"]
    assert d["answers"]["over_18"] == "yes" and d["answers"]["related_to_official"] == ""
    assert d["answers"]["referral_source"] == "Indeed" and d["eeo"]["hispanic"] == "No"
    e = svc.empty()
    assert e["contact"]["city"] == "" and e["answers"]["previously_employed"] == "" and e["eeo"]["hispanic"] == ""


def test_clean_keeps_languages_and_new_answers():
    got = svc.clean({
        "languages": [{"language": "English", "level": "Native", "fluent": True}, {"language": "", "level": "x"}, "junk"],
        "answers": {"confirm_accurate": "yes", "work_states": "All states", "needs_sponsorship": "maybe"},
    })
    assert got["languages"] == [{"language": "English", "level": "Native", "fluent": True}]
    assert got["answers"]["confirm_accurate"] == "yes"
    assert got["answers"]["work_states"] == "All states"
    assert got["answers"]["needs_sponsorship"] == ""
    assert svc.empty()["languages"] == []


def test_citizenship_background_drug_and_travel_answers_are_saved(db):
    _user(db)
    r = client.put("/autofill-profile", json={"profile": {"answers": {
        "us_citizen": "yes", "background_check_ok": "YES", "drug_test_ok": "no", "willing_to_travel": "maybe"}}})
    a = r.json()["profile"]["answers"]
    assert a["us_citizen"] == "yes" and a["background_check_ok"] == "yes" and a["drug_test_ok"] == "no"
    assert a["willing_to_travel"] == ""          # not a yes/no: dropped


def test_replace_text_changes_every_section_case_insensitively():
    p = svc.empty()
    p["work"] = [{"company": "Discover Financial Services", "title": "IT Auditor", "location": "", "start": "2018", "end": "2024",
                  "current": False, "summary": "Audited controls at discover financial services."},
                 {"company": "Bank", "title": "Analyst", "location": "", "start": "", "end": "", "current": False, "summary": ""}]
    new, n = svc.replace_text(p, "Discover Financial Services", "Capital One (formerly Discover)")
    assert n == 2
    assert new["work"][0]["company"] == "Capital One (formerly Discover)" and "Capital One" in new["work"][0]["summary"]
    assert new["work"][1]["company"] == "Bank"
    assert svc.replace_text(p, "Nowhere Inc", "X")[1] == 0


def test_replace_endpoint_updates_own_profile_and_validates(db):
    _user(db)
    client.put("/autofill-profile", json={"profile": {"work": [{"company": "Discover Financial Services", "title": "Auditor"}]}})
    r = client.post("/autofill-profile/replace", json={"find": "Discover Financial Services", "replace": "Capital One"})
    assert r.status_code == 200 and r.json()["changed"] == 1
    assert client.get("/autofill-profile").json()["profile"]["work"][0]["company"] == "Capital One"
    assert client.post("/autofill-profile/replace", json={"find": "x", "replace": "y"}).status_code == 400
    assert client.post("/autofill-profile/replace", json={"find": "Nothing Here", "replace": "y"}).json()["changed"] == 0
