"""Editions of the course: a version written again for the classes that start it (דצמבר 2026: שלב א and שלב ב anew),
beside the one the classes already in the course keep (פברואר 2026). A new edition's levels are numbered in a block of
their own (11, 12; lessons "11.1"...), so they never take the numbers of the first edition's later levels (שלב ג is 3,
as the library has it); they get a מערכת דיגיטלית of their own, and the staff see them with their edition."""
import pytest
from fastapi.testclient import TestClient

from app import course, library
from app.access import class_library, class_sections
from app.course import CourseError
from app.course_draft import apply
from tests.test_access_tiers import MANAGER, STUDENT, TierAuth
from tests.test_course_draft import doc, ready  # noqa: F401 (fixtures)
from tests.test_course_store import served  # noqa: F401 (a fixture)
from tests.test_scoring import emissions, scorer_for

DEC = "דצמבר 2026"


def december(doc):
    new, _ = apply(doc, {"op": "add_level", "name": "שלב א", "count": 10, "edition": DEC})
    new, _ = apply(new, {"op": "add_level", "name": "שלב ב", "count": 9})   # the last level's edition by default
    new, _ = apply(new, {"op": "add_lesson", "level": 11, "n": 1})
    new, _ = apply(new, {"op": "add_topic", "level": 11, "n": 1, "tid": "say", "name": "היכרות", "kind": "say"})
    new, _ = apply(new, {"op": "add_items", "cat": "l11.1-say", "items": [{"he": "שלום", "ar": "مرحبا"}]})
    return new


def test_a_new_editions_levels_have_numbers_of_their_own_and_count_their_lessons_from_one(doc):
    new = december(doc)
    assert [(lv["level"], lv["name"], course.edition_of(lv)) for lv in new["levels"]] == [
        (1, "שלב א", "פברואר 2026"), (2, "שלב ב", "פברואר 2026"), (11, "שלב א", DEC), (12, "שלב ב", DEC)]
    assert [lv["first"] for lv in new["levels"][2:]] == [1, 11]   # שלב ב of December goes on from its own שלב א
    compiled = course.compile_course(new)
    assert compiled.levels[2:] == [{"id": "11", "name": "שלב א", "edition": DEC}, {"id": "12", "name": "שלב ב", "edition": DEC}]
    first = next(l for l in compiled.lessons if l["id"] == "11.1")
    assert first["name"] == "שיעור 1" and first["level"] == "11" and "soon" not in first
    assert any(p["cat"] == "l11.1-say" for p in compiled.phrases)
    # the first edition goes on: its שלב ג is level 3, before December's, and numbered on from its שלב ב
    more, _ = apply(new, {"op": "add_level", "name": "שלב ג", "count": 10, "edition": "פברואר 2026"})
    assert [lv["level"] for lv in more["levels"]] == [1, 2, 3, 11, 12] and more["levels"][2]["first"] == 19
    # the last level of an edition can go (while empty); not one before it
    with pytest.raises(CourseError, match="האחרון"):
        apply(more, {"op": "delete_level", "level": 11})
    gone, _ = apply(more, {"op": "delete_level", "level": 3})
    assert [lv["level"] for lv in gone["levels"]] == [1, 2, 11, 12]


@pytest.mark.parametrize("change, says", [
    (lambda d: d["levels"].append({**d["levels"][-1], "level": 14, "lessons": []}), "ברצף"),
    (lambda d: d["levels"].append({**d["levels"][-1], "level": 13, "lessons": []}), "כבר יש שלב"),
    (lambda d: d["levels"].append({**d["levels"][-1], "level": 21, "lessons": []}), "טווח"),
    (lambda d: d["levels"][-1].update(edition="x" * 41), "ארוך"),
])
def test_an_edition_that_breaks_the_numbering_does_not_validate(doc, change, says):
    new = december(doc)
    change(new)
    with pytest.raises(CourseError, match=says):
        course.validate(new)


def test_the_same_name_is_refused_within_an_edition_only(doc):
    new = december(doc)
    with pytest.raises(CourseError, match="כבר יש שלב"):
        apply(new, {"op": "add_level", "name": "שלב ב", "count": 3})   # December's already
    with pytest.raises(CourseError, match="כבר יש שלב"):
        apply(new, {"op": "update_level", "level": 12, "name": "שלב א"})


