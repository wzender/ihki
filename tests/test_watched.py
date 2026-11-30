"""Which videos an account opened is kept by account (table `video_watched`), so a phone and a computer agree."""
from test_tutor import TutorAuth, bearer, client, FakeClient

from app.auth import AuthUnavailable, CREATE_VIDEO_WATCHED, SupabaseAuth


class WatchedAuth(TutorAuth):
    def __init__(self, table=True):
        super().__init__()
        self.table = {} if table else None

    def watched_videos(self, email):
        if self.table is None:
            return None
        rows = self.table.get(email.lower(), set())
        return {"library": sorted(i for k, i in rows if k == "library"), "daily": sorted(i for k, i in rows if k == "daily")}

    def mark_watched(self, email, marks):
        if self.table is None:
            return False
        self.table.setdefault(email.lower(), set()).update(marks)
        return True


def test_the_marks_are_kept_by_account_and_read_on_another_device():
    auth = WatchedAuth()
    with client(auth, FakeClient()) as c:
        assert c.get("/api/me/watched", headers=bearer("dana")).json() == {"library": [], "daily": [], "kept": True}
        r = c.post("/api/me/watched", json={"videos": [{"kind": "library", "id": 7}, {"kind": "daily", "id": 3}]},
                   headers=bearer("dana"))
        assert r.status_code == 200 and r.json()["kept"]
        got = c.get("/api/me/watched", headers=bearer("dana")).json()   # the computer, signed in as the same account
        assert got == {"library": [7], "daily": [3], "kept": True}
        assert c.get("/api/me/watched", headers=bearer("rina")).json()["library"] == []   # another account's are its own
        assert c.post("/api/me/watched", json={"videos": [{"kind": "x", "id": 1}]}, headers=bearer("dana")).status_code == 400
        assert c.post("/api/me/watched", json={"videos": [{"kind": "library", "id": "1"}]}, headers=bearer("dana")).status_code == 400


def test_before_the_table_is_made_the_marks_stay_on_the_device():
    with client(WatchedAuth(table=False), FakeClient()) as c:
        got = c.get("/api/me/watched", headers=bearer("dana")).json()
        assert got["kept"] is False and got["library"] == []
        assert c.post("/api/me/watched", json={"videos": [{"kind": "library", "id": 7}]},
                      headers=bearer("dana")).json() == {"ok": True, "kept": False}


def test_the_store_reads_and_writes_the_table(monkeypatch):
    a = SupabaseAuth("https://p.supabase.co", "pub", secret="secret")
    calls = []

    def fake(path, method="GET", body=None, prefer="", timeout=10):
        calls.append((method, path, body))
        if method == "GET":
            return [{"kind": "library", "video_id": 5}, {"kind": "daily", "video_id": 2}]
    monkeypatch.setattr(a, "_admin", fake)
    assert a.watched_videos("Dana@x.com") == {"library": [5], "daily": [2]}
    assert "email=eq.dana%40x.com" in calls[0][1]
    assert a.mark_watched("Dana@x.com", [("library", 5)])
    assert calls[1][2] == [{"email": "dana@x.com", "kind": "library", "video_id": 5}]

    def missing(*a, **k):
        raise AuthUnavailable("answered 404")
    monkeypatch.setattr(a, "_admin", missing)
    assert a.watched_videos("dana@x.com") is None and a.mark_watched("dana@x.com", [("daily", 1)]) is False
    assert "primary key (email, kind, video_id)" in CREATE_VIDEO_WATCHED and "revoke all" in CREATE_VIDEO_WATCHED
