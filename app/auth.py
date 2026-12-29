"""Sign-in: the page logs in through Supabase, with Google or with a link sent to the email, and sends the session token with each call.

The token is checked by asking Supabase who it belongs to (GET /auth/v1/user), so no signing key is
kept here and a session revoked in Supabase stops working within CACHE_TTL.

Progress: each scored recording is added to the Supabase table `attempts` with the student's own
token, so row-level security ties the row to them (the table's SQL is in the README).

Teachers: the accounts in TEACHER_EMAILS also get the management panel, which shows every student's
progress. Those rows are read with the project's secret key, which passes row-level security and
never leaves the server.

Classes: the teacher opens classes in the panel (a name, e.g. "October 2026", the lessons it studies, its
students' emails and an optional nickname of each, and the homework: a topic of its lessons, with the day it is due),
kept in the Supabase table `classes`. A student may be in several. Once there is a class, only the classes'
students and the teachers are let in; before the first one (or without the secret key, which reads the table) any account is.

Videos: the teacher adds lesson videos in the panel's content part (a lesson, a title and a Vimeo or YouTube link) and moves
each to its place among the lesson's topics, kept in the Supabase table `videos`. A student's path shows them as
topics of their lessons.

Texts: the teacher also adds texts there (a story or a dialogue: a lesson, a title, its lines in Hebrew and in
Arabic written in Hebrew letters, and a dialogue's two voices), kept in the Supabase table `texts` and placed among
the lesson's topics like the videos. Each is a topic practised line by line (see app/texts.py).

Daily videos: a library the teacher keeps in the content part, a level's videos each with a title and a Vimeo or
YouTube link, in the Supabase table `dailies`. A class gives a video its day (the class's `dailies`); on that day its
students get a reminder above the path to watch it.

Library: other videos (a title and a link each), in the Supabase table `library`, one for every level. Every student
browses them from the tab at the screen's foot, whatever their level and class.

Current lessons: a student tells, once for each class, which lesson the class is on now; the focused home of the page
starts from it. It is the student's own, kept by email and class id in the Supabase table `learner_class_state`,
read and written with the secret key only (the server takes the email from the session, never from the request).

Tutors: the teacher gives a student the tutor's rank in the panel, in the list of all the students above the classes' tabs. It is the student's,
whatever classes they are in, so it is kept by email in the Supabase table `tutors`.

Flags: a teacher, a tutor, and an account in TUTORS_EMAIL, gets a flag under each score, for a recording that was said right and scored
wrong. A flag keeps what describes the case in the Supabase table `flags`, and the recording itself in the storage
bucket `flags`, both written with the secret key: the material for changing the scoring, and later for fine-tuning.

Lab: a teacher's recordings of the lab's diagnostic list (see lab.py), each labelled said right or with one planted
mistake, in the Supabase table `lab_samples` and the storage bucket `lab`, written with the secret key: the
benchmark set of the phoneme recognition.

Writing: a lesson's written homework (see workbook.py) is kept in the Supabase table `writings`, a row per student
and topic, written with the student's own token like the attempts, so it follows them to any device. The panel
reads every student's with the secret key.

Tutor: each conversation of the game יאללה נדבר (see tutor.py), what the student said and how the tutor answered, in the
Supabase table `tutor_chats`, written with the secret key, for the teacher to read.

Env:  SUPABASE_URL             (https://<project-ref>.supabase.co)
      SUPABASE_PUBLISHABLE_KEY  (the publishable/anon key; it is public and also goes to the page)
      TEACHER_EMAILS            (optional: the accounts with the management panel, separated by commas or spaces)
      TUTORS_EMAIL              (optional: more accounts that flag a wrong score, as the teachers do; separated by commas or spaces)
      DEVELOPER_EMAILS           (optional bootstrap accounts with full access, including the Lab)
      SUPABASE_SECRET_KEY       (the secret/service-role key, needed by the panel, the classes and the flags; never public)
Without them the service is open, as before.
"""
from __future__ import annotations

import http.client
import json
import hashlib
import logging
import mimetypes
import os
import re
import tempfile
import gzip
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

log = logging.getLogger("ihki.auth")
TIMEOUT = 10
# urlopen wraps connect errors in URLError, but a connection dropped while waiting for the
# response (RemoteDisconnected, ConnectionResetError, IncompleteRead, SSL errors) escapes raw.
NETWORK_ERRORS = (urllib.error.URLError, http.client.HTTPException, OSError, ValueError)
# A connection that closed before any answer: safe to retry once for a read (GET).
DROPPED = (ConnectionError, http.client.RemoteDisconnected, http.client.IncompleteRead,
           http.client.BadStatusLine)


def _dropped(exc: BaseException) -> bool:
    return isinstance(exc, DROPPED) or (isinstance(exc, urllib.error.URLError)
                                        and not isinstance(exc, urllib.error.HTTPError)
                                        and isinstance(exc.reason, DROPPED))


def _read_body(res) -> bytes:
    """A response's bytes, unzipped when Supabase sent them gzipped (see _open_json)."""
    data = res.read()
    return gzip.decompress(data) if data and (res.headers.get("Content-Encoding") or "").lower() == "gzip" else data


def _error_detail(e: urllib.error.HTTPError, limit: int = 300) -> str:
    """An HTTP error's body as readable text: unzipped when gzipped, and never raising from the error path."""
    try:
        return _read_body(e).decode(errors="replace")[:limit]
    except Exception:
        return ""


def _read_json(res):
    return json.loads(_read_body(res) or b"null")


def _open_json(req: urllib.request.Request, timeout: float, *, read=_read_json):
    """urlopen + parse; a read (GET) whose connection is dropped before an answer is retried once.
    Asks for gzip: Supabase bills egress by the bytes sent, and its JSON shrinks about 8x."""
    if not req.has_header("Accept-encoding"):
        req.add_header("Accept-Encoding", "gzip")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            return read(res)
    except Exception as exc:
        if req.get_method() != "GET" or not _dropped(exc):
            raise
        log.warning("supabase connection dropped (%s); retrying the read once", type(exc).__name__)
        time.sleep(0.2)
        with urllib.request.urlopen(req, timeout=timeout) as res:
            return read(res)
CACHE_TTL = 300  # seconds a checked token is trusted without asking again
CACHE_MAX = 2000
PAGE = 1000  # rows per request: Supabase's default ceiling
MAX_ATTEMPTS = 20_000  # of one student, read for their progress
MAX_CLASS_ATTEMPTS = 200_000  # of all students, read for the teacher's panel
ATTEMPT_PAGES = 8   # pages of them read at once
# The attempts are kept in memory and only the newer ones are read (by id) each time, so the panel, the reports and a
# student's home do not download a whole history again and again (Supabase's egress). A recording is never changed
# once saved; what goes is a deleted account's (dropped at once, see `delete_user`) or a row removed by hand in
# Supabase, which the whole history read again every ATTEMPTS_FULL_EVERY seconds brings in.
ATTEMPTS_FULL_EVERY = 6 * 3600
ATTEMPTS_OVERLAP = 50   # ids before the newest kept are read again: a row saved a moment later with a lower id is not lost
STUDENTS_KEPT = 400   # students whose history is kept (the least recent is dropped)
MAX_MONITOR_ATTEMPTS = 5_000  # newest compact attempts sampled for pronunciation patterns; never audio
MAX_DIFFICULTY_ATTEMPTS = 50_000  # bounded scoped metadata; refuse rather than rank a partial sample
OPERATIONAL_ERROR_CATEGORIES = frozenset({
    "live_connection_failure", "timeout", "authentication", "database", "upstream_service", "internal",
})
OPERATIONAL_ERROR_COMPONENTS = frozenset({
    "live_session", "authentication", "database", "model", "text_to_speech", "mcp", "application",
})
OPERATIONAL_ERROR_OUTCOMES = frozenset({
    "poll_failed", "timed_out", "unavailable", "rejected", "exception",
})
USERS_TTL = 60  # seconds the account list is reused: Monitoring asks for it several times per load, and it is slow
CLASSES_TTL = 60  # seconds the class list is trusted without reading it again (each sign-in check uses it)
CREATE_LEARNER_CLASS_STATE = (
    "create table public.learner_class_state (email text not null, "
    "class_id bigint not null references public.classes (id) on delete cascade, current_lesson text not null, "
    "created_at timestamptz not null default now(), updated_at timestamptz not null default now(), "
    "primary key (email, class_id)); "
    "alter table public.learner_class_state enable row level security; "
    "revoke all on public.learner_class_state from anon, authenticated;")

# Which videos an account has opened (the daily videos and the library's), kept by email so a phone and a computer agree.
CREATE_VIDEO_WATCHED = (
    "create table public.video_watched (email text not null, kind text not null check (kind in ('library','daily')), "
    "video_id bigint not null, watched_at timestamptz not null default now(), primary key (email, kind, video_id)); "
    "alter table public.video_watched enable row level security; "
    "revoke all on public.video_watched from anon, authenticated; notify pgrst, 'reload schema';")

# Application-owned data. Supabase's auth users and managed schemas are deliberately not copied.
BACKUP_TABLES = (
    "dailies", "library", "library_sections", "videos", "texts", "stations", "station_responses", "classes", "writings", "tutors", "flags",
    "lab_samples", "calibrations", "scoring_rules", "user_access", "access_audit", "app_secrets",
    "system_events", "tutor_chats", "model_settings", "course_versions", "course_lexicon",
)
BACKUP_NATURAL_KEYS = {"writings": "user_id,topic", "tutors": "email", "scoring_rules": "id",
                       "user_access": "user_id", "app_secrets": "name", "tutor_chats": "id",
                       "model_settings": "model", "library_sections": "id",
                       "course_versions": "number", "course_lexicon": "word"}


def _missing_tutor_chats(e: Exception) -> str:
    """When the table `tutor_chats` is missing: how to make it, for the log line."""
    if "answered 404" not in str(e):
        return ""
    from .tutor import CREATE_TUTOR_CHATS
    return f"; the table is missing, run in Supabase's SQL editor: {CREATE_TUTOR_CHATS} notify pgrst, 'reload schema';"


class AuthUnavailable(RuntimeError):
    """Supabase could not answer. `kind` says how, `stage` where, both from fixed lists so they can be recorded
    without the message: kind is "timed_out", "rejected" (429, rate limited) or "unavailable" (5xx, other HTTP
    error, connection failure); stage is "identity" (Supabase Auth checking a token) or "data" (a table read
    with the secret key, such as the account's permissions)."""

    def __init__(self, message: str = "", *, kind: str = "unavailable", stage: str = "data"):
        super().__init__(message)
        self.kind, self.stage = kind, stage


def _failure_kind(exc: BaseException) -> str:
    """How a request to Supabase failed, as one of AuthUnavailable's kinds."""
    if isinstance(exc, urllib.error.HTTPError):
        return "rejected" if exc.code == 429 else "unavailable"
    reason = getattr(exc, "reason", None)
    if isinstance(exc, TimeoutError) or isinstance(reason, TimeoutError) or "timed out" in str(reason or exc).lower():
        return "timed_out"
    return "unavailable"


class ClassConflict(ValueError):
    """Supabase refused a class: its name is taken."""


class FlagExists(ValueError):
    """A report for this attempt is already stored (flags_attempt_id_unique)."""


# Columns added to `attempts` after it was created; an insert into a table not migrated yet is retried without them.
OPTIONAL_ATTEMPT_COLUMNS = ("issues", "model", "version", "attempt_id")


class HFAudioStore:
    """Private durable audio storage in a Hugging Face Storage Bucket."""

    def __init__(self, bucket_id: str, prefix: str = "ihki-audio", token: str | None = None):
        self.bucket_id, self.prefix, self.token = bucket_id, prefix.strip("/"), token

    def path(self, bucket: str, name: str) -> str:
        rel = f"{bucket}/{name.lstrip('/')}"
        return f"{self.prefix}/{rel}" if self.prefix else rel

    def put(self, bucket: str, name: str, data: bytes) -> None:
        from huggingface_hub import batch_bucket_files
        batch_bucket_files(self.bucket_id, add=[(data, self.path(bucket, name))], token=self.token)

    def get(self, bucket: str, name: str) -> bytes:
        from huggingface_hub import download_bucket_files
        with tempfile.TemporaryDirectory(prefix="ihki-audio-") as directory:
            target = Path(directory) / Path(name).name
            download_bucket_files(self.bucket_id, [(self.path(bucket, name), target)],
                                  raise_on_missing_files=True, token=self.token)
            return target.read_bytes()

    def delete(self, bucket: str, names: list[str]) -> None:
        if not names:
            return
        from huggingface_hub import batch_bucket_files
        batch_bucket_files(self.bucket_id, delete=[self.path(bucket, name) for name in names], token=self.token)


