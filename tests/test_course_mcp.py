"""The MCP's course tools (app/course_mcp.py): reading the workbook, preparing and making a change to the draft,
replacing a topic from a revised page, adding a word, and publishing a version, each only through its approval."""
import asyncio
import copy
from types import SimpleNamespace

import pytest

from app.grok_mcp import ApprovalStore, ClassApprovalStore, MutationLimiter, build
from tests.test_course_draft import ready, topic  # noqa: F401 (ready: a fixture)
from tests.test_course_store import served  # noqa: F401 (a fixture)
from tests.test_grok_mcp import Clock

MANAGER = {"id": "teacher-1", "email": "teacher@example.com",
           "permissions": ["management.access", "course.edit", "course.publish"]}
OTHER = {**MANAGER, "id": "teacher-2", "email": "other@example.com"}
MATH = {"id": "math-1", "email": "math@example.com", "permissions": ["management.access", "users.manage"]}


class Session:
    """An MCP server over the store, whose caller is `who` (changed between calls)."""

    def __init__(self, auth, store):
        self.who = MANAGER
        host = SimpleNamespace(state=SimpleNamespace(auth=auth, course=store, mcp_build_info={"version": "test"}))
        clock = Clock()
        self.server, _, _ = build(host, approvals=ApprovalStore(clock), limiter=MutationLimiter(clock),
                                  class_approvals=ClassApprovalStore(clock), actor_provider=lambda: self.who)

    def __call__(self, name, **arguments):
        return asyncio.run(self.server.call_tool(name, arguments)).structured_content


@pytest.fixture
def mcp(ready):
    auth, store = ready
    return auth, store, Session(auth, store)


def say_items(doc):
    return topic(doc, "l1-say")["items"]


def test_the_outline_and_a_topic_are_read_and_others_are_refused(mcp):
    auth, store, call = mcp
    outline = call("get_course_outline")
    assert outline["ok"] and outline["of"] == "published" and outline["draft"] is None
    lesson_1 = outline["levels"][0]["lessons"][0]
    say = next(t for t in lesson_1["topics"] if t["id"] == "l1-say")
    assert say["kind"] == "say" and say["size"] == len(say_items(auth.rows[1]["document"]))
    assert [lv["level"] for lv in call("get_course_outline", level=2)["levels"]] == [2]
    read = call("get_course_topic", cat="l1-say")
    first = say_items(auth.rows[1]["document"])[0]
    assert read["items"][0]["id"] == first["id"] and read["items"][0]["he"] == first["he"] and "variants" not in read["items"][0]
    past = call("get_course_topic", cat="l1-past")
    assert past["topic"]["generator"]["name"] == "past" and past["items"]
    call.who = MATH
    for name, args in [("get_course_outline", {}), ("get_course_topic", {"cat": "l1-say"}),
                       ("prepare_course_change", {"operation": "delete_items", "change": {"cat": "l1-say", "ids": [first["id"]]}}),
                       ("prepare_course_publish", {})]:
        refused = call(name, **args)
        assert refused["ok"] is False and "מנהלי קורס הערבית" in refused["error"]
    assert list(auth.rows) == [1]


def test_prepare_changes_nothing_and_publish_makes_exactly_the_previewed_change(mcp):
    auth, store, call = mcp
    before = copy.deepcopy(auth.rows)
    prepared = call("prepare_course_change", operation="add_items",
                    change={"cat": "l1-say", "at": 0, "items": [{"he": "שלום לכם", "tr": "מַרְחַבַּא זַרַאפֵה"}]})
    assert prepared["ok"] and prepared["published"] is False and auth.rows == before
    assert prepared["summary"]["items_added"] == 1 and prepared["guessed"] == ["זַרַאפֵה"]
    assert prepared["draft"]["number"] is None
    done = call("publish_course_change", approval_id=prepared["approval_id"])
    assert done["ok"] and done["learners_see_it"] is False and auth.rows[1]["status"] == "published"
    assert done["items_after"] == prepared["items_after"]
    assert [i["he"] for i in say_items(auth.rows[2]["document"])][0] == "שלום לכם"
    again = call("publish_course_change", approval_id=prepared["approval_id"])
    assert again["ok"] is False and "כבר נוצל" in again["error"]   # single use


