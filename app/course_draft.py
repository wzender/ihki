"""Changes to a draft of the course (course.py's document) and what a draft changes against the published version.

`apply(doc, op)` returns a new document with one change made, and what the change compiled to; it raises CourseError
with a Hebrew message when the change is not allowed or the course would no longer compile. The document it is given
is not touched. Operations (`op["op"]`), each naming the topic by its id (`cat`, e.g. "l1-say"):
  add_items {cat, items: [{he, ar | tr, he_say?}], at?}    new items, each a new id and a key (its Hebrew, numbered
                                                           when the topic has that key already), at `at` or at the end
  normalize_dagesh {}                                       every transliteration of the course: a doubling dagesh
                                                           becomes a shadda (only בּ כּ keep one); a פּ is listed, not
                                                           changed (it is פ or ב)
  update_item {cat, id, he?, ar?, tr?, he_say?}            the item's text; its id and key stay, and so its progress.
                                                           tr and ar together: read from tr, its Arabic letters ar
  delete_items {cat, ids}                                   the items; their progress no longer counts
  move_item {cat, id, to}                                   within its topic, to place `to` (from 0)
  replace_items {cat, items: [{he, ar | tr, he_say?}]}      the whole topic from a revised page: each incoming item
                                                           matched to an existing one (`match_items`) keeps its id and
                                                           key, the rest are new, the unmatched existing ones go
  set_generator {cat, args}                                 a conjugation table's word list; forms that stay keep ids
  add_topic {level, n, tid, name, kind, ordered?, at?, write?, unit?, task?, story?, word_bank?}
                                                           story {"voices": [...]} marks it a story on the path
  update_topic {cat, name?, ordered?, unit?, task?, write?, story?, word_bank?}   story null takes the mark off;
                                                           word_bank true/false puts its items in the word bank or
                                                           out of it, null goes back to the default (course.in_word_bank)
  delete_topic {cat}
  move_topic {cat, to}                                      within its lesson
  add_lesson {level, n}                                     a planned lesson of the level gets written (empty)
  add_level {name, count, first?, edition?}                 a new level after the last one of its edition (by default
                                                           the last level's), with `count` planned lessons shown from
                                                           `first` (by default on from that one's; a new edition's
                                                           levels are numbered in a block of their own, from שיעור 1)
  update_level {level, name?, count?, first?}               its name, how many lessons it plans (not fewer than the
                                                           highest written one), or the number its lessons start from
  update_lesson {level, n, label?}                          the lesson's name for learners ("שיעור הכנה"), in place
                                                           of a number: it takes none, and the next lesson goes on
                                                           from `first`; an empty label numbers it again. Written or
                                                           planned; its id, and so its progress and classes, stay
  delete_level {level}                                      the last level, while none of its lessons is written
  reorder_lessons {level, order: [ids], numbering?}         the order learners meet the level's written lessons
                                                           (every one once; the planned ones stay after them). Ids,
                                                           topics, items and keys stay, so progress, classes and
                                                           homework. numbering "content" (the default: a lesson keeps
                                                           its workbook number wherever it is) or "position"
  move_lesson {level, lesson, to}                           one written lesson to place `to` (from 0) among them
`diff(old, new)` compares two documents by their compiled phrases' ids and their topics' ids.
"""
from __future__ import annotations

import copy
import difflib

from . import course, workbook
from .course import CourseError

EDITABLE_ITEM = ("he", "ar", "tr", "he_say", "answer")   # answer: a talk question's sample answer
TOPIC_FIELDS = ("name", "ordered", "unit", "task", "write", "story", "dialogue", "word_bank", "talk")


MAX_VOICES = 4


def _word_bank(value) -> bool:
    if not isinstance(value, bool):
        raise CourseError("word_bank הוא true (במאגר המילים) או false (לא במאגר), או null לברירת המחדל")
    return value


def _story(value) -> dict:
    """A topic's story mark as the course keeps it, {"voices": [names]} ([] for a story told by one voice, or two
    names for a dialogue's speakers in turn); CourseError for anything else."""
    if value is True:
        value = {}
    if not isinstance(value, dict) or set(value) - {"voices"}:
        raise CourseError('story הוא אובייקט כמו {"voices": []}')
    voices = value.get("voices") or []
    if not isinstance(voices, list) or len(voices) > MAX_VOICES \
            or any(not isinstance(v, str) or not v.strip() for v in voices):
        raise CourseError(f"story.voices היא רשימה של עד {MAX_VOICES} שמות קולות")
    return {"voices": [v.strip() for v in voices]}


