"""Scoped, previewable teacher operations shared by MCP-facing workflows.

This module deliberately knows nothing about user roles/entitlements persistence,
OAuth administration, secrets, or account lifecycle.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import date
import hashlib
import json
from typing import Any

from .access import CLASS_FEATURES, class_features, class_sections, has_permission
from .auth import AuthUnavailable, ClassConflict, SupabaseAuth
from .class_management import (ClassManagementError, EMAIL, MAX_CLASS_NAME, MAX_NICKNAME,
                               normalize_class_name, normalize_student, meetings_text, normalize_meetings,
                               check_edition, class_edition, clean_edition)
from . import library
from . import stations
from .texts import text_phrases


CLASS_OPERATIONS = frozenset({
    "create_class", "update_class", "delete_class", "add_student", "remove_student",
    "update_student_nickname", "set_class_content", "assign_homework", "remove_homework",
    "schedule_daily_video", "unschedule_daily_video", "assign_class_teacher",
    "remove_class_teacher", "set_class_library_sections", "set_class_schedule", "set_class_features",
})
CONTENT_OPERATIONS = frozenset({
    "create_daily_video", "update_daily_video", "delete_daily_video",
    "create_lesson_video", "update_lesson_video", "delete_lesson_video",
    "create_lesson_text", "update_lesson_text", "delete_lesson_text", "reorder_lesson_content",
    "create_lesson_station", "update_lesson_station", "delete_lesson_station",
})
OPERATIONS = CLASS_OPERATIONS | CONTENT_OPERATIONS
# set_class_features too: what a class turns on (השיחה היומית) costs per conversation, so a manager decides it
ADMIN_ONLY_CLASS_OPERATIONS = frozenset({"create_class", "delete_class", "assign_class_teacher",
                                         "remove_class_teacher", "set_class_features"})
MAX_HOMEWORKS = 100
MAX_DAILIES = 400


class TeacherOperationError(ValueError):
    """Safe error suitable for an MCP result.

    ``code`` is a stable machine-readable reason for logs; ``category`` is the failure family
    (validation, not_found, conflict, authorization, upstream). The message is shown to the teacher.
    """

    def __init__(self, message: str, *, code: str = "teacher_operation_refused", category: str = "validation",
                 detail: str = ""):
        super().__init__(message)
        self.code, self.category, self.detail = code, category, detail


def _rows(auth: SupabaseAuth, *, fresh: bool = True) -> list[dict[str, Any]]:
    try:
        return list(auth.classes(fresh=fresh))
    except AuthUnavailable as exc:
        raise TeacherOperationError(f"כיתות אינן זמינות: {exc}", code="classes_unavailable", category="upstream") from exc


def is_developer(actor: dict[str, Any]) -> bool:
    return "developer" in actor.get("roles", ()) or has_permission(actor, "*")


def is_subject_admin(actor: dict[str, Any]) -> bool:
    return is_developer(actor) or has_permission(actor, "management.access")


def visible_classes(auth: SupabaseAuth, actor: dict[str, Any], *, fresh: bool = True) -> list[dict[str, Any]]:
    rows = _rows(auth, fresh=fresh)
    if is_developer(actor):
        return rows
    if is_subject_admin(actor):
        subject = str(actor.get("subject") or "").strip()
        email = str(actor.get("email") or "").lower()
        if not subject and email in getattr(auth, "teachers", ()):
            return rows
        return [row for row in rows if subject and str(row.get("subject") or "").strip() == subject]
    email = str(actor.get("email") or "").strip().lower()
    return [row for row in rows if email and email in {str(item).lower() for item in row.get("teachers") or []}]


def _find(auth: SupabaseAuth, actor: dict[str, Any], class_id: object) -> dict[str, Any]:
    if not isinstance(class_id, int) or isinstance(class_id, bool) or class_id <= 0:
        raise TeacherOperationError("הכיתה לא נמצאה", code="class_not_found", category="not_found")
    found = next((row for row in visible_classes(auth, actor) if row.get("id") == class_id), None)
    if found is None:
        raise TeacherOperationError("הכיתה לא נמצאה", code="class_not_found", category="not_found")
    return deepcopy(found)


def _normalized_row(row: dict[str, Any]) -> dict[str, Any]:
    result = deepcopy(row)
    result["name"] = normalize_class_name(result.get("name"))
    emails, nicknames = [], {}
    for raw in result.get("emails") or []:
        email, _ = normalize_student(raw)
        if email not in emails:
            emails.append(email)
    raw_nicks = result.get("nicknames") or {}
    if not isinstance(raw_nicks, dict):
        raise TeacherOperationError("רשימת הכינויים אינה תקינה", code="nicknames_invalid")
    for email in emails:
        nickname = " ".join(str(raw_nicks.get(email) or "").split())[:MAX_NICKNAME]
        if nickname:
            nicknames[email] = nickname
    teachers = []
    for raw in result.get("teachers") or []:
        email, _ = normalize_student(raw)
        if email not in teachers:
            teachers.append(email)
    if not set(teachers) <= set(emails):
        raise TeacherOperationError("מורה של הכיתה צריך להיות אחד מהתלמידים הרשומים בה", code="teacher_not_class_member")
    lessons = result.get("lessons")
    # a class of library sections only (ערבית בלי פחד, for those who bought it) names no lesson
    only_library = lessons == [] and isinstance(result.get("library_sections"), list) and bool(result["library_sections"])
    if not isinstance(lessons, list) or (not lessons and not only_library) or not all(isinstance(item, str) and item for item in lessons):
        raise TeacherOperationError("בחרו לפחות שיעור או יחידה אחת לכיתה, או מדור בספרייה הדיגיטלית (library_sections)",
                                    code="class_lessons_missing")
    lessons = list(dict.fromkeys(lessons))
    homeworks = result.get("homeworks") or []
    if not isinstance(homeworks, list) or len(homeworks) > MAX_HOMEWORKS or not all(isinstance(item, dict) for item in homeworks):
        raise TeacherOperationError("שיעורי הבית לא תקינים", code="homeworks_invalid")
    normalized_homeworks = []
    for item in homeworks:
        topic, due = str(item.get("topic") or "").strip(), str(item.get("due") or "").strip()
        if not topic:
            continue
        if any(existing["topic"] == topic for existing in normalized_homeworks):
            raise TeacherOperationError("אותו נושא מופיע פעמיים בשיעורי הבית", code="homework_topic_duplicate")
        try:
            due_value = date.fromisoformat(due).isoformat() if due else None
        except ValueError as exc:
            raise TeacherOperationError("התאריך של שיעורי הבית לא תקין", code="homework_date_invalid") from exc
        normalized_homeworks.append({"topic": topic, "due": due_value})
    dailies = result.get("dailies") or []
    if not isinstance(dailies, list) or len(dailies) > MAX_DAILIES or not all(isinstance(item, dict) for item in dailies):
        raise TeacherOperationError("הסרטונים היומיים לא תקינים", code="dailies_invalid")
    normalized_dailies, seen_videos = [], set()
    for item in dailies:
        video, day = item.get("video"), str(item.get("date") or "").strip()
        if not day:
            continue
        if "video" not in item:
            # A common caller mistake is {"video_id": ...} or {"id": ...}: name the expected key.
            keys = ",".join(sorted(str(key)[:30] for key in item)[:10])
            raise TeacherOperationError('בכל סרטון יומי צריך את השדה "video" עם מזהה הסרטון, ואת השדה "date"',
                                        code="daily_video_field_missing", detail=f"keys={keys}")
        if not isinstance(video, int) or isinstance(video, bool) or video <= 0:
            raise TeacherOperationError("מזהה הסרטון היומי אינו תקין", code="daily_video_id_invalid",
                                        detail=f"type={type(video).__name__}")
        if video in seen_videos:
            raise TeacherOperationError("אותו סרטון יומי מופיע פעמיים", code="daily_video_duplicate",
                                        detail=f"video={video}")
        try:
            normalized_day = date.fromisoformat(day).isoformat()
        except ValueError as exc:
            raise TeacherOperationError("התאריך של הסרטון היומי לא תקין", code="daily_video_date_invalid") from exc
        seen_videos.add(video)
        normalized_dailies.append({"video": video, "date": normalized_day})
    if result.get("meetings") is not None:
        try:
            result["meetings"] = normalize_meetings(result["meetings"])
        except ClassManagementError as exc:
            raise TeacherOperationError(str(exc), code="class_meetings_invalid") from exc
    sections = result.get("library_sections")   # None: a class saved before it had sections (see access.class_sections)
    if sections is not None:
        if not isinstance(sections, list) or not all(isinstance(item, str) for item in sections):
            raise TeacherOperationError("מדורי הספרייה אינם תקינים", code="library_sections_invalid")
        unknown = [item for item in sections if not library.has_node(item)]
        if unknown:
            raise TeacherOperationError("אין בספרייה מדור כזה. " + library.choices(), code="library_section_unknown",
                                        detail=f"unknown={','.join(unknown)[:200]}")
        # a main section added later (קורס הלוחמים, העשרה) is opened to a class as the built-in ones are; a sub-section
        # has no permission of its own: whoever opens its parent opens it
        added = [item for item in sections if item not in library.SEED_IDS and library.tree().nodes[item]["parent"]]
        if added:
            raise TeacherOperationError("תת-מדור שנוסף לספרייה נפתח עם המדור שהוא נמצא בו. בחרו את המדור הראשי: "
                                        + ", ".join(library.label(library.tree().nodes[item]["parent"]) for item in added),
                                        code="library_section_inherited", detail=f"sub_sections={','.join(added)[:200]}")
        result["library_sections"] = list(dict.fromkeys(sections))
    result.update(emails=sorted(emails), nicknames=nicknames, teachers=teachers, lessons=lessons,
                  homeworks=normalized_homeworks, dailies=normalized_dailies,
                  subject=" ".join(str(result.get("subject") or "").split()))
    if result.get("features") is not None:   # what the class turns on for its students
        given = result["features"]
        if not isinstance(given, list) or not all(isinstance(k, str) and k in CLASS_FEATURES for k in given):
            raise TeacherOperationError("אפשרות לא מוכרת לכיתה. האפשרויות: " + ", ".join(
                f"{k} ({v})" for k, v in CLASS_FEATURES.items()), code="class_features_invalid")
        result["features"] = [k for k in CLASS_FEATURES if k in given]
    if clean_edition(result.get("edition")):   # the edition kept on the class (checked by prepare_class)
        result["edition"] = clean_edition(result["edition"])
    else:
        result.pop("edition", None)
    return result


def class_fingerprint(row: dict[str, Any]) -> str:
    keys = ("id", "name", "emails", "nicknames", "teachers", "lessons", "homeworks", "dailies", "subject")
    value = {key: row.get(key) for key in keys}
    if row.get("library_sections") is not None:   # a class without them keeps the fingerprint it had
        value["library_sections"] = row["library_sections"]
    if row.get("meetings"):   # nor do classes without meetings
        value["meetings"] = row["meetings"]
    if clean_edition(row.get("edition")):   # nor a class without a kept edition
        value["edition"] = clean_edition(row["edition"])
    if row.get("features"):   # nor one that turns nothing on
        value["features"] = list(row["features"])
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()


def catalog_fingerprint(rows: list[dict[str, Any]]) -> str:
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":"), default=str).encode()).hexdigest()


def _public_class(row: dict[str, Any]) -> dict[str, Any]:
    edition = class_edition(row)
    return {"id": row.get("id"), "name": row["name"], "subject": row.get("subject") or "",
            # the course edition the class studies: kept on it, or (edition_source "lessons") read from its lessons
            **({"edition": edition, "edition_source": "class" if clean_edition(row.get("edition")) else "lessons"}
               if edition else {}),
            "students": [{"email": email, **({"nickname": row["nicknames"][email]}
                          if row.get("nicknames", {}).get(email) else {})} for email in row.get("emails") or []],
            "teachers": list(row.get("teachers") or []), "content_ids": list(row.get("lessons") or []),
            "homeworks": deepcopy(row.get("homeworks") or []), "scheduled_daily_videos": deepcopy(row.get("dailies") or []),
            "meetings": deepcopy(row.get("meetings") or []), "meetings_text": meetings_text(row.get("meetings")),
            # what the class turns on for its students, e.g. tutor.morning (השיחה היומית)
            "features": class_features(row), "features_names": [CLASS_FEATURES[k] for k in class_features(row)],
            "library_sections": class_sections(row),
            "library_sections_names": [library.label(item) for item in class_sections(row) if library.has_node(item)]}


def workspace(auth: SupabaseAuth, actor: dict[str, Any]) -> dict[str, Any]:
    return {"classes": [_public_class(_normalized_row(row)) for row in visible_classes(auth, actor)],
            "scope": "developer" if is_developer(actor) else "subject" if is_subject_admin(actor) else "assigned_classes"}


def _ensure_admin(actor: dict[str, Any]) -> None:
    if not is_subject_admin(actor):
        raise TeacherOperationError("הפעולה משפיעה על כיתות נוספות או על שיוך מורים ודורשת מנהל/ת מקצוע", code="subject_admin_required", category="authorization")


def _ensure_unique_name(auth: SupabaseAuth, actor: dict[str, Any], name: str, class_id: int | None = None) -> None:
    folded = name.casefold()
    for row in visible_classes(auth, actor):
        if row.get("id") != class_id and " ".join(str(row.get("name") or "").split()).casefold() == folded:
            raise TeacherOperationError(f"כבר יש כיתה בשם {row.get('name')}", code="class_name_taken", category="conflict")


def _diff(before: dict[str, Any] | None, after: dict[str, Any] | None) -> list[dict[str, Any]]:
    keys = ("name", "subject", "edition", "emails", "nicknames", "teachers", "lessons", "homeworks", "dailies", "library_sections", "meetings", "features")
    get = lambda row, key: (row or {}).get(key) or ([] if key == "features" else (row or {}).get(key))   # none = []
    return [{"field": key, "before": deepcopy(get(before, key)), "after": deepcopy(get(after, key))}
            for key in keys if get(before, key) != get(after, key)]


def prepare_class(auth: SupabaseAuth, actor: dict[str, Any], operation: str, *, class_id: int | None = None,
                  name: str | None = None, subject: str | None = None,
                  students: list[dict[str, str]] | None = None, teachers: list[str] | None = None,
                  content_ids: list[str] | None = None, homeworks: list[dict[str, Any]] | None = None,
                  dailies: list[dict[str, Any]] | None = None, email: str = "", nickname: str = "",
                  library_sections: list[str] | None = None, meetings: list[dict[str, Any]] | None = None,
                  topic_lessons: dict[str, str] | None = None,
                  daily_video_ids: set[int] | None = None, edition: str | None = None,
                  features: list[str] | None = None, collections: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    if operation not in CLASS_OPERATIONS:
        raise TeacherOperationError("פעולת הכיתה אינה מורשית", code="class_operation_not_allowed", category="authorization")
    if operation in ADMIN_ONLY_CLASS_OPERATIONS:
        _ensure_admin(actor)
    if library_sections is not None:   # ids or Hebrew names, as a chat gives them
        try:
            library_sections = [library.resolve_node(item) for item in library_sections]
        except library.LibraryError as exc:
            raise TeacherOperationError(str(exc), code="library_section_unknown") from exc
    before = None if operation == "create_class" else _find(auth, actor, class_id)
    if operation == "delete_class":
        return {"operation": operation, "class_id": before["id"], "class_name": before["name"],
                "state": class_fingerprint(before), "preview": {"destructive": True,
                "effect": "class_configuration_removed", "accounts_deleted": False, "learning_history_deleted": False,
                "memberships_removed": len(before.get("emails") or []),
                "scheduled_items_removed": len(before.get("dailies") or [])}}
    if operation == "create_class":
        own_subject = str(actor.get("subject") or "").strip()
        chosen_subject = own_subject or " ".join(str(subject or "").split())
        legacy_manager = str(actor.get("email") or "").lower() in getattr(auth, "teachers", ())
        if not chosen_subject and not legacy_manager:
            raise TeacherOperationError("יש לבחור מקצוע לכיתה", code="class_subject_missing")
        after = {"name": name, "subject": chosen_subject, "emails": [], "nicknames": {}, "teachers": [],
                 "lessons": list(content_ids or []), "homeworks": list(homeworks or []), "dailies": list(dailies or [])}
        if edition:
            after["edition"] = edition
        if features is not None:
            after["features"] = list(features)
        if library_sections is not None:
            after["library_sections"] = list(library_sections)
        if meetings is not None:
            after["meetings"] = list(meetings)
        for student in students or []:
            student_email, student_nickname = normalize_student(student.get("email"), student.get("nickname"))
            if student_email not in after["emails"]:
                after["emails"].append(student_email)
            if student_nickname:
                after["nicknames"][student_email] = student_nickname
    else:
        after = deepcopy(before)
    if operation == "update_class":
        if name is not None: after["name"] = name
        if students is not None:
            after["emails"], after["nicknames"] = [], {}
            for item in students:
                student_email, student_nickname = normalize_student(item.get("email"), item.get("nickname"))
                if student_email not in after["emails"]: after["emails"].append(student_email)
                if student_nickname: after["nicknames"][student_email] = student_nickname
        if teachers is not None:
            _ensure_admin(actor)
            after["teachers"] = list(teachers)
        if content_ids is not None: after["lessons"] = list(content_ids)
        if homeworks is not None: after["homeworks"] = list(homeworks)
        if dailies is not None: after["dailies"] = list(dailies)
        if library_sections is not None: after["library_sections"] = list(library_sections)
        if meetings is not None: after["meetings"] = list(meetings)
        if edition is not None: after["edition"] = edition   # "" takes it off: the lessons say it again
        if features is not None and sorted(features) != sorted(before.get("features") or []):
            _ensure_admin(actor)
            after["features"] = list(features)
    elif operation in {"add_student", "remove_student", "update_student_nickname"}:
        student_email, student_nickname = normalize_student(email, nickname)
        emails = list(after.get("emails") or [])
        nicks = dict(after.get("nicknames") or {})
        if operation == "add_student":
            if student_email not in emails: emails.append(student_email)
            if student_nickname: nicks[student_email] = student_nickname
        elif operation == "remove_student":
            if student_email in (after.get("teachers") or []):
                raise TeacherOperationError("אי אפשר להסיר מורה מהכיתה דרך רשימת התלמידים", code="teacher_removal_via_students")
            if student_email not in emails: raise TeacherOperationError("התלמיד/ה אינו/ה בכיתה", code="student_not_in_class", category="not_found")
            emails.remove(student_email); nicks.pop(student_email, None)
        else:
            if student_email not in emails: raise TeacherOperationError("התלמיד/ה אינו/ה בכיתה", code="student_not_in_class", category="not_found")
            if student_nickname: nicks[student_email] = student_nickname
            else: nicks.pop(student_email, None)
        after.update(emails=emails, nicknames=nicks)
    elif operation == "set_class_content":
        after["lessons"] = list(content_ids or [])
        if edition is not None: after["edition"] = edition
    elif operation == "assign_homework": after["homeworks"] = list(homeworks or [])
    elif operation == "remove_homework": after["homeworks"] = []
    elif operation == "schedule_daily_video": after["dailies"] = list(dailies or [])
    elif operation == "unschedule_daily_video": after["dailies"] = []
    elif operation == "set_class_library_sections":
        if library_sections is None:
            raise TeacherOperationError("בחרו את מדורי הספרייה שהכיתה תראה (רשימה ריקה: אף מדור). "
                                        + library.choices(), code="library_sections_missing")
        after["library_sections"] = list(library_sections)
    elif operation == "set_class_features":
        if features is None:
            raise TeacherOperationError("בחרו מה הכיתה פותחת לתלמידים שלה (רשימה ריקה: כלום). האפשרויות: " + ", ".join(
                f"{k} ({v})" for k, v in CLASS_FEATURES.items()), code="class_features_missing")
        after["features"] = list(features)
    elif operation == "set_class_schedule":
        if meetings is None:
            raise TeacherOperationError('כתבו את מפגשי הכיתה, למשל [{"day": "רביעי", "time": "20:30"}] (רשימה ריקה: אין מפגש קבוע)',
                                        code="class_meetings_missing")
        after["meetings"] = list(meetings)
    elif operation in {"assign_class_teacher", "remove_class_teacher"}:
        teacher_email, _ = normalize_student(email)
        assigned = list(after.get("teachers") or [])
        if operation == "assign_class_teacher":
            if teacher_email not in (after.get("emails") or []):
                raise TeacherOperationError("מורה של הכיתה צריך להיות אחד מהתלמידים הרשומים בה", code="teacher_not_class_member")
            if teacher_email not in assigned: assigned.append(teacher_email)
        elif teacher_email in assigned: assigned.remove(teacher_email)
        after["teachers"] = assigned
    after = _normalized_row(after)
    if after.get("edition"):   # the class studies one edition: its lessons are all of it
        try:
            check_edition(after["edition"], after["lessons"], after["subject"] or "ערבית", collections)
        except ClassManagementError as exc:
            raise TeacherOperationError(str(exc), code="class_edition_invalid") from exc
    # only a homework this change gives is checked: one the class already had (its topic since removed from the
    # course, or its lesson since taken off) never blocks an unrelated change (its features, its schedule...)
    had = {item["topic"] for item in (before or {}).get("homeworks") or []} \
        if operation not in {"assign_homework", "set_class_content", "create_class", "update_class"} else set()
    if topic_lessons is not None and any(topic_lessons.get(item["topic"]) not in after["lessons"]
                                         for item in after["homeworks"] if item["topic"] not in had):
        raise TeacherOperationError("שיעורי הבית הם נושא מאחד משיעורי הכיתה", code="homework_topic_not_in_lessons")
    if daily_video_ids is not None and any(item["video"] not in daily_video_ids for item in after["dailies"]):
        raise TeacherOperationError("סרטון יומי אינו בספרייה", code="daily_video_not_in_library", category="not_found")
    _ensure_unique_name(auth, actor, after["name"], before.get("id") if before else None)
    return {"operation": operation, "class_id": before.get("id") if before else None,
            "class_name": after["name"], "state": class_fingerprint(before) if before else None,
            "before": before, "after": after, "preview": {"destructive": False, "changes": _diff(before, after),
            "result": _public_class(after)}}


MIGRATE_SECTIONS = ("alter table public.classes add column if not exists library_sections text[], "
                    "add column if not exists meetings jsonb not null default '[]'; notify pgrst, 'reload schema';")


def apply_class(auth: SupabaseAuth, actor: dict[str, Any], plan: dict[str, Any]) -> dict[str, Any]:
    operation = plan["operation"]
    if operation in ADMIN_ONLY_CLASS_OPERATIONS: _ensure_admin(actor)
    if operation == "delete_class":
        current = _find(auth, actor, plan["class_id"])
        if class_fingerprint(current) != plan.get("state"): raise TeacherOperationError("הכיתה השתנתה; הכינו את הפעולה מחדש", code="class_changed_since_prepare", category="conflict")
        try: auth.delete_class(current["id"])
        except AuthUnavailable as exc: raise TeacherOperationError(f"שמירת הכיתה נכשלה: {exc}", code="class_save_failed", category="upstream") from exc
        return {"operation": operation, "class_id": current["id"], "class_name": current["name"], "deleted": True}
    before = None if operation == "create_class" else _find(auth, actor, plan.get("class_id"))
    if before is not None and class_fingerprint(before) != plan.get("state"):
        raise TeacherOperationError("הכיתה השתנתה; הכינו את הפעולה מחדש", code="class_changed_since_prepare", category="conflict")
    after = _normalized_row(plan["after"])
    _ensure_unique_name(auth, actor, after["name"], before.get("id") if before else None)
    args = (before.get("id") if before else None, after["name"], after["emails"], after["nicknames"],
            after["lessons"], after["homeworks"], after["dailies"], after["subject"])
    more = {"teachers": after["teachers"],
            **({"library_sections": after["library_sections"]}
               if after.get("library_sections") is not None else {}),
            **({"meetings": after["meetings"]}   # a class that never had meetings: a table made before them takes it
               if after.get("meetings") or (before or {}).get("meetings") else {})}
    if after.get("features") or (before or {}).get("features"):   # likewise what it turns on for its students
        more["features"] = list(after.get("features") or [])
    # likewise its edition: sent when it has one, or had one (taken off)
    edition = ({"edition": after.get("edition") or ""}
               if after.get("edition") or clean_edition((before or {}).get("edition")) else {})
    try:
        try:
            auth.save_class(*args, **more, **edition)
        except TypeError:
            if not edition: raise
            auth.save_class(*args, **more)   # a store that keeps no edition (a test's): the lessons say it
    except (AuthUnavailable, ClassConflict, KeyError) as exc:
        hint = (" לטבלה classes חסרה עמודה, ורק מפתח/ת יכול להוסיף אותה. יש להריץ ב-SQL Editor של Supabase: " + MIGRATE_SECTIONS
                if "PGRST204" in str(exc) else "")   # a table made before the column: no retry will help
        raise TeacherOperationError(f"שמירת הכיתה נכשלה: {exc}.{hint}", code="class_save_failed", category="upstream") from exc
    return {"operation": operation, "class_id": before.get("id") if before else None,
            "class_name": after["name"], "result": _public_class(after)}


# a text's video (the text is its transcript): the column a table made before it lacks
MIGRATE_TEXT_VIDEO = "alter table public.texts add column if not exists video text; notify pgrst, 'reload schema';"


def _line_start(value: Any) -> float | None:
    """The second a transcript's line starts at: a number of seconds, or "m:ss.d" as it is written ("0:07.5")."""
    if isinstance(value, bool): return None
    if isinstance(value, (int, float)): seconds = float(value)
    else:
        parts = str(value).strip().split(":")
        try: seconds = sum(float(part) * 60 ** k for k, part in enumerate(reversed(parts))) if 1 <= len(parts) <= 3 else -1
        except ValueError: return None
    return round(seconds, 2) if 0 <= seconds < 6 * 3600 else None


