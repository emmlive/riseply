"""Screenshot Library: admin upload, the coach's marker protocol, placement."""
import io
from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import models
from app.main import app
from app.database import SessionLocal
from app.security import get_current_user
from app.services import screenshots as shots

client = TestClient(app)


def png(w=800, h=500, color=(30, 90, 200)) -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (w, h), color).save(b, "PNG")
    return b.getvalue()


_n = [0]


def _as(db, admin: bool):
    _n[0] += 1
    u = models.User(email=f"shot{_n[0]}@example.com", hashed_password="x", is_admin=admin)
    db.add(u)
    db.commit()
    db.refresh(u)
    app.dependency_overrides[get_current_user] = lambda: u
    return u


@pytest.fixture()
def db():
    s = SessionLocal()
    yield s
    s.close()


@pytest.fixture(autouse=True)
def _clear():
    yield
    app.dependency_overrides.clear()


def _upload(raw=None, **over):
    data = dict(title="AD Users and Computers", application="Microsoft Active Directory", fields="iam, active directory",
                caption="The ADUC console with the Users container open and a new user dialog.", rights_confirmed="true")
    data.update(over)
    return client.post("/screenshots", data=data, files={"file": ("aduc.png", raw or png(), "image/png")})


def test_admin_uploads_and_image_is_served_reencoded(db):
    _as(db, admin=True)
    r = _upload(png(2400, 1200))
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["width"] == 1800 and j["height"] == 900 and j["fields"] == ["iam", "active directory"]
    img = client.get(f"/screenshots/{j['id']}/image")
    assert img.status_code == 200 and img.headers["content-type"] == "image/webp"
    assert Image.open(io.BytesIO(img.content)).size == (1800, 900)


def test_upload_is_refused_without_rights_caption_or_a_real_image(db):
    _as(db, admin=True)
    assert _upload(rights_confirmed="false").status_code == 400
    assert _upload(caption="short").status_code == 400
    bad = client.post("/screenshots", data=dict(title="x y z", caption="a long enough caption here", rights_confirmed="true"),
                      files={"file": ("a.png", b"not an image", "image/png")})
    assert bad.status_code == 400 and "image" in bad.json()["detail"].lower()
    gif = io.BytesIO()
    Image.new("P", (10, 10)).save(gif, "GIF")
    assert _upload(gif.getvalue()).status_code == 400          # PNG/JPEG/WebP only


def test_learners_cannot_manage_but_can_load_active_images(db):
    _as(db, admin=True)
    sid = _upload().json()["id"]
    _as(db, admin=False)
    assert client.get("/screenshots").status_code == 403
    assert _upload().status_code == 403
    assert client.get(f"/screenshots/{sid}/image").status_code == 200
    _as(db, admin=True)
    client.put(f"/screenshots/{sid}", json={"active": False})
    _as(db, admin=False)
    assert client.get(f"/screenshots/{sid}/image").status_code == 404      # hidden from learners


def _item(id_, active=True, **kw):
    return models.Screenshot(id=id_, title=kw.get("title", "AD Users and Computers"), application="Microsoft Active Directory",
                             fields="iam,active directory", caption="ADUC console", active=active)


def test_guard_keeps_one_offered_marker_and_lifts_wants():
    text = "Intro.\n[[shot:3]]\nMore. [[shot:3]] [[shot:9]] [[shot:4]]\n[[want-shot: Entra admin center, Conditional Access]]"
    out, wants = shots.guard(text, {3, 4})
    assert out.count("[[shot:") == 1 and "[[shot:3]]" in out and "want-shot" not in out
    assert wants == ["Entra admin center, Conditional Access"]
    assert shots.guard("[[shot:9]]", {3})[0].strip() == ""          # not offered: dropped


def test_picture_follows_its_intro_line_and_survives_a_visual_block():
    by_id = {3: _item(3)}
    text = "Good question.\nHere's how it looks in ADUC:\n[[shot:3]]\nNotice the Users container.\nSecond point."
    clean, shot, after = shots.extract_placed(text, by_id)
    assert shot.id == 3 and after == 1 and clean.split("\n")[after].startswith("Here's how")
    assert "[[shot" not in clean
    # a diagram block before the marker does not shift the index
    t2 = "Hello.\n[[visual]]{\"kind\":\"flow\"}[[/visual]]\nHere it is:\n[[shot:3]]\nWords."
    from app.services import visuals
    clean2, shot2, after2 = shots.extract_placed(t2, by_id)
    final = visuals.extract_placed(clean2)[0]          # what the learner finally gets
    assert final.split("\n")[after2].startswith("Here it is") and "visual" not in final
    # last line / hidden / unknown
    assert shots.extract_placed("Words.\n[[shot:3]]", by_id)[2] is not None
    assert shots.extract_placed("Words.\n[[shot:3]]", {3: _item(3, active=False)})[1] is None
    assert shots.extract_placed("Words.\n[[shot:7]]", by_id)[1] is None