def _lesson(doc: dict, level: int, n: int) -> dict:
    for lv in doc["levels"]:
        if lv["level"] == level:
            for lesson in lv.get("lessons") or []:
                if lesson["n"] == n:
                    return lesson
            raise CourseError(f"שיעור {workbook.lesson_id(level, n)} עוד לא נכתב (הוסיפו אותו קודם)")
    raise CourseError(f"אין שלב {level}")


def _find_topic(doc: dict, cat: str) -> tuple[dict, dict]:
    for lv in doc["levels"]:
        for lesson in lv.get("lessons") or []:
            for topic in lesson["topics"]:
                if course.cat_of(lv["level"], lesson["n"], topic["tid"]) == cat:
                    return lesson, topic
    raise CourseError(f"אין נושא {cat}")


def _item_fields(raw: dict) -> dict:
    item = {k: " ".join(str(raw[k]).split()) for k in EDITABLE_ITEM if raw.get(k)}
    if not item.get("he"):
        raise CourseError("לכל פריט צריך עברית")
    if not item.get("ar") and not item.get("tr"):
        raise CourseError(f"{item['he']}: כתבו את הערבית באותיות ערביות (ar), באותיות עבריות (tr), או בשתיהן")
    if item.get("tr"):   # the transliteration's rule: a dagesh only in בּ and כּ, a doubled letter with a shadda
        pe = course.pe_dagesh(item["tr"])
        if pe:
            raise CourseError(f"{item['he']}: בתעתיק אין דגש בפ' ({', '.join(pe)}): כתבו פ (ف) או ב (ب)")
        item["tr"] = course.shadda_for_dagesh(item["tr"])
    return item


def _new_key(topic: dict, he: str) -> str:
    keys = {i["key"] for i in topic.get("items") or []} | set((topic.get("ids") or {}))
    key, n = he, 1
    while key in keys:
        n += 1
        key = f"{he} ({n})"
    return key


def _take_id(doc: dict) -> int:
    item_id = doc["next_item_id"]
    if item_id + 1 >= course.ID_LIMIT:
        raise CourseError("נגמרו המזהים של פריטי הקורס")
    doc["next_item_id"] = item_id + 1
    return item_id


def _items_of(topic: dict, cat: str) -> list[dict]:
    if topic["kind"] in course.NO_ITEMS:
        raise CourseError(f"{cat}: לנושא מסוג {topic['kind']} אין פריטים משלו")
    if "generator" in topic:
        raise CourseError(f"{cat}: זו טבלת הטיות. משנים בה את רשימת המילים (set_generator), לא פריטים")
    return topic.setdefault("items", [])


