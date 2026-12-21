"""A class turns features on for its students (access.CLASS_FEATURES), e.g. the daily talk: set by a manager in the
class editor or through MCP, and given to the class's students whatever their tier says (their own exception wins)."""
import pytest

from app import class_management, teacher_operations as ops
from app.access import CLASS_FEATURES, resolve_user_access
from app.auth import AuthUnavailable, SupabaseAuth
from tests.test_access_tiers import TierAuth
from tests.test_teacher_operations import ADMIN, TEACHER, Store


class FeatureStore(Store):
    """A store that keeps a class's features, as the classes table does once it has the column."""
    def save_class(self, class_id, name, emails, nicknames, lessons, homeworks=(), dailies=None,
                   subject="", teachers=None, features=None, **more):
        super().save_class(class_id, name, emails, nicknames, lessons, homeworks, dailies, subject, teachers)
        if features is not None:
            next(row for row in self.class_rows if row["name"] == name)["features"] = list(features)


def morning(auth, overrides=None):
    if overrides is not None:
        auth.overrides = overrides
    user = resolve_user_access(auth, {"id": "student-1", "email": "student@example.com"})
    return "tutor.morning" in user["permissions"]


class ClassAuth(TierAuth):
    def __init__(self):
        super().__init__({})
        self.overrides = {}

    def access_for(self, user_id, fresh=False):
        row = super().access_for(user_id)
        if user_id == "student-1" and self.overrides:
            return {**(row or {"roles": ["student", "flagger"], "entitlements": []}), "overrides": self.overrides}
        return row


def test_the_daily_talk_is_a_class_feature():
    assert CLASS_FEATURES == {"tutor.morning": "השיחה היומית"}


def test_a_class_gives_its_students_the_daily_talk():
    auth = ClassAuth()
    assert not morning(auth)   # students have no daily talk by default
    auth.class_rows[0]["features"] = ["tutor.morning"]
    assert morning(auth)
    assert not morning(auth, {"tutor.morning": False})   # the student's own exception wins
    auth.class_rows[0]["features"] = ["something.else"]
    assert not morning(auth, {})


def test_a_manager_turns_it_on_and_off_and_the_workspace_shows_it():
    store = FeatureStore()
    plan = ops.prepare_class(store, ADMIN, "set_class_features", class_id=1, features=["tutor.morning"])
    assert plan["preview"]["changes"] == [{"field": "features", "before": [], "after": ["tutor.morning"]}]
    ops.apply_class(store, ADMIN, plan)
    assert store.class_rows[0]["features"] == ["tutor.morning"]
    shown = next(c for c in ops.workspace(store, ADMIN)["classes"] if c["id"] == 1)
    assert shown["features"] == ["tutor.morning"] and shown["features_names"] == ["השיחה היומית"]
    off = ops.prepare_class(store, ADMIN, "update_class", class_id=1, features=[])
    ops.apply_class(store, ADMIN, off)
    assert store.class_rows[0]["features"] == []


def test_only_a_manager_and_only_known_features():
    store = FeatureStore()
    with pytest.raises(ops.TeacherOperationError) as refused:
        ops.prepare_class(store, TEACHER, "set_class_features", class_id=1, features=["tutor.morning"])
    assert refused.value.code == "subject_admin_required"
    with pytest.raises(ops.TeacherOperationError) as changed:   # nor by saving the class with it
        ops.prepare_class(store, TEACHER, "update_class", class_id=1, features=["tutor.morning"])
    assert changed.value.code == "subject_admin_required"
    plan = ops.prepare_class(store, TEACHER, "update_class", class_id=1, name="כיתה ב", features=[])   # unchanged: fine
    assert plan["after"]["name"] == "כיתה ב"
    with pytest.raises(ops.TeacherOperationError) as unknown:
        ops.prepare_class(store, ADMIN, "set_class_features", class_id=1, features=["games.all"])
    assert unknown.value.code == "class_features_invalid"


def test_a_table_without_the_column_saves_the_class_and_asks_for_the_sql():
    auth = SupabaseAuth.__new__(SupabaseAuth)
    auth.classes_edition_missing, auth.classes_features_missing, auth._classes, sent = False, False, None, []

    def admin(path, method, body=None):
        sent.append(dict(body))
        for column in ("edition", "features"):
            if column in body:
                raise AuthUnavailable(f"PGRST204: Could not find the '{column}' column of 'classes'")
        return [{"id": 3}]
    auth._admin = admin
    auth.save_class(None, "חדשה", [], {}, ["1"], subject="ערבית", edition="פברואר 2026", features=["tutor.morning"])
    assert auth.classes_edition_missing and auth.classes_features_missing
    assert "features" not in sent[-1] and "edition" not in sent[-1] and sent[-1]["name"] == "חדשה"
    assert "add column if not exists features" in class_management.MIGRATE_FEATURES


def test_a_homework_whose_topic_is_gone_never_blocks_turning_a_feature_on():
    """Class 42 (21.12): its old homework's topic left the course, and every change to the class was refused."""
    store = FeatureStore()
    store.class_rows[0]["homeworks"] = [{"topic": "gone-topic", "due": None}]
    lessons = {"some-topic": "1"}   # the course's topics now: the homework's is gone
    plan = ops.prepare_class(store, ADMIN, "set_class_features", class_id=1, features=["tutor.morning"],
                             topic_lessons=lessons)
    ops.apply_class(store, ADMIN, plan)
    assert store.class_rows[0]["features"] == ["tutor.morning"]
    with pytest.raises(ops.TeacherOperationError):   # a homework given now is still checked
        ops.prepare_class(store, ADMIN, "assign_homework", class_id=1, homeworks=[{"topic": "gone-topic"}],
                          topic_lessons=lessons)
