"""Study picked for a rewritten resume: offered from the person's own courses, shown only as training."""
import json
import uuid
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.database import SessionLocal
from app import models
from app.security import get_current_user
from app.services import resume_learning, resume_rewrite as rr

SRC = ("Jane Doe\njane@x.com | Chicago, IL\n\nExperience\nIT Auditor, Acme (2018 - 2024)\n"
       "- Led SOX and ITGC access reviews for 12 systems\n- Tested user provisioning controls\nEducation\nBS Accounting, 2012\n")
OUT = ("LABEL: IAM resume\n---\nJane Doe\njane@x.com | Chicago, IL\n\nIT Auditor building IAM knowledge\nExperience\n"
       "IT Auditor, Acme (2018 - 2024)\n- Led SOX and ITGC access reviews for 12 systems\n- Tested user provisioning controls\n"
       "Training & Self-Study\n- Identity and Access Management course, in progress (self-directed study): RBAC, MFA\nEducation\nBS Accounting, 2012\n")


def _reply(text):
    return SimpleNamespace(content=[SimpleNamespace(text=text)])


@pytest.fixture()
def setup():
    db = SessionLocal()
    mk = lambda: models.User(email=f"rl-{uuid.uuid4().hex[:8]}@example.com", hashed_password="x", resume_text=SRC)
    u, other = mk(), mk()
    db.add_all([u, other]); db.commit(); db.refresh(u); db.refresh(other)
    db.add(models.Resume(user_id=u.id, label="Main", resume_text=SRC, is_default=True))
    data = {"title": "Anchor Your IAM Story", "modules": [
        {"id": "m1", "title": "What IAM is", "objectives": ["Explain RBAC and MFA in plain language"]},
        {"id": "m2", "title": "Lifecycle", "objectives": ["Describe joiner mover leaver"]}]}
    c = models.CoachCourse(user_id=u.id, target_role="IAM Associate", title="Anchor Your IAM Story", data=json.dumps(data), done=json.dumps(["m1"]))
    untouched = models.CoachCourse(user_id=u.id, target_role="X", title="Nothing done", data=json.dumps(data), done="[]")
    theirs = models.CoachCourse(user_id=other.id, target_role="Y", title="Secret course", data=json.dumps(data), done=json.dumps(["m1"]))
    taught = models.CareerCoachSession(user_id=u.id, session_type="upskill", target_role="IAM Associate",
                                       topic="Zero trust " + "and more " * 12, plan=json.dumps({"goals": ["Define zero trust", "Name its pillars"], "covered": [1]}))
    opened = models.CareerCoachSession(user_id=u.id, session_type="upskill", target_role="X", topic="Only opened",
                                       plan=json.dumps({"goals": ["A", "B"], "covered": []}))
    db.add_all([c, untouched, theirs, taught, opened]); db.commit()
    for x in (c, theirs): db.refresh(x)
    app.dependency_overrides[get_current_user] = lambda: u
    yield db, u, c, theirs, TestClient(app)
    app.dependency_overrides.clear(); db.close()


def test_options_list_only_my_courses_with_finished_modules(setup):
    db, u, c, theirs, client = setup
    res = client.get("/resumes/learning")
    assert res.status_code == 200, res.text
    titles = [o["title"] for o in res.json()]
    assert "Anchor Your IAM Story" in titles and "Nothing done" not in titles and "Secret course" not in titles
    assert next(o for o in res.json() if o["id"] == f"course:{c.id}")["detail"] == "In progress: 1 of 2 modules"


def test_rewrite_sends_only_ticked_study_framed_as_training_and_allows_its_terms(setup):
    db, u, c, theirs, client = setup
    with patch.object(rr.client.messages, "create", return_value=_reply(OUT)) as m:
        res = client.post("/resumes/rewrite", json={
            "focus": "IAM Associate; keep my audit background", "keep": "brief",
            "learned": [f"course:{c.id}", f"course:{theirs.id}", "course:99999999"]})
    assert res.status_code == 200, res.text
    assert "RBAC" in res.json()["resume_text"]          # a term from the picked course is not flagged as invented
    sent = m.call_args.kwargs["messages"][0]["content"]
    assert "NOT job experience" in sent and "Anchor Your IAM Story" in sent
    assert "Secret course" not in sent                   # someone else's course is never used
    assert "cut older or less relevant roles" in sent    # the chosen amount of past experience


def test_unpicked_study_terms_are_still_refused(setup):
    db, u, c, theirs, client = setup
    with patch.object(rr.client.messages, "create", return_value=_reply(OUT)):
        res = client.post("/resumes/rewrite", json={"focus": "IAM Associate; keep my audit background"})
    assert res.status_code == 502                        # RBAC/MFA were not picked, so they are not allowed


def test_lessons_count_only_when_something_was_covered_and_long_titles_are_trimmed(setup):
    db, u, c, theirs, client = setup
    opts = client.get("/resumes/learning").json()
    titles = [o["title"] for o in opts]
    assert "Only opened" not in titles                      # opened, nothing taught: left out
    lesson = next(o for o in opts if o["title"].startswith("Zero trust"))
    assert len(lesson["title"]) <= 60 and lesson["detail"] == "Lesson, 1 of 2 goals covered"
    sent = resume_learning.lines(db, u.id, [lesson["id"]])[0]
    assert "Define zero trust" in sent and "Name its pillars" not in sent   # only the goal actually covered


def test_a_capital_study_heading_is_not_flagged_but_only_when_study_was_picked():
    out = OUT.split("---\n", 1)[1].replace("Training & Self-Study", "TRAINING & SELF-STUDY")
    picked = ["Course: Anchor Your IAM Story (in progress). What it taught: RBAC and MFA."]
    assert rr.unsupported(SRC, None, out, picked) == []
    assert "SELF-STUDY" in rr.unsupported(SRC, None, out, None)      # without picked study the same words are still checked
    assert "TRAINING" in rr.unsupported(SRC, None, out, None)


def test_a_refusal_says_which_terms_it_would_not_use():
    bad = "LABEL: X\n---\n" + SRC + "\nCertified: CISSP, SSO, SAML\n"
    with patch.object(rr.client.messages, "create", return_value=_reply(bad)):
        with pytest.raises(ValueError) as e:
            rr.rewrite(SRC, "Security Architect; keep my audit background", None)
    assert "CISSP" in str(e.value) and "SSO" in str(e.value)