def test_retrieve_ranks_by_topic_and_prompt_has_no_addresses():
    items = [_item(1), _item(2, title="Okta admin console")]
    items[1].application, items[1].fields, items[1].caption = "Okta", "iam,sso", "Okta apps page"
    got = shots.retrieve(items, "Identity management with Active Directory")
    assert got and got[0].id == 1
    block = shots.prompt_block(got)
    assert "[ID 1]" in block and "http" not in block.lower().replace("https", "")
    assert "none relevant" in shots.prompt_block([])


def test_wishes_are_counted_and_resolved_by_upload(db):
    admin = _as(db, admin=True)
    shots.record_wants(db, ["Entra admin center, Conditional Access", "entra admin center  conditional access!"], "IAM")
    shots.record_wants(db, ["Entra admin center, Conditional Access"], "IAM")
    w = client.get("/screenshots/wishes").json()
    row = next(x for x in w if "conditional access" in x["wanted"].lower())
    assert row["count"] == 2            # same request twice in one reply counts once; the second reply adds one
    r = _upload(wish_id=row["id"], title="Entra Conditional Access")
    assert r.status_code == 200
    assert all(x["id"] != row["id"] for x in client.get("/screenshots/wishes").json())


def test_messages_carry_the_screenshot_and_its_position(db):
    from app.routers.career_coach import _messages_out
    shot = models.Screenshot(title="ADUC", application="Microsoft Active Directory", caption="ADUC console", fields="iam")
    db.add(shot); db.commit(); db.refresh(shot)
    m = models.CareerCoachMessage(id=999001, session_id=1, user_id=1, role="assistant", created_at=datetime.utcnow(),
                                  content=f"Let's look.\nHere's what it looks like:\n[[shot:{shot.id}]]\nNotice the tree.")
    out = _messages_out(db, [m])[0]
    assert out.screenshot and out.screenshot.id == shot.id and out.screenshot_after == 1
    assert "[[shot" not in out.content


# ---- end to end through the coach routes --------------------------------------

from unittest.mock import patch

SVC = "app.routers.career_coach.career_coach_service"


def _learner(db):
    _n[0] += 1
    u = models.User(email=f"shotl{_n[0]}@example.com", hashed_password="x", full_name="T", resume_text="Help desk, 2 years.")
    db.add(u); db.commit(); db.refresh(u)
    app.dependency_overrides[get_current_user] = lambda: u
    return u


def test_coach_shows_an_offered_screenshot_after_its_intro_and_notes_wishes(db):
    zz = models.Screenshot(title="Zymurgy mash tun panel", application="BrewOS", fields="zymurgy,brewing",
                           caption="The mash tun control panel", data=b"x")
    db.add(zz); db.commit(); db.refresh(zz)
    _learner(db)
    seen = []

    def fake_start(*a, screenshots=None, **k):
        seen.extend(i.id for i in (screenshots or []))
        return {"topic": "Zymurgy", "opening_message": "Hi."}

    with patch(f"{SVC}.start_session", side_effect=fake_start):
        sid = client.post("/career-coach/sessions", json={"session_type": "upskill", "target_role": "zymurgy brewer"}).json()["session"]["id"]
    assert zz.id in seen

    raw = (f"Let's look at the panel.\nHere's what the mash tun panel looks like:\n[[shot:{zz.id}]]\nNotice the gauge.\n"
           f"[[shot:99999999]] [[want-shot: BrewOS cleaning cycle screen]]")
    with patch(f"{SVC}.reply", return_value=raw):
        body = client.post(f"/career-coach/sessions/{sid}/messages", json={"message": "zymurgy panel?"}).json()
    assert body["screenshot"]["id"] == zz.id and body["screenshot_after"] == 1
    assert "[[" not in body["content"] and "data" not in body["screenshot"]
    saved = db.query(models.CareerCoachMessage).filter_by(session_id=sid, role="assistant").order_by(models.CareerCoachMessage.id.desc()).first()
    assert "99999999" not in saved.content and "want-shot" not in saved.content
    assert db.query(models.ScreenshotWish).filter(models.ScreenshotWish.wanted.like("BrewOS cleaning%")).count() == 1
    # history carries it too, and a hidden screenshot just stops appearing
    msgs = client.get(f"/career-coach/sessions/{sid}/messages").json()
    assert msgs[-1]["screenshot"]["id"] == zz.id
    zz.active = False
    db.commit()
    msgs = client.get(f"/career-coach/sessions/{sid}/messages").json()
    assert msgs[-1]["screenshot"] is None and "[[" not in msgs[-1]["content"]
