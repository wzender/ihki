"""The Arabic course as data: a document of levels, lessons, topics and items that the staff will author, compiled into
what the app serves (lesson tabs, categories, phrases). See openspec/changes/add-teacher-course-authoring.

Until course versions are stored (in Supabase), the document is the code workbook's (workbook.py), exported at start:
`start` exports it, compiles it and makes it the current course, and the result is what workbook.py produced before.

The document (FORMAT 1):
  {"format": 1, "next_item_id": int, "reserved": [[first, end], ...],
   "levels": [{"level": 1, "name": "שלב א", "count": 10, "first": 1, "labels": {"1": "שיעור הכנה"}?,
               "lessons": [{"n": 1, "topics": [topic, ...]}, ...]}, ...]}
A level's lessons 1..count that the document does not have are planned ("soon").
A lesson is shown as "שיעור <number>", the level's lessons numbered from `first`; one the level's `labels` names (by its
n, written or planned) is shown by that name instead and takes no number: the next lesson goes on from where the
numbering was (`display_names`). Its id (level.n) stays, so its progress, topics and classes do.
A topic: {"tid", "name", "kind" (KINDS), "ordered": bool} and either
  "items": [{"id", "key", "he", "ar" | "tr", "he_say"?}, ...]: an item's Arabic in Arabic script ("ar", read with the
      course dictionary) or in Hebrew letters ("tr", read as teacher texts are, words the dictionary lacks by rule); or
  "generator": {"name", "args"} with "ids": {key: id}: a conjugation table made from a word list (workbook.GENERATORS).
  and, by its kind and use, "story": {"voices": [...]}, "dialogue": {speaker: voice}, "write": {"task", "lines"},
  "talk": {"videos", "story", "words"} (a talk topic: Rafiq's fixed questions about a video, see `talk_fields`),
  "unit", "task", "word_bank": bool (in the word bank, מילים ופעלים ‣ מילים: a learn topic's words and a topic whose
  unit is "מילה" are unless it says false; any other topic only when it says true; `in_word_bank`).
An item's `id` is its phrase id: the page names a sentence by it and keeps the learner's scores on the device under it.
Its `key` is what a recorded attempt names it by (with the topic). Both are fixed when the item is made and never
reused, so editing or moving an item keeps its progress. Ids at or above ID_LIMIT are the teacher texts' (main.py),
and the `reserved` ranges are the games' phrases, which stay in code.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import workbook
from .texts import read_line

FORMAT = 1
# A course edition: the levels of one version of the course taught to the classes that started it (פברואר 2026, then
# דצמבר 2026: שלב א and שלב ב written again). A level names its edition ("edition"); one that names none is of the
# first. Each edition's levels are numbered in a block of their own (1-10, 11-20...), so a new edition's שלב א is a
# level of its own (11, its lessons "11.1"...), never the next level of another edition (3 is שלב ג of the first, as
# the library's sections have it). Learners see a level's name ("שלב א"); the staff see it with its edition.
DEFAULT_EDITION = "פברואר 2026"
EDITION_BLOCK = 10
MAX_EDITION = 40
KINDS = frozenset({"learn", "match", "say", "read", "write", "talk"})
# A talk topic ("talk"): the school's fixed questions about a video, which Rafiq (the daily talk, video_talks.py) asks
# aloud, one at a time. Its items are the questions (he: the question in Hebrew, ar | tr: in Arabic, "answer": a short
# sample answer, for Rafiq alone); its "talk" names the video's parts, what happens in it and the lesson's topics
# whose words the video taught. It is no station of the learners' path and no practice: it compiles apart
# (Compiled.talk_categories, talk_phrases).
MAX_TALK_VIDEOS, MAX_TALK_STORY, MAX_ANSWER = 6, 6000, 400
NO_ITEMS = frozenset({"match", "write"})   # a matching game deals the lesson's words; a writing task has a task
ID_LIMIT = 1_000_000   # main.TEXT_BASE: the teacher texts' phrase ids start there


class CourseError(ValueError):
    """A document that cannot be served: the message says where and why (Hebrew where a teacher will read it)."""


@dataclass
class Compiled:
    """A course ready to serve: the shapes workbook.py has always given the rest of the app."""
    levels: list[dict]
    lessons: list[dict]
    categories: list[dict]
    phrases: list[dict]   # each with its "id" and "key"
    guessed: dict[str, list[str]] = field(default_factory=dict)   # topic id -> words read by rule
    talk_categories: list[dict] = field(default_factory=list)   # the talk topics (Rafiq's), never on the path
    talk_phrases: list[dict] = field(default_factory=list)      # their questions

    @property
    def all_categories(self) -> list[dict]:
        return self.categories + self.talk_categories

    @property
    def all_phrases(self) -> list[dict]:
        return self.phrases + self.talk_phrases


def talk_fields(value, tids: set[str] | None = None) -> dict:
    """A talk topic's own fields as the course keeps them: {"videos": [{"title", "url"}], "story": what happens in
    the video (for Rafiq, to judge an answer's content), "words": [tids of the lesson's topics whose words the video
    taught]}; CourseError for anything else. `tids`: the lesson's topics, when the words are to be checked."""
    if value is None:
        value = {}
    if not isinstance(value, dict) or set(value) - {"videos", "story", "words"}:
        raise CourseError('talk הוא אובייקט כמו {"videos": [{"title": "חלק 1", "url": "https://vimeo.com/..."}], '
                          '"story": "מה קורה בסרטון", "words": ["new"]}')
    videos = value.get("videos") or []
    if not isinstance(videos, list) or len(videos) > MAX_TALK_VIDEOS or any(
            not isinstance(v, dict) or set(v) - {"title", "url"} or not str(v.get("title") or "").strip()
            or not re.match(r"https://[^\s]+$", str(v.get("url") or "")) for v in videos):
        raise CourseError(f"talk.videos: עד {MAX_TALK_VIDEOS} סרטונים, לכל אחד title וכתובת url שמתחילה ב-https://")
    story = value.get("story") or ""
    if not isinstance(story, str) or len(story) > MAX_TALK_STORY:
        raise CourseError(f"talk.story: טקסט של עד {MAX_TALK_STORY} תווים")
    words = value.get("words") or []
    if not isinstance(words, list) or any(not isinstance(w, str) or not w.strip() for w in words) \
            or (tids is not None and any(w not in tids for w in words)):
        raise CourseError("talk.words: רשימת מזהי נושאים (tid) של אותו שיעור, למשל [\"new\"]")
    return {"videos": [{"title": " ".join(str(v["title"]).split()), "url": str(v["url"])} for v in videos],
            "story": story.strip(), "words": [w.strip() for w in words]}