def apply(doc: dict, op: dict) -> tuple[dict, dict]:
    """(the new document, a report: {"cat", "items": the compiled phrases of the topic changed, "guessed": its words
    read by rule}). CourseError when the change cannot be made."""
    new = copy.deepcopy(doc)
    kind = op.get("op")
    cat = op.get("cat")
    pe_left = None
    if kind == "add_items":
        _, topic = _find_topic(new, cat)
        items = _items_of(topic, cat)
        made = []
        for raw in op.get("items") or []:
            item = _item_fields(raw)
            made.append({"id": _take_id(new), "key": _new_key(topic, item["he"]), **item})
        if not made:
            raise CourseError("אין פריטים להוסיף")
        at = op.get("at")
        at = len(items) if at is None else max(0, min(int(at), len(items)))
        items[at:at] = made
    elif kind == "update_item":
        _, topic = _find_topic(new, cat)
        item = next((i for i in _items_of(topic, cat) if i["id"] == op.get("id")), None)
        if item is None:
            raise CourseError(f"{cat}: אין פריט {op.get('id')}")
        merged = {**{k: item[k] for k in EDITABLE_ITEM if k in item},
                  **{k: op[k] for k in EDITABLE_ITEM if k in op}}
        # one of them alone replaces the item's Arabic: in Arabic letters (its words from the dictionary) or in
        # Hebrew letters (read by the rules). Both: read from tr, written in Arabic letters as ar says
        if op.get("ar") and not op.get("tr"):
            merged.pop("tr", None)
        if op.get("tr") and not op.get("ar"):
            merged.pop("ar", None)
        fields = _item_fields(merged)
        for k in EDITABLE_ITEM:
            item.pop(k, None)
        item.update(fields)
    elif kind == "delete_items":
        _, topic = _find_topic(new, cat)
        items, gone = _items_of(topic, cat), set(op.get("ids") or [])
        missing = gone - {i["id"] for i in items}
        if missing or not gone:
            raise CourseError(f"{cat}: אין פריטים {sorted(missing)}")
        topic["items"] = [i for i in items if i["id"] not in gone]
    elif kind == "move_item":
        _, topic = _find_topic(new, cat)
        items = _items_of(topic, cat)
        at = next((k for k, i in enumerate(items) if i["id"] == op.get("id")), None)
        if at is None:
            raise CourseError(f"{cat}: אין פריט {op.get('id')}")
        item = items.pop(at)
        items.insert(max(0, min(int(op.get("to", 0)), len(items))), item)
    elif kind == "replace_items":
        _, topic = _find_topic(new, cat)
        items = _items_of(topic, cat)
        incoming = [_item_fields(raw) for raw in op.get("items") or []]
        if not incoming:
            raise CourseError(f"{cat}: אין פריטים. כדי לרוקן נושא מוחקים את פריטיו")
        pairs = match_items(items, incoming)
        replaced = []
        for k, item in enumerate(incoming):
            old = pairs.get(k)
            replaced.append({"id": old["id"], "key": old["key"], **item} if old else None)
        kept = [r for r in replaced if r]
        topic["items"] = kept   # the keys new items must not repeat: the kept ones
        for k, item in enumerate(incoming):
            if replaced[k] is None:
                replaced[k] = {"id": _take_id(new), "key": _new_key(topic, item["he"]), **item}
                topic["items"].append(replaced[k])
        topic["items"] = replaced
    elif kind == "set_generator":
        _, topic = _find_topic(new, cat)
        if "generator" not in topic:
            raise CourseError(f"{cat}: זה לא נושא של טבלת הטיות")
        topic["generator"] = {"name": topic["generator"]["name"], "args": course._plain(op.get("args"))}
        made = workbook.topic_phrases(cat, topic["kind"], topic["ordered"],
                                      _expand(topic, cat), topic.get("dialogue"))
        old = topic.get("ids") or {}
        topic["ids"] = {p["he"]: old[p["he"]] if p["he"] in old else _take_id(new) for p in made}
    elif kind == "add_topic":
        lesson = _lesson(new, int(op.get("level", 0)), int(op.get("n", 0)))
        tid = str(op.get("tid") or "").strip()
        if not tid or any(t["tid"] == tid for t in lesson["topics"]):
            raise CourseError(f"מזהה הנושא {tid!r} חסר או קיים כבר בשיעור")
        topic = {"tid": tid, "name": str(op.get("name") or "").strip(), "kind": op.get("kind"),
                 "ordered": bool(op.get("ordered", True)),
                 **{k: op[k] for k in ("write", "unit", "task", "dialogue") if op.get(k)}}
        if op.get("story") is not None:
            topic["story"] = _story(op["story"])
        if op.get("word_bank") is not None:
            topic["word_bank"] = _word_bank(op["word_bank"])
        if topic["kind"] == "talk":   # Rafiq's questions about a video: its videos, story and word topics
            topic["talk"] = course.talk_fields(op.get("talk"))
        elif op.get("talk") is not None:
            raise CourseError("talk שייך רק לנושא מסוג talk (שיחת רפיק על סרטון)")
        if topic["kind"] not in course.NO_ITEMS:
            topic["items"] = []
        at = op.get("at")
        lesson["topics"].insert(len(lesson["topics"]) if at is None else max(0, min(int(at), len(lesson["topics"]))), topic)
        cat = course.cat_of(int(op["level"]), int(op["n"]), tid)
    elif kind == "update_topic":
        _, topic = _find_topic(new, cat)
        if "story" in op:   # an object marks it a story ({} too: one voice), null takes the mark off
            if op["story"] is None or op["story"] is False:
                topic.pop("story", None)
            else:
                topic["story"] = _story(op["story"])
        if "talk" in op:   # the given fields replace the talk's; the others stay
            if topic["kind"] != "talk" or not isinstance(op["talk"], dict):
                raise CourseError("talk שייך רק לנושא מסוג talk, והוא אובייקט: videos, story, words")
            topic["talk"] = course.talk_fields({**topic.get("talk", {}), **op["talk"]})
        for k in TOPIC_FIELDS:
            if k in op and k not in ("story", "talk"):
                if op[k] in (None, "", {}):
                    topic.pop(k, None)
                else:
                    topic[k] = bool(op[k]) if k == "ordered" else _word_bank(op[k]) if k == "word_bank" else op[k]
    elif kind == "delete_topic":
        lesson, topic = _find_topic(new, cat)
        lesson["topics"].remove(topic)
    elif kind == "move_topic":
        lesson, topic = _find_topic(new, cat)
        lesson["topics"].remove(topic)
        lesson["topics"].insert(max(0, min(int(op.get("to", 0)), len(lesson["topics"]))), topic)
    elif kind == "add_lesson":
        level, n = int(op.get("level", 0)), int(op.get("n", 0))
        lv = next((v for v in new["levels"] if v["level"] == level), None)
        if lv is None or not 1 <= n <= lv["count"]:
            raise CourseError(f"שלב {level} אינו מתכנן שיעור {n}")
        if any(lesson["n"] == n for lesson in lv["lessons"]):
            raise CourseError(f"שיעור {workbook.lesson_id(level, n)} כבר כתוב")
        lv["lessons"].append({"n": n, "topics": []})
        if "order" in lv:   # a reordered level: the lesson written now comes after its other written lessons
            lv["order"].append(n)
        else:
            lv["lessons"].sort(key=lambda lesson: lesson["n"])
    elif kind in ("reorder_lessons", "move_lesson"):
        lv = _level(new, op.get("level"))
        written = [n for n in course.lesson_sequence(lv) if n in {lesson["n"] for lesson in lv["lessons"]}]
        if kind == "move_lesson":
            n = _lesson_n(lv, op.get("lesson", op.get("n")))
            if n not in written:
                raise CourseError(f"שיעור {workbook.lesson_id(lv['level'], n)} עוד לא נכתב")
            written.remove(n)
            written.insert(max(0, min(_count(op.get("to"), "המקום", 10_000) if op.get("to") else 0, len(written))), n)
            order = written
        else:
            given = op.get("order")
            if not isinstance(given, list) or not given:
                raise CourseError("order היא רשימת השיעורים הכתובים של השלב בסדר החדש, למשל [\"2.1\", \"2.2\"]")
            order = [_lesson_n(lv, item) for item in given]
            ids = lambda ns: ", ".join(workbook.lesson_id(lv["level"], n) for n in ns)
            missing = [n for n in written if n not in order]
            extra = [n for n in order if n not in written]
            twice = sorted({n for n in order if order.count(n) > 1})
            if missing or extra or twice:
                raise CourseError("order צריכה למנות כל שיעור כתוב של השלב פעם אחת בדיוק ("
                                  + "; ".join(part for part in (missing and f"חסרים: {ids(missing)}",
                                                                extra and f"לא שיעורים כתובים של השלב: {ids(extra)}",
                                                                twice and f"פעמיים: {ids(twice)}") if part) + ")")
        if order == sorted(order):
            lv.pop("order", None)   # the workbook's own order again
        else:
            lv["order"] = order
        lv["lessons"].sort(key=lambda lesson: order.index(lesson["n"]))
        numbering = op.get("numbering")
        if numbering is not None:
            if numbering not in course.NUMBERINGS:
                raise CourseError("numbering הוא \"content\" (המספר הולך עם התוכן, כמו בחוברת) או \"position\" (לפי המקום)")
            if numbering == "content":
                lv.pop("numbering", None)
            else:
                lv["numbering"] = numbering
    elif kind == "add_level":
        name, count = str(op.get("name") or "").strip(), _count(op.get("count"))
        if not name:
            raise CourseError("כתבו את שם השלב")
        given = " ".join(str(op.get("edition") or "").split())
        edition = given or course.edition_of(new["levels"][-1])
        if len(edition) > course.MAX_EDITION:
            raise CourseError(f"שם המהדורה ארוך מדי (עד {course.MAX_EDITION} תווים)")
        mine = [lv for lv in new["levels"] if course.edition_of(lv) == edition]
        if any(lv["name"] == name for lv in mine):
            raise CourseError(f"כבר יש שלב בשם {name} במהדורה {edition}")
        first = op.get("first")
        if mine:   # the edition's next level, numbered on from its last (and its lessons, unless `first` says otherwise)
            last = mine[-1]
            number = last["level"] + 1
            if (number - 1) // course.EDITION_BLOCK != (last["level"] - 1) // course.EDITION_BLOCK:
                raise CourseError(f"למהדורה {edition} אין מקום לשלב נוסף ({course.EDITION_BLOCK} שלבים לכל מהדורה)")
            start = last.get("first", 1) + last["count"]
        else:   # a new edition: its levels in the next block of numbers, its lessons from שיעור 1
            number = max(lv["level"] for lv in new["levels"]) // course.EDITION_BLOCK * course.EDITION_BLOCK \
                + course.EDITION_BLOCK + 1
            start = 1
        first = start if first in (None, "") else _count(first, "מספר השיעור הראשון", 1000)
        level = {"level": number, "name": name, "count": count, "first": first, "lessons": []}
        if edition != course.DEFAULT_EDITION:
            level = {"level": number, "edition": edition, **{k: v for k, v in level.items() if k != "level"}}
        new["levels"].append(level)
        new["levels"].sort(key=lambda lv: lv["level"])
    elif kind == "update_level":
        lv = _level(new, op.get("level"))
        if op.get("name") not in (None, ""):
            name = str(op["name"]).strip()
            if any(v is not lv and v["name"] == name and course.edition_of(v) == course.edition_of(lv) for v in new["levels"]):
                raise CourseError(f"כבר יש שלב בשם {name} במהדורה {course.edition_of(lv)}")
            lv["name"] = name
        if op.get("count") not in (None, ""):
            count = _count(op["count"])
            written = max((lesson["n"] for lesson in lv["lessons"]), default=0)
            if count < written:
                raise CourseError(f"שיעור {written} של {lv['name']} כתוב, ולכן השלב צריך לפחות {written} שיעורים")
            lv["count"] = count
            if lv.get("labels"):   # a planned lesson that is no longer planned has no name
                lv["labels"] = {k: v for k, v in lv["labels"].items() if int(k) <= count}
                if not lv["labels"]:
                    del lv["labels"]
        if op.get("first") not in (None, ""):
            lv["first"] = _count(op["first"], "מספר השיעור הראשון", 1000)
    elif kind == "update_lesson":
        lv = _level(new, op.get("level"))
        try:
            n = int(op.get("n"))
        except (TypeError, ValueError):
            n = 0
        if not 1 <= n <= lv["count"]:
            raise CourseError(f"בשלב {lv['name']} אין שיעור {op.get('n')} (יש בו {lv['count']} שיעורים)")
        label = " ".join(str(op.get("label") or "").split())
        if len(label) > course.MAX_LABEL:
            raise CourseError(f"שם השיעור ארוך מדי (עד {course.MAX_LABEL} תווים)")
        labels = {k: v for k, v in (lv.get("labels") or {}).items() if k != str(n)}
        if label:
            labels[str(n)] = label
        if labels:
            lv["labels"] = dict(sorted(labels.items(), key=lambda kv: int(kv[0])))
        else:
            lv.pop("labels", None)
    elif kind == "add_edition":   # an edition named before its first level, so it can be chosen and filled
        name = " ".join(str(op.get("edition") or "").split())
        if not name:
            raise CourseError("כתבו את שם המהדורה, למשל ינואר 2027")
        if len(name) > course.MAX_EDITION:
            raise CourseError(f"שם המהדורה ארוך מדי (עד {course.MAX_EDITION} תווים)")
        if name in course.editions(new):
            raise CourseError(f"כבר יש מהדורה בשם {name}")
        new["editions"] = [*(new.get("editions") or []), name]
    elif kind == "delete_edition":   # one with no level, e.g. a name typed wrong
        name = " ".join(str(op.get("edition") or "").split())
        if any(course.edition_of(lv) == name for lv in new["levels"]):
            raise CourseError(f"במהדורה {name} יש שלבים. אפשר למחוק רק מהדורה ריקה")
        if name not in (new.get("editions") or []):
            raise CourseError(f"אין מהדורה בשם {name}")
        new["editions"] = [e for e in new["editions"] if e != name]
        if not new["editions"]:
            del new["editions"]
    elif kind == "delete_level":
        lv = _level(new, op.get("level"))
        mine = [v for v in new["levels"] if course.edition_of(v) == course.edition_of(lv)]
        if lv is not mine[-1] or len(new["levels"]) == 1 or lv["level"] == 1:
            raise CourseError("אפשר למחוק רק את השלב האחרון של מהדורה, ולא את השלב הראשון של הקורס")
        if lv["lessons"]:
            raise CourseError(f"ב{lv['name']} יש שיעורים כתובים. מחקו אותם קודם")
        new["levels"].remove(lv)
    elif kind == "normalize_dagesh":   # the whole course: each doubling dagesh in a transliteration becomes a shadda
        left = []
        for lv in new["levels"]:
            for lesson in lv.get("lessons") or []:
                for topic in lesson["topics"]:
                    for item in topic.get("items") or []:
                        if item.get("tr"):
                            item["tr"] = course.shadda_for_dagesh(item["tr"])
                            if course.pe_dagesh(item["tr"]):
                                left.append({"cat": course.cat_of(lv["level"], lesson["n"], topic["tid"]),
                                             "id": item["id"], "tr": item["tr"]})
        pe_left = left
    else:
        raise CourseError(f"פעולה לא מוכרת: {kind}")
    compiled = course.compile_course(new)   # every change leaves a course that compiles, or is refused
    report = {"cat": cat, "items": [p for p in compiled.all_phrases if p["cat"] == cat],
              "guessed": compiled.guessed.get(cat, [])} if cat else {"cat": None, "items": [], "guessed": []}
    if pe_left is not None:
        report["pe_dagesh_left"] = pe_left
    return new, report


