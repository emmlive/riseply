"""Must-haves and nice-to-haves from a posting or a prompt, checked against a resume; used by the rewrite."""
import uuid
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app import models
from app.database import SessionLocal
from app.main import app
from app.security import get_current_user
from app.services import job_requirements as jr, resume_rewrite as rr

RES = ("Jane Doe\njane@x.com\n\nExperience\nIT Auditor, Bank (2014 - 2024)\n- Tested SOX controls and NIST CSF mappings\n"
       "- Reviewed Okta access and provisioning\nCertifications\nCISA\n")
JD = """About us
We are a great company.

Responsibilities:
- Run access reviews

Requirements:
- 5+ years of experience in IT audit
- Experience with Okta, SailPoint or CyberArk
- Knowledge of SOX and NIST CSF controls
- Terraform and Kubernetes

Nice to have:
- CISSP or CISA
- Python scripting
"""


def test_headings_sort_must_and_nice_and_skip_duties_and_about():
    a = jr.analyze(JD, RES, 2026)
    assert [r["kind"] for r in a["must"]] == ["must"] * len(a["must"]) and {r["kind"] for r in a["nice"]} == {"nice"}
    texts = " ".join(r["text"] for r in a["must"] + a["nice"])
    assert "great company" not in texts and "Run access reviews" not in texts


def test_status_any_of_lists_and_gaps():
    a = jr.analyze(JD, RES, 2026)
    by = {r["text"]: r for r in a["must"] + a["nice"]}
    assert by["Okta, SailPoint or CyberArk"]["status"] == "met"          # any one of them meets it
    assert by["SOX and NIST CSF controls"]["status"] == "met"
    assert by["CISSP or CISA"]["status"] == "met"
    assert "Terraform" in a["missing_must"] and "Kubernetes" in a["missing_must"]
    assert any("ython" in t for t in a["missing_nice"])
    assert a["summary"]["must_total"] == len(a["must"])


def test_inline_prompt_and_plain_direction():
    a = jr.analyze("Must have Okta and SailPoint. Nice to have CyberArk, Python.", RES, 2026)
    assert a["must"][0]["status"] == "partial" and "SailPoint" in a["missing_must"]
    assert {r["kind"] for r in a["nice"]} == {"nice"}
    plain = jr.analyze("IAM Analyst. Keep it on governance", RES, 2026)
    assert plain["must"] == [] and plain["nice"] == []


def test_years_come_from_the_screening_checks():
    a = jr.analyze(JD, RES, 2026)
    assert any("years" in c["label"] for c in a["screening"])


def test_rewrite_is_told_what_to_lead_with_and_refuses_unsupported_tools():
    good = ("LABEL: IAM resume\n---\nJane Doe\njane@x.com\n\nIT Auditor, Bank (2014 - 2024)\n"
            + "- Reviewed Okta access and provisioning\n- Tested SOX controls and NIST CSF mappings\nCISA\n" * 3)
    bad = good.replace("CISA\n", "CISA, Terraform\n", 1)
    reply = lambda t: SimpleNamespace(content=[SimpleNamespace(text=t)])
    with patch.object(rr.client.messages, "create", side_effect=[reply(bad), reply(good)]) as m:
        label, text = rr.rewrite(RES, "IAM Analyst", None, posting=JD)
    p0 = m.call_args_list[0].kwargs["messages"][0]["content"]
    assert "MUST-HAVES the resume already shows" in p0 and "does NOT clearly show" in p0 and "Terraform" in p0
    assert "THE JOB POSTING" in p0 and "Terraform" not in text   # a tool the resume lacks is not written in


@pytest.fixture()
def client_user():
    db = SessionLocal()
    u = models.User(email=f"jr-{uuid.uuid4().hex[:8]}@example.com", hashed_password="x", resume_text=RES)
    db.add(u); db.commit(); db.refresh(u)
    db.add(models.Resume(user_id=u.id, label="Main", resume_text=RES, is_default=True)); db.commit()
    app.dependency_overrides[get_current_user] = lambda: u
    yield TestClient(app), u, db
    app.dependency_overrides.clear(); db.close()


def test_requirements_endpoint_is_free_and_rewrite_returns_the_new_check(client_user):
    client, u, db = client_user
    r = client.post("/resumes/requirements", json={"text": JD})
    assert r.status_code == 200 and r.json()["summary"]["must_total"] >= 3
    assert client.post("/resumes/requirements", json={"text": JD, "resume_id": 999999}).status_code == 404
    assert client.post("/resumes/rewrite", json={"focus": "x"}).status_code == 422       # needs a direction or a posting
    good = ("LABEL: IAM\n---\n" + RES + "- Tested SOX controls and NIST CSF mappings across the bank\n" * 3)
    with patch.object(rr.client.messages, "create", return_value=SimpleNamespace(content=[SimpleNamespace(text=good)])):
        out = client.post("/resumes/rewrite", json={"posting": JD})
    assert out.status_code == 200 and out.json()["requirements"]["summary"]["must_total"] >= 3


def test_the_editors_unsaved_text_is_what_gets_checked_and_rewritten(client_user):
    client, u, db = client_user
    edited = RES + "\n- Administered Okta single sign-on and provisioning for 4,000 users\n"
    plain = client.post("/resumes/requirements", json={"text": JD}).json()["summary"]["must_met"]
    live = client.post("/resumes/requirements", json={"text": JD, "resume_text": edited}).json()["summary"]["must_met"]
    assert live >= plain
    good = ("LABEL: IAM\n---\n" + edited + "- Tested SOX controls and NIST CSF mappings across the bank\n" * 3)
    with patch.object(rr.client.messages, "create", return_value=SimpleNamespace(content=[SimpleNamespace(text=good)])) as m:
        out = client.post("/resumes/rewrite", json={"posting": JD, "resume_text": edited})
    assert out.status_code == 200 and "4,000 users" in m.call_args.kwargs["messages"][0]["content"]
    assert out.json()["base_label"] == "Main"