def edition_of(level: dict) -> str:
    """A level's edition: what it names, or the first edition's."""
    return " ".join(str(level.get("edition") or "").split()) or DEFAULT_EDITION


def editions(doc: dict) -> list[str]:
    """The course's editions, in order: those its levels name, then those announced (`editions`) before any level of
    theirs is written, such as a new workbook still being typed in."""
    out = []
    for name in [edition_of(lv) for lv in doc.get("levels") or []] + list(doc.get("editions") or []):
        if name not in out:
            out.append(name)
    return out


MAX_LABEL = 40


NUMBERINGS = ("content", "position")


def lesson_sequence(level: dict) -> list[int]:
    """The level's lessons (their n) in the order learners meet them: its written lessons in `order` when the level
    has one (reorder_lessons), then the planned ones; without `order`, 1..count."""
    count = int(level.get("count") or 0)
    order = [n for n in level.get("order") or [] if isinstance(n, int)]
    if not order:
        return list(range(1, count + 1))
    return order + [n for n in range(1, count + 1) if n not in set(order)]


def display_names(level: dict) -> dict[int, tuple[str, int | None]]:
    """Each of the level's lessons, in the order learners meet them (`lesson_sequence`): (what learners see, its
    number). A lesson its `labels` names shows that name and has no number; the others are "שיעור <number>", numbered
    on from `first` past the named ones. The numbers go with the content (`numbering` "content", the default: a
    lesson keeps the number the printed workbook gives it, 1..count, wherever it is placed) or with the place
    ("position": counted along the order)."""
    labels, number, numbers = level.get("labels") or {}, level.get("first", 1), {}
    sequence = lesson_sequence(level)
    counted = sequence if level.get("numbering") == "position" else range(1, int(level.get("count") or 0) + 1)
    for n in counted:
        label = " ".join(str(labels.get(str(n)) or "").split())
        if label:
            numbers[n] = (label, None)
        else:
            numbers[n] = (f"שיעור {number}", number)
            number += 1
    return {n: numbers[n] for n in sequence}