MATCH_AT = 0.55   # how alike two sentences' Hebrew must be to be the same item reworded


def _similar(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, " ".join(a.split()), " ".join(b.split())).ratio()


def match_items(existing: list[dict], incoming: list[dict]) -> dict[int, dict]:
    """{index of an incoming item: the existing item it is} for a topic rewritten from a revised workbook page. Pairs
    are taken best first: the same Hebrew, or the same Arabic, is a match; otherwise Hebrew alike by at least MATCH_AT,
    a little more when at about the same place in the topic. Each existing item is matched at most once."""
    if not existing or not incoming:
        return {}
    scored = []
    for k, new in enumerate(incoming):
        for j, old in enumerate(existing):
            same = (new["he"] == old.get("he") or (new.get("ar") and new.get("ar") == old.get("ar"))
                    or (new.get("tr") and new.get("tr") == old.get("tr")))
            alike = 1.0 if same else _similar(new["he"], old.get("he", ""))
            if alike < MATCH_AT:
                continue
            place = 1 - abs(k / max(len(incoming) - 1, 1) - j / max(len(existing) - 1, 1))
            scored.append((alike + 0.1 * place + (0.5 if same else 0), k, j))
    pairs, used_new, used_old = {}, set(), set()
    for _, k, j in sorted(scored, reverse=True):
        if k not in used_new and j not in used_old:
            pairs[k] = existing[j]
            used_new.add(k)
            used_old.add(j)
    return pairs


