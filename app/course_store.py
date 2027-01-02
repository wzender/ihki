"""Where the course being served comes from: its versions in Supabase (`course_versions`), a copy on disk, or the code
workbook. See course.py for the document, and openspec/changes/add-teacher-course-authoring for the whole design.

On start and every POLL_SECONDS the published version's number is read; when it changed, its document is read,
compiled and served (phrases.serve), and a copy is written to the cache file. When the table exists and is empty,
the code workbook's document is stored as version 1 and published: learners see no difference. When Supabase cannot
be read, the cached copy is served, else the code workbook; when a stored version does not compile, the course being
served stays and the failure is logged.
"""
from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path

from . import course, course_draft, phrases
from .auth import AuthUnavailable, ClassConflict

log = logging.getLogger("ihki.course")

POLL_SECONDS = 30

CREATE_COURSE_TABLES = (
    "create table public.course_versions (number int primary key, "
    "status text not null check (status in ('draft','published','history')), document jsonb not null, "
    "note text not null default '', created_by text not null default '', created_at timestamptz not null default now(), "
    "updated_at timestamptz not null default now(), published_by text, published_at timestamptz); "
    "create unique index course_versions_one_published on public.course_versions (status) where status = 'published'; "
    "create unique index course_versions_one_draft on public.course_versions (status) where status = 'draft'; "
    "alter table public.course_versions enable row level security; "
    "create table public.course_lexicon (word text primary key, tr text not null, meaning text not null default '', "
    "ipa jsonb not null default '[]'::jsonb, ipa_source text not null default 'rule' check (ipa_source in ('rule','reviewed')), "
    "created_by text not null default '', created_at timestamptz not null default now(), reviewed_by text, "
    "reviewed_at timestamptz); "
    "alter table public.course_lexicon enable row level security; "
    "create or replace function public.publish_course_version(p_number int, p_by text) returns void "
    "language plpgsql security definer set search_path = public as $$ begin "
    "update course_versions set status = 'history' where status = 'published' and number <> p_number; "
    "update course_versions set status = 'published', published_by = p_by, published_at = now(), updated_at = now() "
    "where number = p_number; "
    "if not found then raise exception 'no course version %', p_number; end if; end $$; "
    "revoke execute on function public.publish_course_version(int, text) from public, anon, authenticated; "
    "notify pgrst, 'reload schema';")


# how many learners practised each item a version changes or deletes, counted in the database (one request, the items
# in its body): a version that rewrites a level names hundreds, which read as rows timed out
MIGRATE_ITEM_LEARNERS = (
    "create index if not exists attempts_cat_phrase_user_idx on public.attempts (cat, phrase, user_id); "
    "create or replace function public.item_learners(p_items jsonb) "
    "returns table (cat text, phrase text, learners bigint) language sql stable security definer "
    "set search_path = public as $$ "
    "select a.cat, a.phrase, count(distinct a.user_id) from public.attempts a "
    "join jsonb_to_recordset(p_items) as w(cat text, phrase text) on a.cat = w.cat and a.phrase = w.phrase "
    "where a.user_id is not null group by a.cat, a.phrase $$; "
    "revoke execute on function public.item_learners(jsonb) from public, anon, authenticated; "
    "notify pgrst, 'reload schema';")


def cache_path() -> Path:
    """COURSE_CACHE, else the Space's persistent storage (/data) when it is mounted, else the user's cache folder."""
    named = os.environ.get("COURSE_CACHE", "").strip()
    if named:
        return Path(named)
    if os.path.isdir("/data") and os.access("/data", os.W_OK):
        return Path("/data/ihki-course-cache.json")
    return Path.home() / ".cache" / "ihki" / "course-cache.json"