def _text_lines(lines: Any) -> list[list[Any]]:
    """A text's lines as they are kept: [Hebrew, transliteration] each, or with the line's start in its video third
    ([Hebrew, transliteration, seconds]) on every line, the starts never going back."""
    bad = TeacherOperationError("שורות הטקסט אינן תקינות או אינן תואמות", code="text_lines_invalid")
    if not isinstance(lines, list) or not lines or len(lines) > 200: raise bad
    out: list[list[Any]] = []
    for line in lines:
        if not isinstance(line, list) or len(line) not in (2, 3) or not all(isinstance(v, str) and v.strip() for v in line[:2]):
            raise bad
        out.append([line[0].strip(), line[1].strip(), *([_line_start(line[2])] if len(line) == 3 else [])])
    timed = [line[2] for line in out if len(line) == 3]
    if timed and (len(timed) != len(out) or None in timed or any(b < a for a, b in zip(timed, timed[1:]))):
        raise TeacherOperationError("זמני השורות אינם תקינים: צריך זמן התחלה לכל שורה (שניות, או דקות:שניות), בסדר עולה",
                                    code="text_line_times_invalid")
    return out


def _content_rows(auth: SupabaseAuth, kind: str) -> list[dict[str, Any]]:
    try:
        if kind == "daily_video": return list(auth.level_videos("dailies", fresh=True))
        method = getattr(auth, {"lesson_video": "videos", "lesson_text": "texts",
                                "lesson_station": "stations"}.get(kind, ""), None)
        if not callable(method):
            raise AttributeError(f"storage adapter has no callable {kind} reader")
        return list(method(fresh=True))
    except (AuthUnavailable, AttributeError, TypeError) as exc:
        raise TeacherOperationError(f"התוכן אינו זמין: {exc}", code="content_unavailable", category="upstream") from exc