def cat_of(level: int, n: int, tid: str) -> str:
    return f"l{workbook.lesson_id(level, n)}-{tid}"


# ---- the code workbook as a document ----------------------------------------------------------------------------

def export_workbook(first_id: int) -> dict:
    """The code workbook as a FORMAT 1 document whose items keep the ids and keys their phrases have today: `first_id`
    is the first workbook phrase's place in phrases.PHRASES. The lessons' phrases come first, then the games', then
    the "learn" cards' (see workbook.workbook_phrases): the games' range is reserved."""
    next_id = first_id
    levels = {level: {"level": level, "name": name, "count": count, "first": workbook.FIRST_LESSON.get(level, 1),
                      "lessons": []} for level, (name, count) in workbook.LEVELS.items()}
    learn = []   # (items list to fill, phrases) of the "learn" topics, whose ids come after the games'

    for (level, n), topics in workbook.LESSONS.items():
        lesson = {"n": n, "topics": []}
        for tid, name, kind, ordered, items in topics:
            cat = cat_of(level, n, tid)
            topic = {"tid": tid, "name": name, "kind": kind, "ordered": bool(ordered), **_side_fields(cat, tid, kind)}
            if kind not in NO_ITEMS:
                phrases = workbook.topic_phrases(cat, kind, ordered, items, workbook.DIALOGUES.get(cat))
                if isinstance(items, workbook.Generated):
                    topic["generator"] = _plain(items.generator)
                    topic["ids"] = {}
                    for p in phrases:
                        topic["ids"][p["he"]], next_id = next_id, next_id + 1
                else:
                    topic["items"] = [dict(zip(("he", "ar", "he_say"), item)) for item in items]
                    if kind == "learn":
                        learn.append((topic["items"], phrases))
                    else:
                        for item, p in zip(topic["items"], phrases):
                            item["id"], item["key"], next_id = next_id, p["he"], next_id + 1
            lesson["topics"].append(topic)
        levels[level]["lessons"].append(lesson)

    games = sum(len(v) for v in workbook.GAME_ITEMS.values())
    reserved = [[next_id, next_id + games]]
    next_id += games
    for items, phrases in learn:
        for item, p in zip(items, phrases):
            item["id"], item["key"], next_id = next_id, p["he"], next_id + 1
    for level in levels.values():
        for lesson in level["lessons"]:
            for topic in lesson["topics"]:
                for item in topic.get("items", []):
                    item.update({k: item.pop(k) for k in ("he", "ar", "he_say") if k in item})   # id, key first
    return {"format": FORMAT, "next_item_id": next_id, "reserved": reserved, "levels": list(levels.values())}


def _side_fields(cat: str, tid: str, kind: str) -> dict:
    out = {}
    if cat in workbook.STORIES:
        out["story"] = {"voices": list(workbook.STORIES[cat])}
    if cat in workbook.DIALOGUES:
        out["dialogue"] = dict(workbook.DIALOGUES[cat])
    if kind == "write":
        task, lines = workbook.WRITING[cat]
        out["write"] = {"task": task, "lines": lines}
    if tid in workbook.UNITS:
        out["unit"] = workbook.UNITS[tid]
    if tid in workbook.TASKS:
        out["task"] = workbook.TASKS[tid]
    return out


def _plain(value):
    """Tuples as lists, as JSON keeps them."""
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    return value


# ---- validation -------------------------------------------------------------------------------------------------

MAX_LEVEL_LESSONS = 60