def test_the_approval_is_the_managers_own_and_a_moved_draft_refuses_it(mcp):
    auth, store, call = mcp
    first = say_items(auth.rows[1]["document"])[0]
    prepared = call("prepare_course_change", operation="update_item",
                    change={"cat": "l1-say", "id": first["id"], "he": "משפט מתוקן"})
    assert prepared["effect"]["items_changed"][0]["fields"] == ["he"]
    call.who = OTHER
    assert call("publish_course_change", approval_id=prepared["approval_id"])["ok"] is False
    call.who = MANAGER
    stale = call("prepare_course_change", operation="update_item",
                 change={"cat": "l1-say", "id": first["id"], "he": "עוד תיקון"})
    store.change({"op": "delete_items", "cat": "l1-say", "ids": [say_items(auth.rows[1]["document"])[3]["id"]]}, "boss")
    snapshot = copy.deepcopy(auth.rows)
    refused = call("publish_course_change", approval_id=stale["approval_id"])
    assert refused["ok"] is False and "הטיוטה השתנתה" in refused["error"] and auth.rows == snapshot


def test_a_reworded_and_reordered_topic_keeps_every_matched_items_key(mcp):
    auth, store, call = mcp
    old = say_items(auth.rows[1]["document"])[:4]
    auth.attempt_rows = [{"cat": "l1-say", "phrase": i["key"], "user_id": u} for i in old for u in ("u1", "u2")]
    rest = say_items(auth.rows[1]["document"])[4:]
    page = [{"he": old[2]["he"], "ar": old[2].get("ar"), "tr": old[2].get("tr")},
            {"he": old[0]["he"].rstrip("?.!") + " בבקשה", **({"ar": old[0]["ar"]} if old[0].get("ar") else {"tr": old[0]["tr"]})},
            {"he": "משפט חדש לגמרי", "tr": "מַרְחַבַּא"},
            {"he": old[1]["he"], "ar": old[1].get("ar"), "tr": old[1].get("tr")}]
    page = [{k: v for k, v in p.items() if v} for p in page] + \
           [{k: i[k] for k in ("he", "ar", "tr", "he_say") if i.get(k)} for i in rest]
    prepared = call("prepare_course_change", operation="replace_topic_items", change={"cat": "l1-say", "items": page})
    assert prepared["ok"], prepared
    assert [i["id"] for i in prepared["effect"]["items_deleted"]] == [old[3]["id"]]
    assert prepared["effect"]["items_deleted"][0]["learners"] == 2
    assert prepared["summary"]["items_added"] == 1
    call("publish_course_change", approval_id=prepared["approval_id"])
    after = say_items(auth.rows[2]["document"])
    assert [(i["id"], i["key"]) for i in after[:2]] == [(old[2]["id"], old[2]["key"]), (old[0]["id"], old[0]["key"])]
    assert after[1]["he"].endswith("בבקשה") and (after[3]["id"], after[3]["key"]) == (old[1]["id"], old[1]["key"])
    assert after[2]["id"] >= auth.rows[1]["document"]["next_item_id"] and after[2]["key"] == "משפט חדש לגמרי"


def test_a_word_is_added_to_the_dictionary_only_through_its_approval(mcp):
    auth, store, call = mcp
    prepared = call("prepare_course_change", operation="add_word",
                    change={"word": "زرافة", "tr": "זַרַאפֵה", "meaning": "ג'ירפה"})
    assert prepared["ok"] and auth.words == {}
    done = call("publish_course_change", approval_id=prepared["approval_id"])
    assert done["ok"] and auth.words["زرافة"]["ipa_source"] == "rule"
    assert call("prepare_course_change", operation="add_word", change={"word": "مرحبا", "tr": "מַרְחַבַּא"})["ok"] is False