class SupabaseAuth:
    def __init__(self, url: str, key: str, teachers: frozenset[str] = frozenset(), secret: str = "",
                 tutors: frozenset[str] = frozenset(), developers: frozenset[str] = frozenset(),
                 audio_store: HFAudioStore | None = None):
        self.url, self.key = url.rstrip("/"), key
        self.teachers = teachers  # lower-case emails of the accounts with the management panel
        self.classes_edition_missing = False   # the table classes has no edition column yet (MIGRATE_EDITION)
        self.classes_features_missing = False   # nor a features column (MIGRATE_FEATURES)
        self.tutors = tutors  # lower-case emails of the accounts that flag a wrong score, besides the teachers
        self.developers = developers  # bootstrap accounts; only developers may use the lab
        self.secret = secret  # reads every student's rows and the classes; empty = the panel has no data
        self.audio_store = audio_store
        self._cache: dict[str, tuple[float, dict]] = {}
        self._classes: tuple[float, list[dict]] | None = None
        self._videos: tuple[float, list[dict]] | None = None
        self._texts: tuple[float, list[dict]] | None = None
        self._stations: tuple[float, list[dict]] | None = None
        self._all_attempts: tuple[float, list[dict]] | None = None   # (read in full at, every student's, newest first)
        self._all_attempts_lock = threading.Lock()
        from collections import OrderedDict
        self._my_attempts: "OrderedDict[str, tuple[float, list[dict]]]" = OrderedDict()   # user id -> same, one student's
        self._ranked: tuple[float, frozenset[str] | None] | None = None
        self._access: dict[str, tuple[float, dict | None]] = {}
        self._features: tuple[float, list[dict] | None] | None = None   # the tiers' feature switches, briefly kept
        self._level_videos: dict[str, tuple[float, list[dict]]] = {}   # by table: the daily videos, the library
        self._library_sections: tuple[float, list[dict] | None] | None = None   # the library's sections, briefly kept
        self._users: tuple[float, list[dict]] | None = None
        self._users_fetch = threading.Lock()   # one request reads the account list; the others wait and reuse it
        self._lock = threading.Lock()

    def user(self, token: str) -> dict | None:
        """The signed-in user of this access token ({"id", "email"}), or None when it is not valid."""
        now = time.monotonic()
        with self._lock:
            hit = self._cache.get(token)
        if hit and hit[0] > now:
            return hit[1]
        req = urllib.request.Request(
            self.url + "/auth/v1/user",
            headers={"Authorization": f"Bearer {token}", "apikey": self.key, "User-Agent": "ihki/1.0"},
        )
        try:
            data = _open_json(req, TIMEOUT)
        except urllib.error.HTTPError as e:
            if e.code in (400, 401, 403):
                return None
            raise AuthUnavailable(f"supabase answered {e.code}", kind=_failure_kind(e), stage="identity") from e
        except NETWORK_ERRORS as e:
            raise AuthUnavailable(str(e) or type(e).__name__, kind=_failure_kind(e), stage="identity") from e
        if not data.get("id"):
            return None
        user = {"id": data["id"], "email": data.get("email", ""),
                "name": str((data.get("user_metadata") or {}).get("full_name") or "")}
        with self._lock:
            if len(self._cache) >= CACHE_MAX:
                self._cache.clear()
            self._cache[token] = (now + CACHE_TTL, user)
        return user

    def record(self, token: str, row: dict) -> None:
        """Adds one row to `attempts` as the student of this token. A failure is logged, never raised."""
        def request(values: dict):
            return urllib.request.Request(
                self.url + "/rest/v1/attempts", data=json.dumps(values).encode(), method="POST",
                headers={"Authorization": f"Bearer {token}", "apikey": self.key, "Content-Type": "application/json",
                         "Prefer": "return=minimal", "User-Agent": "ihki/1.0"})
        try:
            urllib.request.urlopen(request(row), timeout=TIMEOUT).close()
        except urllib.error.HTTPError as e:
            # Retry without only the optional columns the error names as missing (a table not migrated yet). Any
            # other 400 is not retried: dropping attempt_id there would leave the learner's page holding an id that
            # no row has, so a later report would point at nothing.
            detail = _error_detail(e) if e.code == 400 else ""
            missing = [k for k in OPTIONAL_ATTEMPT_COLUMNS if k in row and f"'{k}'" in detail]
            if missing:
                legacy = {k: v for k, v in row.items() if k not in missing}
                try:
                    urllib.request.urlopen(request(legacy), timeout=TIMEOUT).close()
                    log.warning("attempt stored without %s; migrate the attempts table (see README)", ",".join(missing))
                    return
                except (urllib.error.URLError, TimeoutError) as retry:
                    e = retry
            log.warning("attempt not recorded: HTTP %s", getattr(e, "code", "?"))
        except (urllib.error.URLError, TimeoutError) as e:  # HTTPError is a URLError
            log.warning("attempt not recorded: %s", type(e).__name__)

    def attempt_link(self, attempt_id: str) -> dict | None:
        """Who made one persisted attempt and on which exercise ({attempt_id, user_id, cat, phrase}), or None when no
        row has this id. Used to check a report against its reporter; no score, answer or audio is read."""
        query = urllib.parse.urlencode({"select": "attempt_id,user_id,cat,phrase", "attempt_id": f"eq.{attempt_id}",
                                        "limit": 1})
        rows = self._admin(f"/rest/v1/attempts?{query}") or []
        return rows[0] if rows else None

    def flag_for_attempt(self, attempt_id: str) -> dict | None:
        """The report already kept for this attempt (the oldest, if an old duplicate exists), or None."""
        query = urllib.parse.urlencode({"select": "*", "attempt_id": f"eq.{attempt_id}", "order": "id.asc", "limit": 1})
        rows = self._admin(f"/rest/v1/flags?{query}") or []
        return rows[0] if rows else None

    def attempts(self, token: str) -> list[dict]:
        """The student's non-empty scored recordings, newest first: id, cat, phrase, score, unrelated, created_at.
        Row-level security limits them to the token's student. What cannot be read is logged. The history is kept,
        and only what is newer is read (see ATTEMPTS_FULL_EVERY)."""
        with self._lock:
            hit = self._cache.get(token)
        uid = str(hit[1]["id"]) if hit else ""
        now = time.monotonic()
        kept = self._my_attempts.get(uid) if uid else None
        if kept is None or now - kept[0] > ATTEMPTS_FULL_EVERY:
            rows = self._read_attempts(token)
            if uid and rows is not None:
                self._keep_mine(uid, now, rows)
            return [dict(r) for r in rows or []]
        newest = max((int(r["id"]) for r in kept[1] if r.get("id") is not None), default=0)
        new = self._read_attempts(token, after=max(0, newest - ATTEMPTS_OVERLAP))
        if new is None:   # not read now: what is kept is shown
            return [dict(r) for r in kept[1]]
        known = {r.get("id") for r in kept[1]}
        rows = sorted([r for r in new if r.get("id") not in known], key=lambda r: -int(r["id"])) + kept[1]
        self._keep_mine(uid, kept[0], rows[:MAX_ATTEMPTS])
        return [dict(r) for r in rows[:MAX_ATTEMPTS]]

    def _keep_mine(self, uid: str, at: float, rows: list[dict]) -> None:
        with self._lock:
            self._my_attempts[uid] = (at, rows)
            self._my_attempts.move_to_end(uid)
            while len(self._my_attempts) > STUDENTS_KEPT:
                self._my_attempts.popitem(last=False)

    def _read_attempts(self, token: str, after: int | None = None) -> list[dict] | None:
        """One student's attempts, newest first: all of them, or those with an id past `after`. None when the first
        page could not be read."""
        rows: list[dict] = []
        while len(rows) < MAX_ATTEMPTS:
            params = {"select": "id,cat,phrase,score,unrelated,created_at",
                      "order": "id.desc", "limit": PAGE, "offset": len(rows)}
            if after is not None:
                params["id"] = f"gt.{after}"
            query = urllib.parse.urlencode(params)
            try:
                batch = self._get(f"/rest/v1/attempts?{query}", token, self.key)
            except (urllib.error.URLError, TimeoutError, ValueError) as e:
                log.warning("attempts not read: %s", e)
                if not rows:
                    return None
                break
            rows += batch
            if len(batch) < PAGE:
                break
        return rows

    def writings(self, token: str) -> dict[str, list[str]]:
        """The student's written homework, {topic id: its lines}. Row-level security limits it to the token's student.
        Before the table is created there is none; any other failure is raised, so the page keeps its own copy."""
        try:
            rows = self._get("/rest/v1/writings?select=topic,lines", token, self.key)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                log.warning("the table `writings` is missing (see the README): written homework stays on the device")
                raise AuthUnavailable("the table writings is missing") from e
            raise AuthUnavailable(f"supabase answered {e.code}") from e
        except (urllib.error.URLError, TimeoutError, ValueError) as e:
            raise AuthUnavailable(str(e)) from e
        return {r["topic"]: [str(x) for x in r["lines"]] for r in rows if isinstance(r.get("lines"), list)}

    def save_writing(self, token: str, user_id: str, topic: str, lines: list[str]) -> None:
        """Keeps a topic's lines as the student of this token, in place of what they wrote in it before."""
        row = {"user_id": user_id, "topic": topic, "lines": lines, "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        req = urllib.request.Request(
            self.url + "/rest/v1/writings?on_conflict=user_id,topic", data=json.dumps(row).encode(), method="POST",
            headers={"Authorization": f"Bearer {token}", "apikey": self.key, "Content-Type": "application/json",
                     "Prefer": "resolution=merge-duplicates,return=minimal", "User-Agent": "ihki/1.0"})
        try:
            urllib.request.urlopen(req, timeout=TIMEOUT).close()
        except urllib.error.HTTPError as e:
            raise AuthUnavailable(f"supabase answered {e.code}: {_error_detail(e)}") from e
        except (urllib.error.URLError, TimeoutError) as e:
            raise AuthUnavailable(str(e)) from e

    def all_writings(self) -> list[dict] | None:
        """Every student's written homework, for the panel: user_id, topic, lines. Before the table is created it is
        None: nothing a student writes is kept, which the panel says."""
        try:
            return self._admin(f"/rest/v1/writings?select=user_id,topic,lines&limit={PAGE * 10}")
        except AuthUnavailable as e:
            if "answered 404" not in str(e):
                raise
            log.warning("the table `writings` is missing (see the README): the panel shows no written homework")
            return None

    def _get(self, path: str, token: str, key: str):
        req = urllib.request.Request(
            self.url + path, headers={"Authorization": f"Bearer {token}", "apikey": key, "User-Agent": "ihki/1.0",
                                      "Accept-Encoding": "gzip"})
        with urllib.request.urlopen(req, timeout=TIMEOUT) as res:
            return json.loads(_read_body(res) or b"null")

    def _admin(self, path: str, method: str = "GET", body: dict | None = None, prefer: str = "return=representation",
               timeout: int = TIMEOUT):
        """A call with the secret key, for the teacher's panel. Unlike a student's own progress, a failure is raised."""
        if not self.secret:
            raise AuthUnavailable("SUPABASE_SECRET_KEY is not set")
        req = urllib.request.Request(
            self.url + path, method=method, data=json.dumps(body).encode() if body is not None else None,
            headers={"Authorization": f"Bearer {self.secret}", "apikey": self.secret, "Content-Type": "application/json",
                     "Prefer": prefer, "User-Agent": "ihki/1.0"})
        try:
            return _open_json(req, timeout)
        except urllib.error.HTTPError as e:
            detail = _error_detail(e)
            if e.code == 409:
                raise ClassConflict(detail) from e
            raise AuthUnavailable(f"supabase answered {e.code}: {detail}", kind=_failure_kind(e)) from e
        except NETWORK_ERRORS as e:
            raise AuthUnavailable(str(e) or type(e).__name__, kind=_failure_kind(e)) from e

    def backup_rows(self) -> dict[str, list[dict]]:
        """All application-owned table rows. Tables not installed in an older deployment are omitted."""
        result: dict[str, list[dict]] = {}
        for table in BACKUP_TABLES:
            rows = []
            try:
                for offset in range(0, 10_000_000, PAGE):
                    path = f"/rest/v1/{table}?select=*&limit={PAGE}&offset={offset}"
                    for attempt in range(3):
                        try:
                            batch = self._admin(path, timeout=60) or []
                            break
                        except AuthUnavailable as e:
                            if attempt == 2 or not any(x in str(e).lower() for x in ("timed out", "timeout")):
                                raise
                    rows.extend(batch)
                    if len(batch) < PAGE:
                        break
                result[table] = rows
            except AuthUnavailable as e:
                if "answered 404" not in str(e):
                    raise
        return result

    def final_scores(self) -> list[dict]:
        """One compact row per student and exercise: the highest score that drives the panel's final grades."""
        best: dict[tuple[str, str, str], dict] = {}
        # Walk the attempts primary key instead of using OFFSET.  Large offsets make Postgres scan and discard
        # every preceding row on every page and can hit Supabase's statement timeout while a backup is running.
        last_id: int | None = None
        read = 0
        while read < MAX_CLASS_ATTEMPTS:
            limit = min(PAGE, MAX_CLASS_ATTEMPTS - read)
            params = {"select": "id,user_id,cat,phrase,score,created_at", "order": "id.asc", "limit": limit}
            if last_id is not None:
                params["id"] = f"gt.{last_id}"
            query = urllib.parse.urlencode(params)
            path = f"/rest/v1/attempts?{query}"
            for attempt in range(3):
                try:
                    batch = self._admin(path, timeout=60) or []
                    break
                except AuthUnavailable as e:
                    if attempt == 2 or not any(x in str(e).lower() for x in ("timed out", "timeout")):
                        raise
            for row in batch:
                key = (str(row["user_id"]), str(row["cat"]), str(row["phrase"]))
                if key not in best or int(row["score"]) > int(best[key]["score"]):
                    best[key] = {k: v for k, v in row.items() if k != "id"}
            read += len(batch)
            if len(batch) < limit:
                break
            last_id = int(batch[-1]["id"])
        return list(best.values())

    def restore_final_scores(self, rows: list[dict]) -> int:
        """Restore only grades that improve the currently stored best score, without restoring attempt history."""
        current = {(r["user_id"], r["cat"], r["phrase"]): int(r["score"]) for r in self.final_scores()}
        add = [{**r, "unrelated": False} for r in rows
               if int(r.get("score", -1)) > current.get((r.get("user_id"), r.get("cat"), r.get("phrase")), -1)]
        for start in range(0, len(add), 200):
            self._admin("/rest/v1/attempts", "POST", add[start:start + 200], prefer="return=minimal", timeout=60)
        if add:
            self.forget_attempts()
        return len(add)

    def restore_rows(self, tables: dict[str, list[dict]]) -> dict[str, int]:
        """Merge a validated application backup. Existing rows are updated; unrelated current rows remain."""
        restored: dict[str, int] = {}
        text_ids: dict[int, int] = {}
        daily_ids: dict[int, int] = {}
        for table in BACKUP_TABLES:
            rows = [dict(r) for r in tables.get(table, [])]
            if not rows:
                continue
            if table == "classes":
                for row in rows:
                    row["dailies"] = [{**d, "video": daily_ids.get(d.get("video"), d.get("video"))}
                                      for d in (row.get("dailies") or [])]
                    for field in ("homework",):
                        value = row.get(field, "")
                        if isinstance(value, str) and value.startswith("t") and value[1:].isdigit():
                            row[field] = "t" + str(text_ids.get(int(value[1:]), int(value[1:])))
                    row["homeworks"] = [{**h, "topic": "t" + str(text_ids.get(int(h["topic"][1:]), int(h["topic"][1:])))
                                          if isinstance(h.get("topic"), str) and h["topic"].startswith("t") and h["topic"][1:].isdigit()
                                          else h.get("topic")} for h in (row.get("homeworks") or [])]
            if table == "writings":
                field = "topic"
                for row in rows:
                    value = row.get(field, "")
                    if isinstance(value, str) and value.startswith("t") and value[1:].isdigit():
                        row[field] = "t" + str(text_ids.get(int(value[1:]), int(value[1:])))
            published = None
            if table == "course_versions":
                published = next((r["number"] for r in rows if r.get("status") == "published"), None)
                for row in rows:
                    row["status"] = "history"   # one published version at a time: it is published again below
            if table in BACKUP_NATURAL_KEYS:
                key = BACKUP_NATURAL_KEYS[table]
                for start in range(0, len(rows), 200):
                    self._admin(f"/rest/v1/{table}?on_conflict={key}", "POST", rows[start:start + 200],
                                prefer="resolution=merge-duplicates,return=minimal")
                if published is not None:
                    self.publish_course_version(published, "restore")
                restored[table] = len(rows)
                continue
            for original in rows:
                row = dict(original)
                old_id = row.get("id")
                if old_id is not None:
                    patch = dict(row)
                    patch.pop("id", None)
                    existing = self._admin(f"/rest/v1/{table}?id=eq.{urllib.parse.quote(str(old_id))}", "PATCH", patch)
                    if existing:
                        new_id = old_id
                    else:
                        row.pop("id", None)  # identity columns reject explicitly supplied values
                        made = self._admin(f"/rest/v1/{table}", "POST", row)
                        new_id = made[0].get("id") if made else None
                    if table == "texts" and new_id is not None:
                        text_ids[int(old_id)] = int(new_id)
                    if table == "dailies" and new_id is not None:
                        daily_ids[int(old_id)] = int(new_id)
                else:
                    self._admin(f"/rest/v1/{table}", "POST", row, prefer="return=minimal")
            restored[table] = len(rows)
        self._classes = self._videos = self._texts = self._stations = self._ranked = None
        self._level_videos.clear()
        self._access.clear()
        return restored

    def classes(self, fresh: bool = False) -> list[dict]:
        """Every class, newest first: id, name, emails (lower-case), nicknames ({email: nickname}), lessons (lesson ids;
        empty in a class saved before classes had lessons), homeworks ([{"topic": a topic id, "due": its ISO date or
        None}], one for each topic the class has as homework), homework and due (the first of them, as a class had
        before it could have several; a class saved then has only these), dailies ([{"video": the id of a daily
        video, "date": the ISO date the class watches it}]), created_at.
        Kept for CLASSES_TTL, as each sign-in
        check asks. Without the secret key, or before the table is created, there are none."""
        now = time.monotonic()
        with self._lock:
            hit = self._classes
        if hit and hit[0] > now and not fresh:
            return hit[1]
        rows: list[dict] = []
        if self.secret:
            try:
                # every column: a table made before the nicknames still lets its students in
                rows = self._admin("/rest/v1/classes?select=*&order=created_at.desc")
                for r in rows:
                    r["nicknames"], r["lessons"] = r.get("nicknames") or {}, r.get("lessons") or []
                    r["homework"], r["due"] = r.get("homework") or "", r.get("due") or None
                    r["homeworks"], r["dailies"] = r.get("homeworks") or [], r.get("dailies") or []
                    r["teachers"] = [str(e).lower() for e in (r.get("teachers") or [])]
                    r["meetings"] = r.get("meetings") or []
                    r["features"] = r.get("features") or []
            except AuthUnavailable as e:
                if "answered 404" not in str(e):
                    raise
                log.warning("the table `classes` is missing (see the README): every account is let in")
        with self._lock:
            self._classes = (now + CLASSES_TTL, rows)
        return rows

    def database_health(self) -> bool:
        """Perform one bounded, read-only PostgREST probe without returning table data."""
        if not self.secret:
            return False
        try:
            self._admin("/rest/v1/classes?select=id&limit=1")
        except AuthUnavailable as exc:
            if "answered 404" not in str(exc):
                raise
        return True

    def save_class(self, id: int | None, name: str, emails: list[str], nicknames: dict[str, str],
                   lessons: list[str], homeworks: list[dict] = (), dailies: list[dict] | None = None,
                   subject: str = "", teachers: list[str] | None = None,
                   library_sections: list[str] | None = None, meetings: list[dict] | None = None,
                   edition: str | None = None, features: list[str] | None = None) -> None:
        """Adds a class (id None) or replaces one's name, emails, nicknames, lessons and homeworks ([{"topic", "due"}]),
        the library sections it opens to its students (None leaves them as they are; see access.class_sections),
        its daily videos' days ([{"video", "date"}]; None leaves them as they are, so a table made before them
        still takes a class that has none) and its weekly meetings ([{"day": 0-6, Sunday first, "time": "HH:MM"}];
        None leaves them as they are). A name already taken raises ClassConflict."""
        first = homeworks[0] if homeworks else {"topic": "", "due": None}   # the columns of a class with one homework
        body = {"name": name, "emails": emails, "nicknames": nicknames, "lessons": lessons,
                "homework": first["topic"], "due": first["due"], "homeworks": list(homeworks)}
        if dailies is not None:
            body["dailies"] = list(dailies)
        if teachers is not None:
            body["teachers"] = list(teachers)
        if library_sections is not None:
            body["library_sections"] = list(library_sections)
        if meetings is not None:
            body["meetings"] = list(meetings)
        if edition is not None:   # the course edition the class studies ("" for none)
            body["edition"] = edition or None
        if features is not None:   # what the class turns on for its students (access.CLASS_FEATURES)
            body["features"] = list(features)
        if id is None:
            body["subject"] = subject

        def write(body: dict):
            if id is None:
                return self._admin("/rest/v1/classes", "POST", body)
            if not self._admin(f"/rest/v1/classes?id=eq.{int(id)}", "PATCH", body):
                raise KeyError(id)
        for _ in range(3):
            try:
                write(body)
                break
            except AuthUnavailable as e:
                # a table made before a class kept its edition or its features: the class is saved without the
                # column (the lessons say the edition), and the panel shows the SQL that adds it
                column = next((c for c in ("edition", "features") if c in body and c in str(e)), None)
                if column is None:
                    raise
                log.warning("the table `classes` has no %s column: %s", column, e)
                setattr(self, f"classes_{column}_missing", True)
                body = {k: v for k, v in body.items() if k != column}
        self._classes = None

    def delete_class(self, id: int) -> None:
        self._admin(f"/rest/v1/classes?id=eq.{int(id)}", "DELETE")
        self._classes = None

    def videos(self, fresh: bool = False) -> list[dict]:
        """Every lesson video, each lesson's in the order the teacher gave them: id, lesson (a lesson id), title, url
        (the Vimeo or YouTube link), pos (how many of the lesson's own topics stand before it; None in a table made before videos
        had places: after them all) and ord (its turn among the videos of one place).
        Kept for CLASSES_TTL, as the path asks. Without the secret key, or before the table is created, there are none."""
        now = time.monotonic()
        with self._lock:
            hit = self._videos
        if hit and hit[0] > now and not fresh:
            return hit[1]
        rows: list[dict] = []
        if self.secret:
            try:
                # every column: a table made before the places still shows its videos
                rows = self._admin("/rest/v1/videos?select=*&order=id.asc")
                for r in rows:
                    r["pos"], r["ord"] = r.get("pos"), r.get("ord") or 0
            except AuthUnavailable as e:
                if "answered 404" not in str(e):
                    raise
                log.warning("the table `videos` is missing (see the README): the lessons have no videos")
        with self._lock:
            self._videos = (now + CLASSES_TTL, rows)
        return rows

    def add_video(self, lesson: str, title: str, url: str, pos: int, ord: int) -> None:
        self._admin("/rest/v1/videos", "POST", {"lesson": lesson, "title": title, "url": url, "pos": pos, "ord": ord})
        self._videos = None

    def update_video(self, id: int, row: dict) -> None:
        """Replace the editable fields of one lesson video."""
        body = {key: row[key] for key in ("lesson", "title", "url", "pos", "ord") if key in row}
        if not self._admin(f"/rest/v1/videos?id=eq.{int(id)}", "PATCH", body):
            raise KeyError(id)
        self._videos = None

    def place(self, places: list[tuple[str, int, int, int]]) -> None:
        """Moves videos, texts and stations: (table, id, pos, ord) of each; the table is "videos", "texts" or "stations"."""
        try:
            for table, id, pos, ord in places:
                assert table in ("videos", "texts", "stations")
                self._admin(f"/rest/v1/{table}?id=eq.{int(id)}", "PATCH", {"pos": pos, "ord": ord})
        finally:
            self._videos = self._texts = self._stations = None

    def texts(self, fresh: bool = False) -> list[dict]:
        """Every text the teacher added: id, lesson (a lesson id), title, voices (a dialogue's two voices by name,
        the odd lines' and the even lines'; empty for a story), lines ([Hebrew, Arabic in Hebrew letters] each), video
        (the link of the video it is the transcript of, when it has one), and pos and ord as a video has them (see
        `videos`).
        Kept for CLASSES_TTL, as each score asks. Without the secret key, or before the table is created, there are none."""
        now = time.monotonic()
        with self._lock:
            hit = self._texts
        if hit and hit[0] > now and not fresh:
            return hit[1]
        rows: list[dict] = []
        if self.secret:
            try:
                rows = self._admin("/rest/v1/texts?select=*&order=id.asc")
                for r in rows:
                    r["voices"], r["ord"] = r.get("voices") or [], r.get("ord") or 0
            except AuthUnavailable as e:
                if "answered 404" not in str(e):
                    raise
                log.warning("the table `texts` is missing (see the README): the lessons have no texts")
        with self._lock:
            self._texts = (now + CLASSES_TTL, rows)
        return rows

    def add_text(self, lesson: str, title: str, voices: list[str], lines: list[list[str]], pos: int, ord: int,
                 video: str = "") -> None:
        """`video`: the link of the video the text is the transcript of. It is sent only when there is one, so a
        table made before texts had videos still takes a plain text."""
        self._admin("/rest/v1/texts", "POST", {"lesson": lesson, "title": title, "voices": voices, "lines": lines,
                                               "pos": pos, "ord": ord, **({"video": video} if video else {})})
        self._texts = None

    def update_text(self, id: int, row: dict) -> None:
        """Replace the editable fields of one teacher-authored text."""
        body = {key: row[key] for key in ("lesson", "title", "voices", "lines", "pos", "ord", "video") if key in row}   # nothing else of a plan's item
        if not self._admin(f"/rest/v1/texts?id=eq.{int(id)}", "PATCH", body):
            raise KeyError(id)
        self._texts = None

    def delete_text(self, id: int) -> None:
        self._admin(f"/rest/v1/texts?id=eq.{int(id)}", "DELETE")
        self._texts = None

    def stations(self, fresh: bool = False) -> list[dict]:
        """Every station that is neither a video nor practice (see stations.py): id, lesson, kind (share, action or
        record), title, body, and pos and ord as a video has them. Kept for CLASSES_TTL. Without the secret key, or
        before the table is created, there are none."""
        now = time.monotonic()
        with self._lock:
            hit = self._stations
        if hit and hit[0] > now and not fresh:
            return hit[1]
        rows: list[dict] = []
        if self.secret:
            try:
                rows = self._admin("/rest/v1/stations?select=*&order=id.asc") or []
                for r in rows:
                    r["ord"] = r.get("ord") or 0
            except AuthUnavailable as e:
                if "answered 404" not in str(e):
                    raise
        with self._lock:
            self._stations = (now + CLASSES_TTL, rows)
        return rows

    def add_station(self, lesson: str, kind: str, title: str, body: str, pos: int, ord: int) -> None:
        self._admin("/rest/v1/stations", "POST", {"lesson": lesson, "kind": kind, "title": title, "body": body,
                                                   "pos": pos, "ord": ord})
        self._stations = None

    def update_station(self, id: int, row: dict) -> None:
        body = {key: row[key] for key in ("lesson", "kind", "title", "body", "pos", "ord") if key in row}
        if not self._admin(f"/rest/v1/stations?id=eq.{int(id)}", "PATCH", body):
            raise KeyError(id)
        self._stations = None

    def delete_station(self, id: int) -> None:
        self._admin(f"/rest/v1/stations?id=eq.{int(id)}", "DELETE")
        self._stations = None

    def station_responses(self, user_id: str = "", kind: str = "") -> list[dict]:
        """What students did at the stations, newest first: one student's (`user_id`), or of one kind; [] before
        the table is created."""
        query = {"select": "*", "order": "id.desc", "limit": "2000"}
        if user_id:
            query["user_id"] = f"eq.{user_id}"
        if kind:
            query["kind"] = f"eq.{kind}"
        try:
            return self._admin("/rest/v1/station_responses?" + urllib.parse.urlencode(query)) or []
        except AuthUnavailable as e:
            if "answered 404" in str(e):
                return []
            raise

    def station_response(self, id: int) -> dict | None:
        rows = self._admin(f"/rest/v1/station_responses?id=eq.{int(id)}&select=*") or []
        return rows[0] if rows else None

    def add_station_response(self, row: dict) -> dict | None:
        """Keeps what a student did at a station; None when they already did (the table's unique key)."""
        try:
            rows = self._admin("/rest/v1/station_responses", "POST", row)
        except ClassConflict:
            return None
        return rows[0] if rows else None

    def mark_station_response(self, id: int, fields: dict) -> None:
        self._admin(f"/rest/v1/station_responses?id=eq.{int(id)}", "PATCH", fields, prefer="return=minimal")

    def put_station_audio(self, name: str, data: bytes, mime: str) -> bool:
        return self._put_audio("stations", name, data, mime)

    def get_station_audio(self, name: str) -> tuple[bytes, str]:
        return self._get_audio("stations", name)

    def delete_video(self, id: int) -> None:
        self._admin(f"/rest/v1/videos?id=eq.{int(id)}", "DELETE")
        self._videos = None

    def level_videos(self, table: str, fresh: bool = False, *, include_deleted: bool = False) -> list[dict]:
        """A level's videos that stand outside the path, in the order the teacher gave them (`ord`, see
        `order_level_videos`) and then, those never moved, in the order they were added: id, level (a level id), title,
        url (the Vimeo or YouTube link). `table` is "dailies" (the daily videos) or "library" (the video library,
        which is one for every level: its `level` is empty). Kept for CLASSES_TTL. Without the secret key, or before the table is created, there are none."""
        assert table in ("dailies", "library")
        now = time.monotonic()
        with self._lock:
            hit = self._level_videos.get(table)
        if hit and hit[0] > now and not fresh:
            return hit[1] if include_deleted else [r for r in hit[1] if not r.get("deleted_at")]
        rows: list[dict] = []
        if self.secret:
            try:
                rows = self._admin(f"/rest/v1/{table}?select=*&order=id.asc")
                rows.sort(key=lambda r: (r.get("ord") is None, r.get("ord") or 0, r["id"]))
            except AuthUnavailable as e:
                if "answered 404" not in str(e):
                    raise
                log.warning("the table `%s` is missing (see the README): it has no videos", table)
        with self._lock:
            self._level_videos[table] = (now + CLASSES_TTL, rows)
        return rows if include_deleted else [r for r in rows if not r.get("deleted_at")]

    def library_sections(self, fresh: bool = False) -> list[dict] | None:
        """The digital library's sections ([{"id", "parent_id", "name", "ord", "level", "holds_videos"}]), or None until
        the library_sections table is created (the seed in app/library.py then stands). Kept for CLASSES_TTL, and dropped
        at once by every write here."""
        now = time.monotonic()
        with self._lock:
            hit = self._library_sections
        if not fresh and hit and hit[0] > now:
            return hit[1]
        if not self.secret:
            return None
        try:
            value = self._admin("/rest/v1/library_sections?select=*&order=ord.asc") or []
        except AuthUnavailable as e:
            if "answered 404" not in str(e):
                raise
            value = None
        with self._lock:
            self._library_sections = (now + CLASSES_TTL, value)
        return value

    def seed_library_sections(self, rows: list[dict]) -> None:
        """Writes the built-in sections the table lacks (ids already there are kept as they are)."""
        try:
            self._admin("/rest/v1/library_sections?on_conflict=id", "POST",
                        [{k: r[k] for k in ("id", "parent_id", "name", "ord", "level")} for r in rows],
                        prefer="resolution=ignore-duplicates,return=minimal")
        finally:
            self._library_sections = None

    def add_library_section(self, row: dict) -> None:
        """One new sub-section; ClassConflict when its id or its name among its siblings is taken."""
        try:
            self._admin("/rest/v1/library_sections", "POST", row, prefer="return=minimal")
        finally:
            self._library_sections = None

    def update_library_section(self, section_id: str, fields: dict) -> None:
        """Changes a section's row: name, parent_id, ord, holds_videos or deleted (its id never changes). A name taken
        among the new siblings raises ClassConflict."""
        try:
            if not self._admin("/rest/v1/library_sections?" + urllib.parse.urlencode({"id": "eq." + section_id}), "PATCH",
                               fields, prefer="return=representation"):
                raise KeyError(section_id)
        finally:
            self._library_sections = None

    def add_level_video(self, table: str, level: str, title: str, url: str) -> None:
        assert table in ("dailies", "library")
        self._admin(f"/rest/v1/{table}", "POST", {"level": level, "title": title, "url": url})
        self._level_videos.pop(table, None)

    def delete_level_video(self, table: str, id: int) -> None:
        assert table in ("dailies", "library")
        self._admin(f"/rest/v1/{table}?id=eq.{int(id)}", "DELETE")
        self._level_videos.pop(table, None)

    def mark_level_video_deleted(self, table: str, id: int, deleted_at: str | None, by: str | None) -> None:
        """A library video deleted softly (deleted_at, deleted_by: its row stays, hidden from every listing, so it can
        be restored), or restored (None). KeyError when there is no such row."""
        assert table == "library"
        try:
            if not self._admin(f"/rest/v1/{table}?id=eq.{int(id)}", "PATCH",
                               {"deleted_at": deleted_at, "deleted_by": by}, prefer="return=representation"):
                raise KeyError(id)
        finally:
            self._level_videos.pop(table, None)

    def rename_level_video(self, table: str, id: int, title: str) -> None:
        assert table in ("dailies", "library")
        try:
            self._admin(f"/rest/v1/{table}?id=eq.{int(id)}", "PATCH", {"title": title})
        finally:
            self._level_videos.pop(table, None)

    def update_level_video(self, table: str, id: int, *, level: str, title: str, url: str) -> None:
        """Replace the editable fields of a daily or library video."""
        assert table in ("dailies", "library")
        try:
            if not self._admin(f"/rest/v1/{table}?id=eq.{int(id)}", "PATCH",
                               {"level": level, "title": title, "url": url}):
                raise KeyError(id)
        finally:
            self._level_videos.pop(table, None)

    def order_level_videos(self, table: str, ids: list[int]) -> None:
        """Puts the table's videos in this order: each one's `ord` is its turn."""
        assert table in ("dailies", "library")
        try:
            for k, id in enumerate(ids):
                self._admin(f"/rest/v1/{table}?id=eq.{int(id)}", "PATCH", {"ord": k})
        finally:
            self._level_videos.pop(table, None)

    def ranked(self, fresh: bool = False) -> frozenset[str] | None:
        """The lower-case emails the teacher gave the tutor's rank (the table `tutors`). Kept for CLASSES_TTL, as each
        sign-in check asks. None before the table is created; without the secret key there are none."""
        now = time.monotonic()
        with self._lock:
            hit = self._ranked
        if hit and hit[0] > now and not fresh:
            return hit[1]
        emails: frozenset[str] | None = frozenset()
        if self.secret:
            try:
                emails = frozenset(r["email"].lower() for r in self._admin("/rest/v1/tutors?select=email"))
            except AuthUnavailable as e:
                if "answered 404" not in str(e):
                    raise
                log.warning("the table `tutors` is missing (see the README): no student has the tutor's rank")
                emails = None
        with self._lock:
            self._ranked = (now + CLASSES_TTL, emails)
        return emails

    def set_tutor(self, email: str, on: bool, by: str) -> None:
        """Gives the account of this email the tutor's rank, or takes it back. `by` is the teacher who gave it."""
        email = email.lower()
        try:
            if on:
                self._admin("/rest/v1/tutors", "POST", {"email": email, "granted_by": by})
            else:
                self._admin(f"/rest/v1/tutors?email=eq.{urllib.parse.quote(email)}", "DELETE")
        except ClassConflict:   # has it already
            pass
        finally:
            self._ranked = None

    def current_lessons(self, email: str) -> dict[int, str]:
        """The current lesson this account chose in each of its classes: {class id: lesson id}. Empty without the
        secret key or before the table is created (the page then keeps the choice on the device); other failures raise."""
        if not self.secret:
            return {}
        q = urllib.parse.urlencode({"select": "class_id,current_lesson", "email": f"eq.{email.strip().lower()}"})
        try:
            rows = self._admin(f"/rest/v1/learner_class_state?{q}") or []
        except AuthUnavailable as e:
            if "answered 404" not in str(e):
                raise
            log.warning("the table `learner_class_state` is missing (see the README): current lessons stay on the device")
            return {}
        return {int(r["class_id"]): str(r["current_lesson"]) for r in rows if r.get("current_lesson")}

    def set_current_lesson(self, email: str, class_id: int, lesson: str) -> None:
        """Keeps this account's current lesson in one class, replacing the one it had there. Only the account's own row:
        the caller passes the session's email. A missing table raises with the command that creates it."""
        row = {"email": email.strip().lower(), "class_id": int(class_id), "current_lesson": str(lesson).strip(),
               "updated_at": datetime.now(timezone.utc).isoformat()}
        try:
            self._admin("/rest/v1/learner_class_state?on_conflict=email,class_id", "POST", row,
                        prefer="resolution=merge-duplicates,return=minimal")
        except AuthUnavailable as e:
            if "answered 404" in str(e):
                raise AuthUnavailable("the table learner_class_state is missing; run in Supabase's SQL editor: "
                                      f"{CREATE_LEARNER_CLASS_STATE}") from e
            raise

    def watched_videos(self, email: str) -> dict[str, list[int]] | None:
        """The videos this account opened, on any device: {"library": [ids], "daily": [ids]}. None before the table
        `video_watched` is made (the page then keeps the marks on the device); other failures raise."""
        if not self.secret:
            return None
        q = urllib.parse.urlencode({"select": "kind,video_id", "email": f"eq.{email.strip().lower()}", "limit": 5000})
        try:
            rows = self._admin(f"/rest/v1/video_watched?{q}") or []
        except AuthUnavailable as e:
            if "answered 404" not in str(e):
                raise
            log.warning("the table `video_watched` is missing: watched marks stay on each device")
            return None
        out: dict[str, list[int]] = {"library": [], "daily": []}
        for r in rows:
            if r.get("kind") in out:
                out[r["kind"]].append(int(r["video_id"]))
        return out

    def mark_watched(self, email: str, marks: list[tuple[str, int]]) -> bool:
        """Keeps that this account opened these videos ([(kind, id)]); False before the table is made."""
        if not self.secret or not marks:
            return False
        rows = [{"email": email.strip().lower(), "kind": k, "video_id": int(i)} for k, i in marks]
        try:
            self._admin("/rest/v1/video_watched?on_conflict=email,kind,video_id", "POST", rows,
                        prefer="resolution=ignore-duplicates,return=minimal")
        except AuthUnavailable as e:
            if "answered 404" in str(e):
                return False
            raise
        return True

    def _put_object(self, bucket: str, name: str, data: bytes, mime: str) -> bool:
        """Stores a recording in a private storage bucket; False (logged) when it cannot be stored."""
        if not self.secret:
            return False
        req = urllib.request.Request(
            f"{self.url}/storage/v1/object/{bucket}/{urllib.parse.quote(name)}", data=data, method="POST",
            headers={"Authorization": f"Bearer {self.secret}", "apikey": self.secret, "Content-Type": mime,
                     "User-Agent": "ihki/1.0"})
        try:
            urllib.request.urlopen(req, timeout=TIMEOUT).close()
            return True
        except (urllib.error.URLError, TimeoutError) as e:  # HTTPError is a URLError
            log.warning("a recording not stored (is there a storage bucket `%s`? see the README): %s", bucket, e)
            return False

    def _delete_objects(self, bucket: str, names: list[str]) -> bool:
        """Removes recordings of a private storage bucket; False (logged) when some could not be removed."""
        ok = True
        for k in range(0, len(names), 1000):   # the storage API takes up to 1000 names a call
            req = urllib.request.Request(
                f"{self.url}/storage/v1/object/{bucket}", method="DELETE",
                data=json.dumps({"prefixes": names[k:k + 1000]}).encode(),
                headers={"Authorization": f"Bearer {self.secret}", "apikey": self.secret,
                         "Content-Type": "application/json", "User-Agent": "ihki/1.0"})
            try:
                urllib.request.urlopen(req, timeout=TIMEOUT).close()
            except (urllib.error.URLError, TimeoutError) as e:
                log.warning("recordings of the storage bucket `%s` not removed: %s", bucket, e)
                ok = False
        return ok

    def _get_object(self, bucket: str, name: str) -> tuple[bytes, str]:
        """A recording of a private storage bucket and its media type."""
        req = urllib.request.Request(
            f"{self.url}/storage/v1/object/authenticated/{bucket}/{urllib.parse.quote(name)}",
            headers={"Authorization": f"Bearer {self.secret}", "apikey": self.secret, "User-Agent": "ihki/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as res:
                data = res.read()
                media_type = res.headers.get_content_type()
        except urllib.error.HTTPError as e:
            detail = _error_detail(e)
            suffix = f": {detail}" if detail else ""
            raise AuthUnavailable(f"{bucket} audio unavailable: Supabase answered {e.code}{suffix}") from e
        except (urllib.error.URLError, TimeoutError) as e:
            raise AuthUnavailable(f"{bucket} audio unavailable: {e}") from e
        if media_type == "application/octet-stream":
            media_type = mimetypes.guess_type(name)[0] or media_type
        return data, media_type

    def _put_audio(self, bucket: str, name: str, data: bytes, mime: str) -> bool:
        """Keep audio in HF when configured; Supabase is the legacy/default store only."""
        if self.audio_store:
            try:
                self.audio_store.put(bucket, name, data)
                return True
            except Exception as e:
                log.warning("%s audio not stored in Hugging Face bucket: %s", bucket, e)
                return False
        return self._put_object(bucket, name, data, mime)

    def _get_audio(self, bucket: str, name: str, created_at: str = "") -> tuple[bytes, str]:
        """Read new HF audio first, then fall back to legacy Supabase recordings."""
        sources = ("hf", "supabase") if self.audio_store else ("supabase",)
        errors = []
        for source in sources:
            if source == "hf":
                if not self.audio_store:
                    continue
                try:
                    return self.audio_store.get(bucket, name), mimetypes.guess_type(name)[0] or "application/octet-stream"
                except Exception as e:
                    errors.append(f"Hugging Face: {e}")
            else:
                try:
                    return self._get_object(bucket, name)
                except AuthUnavailable as e:
                    errors.append(f"Supabase: {e}")
        raise AuthUnavailable(f"{bucket} audio unavailable ({'; '.join(errors)})")

    def migrate_legacy_audio(self) -> None:
        """Moves the recordings still in Supabase Storage to the Hugging Face bucket, in the background."""
        if not self.audio_store or not self.secret:
            return
        threading.Thread(target=self._migrate_legacy_audio, name="ihki-audio-migration", daemon=True).start()

    def _list_objects(self, bucket: str, prefix: str = "") -> list[str]:
        """Every object name in a Supabase Storage bucket (folders walked)."""
        names = []
        for offset in range(0, 10_000_000, 1000):
            items = self._admin(f"/storage/v1/object/list/{bucket}", "POST",
                                {"prefix": prefix, "limit": 1000, "offset": offset}) or []
            for item in items:
                path = f"{prefix}{item['name']}"
                names += self._list_objects(bucket, path + "/") if item.get("id") is None else [path]
            if len(items) < 1000:
                return names
        return names

    def _migrate_legacy_audio(self) -> None:
        """Copy each Supabase recording to HF, then remove only the copied ones; runs each startup until Supabase is empty."""
        for bucket in ("flags", "lab"):
            try:
                names = self._list_objects(bucket)
            except Exception as e:
                log.warning("%s recordings in Supabase not listed; none moved: %s", bucket, e)
                continue
            copied = []
            for name in names:
                try:
                    data, _mime = self._get_object(bucket, name)
                    self.audio_store.put(bucket, name, data)
                    copied.append(name)
                except Exception as e:
                    log.warning("%s audio %s not moved to Hugging Face; Supabase copy kept: %s", bucket, name, e)
            if copied and self._delete_objects(bucket, copied):
                log.info("moved %d %s recordings from Supabase to Hugging Face", len(copied), bucket)

    def ensure_backup_bucket(self) -> None:
        """Create the private application-backup bucket on first use."""
        try:
            self._admin("/storage/v1/bucket/backups")
        except AuthUnavailable as e:
            detail = str(e).lower()
            if not any(mark in detail for mark in ("answered 404", '"statuscode":"404"', "nosuchbucket", "bucket not found")):
                raise
            self._admin("/storage/v1/bucket", "POST", {"id": "backups", "name": "backups", "public": False},
                        prefer="return=minimal")

    def save_backup(self, name: str, data: bytes) -> None:
        self.ensure_backup_bucket()
        req = urllib.request.Request(
            f"{self.url}/storage/v1/object/backups/{urllib.parse.quote(name)}", data=data, method="POST",
            headers={"Authorization": f"Bearer {self.secret}", "apikey": self.secret,
                     "Content-Type": "application/zip", "User-Agent": "ihki/1.0"})
        try:
            urllib.request.urlopen(req, timeout=max(TIMEOUT, 60)).close()
        except urllib.error.HTTPError as e:
            raise AuthUnavailable(f"supabase storage answered {e.code}: {_error_detail(e)}") from e
        except (urllib.error.URLError, TimeoutError) as e:
            raise AuthUnavailable(str(e)) from e

    def list_backups(self) -> list[dict]:
        self.ensure_backup_bucket()
        rows = self._admin("/storage/v1/object/list/backups", "POST",
                           {"prefix": "", "limit": 100, "offset": 0, "sortBy": {"column": "name", "order": "desc"}})
        return [r for r in (rows or []) if str(r.get("name", "")).endswith(".zip")]

    def delete_backups(self, names: list[str]) -> bool:
        return self._delete_objects("backups", names)

    def add_flag(self, row: dict, audio: bytes, mime: str, name: str) -> bool:
        """Keeps a flagged score and its recording in HF, or Supabase when HF is not configured.
        Raises FlagExists when the unique index on flags.attempt_id already holds a report for this attempt (a retry
        that raced the first submission); the recording just uploaded is then removed again."""
        kept = self._put_audio("flags", name, audio, mime)
        try:
            self._admin("/rest/v1/flags", "POST", {**row, "audio": name if kept else None})
        except ClassConflict as e:   # _admin's name for any 409
            if kept:
                self._delete_audio("flags", name)
            raise FlagExists(str(e)) from e
        return kept

    def _delete_audio(self, bucket: str, name: str) -> None:
        """Best effort: an orphaned recording is logged, never raised."""
        try:
            if self.audio_store:
                self.audio_store.delete(bucket, [name])
            else:
                self._delete_objects(bucket, [name])
        except Exception as e:
            log.warning("%s audio not removed: %s", bucket, type(e).__name__)

    def list_flags(self, status: str = "pending") -> list[dict]:
        """Flagged scores for the teacher's review, newest first."""
        query = urllib.parse.urlencode({"select": "*", "status": f"eq.{status}", "order": "created_at.desc"})
        return self._admin(f"/rest/v1/flags?{query}")

    def add_feedback(self, row: dict) -> None:
        """Keeps one user's feedback note (see feedback.py)."""
        self._admin("/rest/v1/feedback", "POST", row, prefer="return=minimal")

    def put_feedback_image(self, name: str, data: bytes, mime: str) -> bool:
        """Keeps a note's screenshot where the recordings are (the Hugging Face bucket, else Supabase Storage)."""
        return self._put_audio("feedback", name, data, mime)

    def feedback_image(self, name: str) -> tuple[bytes, str]:
        """A note's screenshot and its media type."""
        return self._get_audio("feedback", name)

    def retag_tutor_feedback(self) -> bool:
        """The notes on יאללה נדבר kept as "idea" before the table had a tutor kind, given their own kind. False when
        the table still refuses it (feedback.MIGRATE_FEEDBACK_TUTOR not run yet)."""
        try:
            self._admin("/rest/v1/feedback?kind=eq.idea&screen=eq.tutor", "PATCH", {"kind": "tutor"}, prefer="return=minimal")
            return True
        except AuthUnavailable as e:
            if any(m in str(e).lower() for m in ("check constraint", "23514", "feedback_kind_check")):
                return False
            raise

    def list_feedback(self, status: str | None = None, limit: int = 200) -> list[dict]:
        """The feedback notes, newest first; one status, or all of them."""
        query = {"select": "*", "order": "created_at.desc", "limit": int(limit)}
        if status:
            query["status"] = f"eq.{status}"
        return self._admin(f"/rest/v1/feedback?{urllib.parse.urlencode(query)}") or []

    def feedback_row(self, feedback_id: int) -> dict | None:
        """One feedback note, or None."""
        rows = self._admin(f"/rest/v1/feedback?select=*&id=eq.{int(feedback_id)}") or []
        return rows[0] if rows else None

    def my_feedback(self, email: str, limit: int = 100) -> list[dict]:
        """One account's feedback notes, newest first."""
        query = {"select": "*", "email": f"eq.{email.lower()}", "order": "created_at.desc", "limit": int(limit)}
        return self._admin(f"/rest/v1/feedback?{urllib.parse.urlencode(query)}") or []

    def review_feedback(self, feedback_id: int, values: dict) -> None:
        """Marks a note read or done, and by whom; or keeps its conversation (`replies`)."""
        self._admin(f"/rest/v1/feedback?id=eq.{int(feedback_id)}", "PATCH", values, prefer="return=minimal")

    def scoped_flags(self, emails: set[str], since: datetime, until: datetime,
                     limit: int = MAX_DIFFICULTY_ATTEMPTS) -> tuple[list[dict], bool]:
        """Bounded report metadata for authorized roster emails.

        Audio, score traces, notes, reviewer identities, and learner answers are deliberately
        not requested.  ``flags`` has no attempt foreign key, so callers must not infer one.
        """
        scoped = sorted({str(email).strip().lower() for email in emails if str(email).strip()})
        if not scoped:
            return [], False
        limit = max(1, min(int(limit), MAX_DIFFICULTY_ATTEMPTS))
        wanted, rows = limit + 1, []
        while len(rows) < wanted:
            page = min(PAGE, wanted - len(rows))
            query = urllib.parse.urlencode([
                ("select", "id,attempt_id,email,cat,phrase,status,category,reviewed_at,created_at"),
                ("email", f"in.({','.join(scoped)})"),
                ("created_at", f"gte.{since.astimezone(timezone.utc).isoformat()}"),
                ("created_at", f"lt.{until.astimezone(timezone.utc).isoformat()}"),
                ("order", "created_at.asc,id.asc"), ("limit", page), ("offset", len(rows)),
            ])
            batch = self._admin(f"/rest/v1/flags?{query}") or []
            rows += batch
            if len(batch) < page:
                break
        return rows[:limit], len(rows) > limit

    def scoped_push_subscriptions(self, emails: set[str]) -> list[dict]:
        """Return only the fields needed to validate/count Push subscriptions in scope."""
        scoped = sorted({str(email).strip().lower() for email in emails if str(email).strip()})
        if not scoped:
            return []
        query = urllib.parse.urlencode({
            "select": "email,endpoint,p256dh,auth",
            "email": f"in.({','.join(scoped)})",
            "order": "email.asc,endpoint.asc",
        })
        return self._admin(f"/rest/v1/push_subs?{query}") or []

    def review_flag(self, flag_id: int, values: dict) -> None:
        """Records a teacher's decision about one flagged score."""
        self._admin(f"/rest/v1/flags?id=eq.{int(flag_id)}", "PATCH", values)

    def flag(self, flag_id: int) -> dict | None:
        """One flag's row, or None."""
        rows = self._admin(f"/rest/v1/flags?{urllib.parse.urlencode({'select': '*', 'id': f'eq.{int(flag_id)}', 'limit': 1})}")
        return rows[0] if rows else None

    def flag_audio(self, flag_id: int) -> tuple[bytes, str] | None:
        """Returns one private flag recording and its media type, or None when it was not stored."""
        query = urllib.parse.urlencode({"select": "audio,created_at", "id": f"eq.{int(flag_id)}", "limit": 1})
        rows = self._admin(f"/rest/v1/flags?{query}")
        name = rows[0].get("audio") if rows else None
        return self._get_audio("flags", name, rows[0].get("created_at", "")) if name else None

    def add_lab_sample(self, row: dict, audio: bytes, mime: str, name: str, attempts: int = 1) -> bool:
        """Keeps a lab recording (see lab.py): the recording in the storage bucket `lab`, the row in the table
        `lab_samples`. As with a flag, a recording that cannot be stored leaves the row without it (False).
        `attempts` retries the upload (a bulk import outlives the storage's transient 5xx errors)."""
        kept = False
        for attempt in range(max(1, attempts)):
            if attempt:
                time.sleep(2 * attempt)
            kept = self._put_audio("lab", name, audio, mime)
            if kept:
                break
        self._admin("/rest/v1/lab_samples", "POST", {**row, "audio": name if kept else None}, prefer="return=minimal")
        return kept

    def lab_samples(self, full: bool = False, *, ids=None, speaker: str | None = None) -> list[dict]:
        """The lab's recordings, oldest first: what labels each one (and, with `full`, the scorer's whole result).
        `ids` / `speaker` narrow it in the database: the full rows are large, and Supabase bills every byte read."""
        cols = "*" if full else "id,item,speaker,label,mistake,score,heard_ipa,flagged,model,audio,created_at"
        if ids is not None:
            wanted = sorted({int(i) for i in ids})
            rows = []
            for k in range(0, len(wanted), 200):   # keeps the URL short
                chunk = ",".join(map(str, wanted[k:k + 200]))
                query = urllib.parse.urlencode({"select": cols, "order": "id.asc", "id": f"in.({chunk})"})
                rows += self._admin(f"/rest/v1/lab_samples?{query}") or []
            return [r for r in rows if speaker is None or (r.get("speaker") or "") == speaker]
        # PostgREST caps a response (1000 rows by default), so the table is read in pages by id.
        rows, last, page = [], 0, 500 if full else 1000
        while True:
            where = {"select": cols, "order": "id.asc", "id": f"gt.{last}", "limit": page}
            if speaker is not None:
                where["speaker"] = f"eq.{speaker}"
            batch = self._admin(f"/rest/v1/lab_samples?{urllib.parse.urlencode(where)}") or []
            rows.extend(batch)
            if len(batch) < page:
                return rows
            last = batch[-1]["id"]

    def lab_sample(self, sample_id: int) -> dict | None:
        """One lab recording's row, without the scorer's result, or None."""
        query = urllib.parse.urlencode({"select": "id,item,ar,ipa,speaker,label,mistake,audio,result", "id": f"eq.{int(sample_id)}",
                                        "limit": 1})
        rows = self._admin(f"/rest/v1/lab_samples?{query}")
        return rows[0] if rows else None

    def lab_audio(self, sample_id: int) -> tuple[bytes, str] | None:
        """One lab recording and its media type, or None when it was not stored."""
        row = self.lab_sample(sample_id)
        return self._get_audio("lab", row["audio"], row.get("created_at", "")) if row and row.get("audio") else None

    def update_lab_result(self, sample_id: int, result: dict) -> None:
        """Updates a lab result's review metadata (the original scoring fields remain in the same JSON document)."""
        self._admin(f"/rest/v1/lab_samples?id=eq.{int(sample_id)}", "PATCH", {"result": result})

    def delete_lab_samples(self, speaker: str | None = None) -> int:
        """Deletes the lab's recordings of one speaker ("": the unnamed), or of every speaker when None: the rows,
        then their files in the bucket `lab` (a file that cannot be removed is logged and left). Returns how many rows."""
        where = {"speaker": f"eq.{speaker}"} if speaker is not None else {"id": "gt.0"}  # a DELETE needs a filter
        rows = self._admin(f"/rest/v1/lab_samples?{urllib.parse.urlencode({**where, 'select': 'id,audio'})}",
                           "DELETE") or []
        names = [r["audio"] for r in rows if r.get("audio")]
        if names:
            self._delete_objects("lab", names)
            if self.audio_store:
                try:
                    self.audio_store.delete("lab", names)
                except Exception as e:
                    log.warning("lab recordings not deleted from Hugging Face bucket: %s", e)
        return len(rows)

    def calibrations(self, status: str | None = None) -> list[dict]:
        """Calibration proposals, optionally filtered by their workflow status."""
        params = {"select": "*", "order": "created_at.desc"}
        if status:
            params["status"] = f"eq.{status}"
        return self._admin(f"/rest/v1/calibrations?{urllib.parse.urlencode(params)}")

    def add_calibration(self, row: dict) -> dict:
        """Creates one draft calibration proposal and returns its stored row."""
        made = self._admin("/rest/v1/calibrations", "POST", row)
        return made[0] if made else row

    def update_calibration(self, calibration_id: int, values: dict) -> None:
        """Updates and optionally applies or rejects a calibration proposal."""
        self._admin(f"/rest/v1/calibrations?id=eq.{int(calibration_id)}", "PATCH", values)

    def delete_calibration(self, calibration_id: int) -> bool:
        """Deletes a calibration proposal or rule; returns whether it existed."""
        return bool(self._admin(f"/rest/v1/calibrations?id=eq.{int(calibration_id)}", "DELETE"))

    def scoring_rules(self) -> list[dict]:
        """The teacher's switches over the rules of pronunciation-rules.md: id, active, updated_by, updated_at.
        A rule with no row is on."""
        return self._admin("/rest/v1/scoring_rules?select=*") or []

    def set_scoring_rule(self, rule_id: str, active: bool, by: str) -> None:
        """Switches one rule on or off (an upsert on its id)."""
        self._admin("/rest/v1/scoring_rules", "POST", {"id": rule_id, "active": bool(active), "updated_by": by,
                                                       "updated_at": datetime.now(timezone.utc).isoformat()},
                    prefer="resolution=merge-duplicates,return=minimal")

    def model_settings(self) -> list[dict]:
        """The scorer settings tuned per model in the panel's "מודלים" tab: model, settings, updated_by, updated_at."""
        return self._admin("/rest/v1/model_settings?select=*") or []

    def set_model_settings(self, model: str, settings: dict, by: str) -> None:
        """Replaces one model's settings (an upsert on the model id)."""
        self._admin("/rest/v1/model_settings", "POST", {"model": model, "settings": settings, "updated_by": by,
                                                        "updated_at": datetime.now(timezone.utc).isoformat()},
                    prefer="resolution=merge-duplicates,return=minimal")

    def users(self, fresh: bool = False) -> list[dict]:
        """Every account that has signed in: id, email, name (as Google gave it; empty for one who signed in by email).
        Reused for USERS_TTL seconds, so a new account shows up within a minute."""
        def cached() -> list[dict] | None:
            with self._lock:
                hit = self._users
            return [dict(u) for u in hit[1]] if hit and hit[0] > time.monotonic() else None
        if not fresh and (hit := cached()) is not None:
            return hit
        with self._users_fetch:
            if not fresh and (hit := cached()) is not None:   # another request has just read it
                return hit
            users: list[dict] = []
            signins: dict[str, dict] = {}
            for page in range(1, 51):
                batch = self._admin(f"/auth/v1/admin/users?page={page}&per_page={PAGE}").get("users", [])
                users += [{"id": u["id"], "email": u.get("email") or "",
                           "name": (u.get("user_metadata") or {}).get("full_name") or ""} for u in batch]
                signins.update({u["id"]: {"providers": list((u.get("app_metadata") or {}).get("providers") or []),
                                          "last_sign_in": u.get("last_sign_in_at") or "",
                                          "created": u.get("created_at") or ""} for u in batch})
                if len(batch) < PAGE:
                    break
            with self._lock:
                self._users = (time.monotonic() + USERS_TTL, users)
                self._signins = signins
            return [dict(u) for u in users]

    def signins(self, fresh: bool = False) -> dict[str, dict]:
        """How each account signs in, by its id: providers ("google", "email"), last_sign_in and created (ISO times).
        Read with `users`, and kept apart from it so the account lists do not carry it."""
        self.users(fresh=fresh)
        with self._lock:
            return {k: dict(v) for k, v in (getattr(self, "_signins", None) or {}).items()}

    def ping(self, timeout: float = 8) -> dict:
        """How Supabase answers right now, for Monitoring: its sign-in service and its database, each timed in ms.
        A part that fails holds {"ok": False, "error"} and does not hide the other."""
        def timed(path: str, key: str) -> dict:
            req = urllib.request.Request(self.url + path, headers={
                "apikey": key, "Authorization": f"Bearer {key}", "User-Agent": "ihki/1.0"})
            start = time.monotonic()
            try:
                with urllib.request.urlopen(req, timeout=timeout) as res:
                    res.read()
                return {"ok": True, "ms": round((time.monotonic() - start) * 1000)}
            except urllib.error.HTTPError as e:
                return {"ok": False, "ms": round((time.monotonic() - start) * 1000), "error": f"HTTP {e.code}"}
            except NETWORK_ERRORS as e:
                return {"ok": False, "error": str(e) or type(e).__name__}
        with ThreadPoolExecutor(2) as pool:
            auth = pool.submit(timed, "/auth/v1/health", self.key)
            db = pool.submit(timed, "/rest/v1/classes?select=id&limit=1", self.secret) if self.secret else None
            return {"auth": auth.result(),
                    "db": db.result() if db else {"ok": False, "error": "SUPABASE_SECRET_KEY is not set"}}

    def access_for(self, user_id: str, fresh: bool = False) -> dict | None:
        """The roles and student entitlements assigned to an account. None also means the migration table is absent."""
        now = time.monotonic()
        with self._lock:
            hit = self._access.get(user_id)
        if not fresh and hit and hit[0] > now:
            return hit[1]
        try:
            rows = self._admin("/rest/v1/user_access?" + urllib.parse.urlencode({
                "user_id": f"eq.{user_id}", "select": "*"}))   # with subject and overrides, where the table has them
            value = {"subject": "", "overrides": {}, **rows[0]} if rows else None
        except AuthUnavailable as e:
            if "subject" in str(e).lower():
                rows = self._admin("/rest/v1/user_access?" + urllib.parse.urlencode({
                    "user_id": f"eq.{user_id}", "select": "user_id,email,roles,entitlements,updated_at"}))
                value = ({**rows[0], "subject": ""} if rows else None)
            elif "answered 404" not in str(e):
                raise
            else:
                value = None
        with self._lock:
            self._access[user_id] = (now + CLASSES_TTL, value)
        return value

    def access_rows(self) -> list[dict] | None:
        """All explicit access assignments, or None until the user_access table is installed."""
        try:
            return [{"subject": "", "overrides": {}, **r} for r in (self._admin("/rest/v1/user_access?select=*") or [])]
        except AuthUnavailable as e:
            if "subject" in str(e).lower():
                return [{**r, "subject": ""} for r in
                        (self._admin("/rest/v1/user_access?select=user_id,email,roles,entitlements,updated_at") or [])]
            if "answered 404" in str(e):
                return None
            raise

    def set_access(self, target: dict, roles: list[str], entitlements: list[str], actor: dict) -> None:
        """Upsert an assignment and append a best-effort audit record."""
        old = self.access_for(target["id"])
        row = {"user_id": target["id"], "email": target["email"].lower(), "roles": roles,
               "entitlements": entitlements, "updated_at": datetime.now(timezone.utc).isoformat(),
               "updated_by": actor["id"]}
        self._admin("/rest/v1/user_access?on_conflict=user_id", "POST", row,
                    prefer="resolution=merge-duplicates,return=minimal")
        with self._lock:
            self._access.pop(target["id"], None)
        try:
            self._admin("/rest/v1/access_audit", "POST",
                        {"target_user_id": target["id"], "changed_by": actor["id"],
                         "old_access": old or {}, "new_access": row}, prefer="return=minimal")
        except AuthUnavailable as e:
            log.warning("access changed but audit row was not stored: %s", e)
        self.log_event("permission", actor, target["email"], {"roles": roles, "entitlements": entitlements})

    def delete_user(self, target: dict, actor: dict) -> None:
        """Deletes a login account (Supabase Auth). Its permission row, practice and writing go with it (their tables
        cascade); its feedback notes stay, without it. The account lists and identity caches are dropped at once."""
        self._admin(f"/auth/v1/admin/users/{urllib.parse.quote(str(target['id']), safe='')}", "DELETE",
                    prefer="return=minimal")
        with self._lock:
            self._users = None
            self._access.pop(target["id"], None)
            self._cache.clear()   # a session of the deleted account is not taken from the cache
        self.forget_attempts()   # its attempts went with it
        self.log_event("permission", actor, target["email"], {"deleted_account": True})

    def feature_rows(self, fresh: bool = False) -> list[dict] | None:
        """The managers' feature switches per tier ([{"tier", "feature_key", "enabled"}]), or None until the
        feature_access table is created. Kept for CLASSES_TTL, and dropped at once by set_feature, so an open session
        gets a change on its next request."""
        now = time.monotonic()
        with self._lock:
            hit = self._features
        if not fresh and hit and hit[0] > now:
            return hit[1]
        if not self.secret:
            return None
        try:
            value = self._admin("/rest/v1/feature_access?select=tier,feature_key,enabled") or []
        except AuthUnavailable as e:
            if "answered 404" not in str(e) and "feature_access" not in str(e):
                raise
            value = None
        with self._lock:
            self._features = (now + CLASSES_TTL, value)
        return value

    def set_feature(self, tier: str, key: str, enabled: bool | None, before: bool, after: bool, actor: dict) -> None:
        """A tier's switch of one feature: True or False, or None to go back to the default (`after` is the value
        that then holds). Audited."""
        if enabled is None:
            self._admin("/rest/v1/feature_access?" + urllib.parse.urlencode(
                {"tier": f"eq.{tier}", "feature_key": f"eq.{key}"}), "DELETE", prefer="return=minimal")
        else:
            self._admin("/rest/v1/feature_access?on_conflict=tier,feature_key", "POST",
                        {"tier": tier, "feature_key": key, "enabled": enabled, "updated_by": actor["id"],
                         "updated_at": datetime.now(timezone.utc).isoformat()},
                        prefer="resolution=merge-duplicates,return=minimal")
        with self._lock:
            self._features = None
            self._access.clear()
        try:
            self._admin("/rest/v1/feature_access_audit", "POST",
                        {"tier": tier, "feature_key": key, "old_enabled": before,
                         "new_enabled": after, "changed_by": actor["id"]},
                        prefer="return=minimal")
        except AuthUnavailable as e:
            log.warning("feature changed but audit row was not stored: %s", e)
        self.log_event("permission", actor, f"{key} · {tier}", {"feature": key, "tier": tier, "enabled": enabled})

    def set_overrides(self, target: dict, overrides: dict, actor: dict) -> None:
        """An account's own exceptions to its tier and classes (access.clean_overrides). An account with no access row
        gets one with the table's defaults (a student). AuthUnavailable names the column when the table lacks it."""
        old = self.access_for(target["id"], fresh=True)
        row = {"user_id": target["id"], "email": target["email"].lower(), "overrides": overrides,
               "updated_at": datetime.now(timezone.utc).isoformat(), "updated_by": actor["id"]}
        self._admin("/rest/v1/user_access?on_conflict=user_id", "POST", row,
                    prefer="resolution=merge-duplicates,return=minimal")
        with self._lock:
            self._access.pop(target["id"], None)
        try:
            self._admin("/rest/v1/access_audit", "POST",
                        {"target_user_id": target["id"], "changed_by": actor["id"],
                         "old_access": old or {}, "new_access": row}, prefer="return=minimal")
        except AuthUnavailable as e:
            log.warning("access changed but audit row was not stored: %s", e)
        self.log_event("permission", actor, target["email"], {"overrides": overrides})

    def set_admin_subject(self, target: dict, subject: str, actor: dict) -> None:
        """Set an admin's subject without changing their access assignment."""
        old = self.access_for(target["id"]) or {}
        row = {"user_id": target["id"], "email": target["email"].lower(),
               "roles": old.get("roles") or ["student", "flagger"], "entitlements": old.get("entitlements") or [],
               "subject": subject, "updated_at": datetime.now(timezone.utc).isoformat(),
               "updated_by": actor["id"]}
        self._admin("/rest/v1/user_access?on_conflict=user_id", "POST", row,
                    prefer="resolution=merge-duplicates,return=minimal")
        with self._lock:
            self._access.pop(target["id"], None)
        self.log_event("permission", actor, target["email"], {"admin_subject": subject})

    def secret_rows(self) -> list[dict] | None:
        """The API keys set in the panel, encrypted (see keystore.py), or None until the table `app_secrets` exists."""
        try:
            return self._admin("/rest/v1/app_secrets?select=name,ciphertext,last4,updated_by,updated_at") or []
        except AuthUnavailable as e:
            if "answered 404" in str(e):
                return None
            raise

    def save_secret(self, row: dict) -> None:
        self._admin("/rest/v1/app_secrets?on_conflict=name", "POST",
                    {**row, "updated_at": datetime.now(timezone.utc).isoformat()},
                    prefer="resolution=merge-duplicates,return=minimal")

    def delete_secret(self, name: str) -> None:
        self._admin("/rest/v1/app_secrets?" + urllib.parse.urlencode({"name": f"eq.{name}"}), "DELETE",
                    prefer="return=minimal")

    def all_attempts(self, limit: int = MAX_CLASS_ATTEMPTS) -> list[dict]:
        """Every student's attempts, as `attempts` gives one student's, each with its user_id, newest first. "Different
        sentence" rows remain marked as unrelated for diagnostics, but count toward progress like every non-empty
        recording. Kept in memory: only the rows newer than those kept are read (see ATTEMPTS_FULL_EVERY)."""
        limit = max(1, min(int(limit), MAX_CLASS_ATTEMPTS))
        with self._all_attempts_lock:   # one read at a time; the others take its rows
            now, kept = time.monotonic(), self._all_attempts
            if kept is None or now - kept[0] > ATTEMPTS_FULL_EVERY:
                rows = self._read_all_attempts(MAX_CLASS_ATTEMPTS)
                self._all_attempts = (now, rows)
            else:
                rows = kept[1]
                newest = max((int(r["id"]) for r in rows[:ATTEMPTS_OVERLAP * 4] if r.get("id") is not None), default=0)
                new = self._attempts_after(max(0, newest - ATTEMPTS_OVERLAP))
                known = {r.get("id") for r in rows[:ATTEMPTS_OVERLAP * 4]}
                new = [r for r in new if r.get("id") not in known]
                if new:
                    rows = (sorted(new, key=lambda r: -int(r["id"])) + rows)[:MAX_CLASS_ATTEMPTS]
                    self._all_attempts = (kept[0], rows)
        return [dict(r) for r in rows[:limit]]

    def _attempts_after(self, after: int) -> list[dict]:
        """Every student's attempts with an id past `after`, oldest first."""
        out: list[dict] = []
        while len(out) < MAX_CLASS_ATTEMPTS:
            query = urllib.parse.urlencode({"select": "id,user_id,cat,phrase,score,unrelated,created_at",
                                            "order": "id.asc", "limit": PAGE, "id": f"gt.{after}"})
            batch = self._admin(f"/rest/v1/attempts?{query}") or []
            out += batch
            if len(batch) < PAGE:
                break
            after = int(batch[-1]["id"])
        return out

    def forget_attempts(self) -> None:
        """Drops the attempts kept in memory: the next read is a whole one."""
        with self._all_attempts_lock:
            self._all_attempts = None
        with self._lock:
            self._my_attempts.clear()

    def _read_all_attempts(self, limit: int) -> list[dict]:
        from concurrent.futures import ThreadPoolExecutor

        def page(offset: int) -> list[dict]:
            query = urllib.parse.urlencode({"select": "id,user_id,cat,phrase,score,unrelated,created_at",
                                            "order": "id.desc", "limit": min(PAGE, limit - offset), "offset": offset})
            return self._admin(f"/rest/v1/attempts?{query}") or []

        # ATTEMPT_PAGES pages at a time (one after another, a large history took many seconds). A recording saved
        # meanwhile moves the later pages down a row: a row may come twice, so they are told apart by id; none is lost
        rows, seen, offset = [], set(), 0
        with ThreadPoolExecutor(ATTEMPT_PAGES) as pool:
            while offset < limit:
                offsets = list(range(offset, limit, PAGE))[:ATTEMPT_PAGES if offset else 1]   # the first alone: most are short
                done = False
                for batch, start in zip(pool.map(page, offsets), offsets):
                    for r in batch:
                        if r.get("id") not in seen or r.get("id") is None:
                            seen.add(r.get("id"))
                            rows.append(r)
                    if len(batch) < min(PAGE, limit - start):
                        done = True
                if done:
                    break
                offset = offsets[-1] + PAGE
        return rows[:limit]

    def scoped_attempts(self, user_ids: set[str], since: datetime, until: datetime,
                        limit: int = MAX_DIFFICULTY_ATTEMPTS, *,
                        include_diagnostics: bool = False) -> tuple[list[dict], bool] | tuple[list[dict], bool, bool]:
        """Bounded attempt metadata for authorized users and ``since <= created_at < until``.

        The caller gets at most ``limit`` rows plus a truncation signal. Audio, diagnostics,
        answers, and attempts from other users are never requested.
        """
        ids = sorted({str(user_id) for user_id in user_ids if str(user_id)})
        if not ids:
            return ([], False, True) if include_diagnostics else ([], False)
        limit = max(1, min(int(limit), MAX_DIFFICULTY_ATTEMPTS))
        wanted, rows = limit + 1, []
        while len(rows) < wanted:
            page = min(PAGE, wanted - len(rows))
            fields = "id,attempt_id,user_id,cat,phrase,score,unrelated,created_at"
            if include_diagnostics:
                fields += ",issues,model,version"
            query = urllib.parse.urlencode([
                ("select", fields),
                ("user_id", f"in.({','.join(ids)})"),
                ("created_at", f"gte.{since.astimezone(timezone.utc).isoformat()}"),
                ("created_at", f"lt.{until.astimezone(timezone.utc).isoformat()}"),
                ("order", "created_at.asc,id.asc"), ("limit", page), ("offset", len(rows)),
            ])
            try:
                batch = self._admin(f"/rest/v1/attempts?{query}") or []
            except AuthUnavailable as exc:
                if include_diagnostics and any(name in str(exc) for name in ("issues", "model", "version")):
                    return [], False, False
                raise
            rows += batch
            if len(batch) < page:
                break
        result = (rows[:limit], len(rows) > limit)
        return (*result, True) if include_diagnostics else result

    # The fixed, allowlisted reads behind game popularity: table, minimal columns, the user column, extra filters.
    # Nothing here selects answers, messages, emails, scores or audio.
    GAME_SOURCES = {
        "game_attempts": ("attempts", "id,user_id,cat,created_at", "user_id", ()),
        "verb_game_events": ("system_events", "id,actor_id,created_at,level:details->>level", "actor_id",
                             (("kind", "eq.game"), ("label", "eq.פועל יוצא"))),
        "tutor_chats": ("tutor_chats", "id,user_id,created_at,turns", "user_id", ()),
        # הפועל זכרון (a finished board) and אותיות נופלות (a verb opened): one row each, the game alone in details
        "app_game_events": ("system_events", "id,actor_id,created_at,game:details->>game", "actor_id",
                            (("kind", "eq.game"), ("details->>game", "in.(verb-memory,falling-letters)"))),
    }

    def scoped_game_rows(self, source: str, user_ids: set[str], since: datetime, until: datetime, *,
                         cats: tuple[str, ...] = (), limit: int = MAX_DIFFICULTY_ATTEMPTS) -> tuple[list[dict], bool]:
        """Minimal game-activity rows of authorized users with ``since <= created_at < until``.

        Returns at most ``limit`` rows plus a truncation signal, so the caller can refuse rather than undercount.
        The rows stay on the server; callers return aggregates only.
        """
        table, fields, user_field, filters = self.GAME_SOURCES[source]
        ids = sorted({str(user_id) for user_id in user_ids if str(user_id)})
        if not ids:
            return [], False
        if source == "game_attempts":
            if not cats:
                return [], False
            filters = (("cat", f"in.({','.join(cats)})"),)
        limit = max(1, min(int(limit), MAX_DIFFICULTY_ATTEMPTS))
        wanted, rows = limit + 1, []
        while len(rows) < wanted:
            page = min(PAGE, wanted - len(rows))
            query = urllib.parse.urlencode([
                ("select", fields), (user_field, f"in.({','.join(ids)})"), *filters,
                ("created_at", f"gte.{since.astimezone(timezone.utc).isoformat()}"),
                ("created_at", f"lt.{until.astimezone(timezone.utc).isoformat()}"),
                ("order", "created_at.asc,id.asc"), ("limit", page), ("offset", len(rows)),
            ])
            batch = self._admin(f"/rest/v1/{table}?{query}") or []
            rows += batch
            if len(batch) < page:
                break
        return rows[:limit], len(rows) > limit

    def activity(self, hours: int = 24, bucket_minutes: int = 15) -> dict:
        """Aggregated attempt counts for monitoring, without returning student identities.

        ``activity_summary`` supplies a distinct-student count for the whole window.  Keep the buckets usable with
        older Supabase installations until that small migration is applied.
        """
        buckets = self._admin("/rest/v1/rpc/activity_buckets", "POST",
                              {"p_hours": hours, "p_bucket_minutes": bucket_minutes})
        summary = None
        try:
            rows = self._admin("/rest/v1/rpc/activity_summary", "POST", {"p_hours": hours}) or []
            summary = rows[0] if rows else None
        except AuthUnavailable as e:
            if "answered 404" not in str(e):
                raise
        return {"buckets": buckets, "summary": summary}

    def scoped_activity(self, user_ids: set[str], since: datetime, bucket_minutes: int = 15) -> dict:
        """Aggregated monitoring data for one admin's students, calculated in Postgres without downloading attempts."""
        if not user_ids:
            return {"buckets": [], "summary": {"attempts": 0, "active_students": 0,
                                                 "returning_students": 0, "active_days": 0}}
        body = {"p_user_ids": sorted(user_ids), "p_since": since.isoformat()}
        try:
            buckets = self._admin("/rest/v1/rpc/activity_buckets_scoped", "POST",
                                  {**body, "p_bucket_minutes": bucket_minutes})
            rows = self._admin("/rest/v1/rpc/activity_summary_scoped", "POST", body) or []
            return {"buckets": buckets or [], "summary": rows[0] if rows else None}
        except AuthUnavailable as e:
            if "answered 404" not in str(e):
                raise
            log.warning("scoped activity RPCs are missing; using the paged timestamp fallback")
            return self._scoped_activity_fallback(user_ids, since, bucket_minutes)

    def scoped_hourly_activity(self, user_ids: set[str], since: datetime, until: datetime,
                               breakdown: str, timezone_name: str) -> dict:
        """Database-side hourly aggregates for an already-authorized, deduplicated user scope.

        The service-role-only RPC returns counts and time labels, never attempt rows or identities.
        There is deliberately no row-level fallback: bounded/paged samples cannot produce reliable
        totals or distinct counts and would make privacy suppression unsafe.
        """
        if not user_ids:
            return {"buckets": [], "summary": {"attempts": 0, "active_students": 0,
                                                  "missing_timestamps": 0}}
        body = {"p_user_ids": sorted({str(value) for value in user_ids if str(value)}),
                "p_since": since.astimezone(timezone.utc).isoformat(),
                "p_until": until.astimezone(timezone.utc).isoformat(),
                "p_breakdown": breakdown, "p_timezone": timezone_name}
        buckets = self._admin("/rest/v1/rpc/hourly_activity_scoped", "POST", body) or []
        rows = self._admin("/rest/v1/rpc/hourly_activity_summary_scoped", "POST", body) or []
        return {"buckets": buckets, "summary": rows[0] if rows else None}

    def _scoped_activity_fallback(self, user_ids: set[str], since: datetime, bucket_minutes: int) -> dict:
        """Accurate compatibility path until the scoped aggregate RPC migration is installed."""
        rows: list[dict] = []
        for offset in range(0, MAX_CLASS_ATTEMPTS, PAGE):
            query = urllib.parse.urlencode({"select": "user_id,created_at", "user_id": f"in.({','.join(sorted(user_ids))})",
                                            "created_at": f"gte.{since.isoformat()}", "order": "created_at.desc",
                                            "limit": PAGE, "offset": offset})
            batch = self._admin(f"/rest/v1/attempts?{query}") or []
            rows += batch
            if len(batch) < PAGE:
                break
        seconds, buckets, per_user = max(1, min(bucket_minutes, 60)) * 60, {}, {}
        local = ZoneInfo("Asia/Jerusalem")
        for row in rows:
            stamp = datetime.strptime(row["created_at"][:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
            slot = int(stamp.timestamp()) // seconds * seconds
            item = buckets.setdefault(slot, {"users": set(), "attempts": 0})
            item["attempts"] += 1; item["users"].add(row["user_id"])
            per_user.setdefault(row["user_id"], set()).add(stamp.astimezone(local).date())
        return {"buckets": [{"bucket": datetime.fromtimestamp(slot, timezone.utc).isoformat(),
                              "attempts": item["attempts"], "active_students": len(item["users"])}
                             for slot, item in sorted(buckets.items())],
                "summary": {"attempts": len(rows), "active_students": len(per_user),
                            "returning_students": sum(len(days) >= 2 for days in per_user.values()),
                            "active_days": len({day for days in per_user.values() for day in days})}}

    def log_event(self, kind: str, user: dict | None, label: str = "", details: dict | None = None) -> None:
        """Best-effort append to the management activity feed; a missing audit table never blocks the action."""
        try:
            self._admin("/rest/v1/system_events", "POST", {
                "kind": kind, "actor_id": user.get("id") if user else None,
                "actor_email": (user or {}).get("email", ""), "label": label[:200], "details": details or {},
            }, prefer="return=minimal")
        except AuthUnavailable as e:
            log.warning("system activity event not stored: %s", e)

    def recent_events(self, limit: int = 60) -> list[dict] | None:
        """Newest audit events, or None when the optional table has not been installed yet."""
        query = urllib.parse.urlencode({"select": "kind,actor_email,label,details,created_at",
                                        "kind": "neq.push_prompt",   # the reminder offer's steps: many, and counted apart
                                        "order": "created_at.desc", "limit": max(1, min(limit, 200))})
        try:
            return self._admin(f"/rest/v1/system_events?{query}") or []
        except AuthUnavailable as e:
            if "answered 404" in str(e):
                return None
            raise

    def events_since(self, kind: str, since: str, limit: int = 5000) -> list[dict]:
        """The events of one kind from `since` (an ISO time) on, newest first; none when the table is not installed."""
        query = urllib.parse.urlencode({"select": "actor_email,details,created_at", "kind": f"eq.{kind}",
                                        "created_at": f"gte.{since}", "order": "created_at.desc", "limit": limit})
        try:
            return self._admin(f"/rest/v1/system_events?{query}") or []
        except AuthUnavailable as e:
            if "answered 404" in str(e):
                return []
            raise

    def record_operational_error(self, category: str, component: str, outcome: str) -> bool:
        """Best-effort structured telemetry; free-form values and identifiers are never accepted."""
        if (category not in OPERATIONAL_ERROR_CATEGORIES or component not in OPERATIONAL_ERROR_COMPONENTS
                or outcome not in OPERATIONAL_ERROR_OUTCOMES):
            raise ValueError("unsupported operational error telemetry value")
        try:
            self._admin("/rest/v1/operational_error_events", "POST", {
                "category": category, "component": component, "outcome": outcome,
            }, prefer="return=minimal")
            return True
        except AuthUnavailable as exc:
            log.warning("operational error telemetry not stored (%s)", type(exc).__name__)
            return False

    def operational_error_summary(self, since: datetime, until: datetime,
                                  category: str | None = None) -> list[dict]:
        """Read database-side aggregates only; individual telemetry rows never leave Postgres."""
        if category is not None and category not in OPERATIONAL_ERROR_CATEGORIES:
            raise ValueError("unsupported operational error category")
        return self._admin("/rest/v1/rpc/operational_error_summary", "POST", {
            "p_since": since.astimezone(timezone.utc).isoformat(),
            "p_until": until.astimezone(timezone.utc).isoformat(),
            "p_category": category, "p_timezone": "Asia/Jerusalem",
        }) or []

    def save_tutor_chat(self, row: dict) -> None:
        """Keeps a conversation with the tutor (see tutor.py), in place of what was kept of it before. A failure is
        logged, never raised: the conversation goes on without it."""
        try:
            self._admin("/rest/v1/tutor_chats?on_conflict=id", "POST", row,
                        prefer="resolution=merge-duplicates,return=minimal")
        except AuthUnavailable as e:
            log.warning("a tutor conversation not kept: %s%s", e, _missing_tutor_chats(e))

    # ---- the course's versions (course_store.py) ----

    def course_published(self) -> dict | None:
        """The published course version's number and when it was published, or None while there is none.
        AuthUnavailable ("answered 404") before the table exists."""
        rows = self._admin("/rest/v1/course_versions?select=number,published_at&status=eq.published") or []
        return rows[0] if rows else None

    def course_version(self, number: int) -> dict | None:
        """One version, with its document."""
        rows = self._admin(f"/rest/v1/course_versions?select=*&number=eq.{int(number)}") or []
        return rows[0] if rows else None

    def course_versions(self) -> list[dict]:
        """Every version without its document, the newest first."""
        return self._admin("/rest/v1/course_versions?select=number,status,note,created_by,created_at,updated_at,"
                           "published_by,published_at&order=number.desc") or []

    def add_course_version(self, number: int, status: str, document: dict, by: str, note: str = "") -> None:
        """Stores a new version; ClassConflict (409) when its number, or a second published or draft one, exists."""
        self._admin("/rest/v1/course_versions", "POST", {"number": int(number), "status": status, "document": document,
                                                         "created_by": by, "note": note,
                                                         **({"published_by": by, "published_at": datetime.now(timezone.utc).isoformat()}
                                                            if status == "published" else {})},
                    prefer="return=minimal")

    def course_draft(self) -> dict | None:
        """The draft version, with its document, or None."""
        rows = self._admin("/rest/v1/course_versions?select=*&status=eq.draft") or []
        return rows[0] if rows else None

    def save_course_draft(self, number: int, document: dict, expected_updated_at: str) -> str | None:
        """Replaces the draft's document when it is still as it was read (its `updated_at`); its new `updated_at`, or
        None when it changed meanwhile."""
        now = datetime.now(timezone.utc).isoformat()
        query = urllib.parse.urlencode({"number": f"eq.{int(number)}", "status": "eq.draft",
                                        "updated_at": f"eq.{expected_updated_at}", "select": "updated_at"})
        rows = self._admin(f"/rest/v1/course_versions?{query}", "PATCH", {"document": document, "updated_at": now})
        return rows[0]["updated_at"] if rows else None

    ROW_COUNT_LIMIT = 200   # items counted from the attempts' rows when the database cannot count them
    item_learners_missing = False   # the database has no item_learners function yet: course_store.MIGRATE_ITEM_LEARNERS

    def learners_per_item(self, items: list[tuple[str, str]]) -> dict[tuple[str, str], int]:
        """How many learners have attempts on each (topic, key): counts only. Counted in the database by
        item_learners (the items in the request's body, one grouped count); where it does not exist yet, from the
        attempts' rows, read in batches side by side."""
        wanted = set(items)
        if not wanted:
            return {}
        try:
            rows = self._admin("/rest/v1/rpc/item_learners", "POST",
                               {"p_items": [{"cat": c, "phrase": k} for c, k in sorted(wanted)]}) or []
        except AuthUnavailable as e:
            if "item_learners" not in str(e) and "PGRST202" not in str(e):
                raise
            log.warning("no item_learners function; counting learners from the attempts: %s", e)
            self.item_learners_missing = True
            if len(wanted) > self.ROW_COUNT_LIMIT:   # too many to read as rows within a chat's time: ask for the SQL
                raise AuthUnavailable(f"{len(wanted)} פריטים הם יותר מדי לספירה בלי הפונקציה item_learners") from e
            return self._learners_per_item_rows(wanted)
        self.item_learners_missing = False
        counts = {(r.get("cat"), r.get("phrase")): int(r.get("learners") or 0) for r in rows}
        return {pair: counts.get(pair, 0) for pair in wanted}

    def _learners_per_item_rows(self, wanted: set) -> dict[tuple[str, str], int]:
        def quoted(values):
            return "(" + ",".join('"' + str(v).replace("\\", "\\\\").replace('"', '\\"') + '"' for v in values) + ")"

        def read(batch_filters):
            cats, keys = batch_filters
            found = []
            for offset in range(0, 1_000_000, PAGE):
                query = urllib.parse.urlencode({"select": "cat,phrase,user_id", "cat": f"in.{quoted(cats)}",
                                                "phrase": f"in.{quoted(keys)}", "limit": PAGE, "offset": offset})
                batch = self._admin(f"/rest/v1/attempts?{query}") or []
                found += batch
                if len(batch) < PAGE:
                    break
            return found
        seen: dict[tuple[str, str], set] = {}
        with ThreadPoolExecutor(6) as pool:
            for found in pool.map(read, self._item_batches(wanted, quoted)):
                for r in found:
                    pair = (r.get("cat"), r.get("phrase"))
                    if pair in wanted and r.get("user_id"):
                        seen.setdefault(pair, set()).add(r["user_id"])
        return {pair: len(seen.get(pair, ())) for pair in wanted}

    ITEM_QUERY_BUDGET = 6000   # characters of a query's filters: Cloudflare refuses a longer address (414)

    @classmethod
    def _item_batches(cls, wanted: set, quoted) -> list[tuple[list[str], list[str]]]:
        """(topics, keys) filters, each short enough for one address, that together cover every wanted pair: the
        pairs by topic, a topic's keys split when they are many (a version that rewrites a level changes hundreds)."""
        size = lambda values: len(urllib.parse.quote(quoted(values)))
        by_cat: dict[str, list[str]] = {}
        for cat, key in sorted(wanted):
            by_cat.setdefault(cat, []).append(key)
        out: list[tuple[list[str], list[str]]] = []
        cats: list[str] = []
        keys: list[str] = []
        for cat, its in by_cat.items():
            for key in its:
                if keys and size(cats + ([cat] if cat not in cats else [])) + size(keys + [key]) > cls.ITEM_QUERY_BUDGET:
                    out.append((cats, keys))
                    cats, keys = [], []
                if cat not in cats:
                    cats.append(cat)
                keys.append(key)
        if keys:
            out.append((cats, keys))
        return out

    def course_lexicon(self) -> list[dict]:
        """The words teachers added to the course's dictionary."""
        return self._admin("/rest/v1/course_lexicon?select=*&order=word.asc") or []

    def add_course_word(self, row: dict) -> None:
        self._admin("/rest/v1/course_lexicon", "POST", row, prefer="return=minimal")

    def update_course_word(self, word: str, values: dict) -> bool:
        rows = self._admin(f"/rest/v1/course_lexicon?word=eq.{urllib.parse.quote(word)}", "PATCH", values)
        return bool(rows)

    def delete_course_word(self, word: str) -> None:
        self._admin(f"/rest/v1/course_lexicon?word=eq.{urllib.parse.quote(word)}", "DELETE", prefer="return=minimal")

    def publish_course_version(self, number: int, by: str) -> None:
        """Publishes a stored version, making the one published until now history, in one transaction."""
        self._admin("/rest/v1/rpc/publish_course_version", "POST", {"p_number": int(number), "p_by": by},
                    prefer="return=minimal")

    def tutor_usage_rows(self, since: datetime, limit: int = 20_000) -> list[dict]:
        """The tokens of every יאללה נדבר conversation begun since `since`: model, input_tokens, output_tokens, turns,
        created_at (nothing of what was said, nor who said it)."""
        rows: list[dict] = []
        while len(rows) < limit:
            query = urllib.parse.urlencode([("select", "model,input_tokens,output_tokens,turns,created_at"),
                                            ("created_at", f"gte.{since.astimezone(timezone.utc).isoformat()}"),
                                            ("order", "created_at.asc,id.asc"), ("limit", PAGE), ("offset", len(rows))])
            batch = self._admin(f"/rest/v1/tutor_chats?{query}") or []
            rows += batch
            if len(batch) < PAGE:
                break
        return rows[:limit]

    def tutor_usage_detail_rows(self, since: datetime, until: datetime, limit: int = 20_000) -> tuple[list[dict], bool]:
        """What each conversation begun in [since, until) used, for get_tutor_usage: whose it is, its scenario, turns,
        tokens and times, and its "usage" entry (the first of its messages; see tutor.Chat.usage_entry). Nothing else
        of the messages is read. The rows stay on the server; callers return aggregates only. (rows, truncated)."""
        fields = "id,user_id,scenario,turns,finished,model,input_tokens,output_tokens,created_at,updated_at,usage:messages->0"
        rows: list[dict] = []
        while len(rows) <= limit:
            query = urllib.parse.urlencode([("select", fields),
                                            ("created_at", f"gte.{since.astimezone(timezone.utc).isoformat()}"),
                                            ("created_at", f"lt.{until.astimezone(timezone.utc).isoformat()}"),
                                            ("order", "created_at.asc,id.asc"), ("limit", PAGE), ("offset", len(rows))])
            batch = self._admin(f"/rest/v1/tutor_chats?{query}") or []
            rows += batch
            if len(batch) < PAGE:
                break
        for row in rows:   # a conversation from before the entry was kept: its first message is not read further
            if not (isinstance(row.get("usage"), dict) and row["usage"].get("from") == "usage"):
                row["usage"] = None
        return rows[:limit], len(rows) > limit

    def tutor_stt_choices(self, since: datetime, limit: int = 5_000) -> list[dict]:
        """The trial's comparisons of speech recognition (the conversations' entries from "stt") since `since`."""
        out: list[dict] = []
        offset = 0
        while len(out) < limit:
            query = urllib.parse.urlencode([("select", "messages"), ("updated_at", f"gte.{since.astimezone(timezone.utc).isoformat()}"),
                                            ("order", "updated_at.desc"), ("limit", PAGE), ("offset", offset)])
            batch = self._admin(f"/rest/v1/tutor_chats?{query}") or []
            offset += len(batch)
            for row in batch:
                out += [m for m in row.get("messages") or [] if isinstance(m, dict) and m.get("from") == "stt"]
            if len(batch) < PAGE:
                break
        return out[:limit]

    def tutor_chats_of(self, user_id: str, limit: int = 12) -> list[dict]:
        """The student's latest conversations with the tutor, newest first: scenario, messages, created_at (for the
        morning talk's tutor, who knows them). Empty when they cannot be read."""
        query = urllib.parse.urlencode({"select": "scenario,messages,created_at", "user_id": f"eq.{user_id}",
                                        "order": "created_at.desc", "limit": limit})
        try:
            return self._admin(f"/rest/v1/tutor_chats?{query}") or []
        except AuthUnavailable as e:
            log.warning("tutor conversations not read: %s%s", e, _missing_tutor_chats(e))
            return []

    def tutor_chats_since(self, user_id: str, since: str) -> int:
        """How many conversations with the tutor the student started since this ISO time. 0 when they cannot be read."""
        query = urllib.parse.urlencode({"select": "id", "user_id": f"eq.{user_id}", "created_at": f"gte.{since}"})
        try:
            return len(self._admin(f"/rest/v1/tutor_chats?{query}") or [])
        except AuthUnavailable as e:
            log.warning("tutor conversations not counted: %s%s", e, _missing_tutor_chats(e))
            return 0

    def all_attempt_issues(self) -> list[dict] | None:
        """Compact phoneme issues from recent attempts. None means the diagnostic columns have not been migrated.

        Monitoring only needs a useful recent sample; bounding this query keeps opening the panel independent of the
        full, ever-growing attempt history. Rows are requested newest first.
        """
        rows: list[dict] = []
        while len(rows) < MAX_MONITOR_ATTEMPTS:
            limit = min(PAGE, MAX_MONITOR_ATTEMPTS - len(rows))
            query = urllib.parse.urlencode({"select": "user_id,phrase,score,issues,model,version",
                                            "unrelated": "is.false", "order": "id.desc",
                                            "limit": limit, "offset": len(rows)})
            try:
                batch = self._admin(f"/rest/v1/attempts?{query}")
            except AuthUnavailable as e:
                if any(name in str(e) for name in ("issues", "model", "version")):
                    return None
                raise
            rows += batch
            if len(batch) < limit:
                break
        return rows


def load_auth() -> SupabaseAuth | None:
    url = os.environ.get("SUPABASE_URL", "").strip()
    key = os.environ.get("SUPABASE_PUBLISHABLE_KEY", "").strip()
    if not url or not key:
        missing = [n for n, v in (("SUPABASE_URL", url), ("SUPABASE_PUBLISHABLE_KEY", key)) if not v]
        seen = sorted(k for k in os.environ if "SUPA" in k.upper())   # names only: shows a misspelt variable
        log.info("no sign-in, the service is open: %s missing or empty (similar names in the environment: %s)",
                 " and ".join(missing), seen or "none")
        return None
    emails = lambda name: frozenset(re.split(r"[\s,;]+", os.environ.get(name, "").strip().lower())) - {""}
    teachers, tutors, developers = emails("TEACHER_EMAILS"), emails("TUTORS_EMAIL"), emails("DEVELOPER_EMAILS")
    secret = os.environ.get("SUPABASE_SECRET_KEY", "").strip()
    log.info("sign-in on: %s", "the students of the classes" if secret else "any account (no SUPABASE_SECRET_KEY)")
    if teachers and not secret:
        log.warning("TEACHER_EMAILS is set without SUPABASE_SECRET_KEY: the management panel has no data to show")
    if tutors and not secret:
        log.warning("TUTORS_EMAIL is set without SUPABASE_SECRET_KEY: a flag cannot be saved")
    # recordings go to a Hugging Face bucket, never Supabase: AUDIO_BUCKET, else the TTS cache's bucket.
    # Supabase Storage keeps them only when neither is set (a local setup), or with AUDIO_BUCKET=supabase.
    audio_store = None
    bucket = os.environ.get("AUDIO_BUCKET", "").strip() or os.environ.get("TTS_BUCKET", "").strip()
    if bucket and bucket.lower() != "supabase":
        audio_store = HFAudioStore(bucket, os.environ.get("AUDIO_BUCKET_PREFIX", "ihki-audio"),
                                   os.environ.get("HF_TOKEN", "").strip() or None)
        log.info("voice reports use Hugging Face bucket %s", bucket)
    else:
        log.warning("recordings are kept in Supabase Storage: set AUDIO_BUCKET (or TTS_BUCKET) to a Hugging Face bucket")
    return SupabaseAuth(url, key, teachers, secret, tutors, developers, audio_store)
