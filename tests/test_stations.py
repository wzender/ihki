"""The path's share, action and record stations (note #84): placed in a lesson, pressed once, sent to the webhook."""
from fastapi.testclient import TestClient

from app import stations, teacher_operations
from app.auth import ClassConflict
from app.main import create_app
from app.phrases import LESSONS
from test_scoring import emissions, scorer_for

LESSON = next(l["id"] for l in LESSONS if not l.get("soon"))


class FakeAuth:
    url, key, teachers, tutors, secret = "https://proj.supabase.co", "sb_publishable_x", frozenset({"t@b.c"}), frozenset(), "s3cret"
    developers = frozenset()

    def __init__(self):
        self.st, self.resp, self.audio, self.events = [], [], {}, []
        self.cls = [{"id": 7, "name": "לוחמים", "emails": ["s@b.c"], "nicknames": {"s@b.c": "דני"}, "lessons": [LESSON]}]

    def user(self, token):
        return {"s": {"id": "u2", "email": "s@b.c", "name": "Danny"}, "t": {"id": "u1", "email": "t@b.c", "name": ""}}.get(token)

    def classes(self, fresh=False):
        return self.cls

    def ranked(self, fresh=False):
        return frozenset()

    def log_event(self, kind, user, label="", details=None):
        self.events.append((kind, label))

    def videos(self, fresh=False):
        return []

    def texts(self, fresh=False):
        return []

    def level_videos(self, table, fresh=False):
        return []

    def stations(self, fresh=False):
        return self.st

    def add_station(self, lesson, kind, title, body, pos, ord):
        self.st.append({"id": len(self.st) + 1, "lesson": lesson, "kind": kind, "title": title, "body": body, "pos": pos, "ord": ord})

    def update_station(self, id, row):
        next(s for s in self.st if s["id"] == id).update({k: row[k] for k in ("kind", "title", "body", "pos", "ord")})

    def delete_station(self, id):
        self.st = [s for s in self.st if s["id"] != id]

    def place(self, places):
        for table, id, pos, ord in places:
            assert table == "stations"
            next(s for s in self.st if s["id"] == id).update(pos=pos, ord=ord)

    def station_responses(self, user_id="", kind=""):
        return [r for r in self.resp[::-1] if (not user_id or r["user_id"] == user_id) and (not kind or r["kind"] == kind)]

    def station_response(self, id):
        return next((r for r in self.resp if r["id"] == id), None)

    def add_station_response(self, row):
        if any(r["station"] == row["station"] and r["user_id"] == row["user_id"] for r in self.resp):
            return None
        self.resp.append({"id": len(self.resp) + 1, "created_at": "2026-12-14T10:00:00+00:00", **row})
        return self.resp[-1]

    def mark_station_response(self, id, fields):
        self.station_response(id).update(fields)

    def put_station_audio(self, name, data, mime):
        self.audio[name] = (data, mime)
        return True

    def get_station_audio(self, name):
        return self.audio[name]


def test_a_station_is_checked_before_it_is_kept():
    assert stations.clean_station("action", "  רוצה  להמשיך? ", " לחץ אישור ") == ("action", "רוצה להמשיך?", "לחץ אישור")
    for bad in (("video", "x", "y"), ("share", "", "y"), ("share", "x", ""), ("share", "x" * 81, "y")):
        try:
            stations.clean_station(*bad)
        except ValueError:
            continue
        raise AssertionError(bad)
    token = stations.sign("k", 5)
    assert stations.signed("k", 5, token) and not stations.signed("k", 6, token) and not stations.signed("", 5, token)
    body = stations.payload("station_action", {"id": 3, "lesson": "l2", "kind": "action", "title": "T"},
                            {"email": "s@b.c", "name": "דני"}, "לוחמים (#7)")
    assert {k: body[k] for k in ("event", "email", "name", "class", "lesson", "station")} == {
        "event": "station_action", "email": "s@b.c", "name": "דני", "class": "לוחמים (#7)", "lesson": "l2", "station": 3}
    assert "time" in body and "listen_url" not in body


