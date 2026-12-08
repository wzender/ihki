"""A class keeps the course edition it studies (e.g. פברואר 2026): set in the panel or through MCP, checked against its
lessons, and read from them when the class keeps none."""
import pytest

from app import class_management, teacher_operations as ops
from app.auth import AuthUnavailable, SupabaseAuth
from tests.test_teacher_operations import ADMIN, Store

EDITIONS = [
    {"id": "arabic-stage-1", "name": "שלב א · פברואר 2026", "subject": "ערבית", "edition": "פברואר 2026", "content_ids": ["1", "2"]},
    {"id": "arabic-stage-11", "name": "שלב א · ינואר 2027", "subject": "ערבית", "edition": "ינואר 2027", "content_ids": ["11.1"]},
]


class EditionStore(Store):
    """A store that keeps the edition, as the classes table does once it has the column."""
    def save_class(self, class_id, name, emails, nicknames, lessons, homeworks=(), dailies=None,
                   subject="", teachers=None, edition=None):
        super().save_class(class_id, name, emails, nicknames, lessons, homeworks, dailies, subject, teachers)
        if edition is not None:
            next(row for row in self.class_rows if row["name"] == name)["edition"] = edition or None


@pytest.fixture(autouse=True)
def served_editions(monkeypatch):
    monkeypatch.setattr(class_management, "LESSON_EDITIONS", {"1": "פברואר 2026", "2": "פברואר 2026", "11.1": "ינואר 2027"})
    monkeypatch.setattr(class_management, "EDITIONS", ["פברואר 2026", "ינואר 2027"])


def classroom(store):
    return next(row for row in ops.workspace(store, ADMIN)["classes"] if row["id"] == 1)


def test_an_edition_is_kept_shown_and_taken_off():
    store = EditionStore()
    assert classroom(store)["edition"] == "פברואר 2026" and classroom(store)["edition_source"] == "lessons"
    plan = ops.prepare_class(store, ADMIN, "update_class", class_id=1, edition=" פברואר  2026 ", collections=EDITIONS)
    assert plan["after"]["edition"] == "פברואר 2026"
    ops.apply_class(store, ADMIN, plan)
    assert store.class_rows[0]["edition"] == "פברואר 2026"
    assert classroom(store)["edition_source"] == "class"
    cleared = ops.prepare_class(store, ADMIN, "update_class", class_id=1, edition="", collections=EDITIONS)
    ops.apply_class(store, ADMIN, cleared)
    assert store.class_rows[0]["edition"] is None
    assert classroom(store)["edition"] == "פברואר 2026" and classroom(store)["edition_source"] == "lessons"


def test_a_new_class_keeps_its_edition():
    store = EditionStore()
    plan = ops.prepare_class(store, ADMIN, "create_class", name="ינואר", subject="ערבית",
                             content_ids=["11.1"], edition="ינואר 2027", collections=EDITIONS)
    ops.apply_class(store, ADMIN, plan)
    assert next(row for row in store.class_rows if row["name"] == "ינואר")["edition"] == "ינואר 2027"


def test_an_edition_must_match_the_lessons_and_the_course():
    store = EditionStore()
    with pytest.raises(ops.TeacherOperationError, match="מהדורה אחרת") as wrong:
        ops.prepare_class(store, ADMIN, "update_class", class_id=1, edition="ינואר 2027", collections=EDITIONS)
    assert wrong.value.code == "class_edition_invalid"
    with pytest.raises(ops.TeacherOperationError, match="אין מהדורה בשם"):
        ops.prepare_class(store, ADMIN, "update_class", class_id=1, edition="מרץ 2030", collections=EDITIONS)
    with pytest.raises(class_management.ClassManagementError, match="רק לכיתה של קורס הערבית"):
        class_management.check_edition("פברואר 2026", ["f"], "מתמטיקה", EDITIONS)


def test_a_store_without_editions_still_saves_the_class():
    store = Store()   # takes no edition keyword
    plan = ops.prepare_class(store, ADMIN, "update_class", class_id=1, name="כיתה א׳", edition="פברואר 2026",
                             collections=EDITIONS)
    ops.apply_class(store, ADMIN, plan)
    assert store.class_rows[0]["name"] == "כיתה א׳" and "edition" not in store.class_rows[0]


def test_a_table_without_the_column_saves_the_class_and_asks_for_the_sql():
    auth = SupabaseAuth.__new__(SupabaseAuth)
    auth.classes_edition_missing, auth._classes, sent = False, None, []

    def admin(path, method, body=None):
        sent.append(dict(body))
        if "edition" in body:
            raise AuthUnavailable("PGRST204: Could not find the 'edition' column of 'classes'")
        return [{"id": 3}]
    auth._admin = admin
    auth.save_class(None, "חדשה", [], {}, ["1"], subject="ערבית", edition="פברואר 2026")
    assert auth.classes_edition_missing and "edition" not in sent[-1] and sent[-1]["name"] == "חדשה"
    assert "add column if not exists edition" in class_management.MIGRATE_EDITION