def test_a_published_edition_gets_its_own_digital_library_and_class_collections(ready, monkeypatch):
    from app.main import create_app
    monkeypatch.setattr(library, "BASE_ROWS", [*library.SEED_ROWS, *library.LESSON_ROWS])   # the built sections on
    library.reset()
    auth, store = ready
    with TestClient(create_app(scorer_for(emissions(["w", "eː", "n"])), auth=TierAuth(), course_store=store)) as c:
        state = c.app.state
        store.change({"op": "add_level", "name": "שלב א", "count": 10, "edition": DEC}, "boss")
        for op in ({"op": "add_lesson", "level": 11, "n": 1},
                   {"op": "add_topic", "level": 11, "n": 1, "tid": "say", "name": "היכרות", "kind": "say"},
                   {"op": "add_items", "cat": "l11.1-say", "items": [{"he": "שלום", "ar": "مرحبا"}]}):
            store.change(op, "boss", auth.course_draft()["updated_at"])
        assert c.post("/api/course/publish", json={"number": 2, "confirm": True}, headers=MANAGER).json()["published"]
        names = {col["id"]: col["name"] for col in state.class_content_collections}
        assert names["arabic-stage-1"] == "שלב א · פברואר 2026" and names["arabic-stage-11"] == f"שלב א · {DEC}"
        # its own מערכת דיגיטלית, with its level and its lessons' sections
        tree = library.tree()
        assert tree.nodes["ed11"]["name"] == f"מערכת דיגיטלית · {DEC}" and tree.nodes["ed11"]["parent"] == ""
        assert tree.nodes["d11"]["parent"] == "ed11" and library.lesson_section("11.1") == "lesson-11-1"
        assert library.is_digital_root("ed11") and library.is_digital_root("digital") and not library.is_digital_root("avot")
        # a December class sees its edition's lessons, not the first's; a February class the other way round
        dec = {"name": "דצמבר", "lessons": ["11.1", "11.2"], "library_sections": ["ed11"]}
        assert "lesson-11-1" in class_library(dec) and "lesson-2-1" not in class_library(dec)
        assert class_sections({"name": "ישנה", "lessons": ["11.1"]}) == ["d11"]   # a class saved without sections
        feb = {"name": "פברואר", "lessons": ["1", "2"], "library_sections": ["digital"]}
        assert "lesson-11-1" not in class_library(feb)
        # learners get the level's name; the edition comes with it for the staff to show
        served = c.get("/api/phrases", headers=STUDENT).json()
        assert {"id": "11", "name": "שלב א", "edition": DEC} in served["levels"]
        # what a December learner has learnt reaches back to their edition's start only (the tutor's words too)
        from app import phrases, tutor
        assert phrases.through("11.1", ["1", "2", "2.1", "11.1"]) == ["11.1"]
        assert phrases.through("2.1", ["1", "2", "2.1", "11.1"]) == ["1", "2", "2.1"]
        tutor.vocabulary.cache_clear()
        learnt, _ = tutor.vocabulary("11.1")
        feb_words = {ar for ar, _, _ in tutor.vocabulary("1")[0]}
        assert feb_words and not feb_words & {ar for ar, _, _ in learnt}
        public = {n["id"]: n for n in library.public_sections()}
        assert public["ed11"]["digital"] and public["digital"]["digital"]


def test_an_edition_is_named_before_its_first_level_and_filled_by_add_level(doc):
    new, _ = apply(doc, {"op": "add_edition", "edition": "  ינואר   2027 "})
    assert new["editions"] == ["ינואר 2027"] and course.editions(new) == ["פברואר 2026", "ינואר 2027"]
    assert course.compile_course(new).levels == course.compile_course(doc).levels   # learners see no change
    with pytest.raises(CourseError):
        apply(new, {"op": "add_edition", "edition": "ינואר 2027"})
    with pytest.raises(CourseError):
        apply(new, {"op": "add_edition", "edition": "פברואר 2026"})
    filled, _ = apply(new, {"op": "add_level", "name": "שלב א", "count": 10, "edition": "ינואר 2027"})
    assert course.editions(filled) == ["פברואר 2026", "ינואר 2027"] and filled["levels"][-1]["level"] == 11
    with pytest.raises(CourseError):   # it has a level now
        apply(filled, {"op": "delete_edition", "edition": "ינואר 2027"})
    gone, _ = apply(new, {"op": "delete_edition", "edition": "ינואר 2027"})
    assert "editions" not in gone and course.editions(gone) == ["פברואר 2026"]


def test_a_broken_list_of_editions_is_refused(doc):
    for bad in ("ינואר 2027", ["ינואר 2027", "ינואר 2027"], [""], ["x" * 41]):
        with pytest.raises(CourseError):
            course.validate({**doc, "editions": bad})