def test_stations_are_added_pressed_once_and_sent_to_the_webhook(monkeypatch):
    sent = []
    monkeypatch.setattr(stations, "post_later", lambda url, body, done=None: (sent.append((url, body)), done and done(True)))
    auth = FakeAuth()
    teacher = {"id": "u1", "email": "t@b.c", "roles": ["developer"], "permissions": ["*"]}
    for kind, title, body in (("share", "שתפו", "רוצים להפיץ? https://www.ahalawasahala.com/"),
                              ("action", "הנחה ללוחמים", "לחץ אישור ונחזור אליך"), ("record", "הודעה לאמיר", "הקליטו")):
        plan = teacher_operations.prepare_content(auth, teacher, "create_lesson_station", station_kind=kind, title=title,
                                                  body=body, lesson=LESSON, pos=1, ord=len(auth.st))
        assert plan["preview"]["target"]["kind"] == kind and ("sends_to_webhook" in plan["preview"]) == (kind != "share")
        teacher_operations.apply_content(auth, teacher, plan)
    try:
        teacher_operations.prepare_content(auth, teacher, "create_lesson_station", station_kind="game", title="x", body="y", lesson=LESSON)
        raise AssertionError("an unknown kind was taken")
    except teacher_operations.TeacherOperationError:
        pass
    plan = teacher_operations.prepare_content(auth, teacher, "reorder_lesson_content", ordered_items=[
        {"kind": "stations", "id": 3, "pos": 0, "ord": 0}, {"kind": "stations", "id": 1, "pos": 2, "ord": 1}])
    teacher_operations.apply_content(auth, teacher, plan)
    assert [(s["id"], s["pos"]) for s in auth.st] == [(1, 2), (2, 1), (3, 0)]
    assert [s["kind"] for s in teacher_operations.public_content(auth, teacher)["lesson_stations"]] == ["share", "action", "record"]

    with TestClient(create_app(scorer_for(emissions(["w"])), auth=auth)) as c:
        c.app.state.keys.get = lambda name: "https://hook.eu2.make.com/abc" if name == "STATIONS_WEBHOOK_URL" else ""
        s, t = {"Authorization": "Bearer s"}, {"Authorization": "Bearer t"}
        got = c.get("/api/stations", headers=s).json()
        assert [x["id"] for x in got["stations"]] == [3, 2, 1] and got["done"] == []
        # the press: kept once, sent with who, which class, lesson and station
        assert c.post("/api/stations/1/action", headers=s).status_code == 404   # a share station has no press
        assert c.post("/api/stations/2/action", headers=s).status_code == 200
        assert c.post("/api/stations/2/action", headers=s).status_code == 409
        url, body = sent[-1]
        assert url == "https://hook.eu2.make.com/abc" and len(sent) == 1
        assert {k: body[k] for k in ("event", "email", "name", "class", "lesson", "station")} == {
            "event": "station_action", "email": "s@b.c", "name": "דני", "class": "לוחמים (#7)", "lesson": LESSON, "station": 2}
        assert auth.resp[0]["sent"] is True and c.get("/api/stations", headers=s).json()["done"] == [2]
        # the recording: kept privately; the webhook gets a link that opens it, and only it
        assert c.post("/api/stations/3/recording", headers={**s, "Content-Type": "text/plain"}, content=b"x").status_code == 415
        assert c.post("/api/stations/3/recording", headers={**s, "Content-Type": "audio/webm"}, content=b"").status_code == 413
        assert c.post("/api/stations/3/recording", headers={**s, "Content-Type": "audio/webm;codecs=opus"}, content=b"OGG").status_code == 200
        assert c.post("/api/stations/3/recording", headers={**s, "Content-Type": "audio/webm"}, content=b"OGG").status_code == 409
        body = sent[-1][1]
        assert body["event"] == "station_recording" and "/api/stations/recordings/2?t=" in body["listen_url"]
        link = body["listen_url"].split("://", 1)[1].split("/", 1)[1]
        assert c.get("/" + link).content == b"OGG"
        assert c.get("/api/stations/recordings/2?t=nope").status_code == 404
        assert c.get("/api/stations/recordings/1?t=" + link.split("t=")[1]).status_code == 404
        # the panel's list: the developers, and the accounts given stations.recordings; no student
        assert c.get("/api/admin/station-recordings", headers=s).status_code == 403
        auth.developers = frozenset({"t@b.c"})
        rows = c.get("/api/admin/station-recordings", headers=t)
        assert rows.status_code == 200, rows.text
        assert [(r["email"], r["name"], r["class"], r["station"], r["sent"]) for r in rows.json()["recordings"]] == [
            ("s@b.c", "דני", "לוחמים (#7)", "הודעה לאמיר", True)]
        assert c.get("/api/admin/station-recordings/2/audio", headers=t).content == b"OGG"
        # a manager deletes a station from the panel; a student cannot
        assert c.delete("/api/stations/1", headers=s).status_code == 403
        assert c.delete("/api/stations/1", headers=t).status_code == 200 and [x["id"] for x in auth.st] == [2, 3]