def validate(doc: dict) -> None:
    """CourseError for a document that cannot be compiled or would break what learners have: a kind that does not
    exist, items in a topic that takes none, an item without its Hebrew or its Arabic, an id used twice or outside
    the course's range (the games' reserved ranges, the teacher texts' from ID_LIMIT, next_item_id and on), a key
    used twice in one topic."""
    if not isinstance(doc, dict) or doc.get("format") != FORMAT:
        raise CourseError("מסמך הקורס אינו בתבנית המוכרת")
    next_id = doc.get("next_item_id")
    if not isinstance(next_id, int) or not 0 < next_id <= ID_LIMIT:
        raise CourseError("next_item_id חסר או מחוץ לטווח")
    reserved = [range(a, b) for a, b in doc.get("reserved", [])]
    seen_ids: set[int] = set()
    seen_lessons: set[tuple[int, int]] = set()

    def take(item_id, where):
        if not isinstance(item_id, int) or isinstance(item_id, bool) or item_id < 0:
            raise CourseError(f"{where}: מזהה לא תקין")
        if item_id >= next_id or any(item_id in r for r in reserved):
            raise CourseError(f"{where}: המזהה {item_id} מחוץ לטווח הקורס")
        if item_id in seen_ids:
            raise CourseError(f"{where}: המזהה {item_id} כבר בשימוש")
        seen_ids.add(item_id)

    numbers = [level.get("level") for level in doc.get("levels") or []]
    if not numbers or numbers[0] != 1 or any(not isinstance(n, int) or isinstance(n, bool) for n in numbers) \
            or any(b <= a for a, b in zip(numbers, numbers[1:])):
        raise CourseError("השלבים צריכים להיות ממוספרים בסדר עולה, מ-1")
    announced = doc.get("editions", [])
    if not isinstance(announced, list) or any(not isinstance(e, str) or not " ".join(e.split()) or e != " ".join(e.split())
                                              or len(e) > MAX_EDITION for e in announced) or len(set(announced)) != len(announced):
        raise CourseError(f"רשימת המהדורות אינה תקינה (שמות שונים, עד {MAX_EDITION} תווים)")
    blocks: dict[int, str] = {}   # each edition's levels in a block of numbers of their own
    names: set[tuple[str, str]] = set()
    last_of: dict[int, int] = {}
    for level in doc.get("levels") or []:
        edition = edition_of(level)
        if len(edition) > MAX_EDITION:
            raise CourseError(f"שלב {level['level']}: שם המהדורה ארוך מדי (עד {MAX_EDITION} תווים)")
        block = (level["level"] - 1) // EDITION_BLOCK
        if blocks.setdefault(block, edition) != edition or list(blocks.values()).count(edition) > 1:
            raise CourseError(f"שלב {level['level']}: כל מהדורה בטווח מספרים משלה ({EDITION_BLOCK} שלבים)")
        if block in last_of and last_of[block] + 1 != level["level"] or block not in last_of and level["level"] != block * EDITION_BLOCK + 1:
            raise CourseError(f"שלב {level['level']}: השלבים של מהדורה ממוספרים ברצף")
        last_of[block] = level["level"]
        key = (edition, " ".join(str(level.get("name") or "").split()))
        if key in names:
            raise CourseError(f"כבר יש שלב בשם {key[1]} במהדורה {edition}")
        names.add(key)
    for level in doc.get("levels") or []:
        number = level.get("level")
        count = level.get("count")
        if not str(level.get("name") or "").strip() or not isinstance(count, int) or isinstance(count, bool) \
                or not 1 <= count <= MAX_LEVEL_LESSONS or not isinstance(level.get("first", 1), int):
            raise CourseError(f"שלב {number}: צריך שם ומספר שיעורים בין 1 ל-{MAX_LEVEL_LESSONS}")
        order = level.get("order")
        written_ns = [lesson.get("n") for lesson in level.get("lessons") or []]
        if order is not None and (not isinstance(order, list) or any(not isinstance(n, int) or isinstance(n, bool)
                                                                       for n in order)
                                  or sorted(order) != sorted(written_ns) or len(set(order)) != len(order)):
            raise CourseError(f"שלב {number}: סדר השיעורים צריך למנות כל שיעור כתוב של השלב פעם אחת")
        if level.get("numbering", "content") not in NUMBERINGS:
            raise CourseError(f"שלב {number}: המספור הוא content או position")
        labels = level.get("labels")
        if labels is not None and (not isinstance(labels, dict) or any(
                not str(k).isdigit() or not 1 <= int(k) <= count or not isinstance(v, str) or not v.strip()
                or len(v.strip()) > MAX_LABEL for k, v in labels.items())):
            raise CourseError(f"שלב {number}: שמות השיעורים אינם תקינים (שם לשיעור קיים בשלב, עד {MAX_LABEL} תווים)")
        for lesson in level.get("lessons") or []:
            n = lesson.get("n")
            if not isinstance(n, int) or not 1 <= n <= int(level.get("count") or 0) or (number, n) in seen_lessons:
                raise CourseError(f"שלב {number}: שיעור {n} אינו תקין או מופיע פעמיים")
            seen_lessons.add((number, n))
            tids = set()
            for topic in lesson.get("topics") or []:
                tid, kind = topic.get("tid"), topic.get("kind")
                where = cat_of(number, n, tid)
                if not tid or tid in tids:
                    raise CourseError(f"{where}: מזהה נושא חסר או כפול")
                tids.add(tid)
                if kind not in KINDS:
                    raise CourseError(f"{where}: סוג נושא לא מוכר ({kind})")
                has_items = bool(topic.get("items")) or "generator" in topic
                if kind in NO_ITEMS and has_items:
                    raise CourseError(f"{where}: לנושא מסוג {kind} אין פריטים משלו")
                if "word_bank" in topic and (not isinstance(topic["word_bank"], bool) or kind in NO_ITEMS):
                    raise CourseError(f"{where}: word_bank הוא true או false, ורק לנושא שיש בו פריטים")
                if ("talk" in topic) != (kind == "talk"):
                    raise CourseError(f"{where}: talk שייך רק לנושא מסוג talk (שיחת רפיק על סרטון)")
                if kind == "talk":
                    try:
                        talk_fields(topic["talk"], {t.get("tid") for t in lesson.get("topics") or [] if t.get("kind") != "talk"})
                    except CourseError as e:
                        raise CourseError(f"{where}: {e}") from None
                    if "generator" in topic or any(len(str(i.get("answer") or "")) > MAX_ANSWER for i in topic.get("items") or []):
                        raise CourseError(f"{where}: שאלות השיחה הן פריטים רגילים, ותשובה לדוגמה של עד {MAX_ANSWER} תווים")
                if kind == "write" and not isinstance(topic.get("write"), dict):
                    raise CourseError(f"{where}: לנושא כתיבה חסרה המשימה")
                if "generator" in topic:
                    if topic["generator"].get("name") not in workbook.GENERATORS:
                        raise CourseError(f"{where}: מחולל לא מוכר")
                    for key, item_id in (topic.get("ids") or {}).items():
                        take(item_id, f"{where} · {key}")
                    continue
                keys = set()
                for item in topic.get("items") or []:
                    label = f"{where} · {item.get('he', '')}"
                    take(item.get("id"), label)
                    key = item.get("key")
                    if not key or key in keys:
                        raise CourseError(f"{label}: מפתח חסר או כפול בנושא")
                    keys.add(key)
                    if not str(item.get("he") or "").strip() or not (item.get("ar") or item.get("tr")):
                        raise CourseError(f"{label}: לכל פריט עברית, וערבית או תעתיק (או שניהם)")