def public_content(auth: SupabaseAuth, actor: dict[str, Any]) -> dict[str, Any]:
    if not is_subject_admin(actor): return {"daily_videos": [], "lesson_videos": [], "lesson_texts": [], "lesson_stations": []}
    def clean(row: dict[str, Any], fields: tuple[str, ...]) -> dict[str, Any]:
        return {field: deepcopy(row.get(field)) for field in fields if field in row}
    return {"daily_videos": [clean(row, ("id", "level", "title", "url")) for row in _content_rows(auth, "daily_video")],
            "lesson_videos": [clean(row, ("id", "lesson", "title", "url", "pos", "ord")) for row in _content_rows(auth, "lesson_video")],
            "lesson_texts": [{**clean(row, ("id", "lesson", "title", "voices", "video", "pos", "ord"))}
                             for row in _content_rows(auth, "lesson_text")],
            "lesson_stations": [clean(row, ("id", "lesson", "kind", "title", "body", "pos", "ord"))
                                for row in (_content_rows(auth, "lesson_station")
                                            if callable(getattr(auth, "stations", None)) else [])]}


def _lesson_content(auth: SupabaseAuth) -> list[dict[str, Any]]:
    """Every video, text and station a lesson has, each marked with its table (`_table`)."""
    return ([{**row, "_table": "videos"} for row in _content_rows(auth, "lesson_video")] +
            [{**row, "_table": "texts"} for row in _content_rows(auth, "lesson_text")] +
            [{**row, "_table": "stations"} for row in (_content_rows(auth, "lesson_station")
                                                      if callable(getattr(auth, "stations", None)) else [])])   # a store from before stations has none