def test_a_version_is_published_only_through_the_approval_and_rolled_back_the_same_way(mcp):
    auth, store, call = mcp
    auth.class_rows = [{"id": 5, "name": "כיתה ה", "subject": "ערבית", "lessons": ["1"],
                        "homeworks": [{"topic": "l1-say"}]}]
    assert call("prepare_course_publish")["ok"] is False   # no draft yet
    change = call("prepare_course_change", operation="delete_topic", change={"cat": "l1-say"})
    call("publish_course_change", approval_id=change["approval_id"])
    prepared = call("prepare_course_publish")
    assert prepared["ok"] and prepared["number"] == 2 and prepared["replaces"] == 1
    assert prepared["summary"]["topics_deleted"] == 1
    assert prepared["affected_classes"] == [{"id": 5, "name": "כיתה ה", "lessons_not_written": [],
                                             "homework_dropped": ["l1-say"]}]
    assert auth.rows[2]["status"] == "draft" and store.number == 1   # preparing published nothing
    call.who = OTHER
    assert call("publish_course_version", approval_id=prepared["approval_id"])["ok"] is False
    call.who = MANAGER
    assert call("publish_course_version", approval_id="made-up")["ok"] is False
    assert auth.rows[2]["status"] == "draft"
    prepared = call("prepare_course_publish")
    done = call("publish_course_version", approval_id=prepared["approval_id"])
    assert done["ok"] and done["published"] and auth.rows[2]["status"] == "published" and store.number == 2
    back = call("prepare_course_publish", number=1)
    assert back["ok"] and back["status"] == "history" and back["summary"]["topics_added"] == 1
    assert call("publish_course_version", approval_id=back["approval_id"])["ok"] and store.number == 1


def test_the_instructions_explain_drafts_preview_and_publishing(mcp):
    _, _, call = mcp
    text = call.server.instructions
    for word in ("draft", "get_course_outline", "prepare_course_change", "replace_topic_items", "תצוגה כתלמיד",
                 "prepare_course_publish", "roll back"):
        assert word in text
    tools = {t.name: t for t in asyncio.run(call.server.list_tools())}
    change = tools["prepare_course_change"]
    assert set(change.input_schema["properties"]) == {"operation", "change"}
    assert "replace_topic_items" in change.input_schema["properties"]["operation"]["enum"]
    assert "only after the manager" in change.description and "learners" in tools["prepare_course_publish"].description


def test_a_lesson_is_named_and_a_levels_numbering_moved_with_their_preview(mcp):
    auth, store, call = mcp
    named = call("prepare_course_change", operation="update_lesson", change={"level": 2, "n": 1, "label": "שיעור הכנה"})
    assert named["ok"] and named["effect"]["lessons_renamed"][0] == {"id": "2.1", "from": "שיעור 10", "to": "שיעור הכנה"}
    assert named["effect"]["lesson_names"][:2] == ["2.1: שיעור 10 → שיעור הכנה", "2.2: שיעור 11 → שיעור 10"]
    assert call("publish_course_change", approval_id=named["approval_id"])["ok"]
    moved = call("prepare_course_change", operation="update_level", change={"level": 2, "first": 11})
    assert moved["ok"] and moved["effect"]["levels_changed"][0]["first"] == 11
    assert "2.2: שיעור 10 → שיעור 11" in moved["effect"]["lesson_names"]   # against the draft
    assert call("publish_course_change", approval_id=moved["approval_id"])["ok"]
    level_2 = call("get_course_outline", level=2)["levels"][0]
    shown = {l["id"]: (l["label"], l["display"]) for l in level_2["lessons"] + level_2["planned"]}
    assert shown["2.1"] == ("שיעור הכנה", "שיעור הכנה") and shown["2.2"] == (None, "שיעור 11")
    publish = call("prepare_course_publish")
    # against what learners have now: the named lesson, and the next one keeps its number
    assert publish["ok"] and publish["effect"]["lesson_names"][:2] == ["2.1: שיעור 10 → שיעור הכנה", "2.2: שיעור 11 (ללא שינוי)"]
    assert auth.rows[1]["status"] == "published" and "labels" not in auth.rows[1]["document"]["levels"][1]   # learners: not yet


def test_a_slash_in_an_items_hebrew_letters_is_kept(mcp):
    auth, store, call = mcp
    prepared = call("prepare_course_change", operation="add_items",
                    change={"cat": "l1-say", "items": [{"he": "הראשון / הראשונה", "tr": "אֵלְאַוַّל / אֵלְאוּלַא"}]})
    assert prepared["ok"] and prepared["items_after"][-1]["tr"] == "אֵלְאַוַّל / אֵלְאוּלַא"