# ---- the transliteration's pointing: a dagesh only in בּ and כּ; a doubled letter takes a shadda (ّ) --------------

_POINTED_LETTER = re.compile(r"([\u05d0-\u05ea])([\u0591-\u05c7\u0651]*)")
DAGESH, SHADDA = "\u05bc", "\u0651"


def shadda_for_dagesh(tr: str) -> str:
    """The transliteration with each doubling dagesh written as the shadda it means (אֵ(ל)סּוּק → אֵ(ל)סّוּק): every
    dagesh but those of ב כ (how they sound), of ו (the vowel וּ) and of פ (`pe_dagesh`). It reads the same."""
    def one(m: re.Match) -> str:
        letter, marks = m[1], m[2]
        if DAGESH not in marks or letter in "בכךופף":
            return m[0]
        return letter + SHADDA + marks.replace(DAGESH, "").replace(SHADDA, "")
    return _POINTED_LETTER.sub(one, tr)


def pe_dagesh(tr: str) -> list[str]:
    """The words of a transliteration with a dagesh in פ: Arabic has no p, so it is פ (ف) or ב (ب), never פּ."""
    return [w for w in tr.split() if re.search("[פף][\u0591-\u05c7\u0651]*" + DAGESH, w)]


# ---- compiling --------------------------------------------------------------------------------------------------