class CourseStore:
    """The course being served and where it came from. `auth` is a SupabaseAuth, or None for an open service."""

    def __init__(self, auth, first_id: int, cache: Path | None = None):
        self.auth, self.first_id, self.cache = auth, first_id, cache or cache_path()
        self.source = "code"     # code | cache | supabase
        self.number: int | None = None   # the published version being served
        self.setup = ""          # the SQL to run while the tables do not exist
        self.error = ""          # why the last load did not serve what Supabase has
        self._lock = threading.Lock()
        self._draft: tuple[str, dict, "course.Compiled"] | None = None   # (updated_at, document, compiled) of the draft
        self.lexicon_words: list[str] = []

    # ---- what is served ----

    def _serve(self, doc: dict, number: int | None, source: str) -> bool:
        try:
            compiled = course.compile_course(doc)
        except course.CourseError as e:
            self.error = f"גרסה {number} לא נבנתה: {e}"
            log.error("course version %s does not compile, the course being served stays: %s", number, e)
            return False
        course.use(doc, compiled)
        phrases.serve(compiled)
        self.number, self.source = number, source
        if source == "supabase":   # served from the cache, the reason Supabase was not read stays to be seen
            self.error = ""
        if source == "supabase":
            self._write_cache(doc, number)
        log.info("serving course version %s from %s", number, source)
        return True

    def _write_cache(self, doc: dict, number: int | None) -> None:
        try:
            self.cache.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.cache.with_suffix(".tmp")
            tmp.write_text(json.dumps({"number": number, "document": doc}, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.cache)
        except OSError as e:
            log.warning("course cache not written (%s): %s", self.cache, e)

    def _serve_cache(self) -> bool:
        try:
            kept = json.loads(self.cache.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        return self._serve(kept["document"], kept.get("number"), "cache")

    # ---- reading Supabase ----

    def load(self) -> None:
        """Serves the published version, importing the code workbook as version 1 into empty tables. Never raises:
        what cannot be read leaves the cache, else the code workbook, being served."""
        with self._lock:
            if self.auth is None or not hasattr(self.auth, "course_published"):
                return
            try:
                published = self.auth.course_published()
                if published is None:
                    published = self._import_first()
            except AuthUnavailable as e:
                if "answered 404" in str(e):   # the tables were not made yet
                    self.setup = CREATE_COURSE_TABLES
                    return
                self.error = f"Supabase לא זמין: {e}"
                log.warning("course versions not read: %s", e)
                if self.source == "code" and self._serve_cache():
                    return
                return
            self.setup = ""
            self._read_lexicon()
            if published["number"] == self.number and self.source == "supabase":
                return
            try:
                row = self.auth.course_version(published["number"])
            except AuthUnavailable as e:
                self.error = f"Supabase לא זמין: {e}"
                log.warning("course version %s not read: %s", published["number"], e)
                return
            if row:
                self._serve(row["document"], row["number"], "supabase")

    def _import_first(self) -> dict:
        """Stores the code workbook's document as version 1, published. Another process may have done it meanwhile:
        then its row is what is read."""
        doc = course.export_workbook(self.first_id)
        try:
            self.auth.add_course_version(1, "published", doc, "system", "ייבוא החוברת מהקוד")
            log.info("course: the code workbook is stored as version 1 and published")
        except ClassConflict:   # stored meanwhile by another process
            pass
        return self.auth.course_published()

    def _read_lexicon(self) -> None:
        if not hasattr(self.auth, "course_lexicon"):
            return
        try:
            rows = self.auth.course_lexicon()
        except AuthUnavailable as e:
            log.warning("course dictionary not read: %s", e)
            return
        taken = course.use_lexicon(rows)
        if taken != self.lexicon_words:
            self.lexicon_words = taken
            self.number = None   # the published version is compiled again, with the words

    # ---- the draft ----

    def draft(self) -> dict | None:
        """The draft's row ({number, updated_at, note, ...}, with its document), or None."""
        return self.auth.course_draft()

    def _published_doc(self) -> dict:
        published = self.auth.course_published()
        if published is None:
            raise course.CourseError("אין עדיין גרסה מפורסמת")
        return self.auth.course_version(published["number"])["document"]

    def change(self, op: dict, by: str, expected: str | None = None) -> dict:
        """Makes one change (course_draft.apply) to the draft, made from the published version when there is none.
        `expected`: the draft's `updated_at` the change was prepared against; CourseError when it moved since."""
        row = self.auth.course_draft()
        if row is None:
            if expected:
                raise course.CourseError("הטיוטה שהשינוי הוכן מולה כבר לא קיימת. הכינו אותו מחדש")
            doc = self._published_doc()
            number = max([v["number"] for v in self.auth.course_versions()] or [0]) + 1
            new, report = course_draft.apply(doc, op)
            self.auth.add_course_version(number, "draft", new, by, "טיוטה")
            row = self.auth.course_draft()
            self._draft = None
            return {"number": number, "updated_at": row["updated_at"], **report}
        if expected and expected != row["updated_at"]:
            raise course.CourseError("הטיוטה השתנתה מאז שהשינוי הוכן. הכינו אותו מחדש")
        new, report = course_draft.apply(row["document"], op)
        stamp = self.auth.save_course_draft(row["number"], new, row["updated_at"])
        if stamp is None:
            raise course.CourseError("הטיוטה השתנתה מאז שהשינוי הוכן. הכינו אותו מחדש")
        self._draft = None
        return {"number": row["number"], "updated_at": stamp, **report}

    def draft_compiled(self) -> "course.Compiled | None":
        """The draft as learners would get it, for its preview; None when there is no draft."""
        row = self.auth.course_draft()
        if row is None:
            return None
        if self._draft is None or self._draft[0] != row["updated_at"]:
            self._draft = (row["updated_at"], row["document"], course.compile_course(row["document"]))
        return self._draft[2]

    def draft_diff(self) -> dict:
        """What the draft changes against the published version, with how many learners practised each item it
        changes or deletes (counts only)."""
        row = self.auth.course_draft()
        if row is None:
            raise course.CourseError("אין טיוטה")
        out = self.with_learners(course_draft.diff(self._published_doc(), row["document"]))
        return {"number": row["number"], "updated_at": row["updated_at"], **out}

    def with_learners(self, out: dict) -> dict:
        """A diff with, on each item it changes or deletes, how many learners practised it (one grouped count)."""
        pairs = [(i["cat"], i["key"]) for i in out["items_changed"] + out["items_deleted"]]
        try:
            counts = self.auth.learners_per_item(pairs) if pairs and hasattr(self.auth, "learners_per_item") else {}
        except AuthUnavailable as e:
            if not getattr(self.auth, "item_learners_missing", False):
                raise
            raise course.CourseError(   # the rows were too many to read: the database should count them
                f"ספירת הלומדים לכל פריט נכשלה ({e}). כדי שהמסד יספור אותם בעצמו, מפתח/ת צריך/ה להריץ פעם אחת "
                f"ב-SQL Editor של Supabase: {MIGRATE_ITEM_LEARNERS}") from e
        for i in out["items_changed"] + out["items_deleted"]:
            i["learners"] = counts.get((i["cat"], i["key"]), 0)
        return out

    def working(self) -> tuple[dict, dict | None]:
        """(the document a change is made to: the draft's, else the published one; the draft's row or None)."""
        row = self.auth.course_draft()
        return (row["document"], row) if row else (self._published_doc(), None)

    # ---- the course dictionary ----

    def add_word(self, word: str, tr: str, meaning: str, by: str) -> dict:
        word, tr = word.strip(), tr.strip()
        if not word or not tr:
            raise course.CourseError("כתבו את המילה באותיות ערביות ואת התעתיק שלה באותיות עבריות")
        if course.in_base_lexicon(word):
            raise course.CourseError(f"המילה {word} כבר במילון הקורס")
        row = {"word": word, "tr": tr, "meaning": meaning.strip(), "ipa": course.rule_reading(tr), "ipa_source": "rule",
               "created_by": by}
        self.auth.add_course_word(row)
        self._read_lexicon()
        self.load()
        return row

    def set_word_ipa(self, word: str, ipa: list[str], by: str) -> None:
        if not ipa or not all(isinstance(i, str) and i.strip() for i in ipa):
            raise course.CourseError("כתבו לפחות הגייה אחת")
        from datetime import datetime, timezone
        if not self.auth.update_course_word(word, {"ipa": [i.strip() for i in ipa], "ipa_source": "reviewed",
                                                   "reviewed_by": by,
                                                   "reviewed_at": datetime.now(timezone.utc).isoformat()}):
            raise course.CourseError(f"אין מילה {word} במילון שנוסף")
        self._read_lexicon()
        self.load()

    def remove_word(self, word: str) -> None:
        """Refused while the course being served, or its draft, uses the word."""
        used = lambda compiled: compiled and any(word in ar.split() for p in compiled.phrases for ar, _ in p["variants"])
        if used(course.current()) or used(self.draft_compiled()):
            raise course.CourseError(f"המילה {word} משמשת פריטים בחוברת ולכן אי אפשר להסיר אותה")
        self.auth.delete_course_word(word)
        self._read_lexicon()
        self.load()

    def publish(self, number: int, by: str) -> None:
        """Publishes a stored version and serves it at once on this process (the others within POLL_SECONDS)."""
        self.auth.publish_course_version(number, by)
        self.load()

    def poll_forever(self, stop: threading.Event) -> None:
        while not stop.wait(POLL_SECONDS):
            try:
                self.load()
            except Exception:   # keep polling whatever happened
                log.exception("course poll failed")

    def status(self) -> dict:
        return {"source": self.source, "number": self.number, "setup": self.setup, "error": self.error,
                "poll_seconds": POLL_SECONDS}


def outline(doc: dict, level: int | None = None) -> list[dict]:
    """The course's tree without its items: levels, their written lessons, each topic's id, name, kind and size."""
    out = []
    for lv in doc["levels"]:
        if level is not None and lv["level"] != level:
            continue
        shown = course.display_names(lv)   # in the order learners meet the lessons
        place = {n: k for k, n in enumerate(shown)}
        label = lambda n: (lv.get("labels") or {}).get(str(n)) or None
        written = {lesson["n"] for lesson in lv.get("lessons") or []}
        out.append({"level": lv["level"], "name": lv["name"], "edition": course.edition_of(lv), "count": lv["count"],
                    "first": lv.get("first", 1), "numbering": lv.get("numbering", "content"),
                    "reordered": "order" in lv, "lessons": [
            {"id": course.workbook.lesson_id(lv["level"], lesson["n"]), "n": lesson["n"],
             "label": label(lesson["n"]), "display": shown[lesson["n"]][0],
             "topics": [{"id": course.cat_of(lv["level"], lesson["n"], t["tid"]), "tid": t["tid"],
                         "name": t["name"], "kind": t["kind"], "generated": "generator" in t,
                         "size": len(t.get("items") or t.get("ids") or {}),
                         **({"story": t["story"]} if "story" in t else {}),
                         **({"talk": {"videos": len(t["talk"].get("videos") or []), "story": bool(t["talk"].get("story")),
                                      "words": t["talk"].get("words") or []}} if "talk" in t else {}),
                         **({"word_bank": True} if course.in_word_bank(t) else {})} for t in lesson["topics"]]}
            for lesson in sorted(lv.get("lessons") or [], key=lambda lesson: place[lesson["n"]])],
            # the level's lessons not written yet, as learners see them (coming soon)
            "planned": [{"id": course.workbook.lesson_id(lv["level"], n), "n": n, "label": label(n), "display": d}
                        for n, (d, _number) in shown.items() if n not in written]})
    return out


def word_bank(doc: dict, level: int, lesson: str | None = None) -> dict:
    """The word bank (the app's מילים ופעלים ‣ מילים) of a level, lesson by lesson in the order learners meet them:
    the topics whose items are in it (course.in_word_bank) with their items, whether each is there by default (a word
    list, or unit "מילה") or because the course says so (word_bank), the topics that could be put in it, and the verbs
    of the verb game that open at the lesson (code, not the workbook). `lesson`, an id like "5.3", narrows it."""
    from .verb_game import VERB_META
    lv = next((v for v in doc["levels"] if v["level"] == level), None)
    if lv is None:
        raise course.CourseError(f"אין שלב {level}")
    shown, out = course.display_names(lv), []
    place = {n: k for k, n in enumerate(shown)}
    for ls in sorted(lv.get("lessons") or [], key=lambda x: place[x["n"]]):
        lid = course.workbook.lesson_id(level, ls["n"])
        if lesson is not None and lid != lesson:
            continue
        topics, others = [], []
        for t in ls["topics"]:
            if t["kind"] in course.NO_ITEMS:
                continue
            row = {"id": course.cat_of(level, ls["n"], t["tid"]), "name": t["name"], "kind": t["kind"],
                   **({"unit": t["unit"]} if t.get("unit") else {})}
            if course.in_word_bank(t):
                items = t.get("items")
                topics.append({**row, "by": "set" if "word_bank" in t else "default",
                               "items": [{"id": i["id"], "he": i["he"], **{k: i[k] for k in ("tr", "ar") if i.get(k)}}
                                         for i in items] if items is not None else [{"he": he} for he in t.get("ids") or {}]})
            else:
                others.append({**row, "size": len(t.get("items") or t.get("ids") or {}),
                               **({"by": "set"} if "word_bank" in t else {})})
        out.append({"id": lid, "display": shown[ls["n"]][0], "topics": topics, "not_in_bank": others,
                    "verbs": [m["name"] for m in VERB_META.values() if m.get("unlock") == lid]})
    if lesson is not None and not out:
        raise course.CourseError(f"אין שיעור כתוב {lesson} בשלב {level}")
    return {"level": level, "name": lv["name"], "edition": course.edition_of(lv), "lessons": out,
            "words": sum(len(t["items"]) for ls in out for t in ls["topics"])}


def classes_on_reordered(lesson_order: list[dict], classes: list[dict]) -> list[dict]:
    """For each level whose lessons a change puts in another order (diff's `lesson_order`): how many Arabic classes
    study it and how many students they have, and each class's place on its path before and after: the lessons of
    the level it has, in the old and the new order, the last of them (where it stands), and the lessons it does not
    have yet that now come before one it has (a gap on its path). Names and counts only."""
    out = []
    for change in lesson_order:
        on_level = set(change["before"]) | set(change["after"])
        rows, students = [], set()
        for c in classes:
            if (c.get("subject") or "") not in ("", "ערבית"):
                continue
            has = [l for l in c.get("lessons") or [] if l in on_level]
            if not has:
                continue
            students.update(e.lower() for e in c.get("emails") or [])
            before = [l for l in change["before"] if l in has]
            after = [l for l in change["after"] if l in has]
            last_after = change["after"].index(after[-1])
            gaps = [l for l in change["after"][:last_after] if l not in has]
            rows.append({"id": c.get("id"), "name": c.get("name"), "students": len(c.get("emails") or []),
                         "lessons_before": before, "lessons_after": after,
                         "stands_before": before[-1], "stands_after": after[-1],
                         "place_before": change["before"].index(before[-1]) + 1, "place_after": last_after + 1,
                         "gaps_after": gaps})
        out.append({"level": change["level"], "classes": len(rows), "students": len(students), "by_class": rows})
    return out


def affected_classes(target: dict, classes: list[dict]) -> list[dict]:
    """The Arabic classes a version would change for: a lesson they study that it does not write (shown as coming
    soon, or gone), or a homework on a topic it does not have. Names only, no learners."""
    compiled = course.compile_course(target)
    written = {lesson["id"] for lesson in compiled.lessons if not lesson.get("soon")}
    topics = {c["id"] for c in compiled.categories}
    out = []
    for c in classes:
        if (c.get("subject") or "") not in ("", "ערבית"):
            continue
        lessons = [l for l in c.get("lessons") or [] if l not in written]
        homework = [h.get("topic") for h in c.get("homeworks") or [] if isinstance(h, dict)
                    and h.get("topic") not in topics and not str(h.get("topic", "")).startswith("t")]
        if lessons or homework:
            out.append({"id": c.get("id"), "name": c.get("name"), "lessons_not_written": lessons,
                        "homework_dropped": homework})
    return out