def prepare_content(auth: SupabaseAuth, actor: dict[str, Any], operation: str, *, item_id: int | None = None,
                    title: str = "", url: str = "", level: str = "", lesson: str = "",
                    lines: list[list[str]] | None = None, voices: list[str] | None = None,
                    pos: int = 0, ord: int = 0, ordered_items: list[dict[str, Any]] | None = None,
                    normalize_url=None, allowed_lessons: set[str] | None = None,
                    allowed_levels: set[str] | None = None, allowed_voices: set[str] | None = None,
                    lesson_topic_counts: dict[str, int] | None = None, station_kind: str = "",
                    body: str = "") -> dict[str, Any]:
    if operation not in CONTENT_OPERATIONS: raise TeacherOperationError("פעולת התוכן אינה מורשית", code="content_operation_not_allowed", category="authorization")
    _ensure_admin(actor)
    kind = ("lesson_content" if operation == "reorder_lesson_content" else
            "daily_video" if "daily_video" in operation else
            "lesson_video" if "lesson_video" in operation else
            "lesson_station" if "lesson_station" in operation else "lesson_text")
    rows = _lesson_content(auth) if kind == "lesson_content" else _content_rows(auth, kind)
    state = catalog_fingerprint(rows)
    current = next((row for row in rows if row.get("id") == item_id), None) if item_id else None
    if operation.startswith(("update_", "delete_")) and current is None: raise TeacherOperationError("פריט התוכן לא נמצא", code="content_item_not_found", category="not_found")
    if kind.endswith("video") and not operation.startswith("delete_"):
        clean_title = library.normalize_title(title or (current or {}).get("title"))
        clean_url = (normalize_url(url) if url and normalize_url else str(url or (current or {}).get("url") or ""))
        if not clean_url: raise TeacherOperationError("צריך קישור לסרטון", code="video_url_missing")
        item = {**(current or {}), "title": clean_title, "url": clean_url}
        if kind == "daily_video": item["level"] = level or item.get("level") or ""
        else: item.update(lesson=lesson or item.get("lesson") or "", pos=int(pos), ord=int(ord))
    elif kind == "lesson_text" and not operation.startswith("delete_"):
        clean_title = library.normalize_title(title or (current or {}).get("title"))
        clean_lines = _text_lines(deepcopy(lines if lines is not None else (current or {}).get("lines") or []))
        item = {**(current or {}), "title": clean_title, "lesson": lesson or (current or {}).get("lesson") or "",
                "lines": clean_lines,
                "voices": list(voices if voices is not None else (current or {}).get("voices") or []),
                "pos": int(pos), "ord": int(ord)}
        if url:   # the video the text is the transcript of; without one, an updated text keeps the one it has
            try:
                item["video"] = normalize_url(url) if normalize_url else str(url)
            except library.LibraryError as exc:
                raise TeacherOperationError(str(exc), code="video_url_invalid") from exc
        if len(item["lines"][0]) == 3 and not item.get("video"):
            raise TeacherOperationError("זמני שורות ניתנים רק לטקסט שיש לו סרטון", code="text_line_times_without_video")
        item["rule_read_words"] = text_phrases("", item["lines"])[1]
        item["line_count"], item["timed_lines"] = len(item["lines"]), len(item["lines"][0]) == 3
    elif kind == "lesson_station" and not operation.startswith("delete_"):
        try:
            clean_kind, clean_title, clean_body = stations.clean_station(
                station_kind or (current or {}).get("kind"), title or (current or {}).get("title"),
                body or (current or {}).get("body"))
        except ValueError as exc:
            raise TeacherOperationError(str(exc), code="station_invalid") from exc
        item = {**(current or {}), "kind": clean_kind, "title": clean_title, "body": clean_body,
                "lesson": lesson or (current or {}).get("lesson") or "", "pos": int(pos), "ord": int(ord)}
    else: item = current
    if operation == "reorder_lesson_content":
        allowed = {(row["_table"], int(row["id"])) for row in rows}
        proposed = ordered_items or []
        if not proposed or any((str(row.get("kind")), row.get("id")) not in allowed or
                               not isinstance(row.get("pos"), int) or not isinstance(row.get("ord"), int)
                               for row in proposed):
            raise TeacherOperationError("סדר תוכן השיעור אינו תקין", code="lesson_order_invalid")
    if item and kind == "daily_video" and allowed_levels is not None and item.get("level") not in allowed_levels:
        raise TeacherOperationError("שלב הסרטון היומי אינו תקין", code="daily_video_level_invalid")
    if item and kind in {"lesson_video", "lesson_text", "lesson_station"} and allowed_lessons is not None and item.get("lesson") not in allowed_lessons:
        raise TeacherOperationError("התוכן משויך לשיעור שאינו זמין", code="content_lesson_unavailable")
    if item and kind == "lesson_text" and allowed_voices is not None:
        item_voices = item.get("voices") or []
        if item_voices and (len(item_voices) != 2 or not set(item_voices) <= allowed_voices):
            raise TeacherOperationError("לשיחה בוחרים שני קולות מהרשימה", code="dialogue_voices_invalid")
    if item and kind in {"lesson_video", "lesson_text", "lesson_station"}:
        maximum = (lesson_topic_counts or {}).get(item.get("lesson"))
        if item.get("pos", 0) < 0 or (maximum is not None and item.get("pos", 0) > maximum):
            raise TeacherOperationError("מיקום התוכן בשיעור אינו תקין", code="lesson_position_invalid")
    destructive = operation.startswith("delete_")
    preview = {"destructive": destructive, "operation": operation, "target": {key: item.get(key) for key in
               ("id", "title", "lesson", "level", "pos", "ord", "video", "line_count", "timed_lines", "rule_read_words",
                "kind", "body") if item and key in item and
               (key != "video" or item[key])}}
    if destructive: preview.update(effect="shared_content_removed", accounts_deleted=False, learning_history_deleted=False)
    if kind == "lesson_text" and item and item.get("video") and destructive:   # a video's transcript: what goes with it
        preview["removed_with_it"] = ["its station on the path, with its video", "its subtitles",
                                      "the pressable words read from its transcript"]
    if kind == "lesson_station" and item and destructive:
        preview["removed_with_it"] = ["its station on the path", "what students did at it (presses, recordings' rows)"]
    if kind == "lesson_station" and item and item.get("kind") in ("action", "record") and not destructive:
        preview["sends_to_webhook"] = ("each student's press, once" if item["kind"] == "action" else
                                       "each student's recording, with a private link to hear it")
    return {"operation": operation, "kind": kind, "item_id": item_id, "state": state, "item": item,
            "ordered_items": deepcopy(ordered_items or []), "preview": preview}