def compile_course(doc: dict) -> Compiled:
    """The document as the app serves it. Validates it first; CourseError when it does not validate, when a word in
    Arabic script is not in the course dictionary, or when a generated table's forms and their ids do not match."""
    validate(doc)
    levels, lessons, categories, phrases, guessed = [], [], [], [], {}
    talk_categories, talk_phrases = [], []
    for level in doc["levels"]:
        number, written = level["level"], {lesson["n"]: lesson for lesson in level.get("lessons") or []}
        levels.append({"id": str(number), "name": level["name"], "edition": edition_of(level)})
        for n, (display, shown) in display_names(level).items():
            label = (level.get("labels") or {}).get(str(n))
            lessons.append({"id": workbook.lesson_id(number, n), "name": display,
                            "level": str(number), "n": shown, **({"label": label.strip()} if label else {}),
                            **({} if n in written else {"soon": True})})
    for level in doc["levels"]:
        number, place = level["level"], {n: k for k, n in enumerate(lesson_sequence(level))}
        for lesson in sorted(level.get("lessons") or [], key=lambda lesson: place.get(lesson["n"], lesson["n"])):
            learn_tid = next((t["tid"] for t in lesson["topics"] if t["kind"] == "learn"), None)
            for topic in lesson["topics"]:
                cat = cat_of(number, lesson["n"], topic["tid"])
                if topic["kind"] == "talk":   # Rafiq's questions: apart from the path and the practice
                    talk = talk_fields(topic["talk"])
                    talk_categories.append({"id": cat, "name": topic["name"], "lesson": workbook.lesson_id(number, lesson["n"]),
                                            "talk": {**talk, "words": [cat_of(number, lesson["n"], t) for t in talk["words"]]}})
                    talk_phrases.extend(_talk_questions(cat, topic))
                    continue
                categories.append(_category(cat, topic, number, lesson["n"], learn_tid))
                if topic["kind"] in NO_ITEMS:
                    continue
                made, words = _topic_phrases(cat, topic)
                if words:
                    guessed[cat] = words
                phrases.extend(made)
    return Compiled(levels, lessons, categories, phrases, guessed, talk_categories, talk_phrases)


def _talk_questions(cat: str, topic: dict) -> list[dict]:
    """A talk topic's questions as phrases of their own: the Arabic as it is written (ar), or read from the Hebrew
    letters (tr) by the rules, with no need for the course's dictionary: Rafiq says them, nobody is scored on them."""
    out = []
    for seq, item in enumerate(topic.get("items") or []):
        ar = item.get("ar")
        if not ar:
            ar = " ".join(word for word, _tr, _ipas in read_line(item["tr"])[0])
            if item["tr"].rstrip().endswith("?"):
                ar += "؟"
        out.append({"id": item["id"], "key": item["key"], "cat": cat, "he": item["he"], "tr": item.get("tr") or "",
                    "variants": [(ar, "")], "seq": seq, **({"answer": item["answer"]} if item.get("answer") else {})})
    return out


def in_word_bank(topic: dict) -> bool:
    """Whether a topic's items are in the word bank (מילים ופעלים ‣ מילים): its own word_bank when it says, else a
    learn topic's and a topic of words' (unit "מילה")."""
    if isinstance(topic.get("word_bank"), bool):
        return topic["word_bank"] and topic.get("kind") not in NO_ITEMS
    return topic.get("kind") == "learn" or topic.get("unit") == "מילה"


def _category(cat: str, topic: dict, level: int, n: int, learn_tid: str | None) -> dict:
    kind = topic["kind"]
    out = {"id": cat, "name": topic["name"], "lesson": workbook.lesson_id(level, n)}
    if kind == "write":
        out["write"] = {"task": topic["write"]["task"], "lines": topic["write"]["lines"]}
    if kind == "learn":
        out["learn"] = True
    if in_word_bank(topic):
        out["words"] = True
    if kind == "match":
        if not learn_tid:
            raise CourseError(f"{cat}: למשחק ההתאמה אין נושא מילים חדשות בשיעור")
        out["match"] = cat_of(level, n, learn_tid)
    if "story" in topic:
        out["story"] = True
        if topic["story"].get("voices"):
            out["voices"] = list(topic["story"]["voices"])
    if "unit" in topic:
        out["unit"] = topic["unit"]
    if "task" in topic:
        out["task"] = topic["task"]
    return out


