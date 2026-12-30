"""ATS readiness for the resume on the Resume page: format, wording, key words, and layout-only fixes."""
import uuid
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app import models
from app.database import SessionLocal
from app.main import app
from app.security import get_current_user
from app.services import ats_ready, ats_resume as ar, resume_rewrite as rr

WEAK = """Jane Doe
jane@x.com  (312) 555-0199

SUMMARY
IT auditor with SOX and ITGC experience.

WORK HISTORY
Discover Financial Services, Riverwoods, IL    2018 - 2024
- Responsible for testing SOX controls
- Helped with access reviews
- I managed the ITGC program for my team
- Worked on Primavera P6 schedules
- Worked on audit reports
- Worked on risk assessments
- Worked on SOX documentation

TOOLS
SOX, ITGC, Primavera P6 \u2705

EDUCATION
MS Cybersecurity, Missouri State University 2016 - 2018
"""

STRONG = """Jane Doe
jane@x.com  (312) 555-0199

SUMMARY
IT auditor with SOX and ITGC experience.

PROFESSIONAL EXPERIENCE
Discover Financial Services, Riverwoods, IL    2018 - 2024
- Tested 120 SOX controls across 4 business units
- Led quarterly access reviews covering 3,000 users
- Cut audit exceptions by 30% through ITGC remediation
- Scheduled 15 projects in Primavera P6

SKILLS
SOX, ITGC, Primavera P6

EDUCATION
MS Cybersecurity, Missouri State University 2016 - 2018
"""


def test_weak_resume_is_flagged_on_wording_and_strong_one_is_not():
    bad = {c["label"]: c for c in ar.check(WEAK)["wording"]}
    assert not bad["Results with numbers"]["ok"] and bad["Results with numbers"]["lines"]
    assert not bad["Opens with what you did"]["ok"] and any("Responsible for" in l for l in bad["Opens with what you did"]["lines"])
    assert not bad["Varied opening words"]["ok"]                    # "Worked" opens four lines
    assert not bad["No “I” or “my”"]["ok"] and not bad["Plain characters only"]["ok"]
    good = {c["label"]: c for c in ar.check(STRONG)["wording"]}
    assert all(c["ok"] for c in good.values()), {k: v["detail"] for k, v in good.items() if not v["ok"]}
    assert ar.check(STRONG)["score"] > ar.check(WEAK)["score"]


def test_keywords_report_missing_terms_and_skills_only_terms():
    jd = ("Requirements:\n- 3+ years of SOX and ITGC testing\n- Experience with Okta access management\n"
          "Preferred:\n- Primavera P6 scheduling\n\nWe are an equal opportunity employer and a great place to work for audit people.")
    out = ar.check(STRONG, jd)
    kw = out["keywords"]
    assert kw["total"] > 0 and kw["found"] >= 1 and any("Okta" in t for t in kw["missing_must"])
    assert out["keywords"]["summary"]["must_total"] >= 2
    assert {p["name"] for p in out["parts"]} == {"Format", "Wording", "Key words", "Requirements"}
    assert ar.check(STRONG)["keywords"] is None                       # no posting: no keyword score, weight moves to the rest


def test_fix_changes_layout_only():
    out = ar.fix(WEAK.replace("- Helped", "\u25aa Helped"))
    t = out["text"]
    assert "\u2705" not in t and "PROFESSIONAL EXPERIENCE" in t and "\nSKILLS\n" in t and "WORK HISTORY" not in t
    assert "- Helped with access reviews" in t and len(out["changes"]) >= 3
    # not one sentence was reworded
    body = lambda s: [l for l in s.split("\n") if l.startswith("-")]
    assert body(WEAK) == body(t)
    assert ar.fix(STRONG)["changes"] == []


def test_ats_ready_without_wording_is_unchanged():
    r = ats_ready.compute([{"ok": True}], {"found": 1, "total": 2}, [])
    assert {p["name"] for p in r["parts"]} == {"Format", "Key words", "Requirements"} and r["score"] == round(100 * (30 * 1 + 50 * .5) / 80)


def test_ats_rewrite_prompt_carries_the_standard_and_stays_honest():
    reply = lambda t: SimpleNamespace(content=[SimpleNamespace(text=t)])
    good = "LABEL: ATS resume\n---\n" + STRONG
    with patch.object(rr.client.messages, "create", return_value=reply(good)) as m:
        label, text = rr.rewrite(STRONG, "", None, ats=True)
    p = m.call_args.kwargs["messages"][0]["content"]
    assert "ATS AND SCREENING STANDARD" in p and "Never add, estimate or round a number" in p and "ready for applicant tracking" in p
    bad = "LABEL: x\n---\n" + STRONG.replace("Tested 120", "Tested 999")
    with patch.object(rr.client.messages, "create", return_value=reply(bad)):
        with pytest.raises(ValueError):
            rr.rewrite(STRONG, "", None, ats=True)                    # an invented number is still refused


@pytest.fixture()
def client_user():
    db = SessionLocal()
    u = models.User(email=f"ats-{uuid.uuid4().hex[:8]}@example.com", hashed_password="x", resume_text=STRONG)
    db.add(u); db.commit(); db.refresh(u)
    app.dependency_overrides[get_current_user] = lambda: u
    yield TestClient(app)
    app.dependency_overrides.clear(); db.close()


def test_endpoints_are_free_and_rewrite_accepts_ats_without_a_direction(client_user):
    c = client_user
    r = c.post("/resumes/ats-check", json={"resume_text": WEAK})
    assert r.status_code == 200 and r.json()["label"] in ("Strong", "Fair", "Needs work") and r.json()["wording"]
    f = c.post("/resumes/ats-fix", json={"resume_text": WEAK})
    assert f.status_code == 200 and "WORK HISTORY" not in f.json()["text"]
    assert c.post("/resumes/rewrite", json={}).status_code == 422
    good = "LABEL: ATS\n---\n" + STRONG
    with patch.object(rr.client.messages, "create", return_value=SimpleNamespace(content=[SimpleNamespace(text=good)])):
        assert c.post("/resumes/rewrite", json={"ats": True, "resume_text": STRONG}).status_code == 200