def apply_content(auth: SupabaseAuth, actor: dict[str, Any], plan: dict[str, Any]) -> dict[str, Any]:
    _ensure_admin(actor)
    operation, kind = plan["operation"], plan["kind"]
    current_rows = _lesson_content(auth) if kind == "lesson_content" else _content_rows(auth, kind)
    if catalog_fingerprint(current_rows) != plan["state"]:
        raise TeacherOperationError("קטלוג התוכן השתנה; הכינו את הפעולה מחדש", code="content_changed_since_prepare", category="conflict")
    item = plan.get("item") or {}
    try:
        if kind == "daily_video":
            if operation == "create_daily_video": auth.add_level_video("dailies", item["level"], item["title"], item["url"])
            elif operation == "update_daily_video":
                if hasattr(auth, "update_level_video"):
                    auth.update_level_video("dailies", plan["item_id"], level=item["level"],
                                            title=item["title"], url=item["url"])
                else:
                    auth.rename_level_video("dailies", plan["item_id"], item["title"])
            elif operation == "delete_daily_video": auth.delete_level_video("dailies", plan["item_id"])
        elif kind == "lesson_video":
            if operation == "create_lesson_video": auth.add_video(item["lesson"], item["title"], item["url"], item["pos"], item["ord"])
            elif operation == "delete_lesson_video": auth.delete_video(plan["item_id"])
            elif operation == "update_lesson_video":
                if not hasattr(auth, "update_video"): raise TeacherOperationError("עדכון סרטון קיים אינו נתמך באחסון", code="video_update_unsupported", category="upstream")
                auth.update_video(plan["item_id"], item)
        elif kind == "lesson_text":
            if operation == "create_lesson_text":
                auth.add_text(item["lesson"], item["title"], item["voices"], item["lines"], item["pos"], item["ord"],
                              **({"video": item["video"]} if item.get("video") else {}))
            elif operation == "delete_lesson_text": auth.delete_text(plan["item_id"])
            elif operation == "update_lesson_text":
                if not hasattr(auth, "update_text"): raise TeacherOperationError("עדכון טקסט קיים אינו נתמך באחסון", code="text_update_unsupported", category="upstream")
                auth.update_text(plan["item_id"], item)
        elif kind == "lesson_station":
            if operation == "create_lesson_station":
                auth.add_station(item["lesson"], item["kind"], item["title"], item["body"], item["pos"], item["ord"])
            elif operation == "delete_lesson_station": auth.delete_station(plan["item_id"])
            elif operation == "update_lesson_station": auth.update_station(plan["item_id"], item)
        if operation == "reorder_lesson_content":
            auth.place([(str(row["kind"]), int(row["id"]), int(row["pos"]), int(row["ord"]))
                        for row in plan.get("ordered_items") or []])
    except (AuthUnavailable, KeyError, AttributeError) as exc:
        hint = (" לטבלה texts חסרה העמודה video, ורק מפתח/ת יכול להוסיף אותה. יש להריץ ב-SQL Editor של Supabase: " + MIGRATE_TEXT_VIDEO
                if kind == "lesson_text" and item.get("video") and "PGRST204" in str(exc) else "")   # a table made before texts had videos
        raise TeacherOperationError(f"שמירת התוכן נכשלה: {exc}.{hint}" if hint else f"שמירת התוכן נכשלה: {exc}",
                                    code="content_save_failed", category="upstream") from exc
    return {"operation": operation, "item_id": plan.get("item_id"), "title": item.get("title"), "published": True}
