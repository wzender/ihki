"""The attempts are kept in memory and only the newer ones are read again (Supabase's egress)."""
import urllib.parse

from app import auth as auth_mod
from app.auth import SupabaseAuth


def table(n):
    return [{"id": i, "user_id": "u1" if i % 2 else "u2", "cat": "c", "phrase": f"p{i}", "score": 50,
             "unrelated": False, "created_at": f"2026-12-14T10:00:{i % 60:02d}+00:00"} for i in range(1, n + 1)]


class Store(SupabaseAuth):
    def __init__(self):
        super().__init__("https://x.supabase.co", "pub", secret="sec")
        self.rows, self.read = table(30), 0

    def _query(self, path):
        q = dict(urllib.parse.parse_qsl(path.split("?", 1)[1]))
        rows = [r for r in self.rows if "id" not in q or r["id"] > int(q["id"][3:])]
        if "user_id" in q:
            rows = [r for r in rows if r["user_id"] == q["user_id"][3:]]
        rows.sort(key=lambda r: r["id"], reverse=q["order"].endswith("desc"))
        off, lim = int(q.get("offset", 0)), int(q["limit"])
        out = rows[off:off + lim]
        self.read += len(out)
        return [{k: r[k] for k in q["select"].split(",")} for r in out]

    def _admin(self, path, method="GET", body=None, prefer="", timeout=0):
        assert method == "GET" and path.startswith("/rest/v1/attempts")
        return self._query(path)

    def _get(self, path, token, key):
        return self._query(path + "&user_id=eq.u1")   # row-level security: the token's student


def test_the_panel_reads_only_the_new_attempts():
    s = Store()
    assert [r["id"] for r in s.all_attempts()][:3] == [30, 29, 28] and s.read == 30
    s.read = 0
    s.rows += table(33)[30:]
    got = s.all_attempts()
    assert len(got) == 33 and got[0]["id"] == 33 and len({r["id"] for r in got}) == 33
    assert s.read == 33 - (30 - auth_mod.ATTEMPTS_OVERLAP if 30 > auth_mod.ATTEMPTS_OVERLAP else 0)   # the new, and the overlap
    assert [r["id"] for r in s.all_attempts(limit=2)] == [33, 32]
    got[0]["score"] = 0
    assert s.all_attempts()[0]["score"] == 50   # what a caller changes is its own copy
    s.forget_attempts(); s.read = 0
    s.all_attempts()
    assert s.read == 33   # read whole again


def test_a_students_history_is_kept_and_only_the_new_is_read(monkeypatch):
    s = Store()
    s._cache["tok"] = (1e18, {"id": "u1", "email": "a@b.c"})
    first = s.attempts("tok")
    assert [r["id"] for r in first][:2] == [29, 27] and len(first) == 15
    s.rows += table(34)[30:]
    s.rows = s.rows[:-1] + [{**table(34)[33], "user_id": "u2"}]   # 34 is another student's
    s.read = 0
    again = s.attempts("tok")
    assert [r["id"] for r in again][:2] == [33, 31] and len(again) == 17 and len({r["id"] for r in again}) == 17
    assert s.read <= 17   # never more than the student's own rows
    monkeypatch.setattr(auth_mod, "ATTEMPTS_FULL_EVERY", -1)   # the whole history is read again after a while
    s.rows = [r for r in s.rows if r["id"] != 1]
    assert 1 not in {r["id"] for r in s.attempts("tok")}
    assert len(s.attempts("other-token")) == 16   # an unknown token: read, not kept
    assert "" not in s._my_attempts