def _topic_phrases(cat: str, topic: dict) -> tuple[list[dict], list[str]]:
    kind, ordered, speakers = topic["kind"], topic["ordered"], topic.get("dialogue")
    extra = {"listed": False} if kind == "learn" else {}
    if "generator" in topic:
        gen = topic["generator"]
        made = workbook.topic_phrases(cat, kind, ordered, workbook.GENERATORS[gen["name"]](*gen["args"]), speakers, **extra)
        ids = topic.get("ids") or {}
        missing = [p["he"] for p in made if p["he"] not in ids]
        if missing:
            raise CourseError(f"{cat}: לצורות {', '.join(missing[:3])} אין מזהה")
        return [{"id": ids[p["he"]], "key": p["he"], **p} for p in made], []
    items, guessed, written = [], [], []
    for item in topic.get("items") or []:
        if item.get("ar") and not item.get("tr"):
            sentence = item["ar"]
            written.append(None)
        else:   # Arabic in Hebrew letters: read as a teacher text's line is, with a dialogue's speaker name cut first
            tr = item["tr"]
            m = workbook.SPEAKER.match(item["he"])
            if m and speakers and m[1] in speakers:
                tr = workbook.SPEAKER.sub("", tr)
            sentence, new = read_line(tr)
            if item.get("ar"):   # both: the words as tr reads them, in the Arabic letters ar gives (عمّو, not عمّه)
                letters = workbook.SPEAKER.sub("", item["ar"]).split() if m and speakers and m[1] in speakers \
                    else item["ar"].split()
                if len(letters) != len(sentence):
                    raise CourseError(f"{cat} · {item['he']}: בתעתיק {len(sentence)} מילים ובערבית {len(letters)}; "
                                      "כשנותנים את שניהם, כל מילה בתעתיק היא מילה אחת בערבית")
                sentence = [(ar, word_tr, ipas) for ar, (_, word_tr, ipas) in zip(letters, sentence)]
            guessed += [w for w in new if w not in guessed]
            # shown as written: reading skips what is not a word ("/" between two forms, a dash), the line keeps it
            written.append(" ".join(tr.split()))
        items.append((item["he"], sentence, *([item["he_say"]] if item.get("he_say") else [])))
    try:
        made = workbook.topic_phrases(cat, kind, ordered, items, speakers, **extra)
    except KeyError as e:   # a word in Arabic script that the course dictionary lacks
        raise CourseError(f"{cat}: {e.args[0]}") from None
    return [{"id": item["id"], "key": item["key"], **p, **({"tr": shown} if shown else {})}
            for item, p, shown in zip(topic["items"], made, written)], guessed


# ---- the course dictionary: the words teachers added (course_lexicon), over the code's LEX --------------------------

_BASE_LEX: dict | None = None   # LEX as the code has it, before any added word


def use_lexicon(rows: list[dict]) -> list[str]:
    """Makes the added words (course_lexicon rows: word, tr, ipa) part of the course dictionary that every item is read
    with, in place of the ones added before. A word the code's dictionary has keeps the code's entry. Returns the
    words that were taken."""
    global _BASE_LEX
    from . import texts
    if _BASE_LEX is None:
        _BASE_LEX = dict(workbook.LEX)
    workbook.LEX.clear()
    workbook.LEX.update(_BASE_LEX)
    taken = []
    for row in rows or []:
        word, tr, ipa = str(row.get("word") or "").strip(), str(row.get("tr") or "").strip(), row.get("ipa") or []
        if word and tr and ipa and word not in _BASE_LEX:
            workbook.LEX[word] = (tr, [str(i) for i in ipa])
            taken.append(word)
    texts.refresh_lexicon()
    return taken


def rule_reading(tr: str) -> list[str]:
    """A word's pronunciations as the course's rules read its Hebrew-letter spelling (a teacher's new word, until a
    developer refines them). CourseError when it is not one word that can be read."""
    words, _ = read_line(tr)
    if len(words) != 1:
        raise CourseError("כתבו מילה אחת, באותיות עבריות עם ניקוד")
    return list(words[0][2])


def in_base_lexicon(word: str) -> bool:
    return word in (_BASE_LEX if _BASE_LEX is not None else workbook.LEX)


# ---- the course being served ------------------------------------------------------------------------------------

_current: Compiled | None = None
_document: dict | None = None


def start(first_id: int) -> Compiled:
    """Exports the code workbook (its first phrase at `first_id`), compiles it and serves it."""
    global _current, _document
    _document = export_workbook(first_id)
    _current = compile_course(_document)
    return _current


def use(doc: dict, compiled: Compiled) -> None:
    """Makes a compiled document the course being served (course_store.py; phrases.serve swaps it into the app)."""
    global _current, _document
    _document, _current = doc, compiled


def current() -> Compiled:
    """The course being served."""
    if _current is None:
        raise CourseError("the course has not been started (phrases.py starts it)")
    return _current


def document() -> dict:
    """The document of the course being served."""
    if _document is None:
        raise CourseError("the course has not been started (phrases.py starts it)")
    return _document