def _lesson_n(lv: dict, value) -> int:
    """A lesson of the level, named by its id ("2.3") or its n (3)."""
    text = str(value if value is not None else "").strip()
    prefix = f"{lv['level']}."
    n = text[len(prefix):] if text.startswith(prefix) else text
    if not n.isdigit() or not 1 <= int(n) <= lv["count"]:
        raise CourseError(f"{text or '(ריק)'} אינו שיעור של שלב {lv['level']} (שיעורים {prefix}1–{prefix}{lv['count']})")
    return int(n)


def _level(doc: dict, number) -> dict:
    lv = next((v for v in doc["levels"] if v["level"] == number or str(v["level"]) == str(number)), None)
    if lv is None:
        raise CourseError(f"אין שלב {number}")
    return lv


def _count(value, what: str = "מספר השיעורים", top: int = course.MAX_LEVEL_LESSONS) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = 0
    if not 1 <= n <= top:
        raise CourseError(f"{what} צריך להיות בין 1 ל-{top}")
    return n


def _expand(topic: dict, cat: str):
    gen = topic["generator"]
    try:
        return workbook.GENERATORS[gen["name"]](*gen["args"])
    except (TypeError, ValueError, IndexError, KeyError) as e:
        raise CourseError(f"{cat}: רשימת המילים של הטבלה אינה תקינה ({e})") from None


