"""The queue archives a posting whose own page says it is closed."""
import uuid
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.database import SessionLocal
from app import models
from app.security import get_current_user


@pytest.fixture()
def setup():
    db = SessionLocal()
    mk = lambda: models.User(email=f"cl-{uuid.uuid4().hex[:8]}@example.com", hashed_password="x", resume_text="r")
    me, other = mk(), mk()
    db.add_all([me, other]); db.commit()
    job = models.Job(source="t", external_id=uuid.uuid4().hex, company="Acme", title="Lead Architect", location="Chicago",
                     description="d", url="https://adzuna.com/details/1", discovered_at=datetime.utcnow())
    db.add(job); db.commit()
    a = models.Application(user_id=me.id, job_id=job.id, status="pending_approval", match_score=80)
    db.add(a); db.commit()
    app.dependency_overrides[get_current_user] = lambda: me
    yield db, me, other, a, TestClient(app)
    app.dependency_overrides.clear()
    db.close()


def test_closed_posting_is_archived_for_this_person_only(setup):
    db, me, other, a, c = setup
    assert c.post("/extension/closed", json={"application_id": a.id}).json() == {"found": True}
    db.refresh(a)
    assert a.is_archived and "closed" in a.notes.lower()
    assert db.query(models.Job).filter_by(id=a.job_id).one().is_active is not False


def test_someone_elses_application_is_not_touched(setup):
    db, me, other, a, c = setup
    app.dependency_overrides[get_current_user] = lambda: other
    assert c.post("/extension/closed", json={"application_id": a.id}).json() == {"found": False}
    db.refresh(a)
    assert not a.is_archived


def test_a_submitted_application_is_never_archived(setup):
    db, me, other, a, c = setup
    a.status = "submitted"; db.commit()
    c.post("/extension/closed", json={"application_id": a.id})
    db.refresh(a)
    assert not a.is_archived
