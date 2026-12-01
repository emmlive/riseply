import uuid
from unittest.mock import patch

from app import models
from tests.test_career_coach import client, _login_as, SVC, db, _clear_overrides  # noqa: F401


def _session(db):
    u = models.User(email=f"dg{uuid.uuid4().hex[:8]}@x.com", hashed_password="x", full_name="T", resume_text="Support specialist")
    db.add(u); db.commit(); db.refresh(u)
    _login_as(u)
    with patch(f"{SVC}.start_session", return_value={"topic": "T", "opening_message": "Hi"}):
        return client.post("/career-coach/sessions", json={"session_type": "drill", "target_role": "Data Analyst"}).json()["session"]["id"]


ITEMS = [{"id": "z1", "kind": "zone", "x": 10, "y": 10, "w": 300, "h": 300, "label": "Internet"},
         {"id": "b2", "kind": "box", "x": 50, "y": 100, "w": 128, "h": 46, "label": "Web app"}]


def test_diagram_round_trips_and_starts_empty(db):
    sid = _session(db)
    assert client.get(f"/career-coach/sessions/{sid}/diagram").json() == {"items": [], "links": [], "note": ""}
    body = {"items": ITEMS, "links": [{"id": "l3", "from": "b2", "to": "z1", "label": "x"}], "note": "why"}
    assert client.put(f"/career-coach/sessions/{sid}/diagram", json=body).status_code == 200
    got = client.get(f"/career-coach/sessions/{sid}/diagram").json()
    assert got["items"][1]["label"] == "Web app" and got["links"][0]["from"] == "b2" and got["note"] == "why"


def test_arrows_to_missing_shapes_are_dropped_and_bad_data_rejected(db):
    sid = _session(db)
    url = f"/career-coach/sessions/{sid}/diagram"
    r = client.put(url, json={"items": ITEMS, "links": [{"id": "l1", "from": "b2", "to": "gone"}]})
    assert r.json()["links"] == []
    assert client.put(url, json={"items": [{**ITEMS[0], "kind": "circle"}]}).status_code == 422
    assert client.put(url, json={"items": [ITEMS[0]] * 41}).status_code == 422


def test_diagram_is_private(db):
    sid = _session(db)
    _session(db)
    assert client.get(f"/career-coach/sessions/{sid}/diagram").status_code == 404


def test_notes_two_way_links_and_colors_are_kept(db):
    sid = _session(db)
    url = f"/career-coach/sessions/{sid}/diagram"
    items = [{**ITEMS[0], "note": "The untrusted side", "color": "red"}, {**ITEMS[1], "note": "Customer facing"}]
    links = [{"id": "l3", "from": "b2", "to": "z1", "label": "TLS", "note": "port 443 only", "dir": "both", "style": "dashed"}]
    assert client.put(url, json={"items": items, "links": links}).status_code == 200
    got = client.get(url).json()
    assert got["items"][0]["note"] == "The untrusted side" and got["items"][0]["color"] == "red"
    assert got["links"][0]["dir"] == "both" and got["links"][0]["style"] == "dashed" and got["links"][0]["note"] == "port 443 only"


def test_old_diagrams_without_the_new_fields_still_save_with_defaults(db):
    sid = _session(db)
    url = f"/career-coach/sessions/{sid}/diagram"
    r = client.put(url, json={"items": ITEMS, "links": [{"id": "l3", "from": "b2", "to": "z1"}]})
    assert r.status_code == 200
    link = r.json()["links"][0]
    assert link["dir"] == "one" and link["style"] == "solid" and link["note"] == ""


def test_bad_direction_color_or_long_note_is_rejected(db):
    sid = _session(db)
    url = f"/career-coach/sessions/{sid}/diagram"
    assert client.put(url, json={"items": ITEMS, "links": [{"id": "l1", "from": "b2", "to": "z1", "dir": "sideways"}]}).status_code == 422
    assert client.put(url, json={"items": [{**ITEMS[0], "color": "pink"}]}).status_code == 422
    assert client.put(url, json={"items": [{**ITEMS[0], "note": "x" * 301}]}).status_code == 422