def test_a_topic_is_marked_a_story_and_unmarked_with_its_preview(mcp):
    auth, store, call = mcp
    from app import course
    kept = call("get_course_topic", cat="l2.1-story")["topic"]
    assert kept["story"] == {"voices": []}   # the level-2 stories carry it
    marked = call("prepare_course_change", operation="update_topic", change={"cat": "l1-say", "story": {"voices": []}})
    assert marked["ok"] and marked["summary"]["topics_changed"] == 1
    assert marked["effect"]["topics_changed"] == [{"id": "l1-say", "name": topic(auth.rows[1]["document"], "l1-say")["name"],
                                                   "fields": {"story": {"from": None, "to": {"voices": []}}}}]
    assert call("publish_course_change", approval_id=marked["approval_id"])["ok"]
    assert call("get_course_topic", cat="l1-say")["topic"]["story"] == {"voices": []}
    say = next(t for t in call("get_course_outline", level=1)["levels"][0]["lessons"][0]["topics"] if t["id"] == "l1-say")
    assert say["story"] == {"voices": []}
    draft = store.working()[0]
    assert next(c for c in course.compile_course(draft).categories if c["id"] == "l1-say")["story"] is True   # the path's mark
    unmarked = call("prepare_course_change", operation="update_topic", change={"cat": "l1-say", "story": None})
    assert unmarked["effect"]["topics_changed"][0]["fields"] == {"story": {"from": {"voices": []}, "to": None}}
    assert call("publish_course_change", approval_id=unmarked["approval_id"])["ok"]
    assert "story" not in call("get_course_topic", cat="l1-say")["topic"]
    added = call("prepare_course_change", operation="add_topic",
                 change={"level": 1, "n": 1, "tid": "tale", "name": "סיפור", "kind": "say", "story": {"voices": ["אמיר", "ראאף"]}})
    assert added["ok"] and added["effect"]["topics_added"][0]["id"] == "l1-tale"
    assert call("publish_course_change", approval_id=added["approval_id"])["ok"]
    assert call("get_course_topic", cat="l1-tale")["topic"]["story"] == {"voices": ["אמיר", "ראאף"]}
    for bad in ({"voices": "אמיר"}, {"voice": []}, "כן", {"voices": [""]}):
        refused = call("prepare_course_change", operation="update_topic", change={"cat": "l1-say", "story": bad})
        assert refused["ok"] is False and "story" in refused["error"]


NEW_ORDER = ["2.1", "2.2", "2.5", "2.6", "2.7", "2.8", "2.9", "2.3", "2.4"]