# ---- what a draft changes --------------------------------------------------------------------------------------

COMPARED = ("he", "tr", "variants", "he_say", "speaker", "voice", "read", "answer")


def diff(old: dict, new: dict) -> dict:
    """What `new` changes against `old`: lessons written or no longer written, topics added, deleted, renamed or moved,
    and items (by id) added, changed, moved and deleted, with the words `new` reads by rule."""
    a, b = course.compile_course(old), course.compile_course(new)
    old_cats, new_cats = {c["id"]: c for c in a.all_categories}, {c["id"]: c for c in b.all_categories}
    old_p, new_p = {p["id"]: p for p in a.all_phrases}, {p["id"]: p for p in b.all_phrases}
    order = lambda cats: {c["id"]: k for k, c in enumerate(c for c in cats)}
    old_order, new_order = order(a.all_categories), order(b.all_categories)
    written = lambda lessons: {l["id"] for l in lessons if not l.get("soon")}

    def item(p):
        return {"id": p["id"], "cat": p["cat"], "key": p["key"], "he": p["he"], "tr": p["tr"]}

    # moved: to another topic, or out of the order the topic's other items keep (not merely shifted by an item added
    # or deleted before it): the items outside the longest run both orders share
    kept_order = set()
    for cat in {p["cat"] for p in new_p.values()}:
        common = old_p.keys() & new_p.keys()
        was = [p["id"] for p in a.all_phrases if p["cat"] == cat and p["id"] in common and new_p[p["id"]]["cat"] == cat]
        now = [p["id"] for p in b.all_phrases if p["cat"] == cat and p["id"] in common and old_p[p["id"]]["cat"] == cat]
        for block in difflib.SequenceMatcher(None, was, now, autojunk=False).get_matching_blocks():
            kept_order.update(was[block.a:block.a + block.size])
    changed, moved = [], []
    for i in old_p.keys() & new_p.keys():
        before, after = old_p[i], new_p[i]
        fields = [f for f in COMPARED if before.get(f) != after.get(f)]
        if fields:
            changed.append({**item(after), "fields": fields, "was": {f: before.get(f) for f in ("he", "tr")}})
        elif before["cat"] != after["cat"] or i not in kept_order:
            moved.append({**item(after), "from_seq": before.get("seq"), "to_seq": after.get("seq")})
    old_lv, new_lv = {v["id"]: v for v in a.levels}, {v["id"]: v for v in b.levels}
    planned = lambda c, lv: sum(l["level"] == lv for l in c.lessons)
    firsts = lambda doc: {str(v["level"]): v.get("first", 1) for v in doc["levels"]}
    old_first, new_first = firsts(old), firsts(new)
    # what learners see as each lesson's name, for every lesson of a level where any of them changed:
    # "5.1: שיעור 18 → שיעור הכנה", "5.2: שיעור 19 (ללא שינוי)"
    was_name = {l["id"]: l["name"] for l in a.lessons}
    renamed = [l for l in b.lessons if l["id"] in was_name and was_name[l["id"]] != l["name"]]
    touched = {l["level"] for l in renamed}
    lesson_names = [f"{l['id']}: {was_name[l['id']]} → {l['name']}" if was_name[l["id"]] != l["name"]
                    else f"{l['id']}: {l['name']} (ללא שינוי)"
                    for l in b.lessons if l["level"] in touched and l["id"] in was_name]
    # the order learners meet a level's lessons, where it changed: before and after, each lesson with its name
    def sequences(compiled):
        out: dict[str, list[dict]] = {}
        for l in compiled.lessons:
            out.setdefault(l["level"], []).append(l)
        return out
    old_seq, new_seq = sequences(a), sequences(b)
    lesson_order = []
    for lv_id in sorted(old_seq.keys() & new_seq.keys(), key=int):
        before, after = [l["id"] for l in old_seq[lv_id]], [l["id"] for l in new_seq[lv_id]]
        if [i for i in before if i in after] != [i for i in after if i in before]:
            was = {l["id"]: l["name"] for l in old_seq[lv_id]}
            lesson_order.append({"level": lv_id, "before": before, "after": after,
                                 "lessons": [{"id": l["id"], "place_before": before.index(l["id"]) + 1 if l["id"] in before else None,
                                              "place_after": k + 1, "display_before": was.get(l["id"]),
                                              "display_after": l["name"], **({"soon": True} if l.get("soon") else {})}
                                             for k, l in enumerate(new_seq[lv_id])]})
    # a topic's own fields (a story mark, a unit, a task...): what each was and is
    def topics(doc):
        return {course.cat_of(lv["level"], lesson["n"], t["tid"]): t
                for lv in doc["levels"] for lesson in lv.get("lessons") or [] for t in lesson["topics"]}
    old_t, new_t = topics(old), topics(new)
    topics_changed = []
    for c in sorted(old_t.keys() & new_t.keys()):
        fields = {k: {"from": old_t[c].get(k), "to": new_t[c].get(k)}
                  for k in TOPIC_FIELDS if k != "name" and old_t[c].get(k) != new_t[c].get(k)}
        if fields:
            topics_changed.append({"id": c, "name": new_t[c]["name"], "fields": fields})
    return {
        "levels_added": [{"id": i, "name": new_lv[i]["name"], "lessons": planned(b, i)} for i in new_lv.keys() - old_lv.keys()],
        "levels_deleted": [{"id": i, "name": old_lv[i]["name"]} for i in old_lv.keys() - new_lv.keys()],
        "levels_changed": [{"id": i, "name": new_lv[i]["name"], "was": old_lv[i]["name"],
                            "lessons": planned(b, i), "lessons_were": planned(a, i),
                            **({"first": new_first.get(i), "first_was": old_first.get(i)}
                               if old_first.get(i) != new_first.get(i) else {})}
                           for i in sorted(old_lv.keys() & new_lv.keys())
                           if old_lv[i]["name"] != new_lv[i]["name"] or planned(a, i) != planned(b, i)
                           or old_first.get(i) != new_first.get(i)],
        "lesson_order": lesson_order,
        "lessons_renamed": [{"id": l["id"], "from": was_name[l["id"]], "to": l["name"]} for l in renamed],
        "lesson_names": lesson_names,
        "lessons_written": sorted(written(b.lessons) - written(a.lessons)),
        "lessons_unwritten": sorted(written(a.lessons) - written(b.lessons)),
        "topics_added": [{"id": c, "name": new_cats[c]["name"]} for c in new_cats.keys() - old_cats.keys()],
        "topics_deleted": [{"id": c, "name": old_cats[c]["name"]} for c in old_cats.keys() - new_cats.keys()],
        "topics_renamed": [{"id": c, "from": old_cats[c]["name"], "to": new_cats[c]["name"]}
                           for c in old_cats.keys() & new_cats.keys() if old_cats[c]["name"] != new_cats[c]["name"]],
        "topics_changed": topics_changed,
        "topics_moved": sorted(c for c in old_cats.keys() & new_cats.keys()
                               if old_cats[c]["lesson"] == new_cats[c]["lesson"]
                               and _rank(old_order, c, old_cats) != _rank(new_order, c, new_cats)),
        "items_added": [item(new_p[i]) for i in sorted(new_p.keys() - old_p.keys())],
        "items_changed": sorted(changed, key=lambda x: x["id"]),
        "items_moved": sorted(moved, key=lambda x: x["id"]),
        "items_deleted": [item(old_p[i]) for i in sorted(old_p.keys() - new_p.keys())],
        "guessed": b.guessed,
    }


def _rank(order: dict, cat: str, cats: dict) -> int:
    """A topic's place among its lesson's topics."""
    lesson = cats[cat]["lesson"]
    return sorted((k for k, c in order.items() if cats[k]["lesson"] == lesson), key=order.get).index(cat)


def empty(d: dict) -> bool:
    return not any(v for k, v in d.items() if k != "guessed")
