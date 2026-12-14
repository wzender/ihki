"""ניהול's summary reads every student's attempts in full (then only the new ones, see test_attempts_kept.py): in pages read at once, none lost and none counted twice."""
import threading
import urllib.parse

from app import auth as auth_module
from app.auth import SupabaseAuth


def fake(total: int, shift_after: int | None = None):
    """An attempts table of `total` rows (ids total..1, newest first); after `shift_after` reads, a new recording
    moves every later page down a row."""
    auth = SupabaseAuth.__new__(SupabaseAuth)
    calls, lock = [], threading.Lock()
    rows = [{"id": i, "user_id": "u", "cat": "c", "phrase": i, "score": 80, "unrelated": False, "created_at": ""}
            for i in range(total, 0, -1)]

    def admin(path, *a, **k):
        q = dict(urllib.parse.parse_qsl(path.split("?", 1)[1]))
        with lock:
            calls.append(int(q["offset"]))
            table = ([{**rows[0], "id": total + 1}] + rows) if shift_after is not None and len(calls) > shift_after else rows
        start = int(q["offset"])
        return table[start:start + int(q["limit"])]
    auth._admin = admin
    return auth, calls


def test_a_short_history_is_one_read():
    auth, calls = fake(300)
    assert len(auth._read_all_attempts(auth_module.MAX_CLASS_ATTEMPTS)) == 300 and calls == [0]


def test_a_long_history_is_read_in_pages_at_once_each_row_once(monkeypatch):
    monkeypatch.setattr(auth_module, "PAGE", 100)
    auth, calls = fake(1250, shift_after=1)   # a recording saved after the first page
    got = auth._read_all_attempts(auth_module.MAX_CLASS_ATTEMPTS)
    assert sorted(r["id"] for r in got) == list(range(1, 1251))   # the shifted pages' repeated rows are kept once
    # the first page alone, then waves of 8 at once: 0, 100-800, 900-1600 (the last wave's pages past the end are empty)
    assert calls[0] == 0 and sorted(calls) == [k * 100 for k in range(17)]
    assert len(auth._read_all_attempts(150)) == 150