def test_a_levels_lessons_are_reordered_published_and_rolled_back_keeping_progress(mcp):
    auth, store, call = mcp
    from app import course, phrases
    level_2 = lambda: [l["id"] for l in course.current().lessons if l["level"] == "2"]
    names = lambda: {l["id"]: l["name"] for l in course.current().lessons if l["level"] == "2"}
    items = lambda: {p["id"]: (p["cat"], p.get("key", p["he"])) for p in phrases.PHRASES}   # what an attempt records
    before_items, before_names = items(), names()
    # a sample student who practised the clock lesson (2.3), in a class that has reached 2.4
    clock = next(p for p in phrases.PHRASES if p["cat"].startswith("l2.3-"))
    auth.attempt_rows = [{"user_id": "dana", "cat": clock["cat"], "phrase": clock["key"]}]
    auth.class_rows = [{"id": 7, "name": "שלב ב", "subject": "ערבית", "emails": ["dana@x.com", "eli@x.com"],
                        "lessons": ["2.1", "2.2", "2.3", "2.4"], "homeworks": [{"topic": clock["cat"]}]}]

    wrong = call("prepare_course_change", operation="reorder_lessons", change={"level": 2, "order": NEW_ORDER[:-1]})
    assert wrong["ok"] is False and "חסרים: 2.4" in wrong["error"]
    prepared = call("prepare_course_change", operation="reorder_lessons", change={"level": 2, "order": NEW_ORDER})
    assert prepared["ok"] and prepared["summary"]["items_changed"] == prepared["summary"]["items_deleted"] == 0
    order = prepared["effect"]["lesson_order"][0]
    assert order["before"][:9] == [f"2.{n}" for n in range(1, 10)] and order["after"][:9] == NEW_ORDER
    clock_row = next(l for l in order["lessons"] if l["id"] == "2.3")
    assert (clock_row["place_before"], clock_row["place_after"]) == (3, 8)
    assert clock_row["display_before"] == clock_row["display_after"] == before_names["2.3"]   # numbering: content
    on_level = prepared["effect"]["classes_on_level"][0]
    assert on_level["classes"] == 1 and on_level["students"] == 2
    row = on_level["by_class"][0]
    assert (row["stands_before"], row["place_before"]) == ("2.4", 4) and (row["stands_after"], row["place_after"]) == ("2.4", 9)
    assert row["gaps_after"] == ["2.5", "2.6", "2.7", "2.8", "2.9"]   # lessons it does not have now come before 2.4
    assert call("publish_course_change", approval_id=prepared["approval_id"])["ok"]
    assert level_2()[:9] == [f"2.{n}" for n in range(1, 10)]   # learners: not yet
    outline = call("get_course_outline", level=2)["levels"][0]
    assert [l["id"] for l in outline["lessons"]] == NEW_ORDER and outline["reordered"] and outline["numbering"] == "content"

    publish = call("prepare_course_publish")
    assert publish["ok"] and publish["effect"]["lesson_order"][0]["after"][:9] == NEW_ORDER
    assert publish["effect"]["classes_on_level"][0]["by_class"][0]["gaps_after"] == ["2.5", "2.6", "2.7", "2.8", "2.9"]
    assert call("publish_course_version", approval_id=publish["approval_id"])["ok"]
    assert level_2()[:9] == NEW_ORDER and names() == before_names   # the path's order; every lesson keeps its name
    assert items() == before_items   # every item keeps its id, topic and key: the student's progress still counts
    assert auth.learners_per_item([(clock["cat"], clock["key"])]) == {(clock["cat"], clock["key"]): 1}
    assert any(c["id"] == clock["cat"] for c in course.current().categories)   # the class's homework still exists
    cats = [c["id"] for c in course.current().categories if c["lesson"].startswith("2.")]
    assert cats.index(next(c for c in cats if c.startswith("l2.3-"))) > cats.index(next(c for c in cats if c.startswith("l2.9-")))

    back = call("prepare_course_publish", number=1)
    assert back["ok"] and back["effect"]["lesson_order"][0]["after"][:9] == [f"2.{n}" for n in range(1, 10)]
    assert call("publish_course_version", approval_id=back["approval_id"])["ok"]
    assert level_2()[:9] == [f"2.{n}" for n in range(1, 10)] and items() == before_items


def test_lessons_numbered_by_position_and_moved_one_at_a_time(mcp):
    auth, store, call = mcp
    by_place = call("prepare_course_change", operation="reorder_lessons",
                    change={"level": 2, "order": NEW_ORDER, "numbering": "position"})
    clock = next(l for l in by_place["effect"]["lesson_order"][0]["lessons"] if l["id"] == "2.3")
    first = call("get_course_outline", level=2)["levels"][0]["first"]
    assert clock["display_before"] == f"שיעור {first + 2}" and clock["display_after"] == f"שיעור {first + 7}"
    moved = call("prepare_course_change", operation="move_lesson", change={"level": 2, "lesson": "2.3", "to": 8})
    assert moved["ok"] and moved["effect"]["lesson_order"][0]["after"][:9] == ["2.1", "2.2", "2.4", "2.5", "2.6",
                                                                                "2.7", "2.8", "2.9", "2.3"]
    bad = call("prepare_course_change", operation="reorder_lessons",
               change={"level": 2, "order": NEW_ORDER, "numbering": "alphabet"})
    assert bad["ok"] is False and "numbering" in bad["error"]


def test_a_developer_confirms_an_added_words_pronunciation_through_its_approval(mcp):
    auth, store, call = mcp
    added = call("prepare_course_change", operation="add_word", change={"word": "عمّو", "tr": "עַמّוֹ"})
    call("publish_course_change", approval_id=added["approval_id"])
    assert call("prepare_course_change", operation="review_word",
                change={"word": "عمّو", "ipa": ["ʕ a m m o"]})["ok"] is False   # a manager, not a developer
    call.who = {**MANAGER, "permissions": ["*"]}
    assert call("prepare_course_change", operation="review_word", change={"word": "زرافة", "ipa": ["x"]})["ok"] is False
    prepared = call("prepare_course_change", operation="review_word", change={"word": "عمّو", "ipa": "ʕ a m m o"})
    assert prepared["ok"] and prepared["preview"]["ipa"] == ["ʕ a m m o"] and auth.words["عمّو"]["ipa_source"] == "rule"
    assert call("publish_course_change", approval_id=prepared["approval_id"])["ok"]
    assert auth.words["عمّو"]["ipa"] == ["ʕ a m m o"] and auth.words["عمّو"]["ipa_source"] == "reviewed"


def test_a_publish_preview_is_a_summary_unless_the_full_effect_is_asked(mcp):
    _, _, call = mcp
    change = call("prepare_course_change", operation="delete_topic", change={"cat": "l1-say"})
    call("publish_course_change", approval_id=change["approval_id"])
    brief = call("prepare_course_publish")
    assert brief["detail"] == "summary" and "items_deleted" not in brief["effect"]
    assert brief["effect"]["items_by_topic"] and "practised_items" in brief["effect"]
    full = call("prepare_course_publish", detail="full")
    assert full["detail"] == "full" and full["effect"]["items_deleted"]
    assert len(str(brief)) < len(str(full))


def test_the_word_bank_is_read_and_a_topic_put_in_it_through_a_change(mcp):
    _, _, call = mcp
    bank = call("get_word_bank", level=1, lesson="1")
    lesson = bank["lessons"][0]
    by = {t["id"]: t["by"] for t in lesson["topics"]}
    assert bank["ok"] and lesson["id"] == "1" and by["l1-new"] == "default" and "l1-say" not in by
    assert all(t["items"] for t in lesson["topics"])
    assert "l1-say" in [t["id"] for t in lesson["not_in_bank"]]
    prepared = call("prepare_course_change", operation="update_topic", change={"cat": "l1-say", "word_bank": True})
    assert prepared["effect"]["topics_changed"][0]["fields"]["word_bank"] == {"from": None, "to": True}
    call("publish_course_change", approval_id=prepared["approval_id"])
    after = call("get_word_bank", level=1, lesson="1")["lessons"][0]
    assert {t["id"]: t["by"] for t in after["topics"]} == {**by, "l1-say": "set"}
    assert call("get_word_bank", level=99)["ok"] is False


def test_a_rafiq_talk_is_written_through_the_course_tools_with_its_preview(mcp):
    auth, store, call = mcp
    made = call("prepare_course_change", operation="add_topic",
                change={"level": 1, "n": 1, "tid": "talk", "name": "שיחה על הסרטון", "kind": "talk",
                        "talk": {"videos": [{"title": "חלק 1", "url": "https://vimeo.com/1/abc"}], "words": ["new"]}})
    assert made["ok"] and made["summary"]["topics_added"] == 1
    assert call("publish_course_change", approval_id=made["approval_id"])["ok"]
    asked = call("prepare_course_change", operation="add_items",
                 change={"cat": "l1-talk", "items": [{"he": "מה שמך?", "tr": "שוּ אִסְמַ-כּ?", "answer": "اسمي داود."}]})
    assert asked["ok"] and asked["summary"]["items_added"] == 1 and asked["items_after"][0]["answer"] == "اسمي داود."
    assert call("publish_course_change", approval_id=asked["approval_id"])["ok"]
    got = call("get_course_topic", cat="l1-talk")
    assert got["topic"]["kind"] == "talk" and got["topic"]["talk"]["words"] == ["new"] and got["items"][0]["he"] == "מה שמך?"
    lesson = call("get_course_outline", level=1)["levels"][0]["lessons"][0]
    (t,) = [t for t in lesson["topics"] if t["kind"] == "talk"]
    assert t["size"] == 1 and t["talk"] == {"videos": 1, "story": False, "words": ["new"]}
    refused = call("prepare_course_change", operation="add_topic",
                   change={"level": 1, "n": 1, "tid": "t2", "name": "x", "kind": "talk", "talk": {"words": ["nope"]}})
    assert refused["ok"] is False and "talk.words" in refused["error"]
