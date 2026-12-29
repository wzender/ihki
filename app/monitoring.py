"""Read-only, privacy-preserving monitoring shared by MCP callers."""
from __future__ import annotations

import hashlib
import math
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Literal
from zoneinfo import ZoneInfo

from .access import has_permission
from .auth import AuthUnavailable, OPERATIONAL_ERROR_CATEGORIES
from .class_management import ClassManagementError, visible_classes


LOCAL_TZ = ZoneInfo("Asia/Jerusalem")
MAX_DAYS = 90
INTERVALS = frozenset({"day", "week", "month"})
STATUSES = frozenset({"healthy", "degraded", "unavailable", "not_configured"})
SUCCESS_SCORE = 75
MIN_DIFFICULTY_STUDENTS = 3
MIN_DIFFICULTY_ATTEMPTS = 5
MAX_DIFFICULTY_RESULTS = 20
MAX_ANALYTICS_RESULTS = 50
EXERCISE_TYPES = frozenset({"pronunciation", "verb", "game", "other"})
CURRENT_ACTIVITY_WINDOWS = frozenset({5, 15})
HOURLY_BREAKDOWNS = frozenset({"hour_of_day", "date_hour"})
FLAG_STATUSES = frozenset({"pending", "confirmed", "rejected", "fixed"})
FLAG_CATEGORIES = frozenset({"recognition", "valid_variant", "alternative_answer", "noise", "other"})


class MonitoringError(ValueError):
    """A safe monitoring error suitable for returning through MCP."""


class MonitoringUnavailable(MonitoringError):
    pass


def _date(value: object, label: str) -> date:
    if not isinstance(value, str):
        raise MonitoringError(f"{label} חייב להיות תאריך בפורמט YYYY-MM-DD")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise MonitoringError(f"{label} חייב להיות תאריך בפורמט YYYY-MM-DD") from exc
    if parsed.isoformat() != value:
        raise MonitoringError(f"{label} חייב להיות תאריך בפורמט YYYY-MM-DD")
    return parsed


def validate_range(from_date: object, to_date: object, interval: object,
                   *, today: date | None = None) -> tuple[date, date, str]:
    start, end = _date(from_date, "from_date"), _date(to_date, "to_date")
    current = today or datetime.now(LOCAL_TZ).date()
    if interval not in INTERVALS:
        raise MonitoringError("interval חייב להיות day, week או month")
    if start > end:
        raise MonitoringError("from_date חייב להיות לפני או שווה ל-to_date")
    if start > current or end > current:
        raise MonitoringError("אי אפשר לבקש טווח עתידי")
    if (end - start).days + 1 > MAX_DAYS:
        raise MonitoringError("אפשר לבקש עד 90 ימים")
    return start, end, str(interval)


def _scope(auth: Any, actor: dict[str, Any], class_id: int | None) -> tuple[list[dict], dict[str, Any]]:
    if not has_permission(actor, "management.access"):
        raise MonitoringError("אין הרשאת ניהול")
    try:
        classes = visible_classes(auth, actor, fresh=True)
    except ClassManagementError as exc:
        raise MonitoringUnavailable("נתוני הפעילות אינם זמינים") from exc
    if class_id is not None:
        if not isinstance(class_id, int) or isinstance(class_id, bool) or class_id <= 0:
            raise MonitoringError("מזהה הכיתה אינו תקין")
        selected = [row for row in classes if row.get("id") == class_id]
        if not selected:
            raise MonitoringError("הכיתה אינה זמינה")
        row = selected[0]
        return selected, {"class_id": row["id"], "class_name": row.get("name", "")}
    return classes, {"class_id": None, "class_name": "כל הכיתות המורשות"}


def _scoped_user_ids(auth: Any, classes: list[dict]) -> set[str]:
    emails = {str(email).strip().lower() for row in classes for email in row.get("emails", ()) if email}
    if not emails:
        return set()
    users = auth.users()
    return {str(user["id"]) for user in users
            if str(user.get("email") or "").strip().lower() in emails and user.get("id")}


def _stamp(value: object) -> datetime:
    text = str(value or "").replace("Z", "+00:00")
    parsed = datetime.fromisoformat(text)
    return (parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)).astimezone(LOCAL_TZ)


def _period_key(day: date, interval: str) -> date:
    if interval == "day":
        return day
    if interval == "week":
        return day - timedelta(days=day.weekday())
    return day.replace(day=1)


def activity_timeseries(auth: Any, actor: dict[str, Any], *, from_date: object, to_date: object,
                        interval: object = "day", class_id: int | None = None,
                        today: date | None = None) -> dict[str, Any]:
    start, end, clean_interval = validate_range(from_date, to_date, interval, today=today)
    classes, scope = _scope(auth, actor, class_id)
    try:
        user_ids = _scoped_user_ids(auth, classes)
        since = datetime.combine(start, time.min, LOCAL_TZ).astimezone(timezone.utc)
        raw = auth.scoped_activity(user_ids, since, 60)
    except (AuthUnavailable, AttributeError, KeyError, TypeError) as exc:
        raise MonitoringUnavailable("נתוני הפעילות אינם זמינים") from exc

    keys: list[date] = []
    cursor = start
    while cursor <= end:
        key = _period_key(cursor, clean_interval)
        if not keys or keys[-1] != key:
            keys.append(key)
        cursor += timedelta(days=1)
    grouped = {key: {"date": key.isoformat(), "attempts": 0, "peak_active_students": 0} for key in keys}
    for item in raw.get("buckets", ()) if isinstance(raw, dict) else ():
        try:
            local_day = _stamp(item.get("bucket")).date()
            if not start <= local_day <= end:
                continue
            bucket = grouped.get(_period_key(local_day, clean_interval))
            if bucket is None:
                continue
            bucket["attempts"] += max(0, int(item.get("attempts") or 0))
            bucket["peak_active_students"] = max(
                bucket["peak_active_students"], max(0, int(item.get("active_students") or 0)))
        except (TypeError, ValueError, OverflowError):
            continue

    if not isinstance(raw, dict) or not isinstance(raw.get("summary"), dict):
        raise MonitoringUnavailable("נתוני הפעילות השעתיים אינם זמינים")
    summary = raw["summary"]
    safe_summary = {key: max(0, int(summary.get(key) or 0))
                    for key in ("attempts", "active_students", "returning_students", "active_days")}
    return {**scope, "from_date": start.isoformat(), "to_date": end.isoformat(),
            "interval": clean_interval, "series": list(grouped.values()), "summary": safe_summary}


def error_summary(auth: Any, actor: dict[str, Any], *, from_date: object, to_date: object,
                  category: object = None, today: date | None = None,
                  checked_at: datetime | None = None) -> dict[str, Any]:
    """Return global enum-only operational aggregates, never individual telemetry rows."""
    if not has_permission(actor, "management.access"):
        raise MonitoringError("אין הרשאת ניהול")
    start, end, _ = validate_range(from_date, to_date, "day", today=today)
    if category is not None and category not in OPERATIONAL_ERROR_CATEGORIES:
        raise MonitoringError("category אינה קטגוריית שגיאה נתמכת")
    since = datetime.combine(start, time.min, LOCAL_TZ).astimezone(timezone.utc)
    until = datetime.combine(end + timedelta(days=1), time.min, LOCAL_TZ).astimezone(timezone.utc)
    try:
        rows = auth.operational_error_summary(since, until, category)
    except (AuthUnavailable, AttributeError, KeyError, TypeError, ValueError) as exc:
        raise MonitoringUnavailable("נתוני השגיאות התפעוליות אינם זמינים") from exc

    categories = [category] if category else sorted(OPERATIONAL_ERROR_CATEGORIES)
    by_day: dict[date, dict[str, int]] = {}
    cursor = start
    while cursor <= end:
        by_day[cursor] = {name: 0 for name in categories}
        cursor += timedelta(days=1)
    database_read_at = None
    for row in rows if isinstance(rows, list) else []:
        try:
            day = date.fromisoformat(str(row["local_date"]))
            name = str(row["category"])
            count = max(0, int(row.get("errors") or 0))
            if day in by_day and name in by_day[day]:
                by_day[day][name] += count
            database_read_at = database_read_at or _activity_stamp(row.get("database_read_at"))
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
    counts = {name: sum(day[name] for day in by_day.values()) for name in categories}
    checked = (checked_at or database_read_at or datetime.now(timezone.utc)).astimezone(timezone.utc)
    total = sum(counts.values())
    return {
        "status": "no_activity" if total == 0 else "complete",
        "from_date": start.isoformat(), "to_date": end.isoformat(), "category": category,
        "timezone": "Asia/Jerusalem", "checked_at": _utc_iso(checked),
        "source": "structured_operational_telemetry", "retention_days": 90,
        "capture_semantics": "best_effort_lower_bound",
        "limitations": ("Counts include only failures observed by the server. Missing client polls and failures "
                        "during telemetry persistence outages may be absent."),
        "total_errors": total, "counts_by_category": counts,
        "series": [{"date": day.isoformat(), "total_errors": sum(values.values()),
                    "counts_by_category": values} for day, values in by_day.items()],
    }


def hourly_activity(auth: Any, actor: dict[str, Any], *, from_date: object, to_date: object,
                    class_id: int | None = None, breakdown: object = "hour_of_day",
                    timezone_name: object = "Asia/Jerusalem", today: date | None = None,
                    read_at: datetime | None = None) -> dict[str, Any]:
    """Return scoped hourly persisted-practice aggregates with non-composable suppression."""
    if breakdown not in HOURLY_BREAKDOWNS:
        raise MonitoringError("breakdown חייב להיות hour_of_day או date_hour")
    if not isinstance(timezone_name, str):
        raise MonitoringError("timezone חייב להיות אזור זמן תקין של IANA")
    try:
        selected_tz = ZoneInfo(timezone_name)
    except (KeyError, ValueError):
        raise MonitoringError("timezone חייב להיות אזור זמן תקין של IANA") from None
    start, end, _ = validate_range(from_date, to_date, "day",
                                   today=today or datetime.now(selected_tz).date())
    classes, scope = _scope(auth, actor, class_id)
    since = datetime.combine(start, time.min, selected_tz).astimezone(timezone.utc)
    until = datetime.combine(end + timedelta(days=1), time.min, selected_tz).astimezone(timezone.utc)
    checked = (read_at or datetime.now(timezone.utc)).astimezone(timezone.utc)
    try:
        user_ids = _scoped_user_ids(auth, classes)
        raw = auth.scoped_hourly_activity(user_ids, since, until, str(breakdown), timezone_name)
    except (AuthUnavailable, AttributeError, KeyError, TypeError) as exc:
        raise MonitoringUnavailable("נתוני הפעילות השעתיים אינם זמינים; יש להחיל את מיגרציית hourly activity") from exc

    summary = raw.get("summary") if isinstance(raw, dict) and isinstance(raw.get("summary"), dict) else {}
    try:
        missing = max(0, int(summary.get("missing_timestamps") or 0))
    except (TypeError, ValueError, OverflowError):
        missing = 0
    database_stamp = _activity_stamp(summary.get("database_read_at")) or checked
    base = {**scope, "from_date": start.isoformat(), "to_date": end.isoformat(),
            "breakdown": breakdown, "timezone": timezone_name, "days_included": (end - start).days + 1,
            "database_read_at": _utc_iso(database_stamp), "source": "persisted_attempts",
            "privacy_threshold": {"minimum_students": MIN_DIFFICULTY_STUDENTS,
                                  "minimum_attempts": MIN_DIFFICULTY_ATTEMPTS},
            "interpretation": ("These figures count persisted practice attempts, not general app visits or proof "
                               "that students were online. A peak practice hour is only a hypothesis for reminder "
                               "timing, not evidence that it is the best notification time."),
            "distinct_count_note": ("Period distinct students are computed directly across the period; hourly "
                                    "distinct counts are never summed or averaged."),
            "period_denominator": {"calendar_days": (end - start).days + 1,
                                   "average_attempts_per_calendar_day_denominator": (end - start).days + 1}}
    if missing:
        return {**base, "status": "unavailable", "reason": "missing_or_unreliable_attempt_timestamps",
                "buckets": [], "summary": {"status": "unavailable"}}

    parsed_by_key: dict[tuple, dict[str, Any]] = {}
    invalid_bucket = False
    for row in raw.get("buckets", ()) if isinstance(raw, dict) else ():
        try:
            attempts = max(0, int(row.get("attempts") or 0))
            students = max(0, int(row.get("active_students") or 0))
            if breakdown == "date_hour":
                utc_stamp = _activity_stamp(row["utc_hour_start"])
                if utc_stamp is None:
                    continue
                local_stamp = utc_stamp.astimezone(selected_tz)
                offset = local_stamp.strftime("%z")
                label = {"date": local_stamp.date().isoformat(), "hour": local_stamp.hour,
                         "utc_offset": offset[:3] + ":" + offset[3:],
                         "utc_hour_start": _utc_iso(utc_stamp)}
            else:
                label = {"hour": int(row["local_hour"])}
        except (KeyError, TypeError, ValueError, OverflowError):
            invalid_bucket = True
            continue
        visible = attempts == 0 or (attempts >= MIN_DIFFICULTY_ATTEMPTS and students >= MIN_DIFFICULTY_STUDENTS)
        key = ((label["utc_hour_start"],) if breakdown == "date_hour" else (label["hour"],))
        parsed_by_key[key] = {**label, "status": "complete" if visible else "suppressed",
                              **({"attempts": attempts, "distinct_active_students": students} if visible else
                                 {"reason": "privacy_threshold"})}

    if invalid_bucket:
        return {**base, "status": "unavailable", "reason": "missing_or_unreliable_attempt_timestamps",
                "buckets": [], "summary": {"status": "unavailable"}}

    parsed: list[dict[str, Any]] = []
    if breakdown == "hour_of_day":
        for hour in range(24):
            parsed.append(parsed_by_key.get((hour,), {"hour": hour, "status": "complete", "attempts": 0,
                                                       "distinct_active_students": 0}))
    else:
        cursor = since
        while cursor < until:
            local = cursor.astimezone(selected_tz)
            utc_key = _utc_iso(cursor)
            offset = local.strftime("%z")
            parsed.append(parsed_by_key.get((utc_key,), {
                "date": local.date().isoformat(), "hour": local.hour,
                "utc_offset": offset[:3] + ":" + offset[3:], "utc_hour_start": utc_key,
                "status": "complete", "attempts": 0, "distinct_active_students": 0}))
            cursor += timedelta(hours=1)

    try:
        total_attempts = max(0, int(summary.get("attempts") or 0))
        total_students = max(0, int(summary.get("active_students") or 0))
    except (TypeError, ValueError, OverflowError):
        raise MonitoringUnavailable("נתוני הפעילות השעתיים אינם זמינים") from None
    suppressed = any(row["status"] == "suppressed" for row in parsed)
    if total_attempts == 0:
        summary_out = {"status": "no_activity", "total_attempts": 0, "distinct_active_students": 0,
                       "average_attempts_per_calendar_day": 0.0,
                       "peak_by_attempts": [], "peak_by_distinct_active_students": []}
    elif suppressed or total_attempts < MIN_DIFFICULTY_ATTEMPTS or total_students < MIN_DIFFICULTY_STUDENTS:
        summary_out = {"status": "suppressed", "reason": "privacy_threshold"}
    else:
        visible = [row for row in parsed if row["status"] == "complete"]
        max_attempts = max((row["attempts"] for row in visible), default=0)
        max_students = max((row["distinct_active_students"] for row in visible), default=0)
        clean = lambda row: {key: value for key, value in row.items() if key not in {"status", "attempts", "distinct_active_students"}}
        summary_out = {"status": "complete", "total_attempts": total_attempts,
                       "distinct_active_students": total_students,
                       "average_attempts_per_calendar_day": round(total_attempts / base["days_included"], 2),
                       "peak_by_attempts": {"attempts": max_attempts,
                                            "hours": [clean(row) for row in visible
                                                      if row["attempts"] == max_attempts]},
                       "peak_by_distinct_active_students": {
                           "distinct_active_students": max_students,
                           "hours": [clean(row) for row in visible
                                     if row["distinct_active_students"] == max_students]}}
    overall_status = ("no_activity" if total_attempts == 0 else
                      "suppressed" if summary_out["status"] == "suppressed" else "complete")
    return {**base, "status": overall_status,
            "buckets": parsed, "summary": summary_out}


def _utc_iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _activity_stamp(value: object) -> datetime | None:
    try:
        return _stamp(value).astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return None


def current_activity(auth: Any, actor: dict[str, Any], *, window_minutes: object = 5,
                     class_id: int | None = None, checked_at: datetime | None = None,
                     live_store: Any = None) -> dict[str, Any]:
    """Return scoped aggregate recency without treating recent attempts as presence."""
    if (not isinstance(window_minutes, int) or isinstance(window_minutes, bool)
            or window_minutes not in CURRENT_ACTIVITY_WINDOWS):
        raise MonitoringError("window_minutes חייב להיות 5 או 15")
    now = checked_at or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    now = now.astimezone(timezone.utc)
    classes, scope = _scope(auth, actor, class_id)
    try:
        user_ids = _scoped_user_ids(auth, classes)
        since = now - timedelta(minutes=window_minutes)
        rows, truncated = auth.scoped_attempts(user_ids, since, now + timedelta(microseconds=1))
    except (AuthUnavailable, AttributeError, KeyError, TypeError) as exc:
        raise MonitoringUnavailable("נתוני הפעילות אינם זמינים") from exc
    if truncated:
        raise MonitoringError("יש יותר מדי אירועים בחלון. נסו חלון קצר יותר.")

    events: dict[str, tuple[str, datetime]] = {}
    for index, row in enumerate(rows if isinstance(rows, list) else []):
        user_id = str(row.get("user_id") or "") if isinstance(row, dict) else ""
        stamp = _activity_stamp(row.get("created_at")) if isinstance(row, dict) else None
        if not user_id or user_id not in user_ids or stamp is None or not since <= stamp <= now:
            continue
        event_id = str(row.get("id") or f"row-{index}")
        events.setdefault(event_id, (user_id, stamp))

    attempts = len(events)
    learners = len({user_id for user_id, _ in events.values()})
    checked_iso = _utc_iso(now)
    threshold = {"minimum_students": MIN_DIFFICULTY_STUDENTS,
                 "minimum_attempts": MIN_DIFFICULTY_ATTEMPTS}
    recent: dict[str, Any] = {
        "source": "persisted_attempts", "window_minutes": window_minutes,
        "checked_at": checked_iso, "collection_delay_seconds": None,
        "update_semantics": "current_as_of_database_read",
        "presence_claim": False,
    }
    last_practice: dict[str, Any] = {"source": "persisted_attempts", "checked_at": checked_iso}
    if not events:
        recent["status"] = "no_activity"
        last_practice.update(status="no_data", reason_code="no_observation_in_window")
    elif learners < MIN_DIFFICULTY_STUDENTS or attempts < MIN_DIFFICULTY_ATTEMPTS:
        recent["status"] = "suppressed"
        last_practice.update(status="suppressed", reason_code="privacy_threshold")
    else:
        latest = max(stamp for _, stamp in events.values())
        recent.update(status="complete", students_with_activity=learners, attempts=attempts)
        last_practice.update(
            status="complete", event_type="practice_attempt", timestamp=_utc_iso(latest),
            local_timestamp=latest.astimezone(LOCAL_TZ).isoformat(), timezone="Asia/Jerusalem",
            elapsed_seconds=max(0, int((now - latest).total_seconds())),
        )
    live_presence: dict[str, Any] = {
        "status": "unavailable", "reason_code": "no_active_live_session",
        "source": "live_session_heartbeat", "checked_at": checked_iso,
    }
    if live_store is not None:
        try:
            summary = live_store.presence_summary({int(row["id"]) for row in classes if row.get("id") is not None})
            if summary.get("active_session"):
                active = max(0, int(summary.get("active_users") or 0))
                live_presence = {
                    "status": "suppressed" if len(user_ids) < MIN_DIFFICULTY_STUDENTS or active in {1, 2}
                    else "complete",
                    "source": "live_session_heartbeat", "checked_at": checked_iso,
                    "heartbeat_ttl_seconds": max(1, int(summary.get("heartbeat_ttl_seconds") or 20)),
                    "ephemeral": True,
                    "definition": "heartbeat_received_within_ttl",
                }
                if live_presence["status"] == "complete":
                    live_presence["active_users"] = active
                else:
                    live_presence["reason_code"] = "privacy_threshold"
        except (AttributeError, KeyError, TypeError, ValueError):
            live_presence = {
                "status": "unavailable", "reason_code": "live_source_unavailable",
                "source": "live_session_heartbeat", "checked_at": checked_iso,
            }
    return {
        **scope, "status": recent["status"], "checked_at": checked_iso,
        "timezone": "Asia/Jerusalem", "privacy_threshold": threshold,
        "recent_practice": recent,
        "live_presence": live_presence,
        "last_practice_activity": last_practice,
        "last_application_activity": {
            "status": "unavailable", "reason_code": "not_collected",
            "checked_at": checked_iso,
            "note": "General application activity is not stored; missing practice does not imply no app use.",
        },
    }


def _exercise_id(category: str, phrase: str) -> str:
    return hashlib.sha256(f"{category}\0{phrase}".encode()).hexdigest()[:12]


def _catalog() -> dict[str, dict[str, Any]]:
    try:
        from .phrases import CATEGORIES, GAMES
        categories = {str(row["id"]): row for row in [*CATEGORIES, *GAMES]}
    except (ImportError, KeyError, TypeError):
        categories = {}
    return categories


def _metadata(category: str, phrase: str) -> dict[str, Any]:
    row = _catalog().get(category, {})
    unit = str(row.get("unit") or "")
    if category == "verb-game" or "פועל" in unit:
        kind = "verb"
    elif row.get("bubble") or category.startswith("game-"):
        kind = "game"
    elif row:
        kind = "pronunciation"
    else:
        kind = "other"
    return {"exercise_id": _exercise_id(category, phrase), "exercise_name": phrase,
            "exercise_type": kind, "topic": row.get("name"), "lesson": row.get("lesson")}


def normalize_attempts(rows: list[dict]) -> list[dict[str, Any]]:
    normalized = []
    for row in rows:
        try:
            user_id, category = str(row.get("user_id") or "").strip(), str(row.get("cat") or "").strip()
            phrase = " ".join(str(row.get("phrase") or "").split())
            score = float(row.get("score"))
            stamp = _stamp(row.get("created_at"))
            if not user_id or not category or not phrase or not math.isfinite(score):
                continue
            score = max(0.0, min(100.0, score))
            issues = []
            for issue in row.get("issues") or []:
                if not isinstance(issue, dict):
                    continue
                expected = str(issue.get("expected") or "").strip()[:20]
                heard = str(issue.get("heard") or "").strip()[:20]
                if not expected:
                    continue
                word = issue.get("word")
                issues.append({"expected": expected, "heard": heard,
                               "word": word if isinstance(word, int) and not isinstance(word, bool) else None,
                               "score": issue.get("score")})
            normalized.append({"id": int(row.get("id") or 0),
                               "attempt_id": str(row.get("attempt_id") or "").strip() or None,
                               "user_id": user_id,
                               "category": category, "phrase": phrase, "score": score,
                               "unrelated": bool(row.get("unrelated")), "stamp": stamp,
                               "local_date": stamp.date(), "issues": issues,
                               "model": str(row.get("model") or ""),
                               "version": str(row.get("version") or ""),
                               **_metadata(category, phrase)})
        except (TypeError, ValueError, OverflowError):
            continue
    return normalized


def _threshold(value: object, *, default: int = MIN_DIFFICULTY_ATTEMPTS) -> int:
    if value is None:
        return max(MIN_DIFFICULTY_ATTEMPTS, default)
    if not isinstance(value, int) or isinstance(value, bool) or value < 1 or value > 10_000:
        raise MonitoringError("min_attempts חייב להיות מספר בין 1 ל-10000")
    return max(MIN_DIFFICULTY_ATTEMPTS, value if value is not None else default)


def _exercise_metrics(items: list[dict[str, Any]]) -> dict[str, Any]:
    students: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in items:
        students[item["user_id"]].append(item)
    successes = sum(not item["unrelated"] and item["score"] >= SUCCESS_SCORE for item in items)
    first_success, never, changes = [], 0, []
    for learner_items in students.values():
        ordered = sorted(learner_items, key=lambda item: (item["stamp"], item["id"]))
        succeeded = [at for at, item in enumerate(ordered, 1)
                     if not item["unrelated"] and item["score"] >= SUCCESS_SCORE]
        if succeeded:
            first_success.append(succeeded[0])
        else:
            never += 1
        if len(ordered) >= 2:
            changes.append(ordered[-1]["score"] - ordered[0]["score"])
    count, learners = len(items), len(students)
    return {"total_attempts": count, "unique_students": learners,
            "successful_attempts": successes,
            "success_rate": round(successes * 100 / count, 1) if count else None,
            "average_attempts_per_student": round(count / learners, 2) if learners else None,
            "average_score": round(sum(item["score"] for item in items) / count, 1) if count else None,
            "average_attempts_to_first_success": round(sum(first_success) / len(first_success), 2)
            if first_success else None, "never_succeeded_students": never,
            "average_score_change": round(sum(changes) / len(changes), 1) if changes else None}


def aggregate_exercise_difficulty(rows: list[dict], *, limit: int,
                                  min_attempts: int = MIN_DIFFICULTY_ATTEMPTS,
                                  exercise_type: str | None = None) -> list[dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in normalize_attempts(rows):
        if exercise_type and item["exercise_type"] != exercise_type:
            continue
        grouped[item["exercise_id"]].append(item)
    ranked = []
    for exercise_id, items in grouped.items():
        metrics = _exercise_metrics(items)
        if metrics["unique_students"] < MIN_DIFFICULTY_STUDENTS or metrics["total_attempts"] < min_attempts:
            continue
        first = items[0]
        ranked.append({"exercise_id": exercise_id, "exercise_name": first["exercise_name"],
                       "exercise_type": first["exercise_type"], "topic": first["topic"],
                       "category": first["category"], "exercise": first["phrase"], **metrics,
                       "attempt_count": metrics["total_attempts"],
                       "student_count": metrics["unique_students"]})
    ranked.sort(key=lambda item: (item["success_rate"],
                                  -(item["average_attempts_to_first_success"] or math.inf),
                                  -item["total_attempts"], item["exercise_id"]))
    for at, item in enumerate(ranked[:limit], 1):
        item["difficulty_rank"] = at
    return ranked[:limit]


def exercise_difficulty(auth: Any, actor: dict[str, Any], *, from_date: object, to_date: object,
                        class_id: int | None = None, limit: object = 20,
                        exercise_type: str | None = None, min_attempts: object = None,
                        today: date | None = None) -> dict[str, Any]:
    start, end, _ = validate_range(from_date, to_date, "day", today=today)
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= MAX_DIFFICULTY_RESULTS:
        raise MonitoringError("limit חייב להיות מספר בין 1 ל-20")
    if exercise_type is not None and exercise_type not in EXERCISE_TYPES:
        raise MonitoringError("exercise_type אינו מוכר")
    effective = _threshold(min_attempts, default=MIN_DIFFICULTY_ATTEMPTS)
    classes, scope = _scope(auth, actor, class_id)
    try:
        user_ids = _scoped_user_ids(auth, classes)
        since = datetime.combine(start, time.min, LOCAL_TZ).astimezone(timezone.utc)
        until = datetime.combine(end + timedelta(days=1), time.min, LOCAL_TZ).astimezone(timezone.utc)
        rows, truncated = auth.scoped_attempts(user_ids, since, until)
    except (AuthUnavailable, AttributeError, KeyError, TypeError) as exc:
        raise MonitoringUnavailable("נתוני הקושי אינם זמינים") from exc
    if truncated:
        raise MonitoringError("יש יותר מדי ניסיונות לניתוח מלא. צמצמו את טווח התאריכים או בחרו כיתה אחת.")
    exercises = aggregate_exercise_difficulty(rows, limit=limit, min_attempts=effective,
                                              exercise_type=exercise_type)
    return {**scope, "from_date": start.isoformat(), "to_date": end.isoformat(),
            "status": "complete" if exercises else "insufficient_data", "success_score": SUCCESS_SCORE,
            "exercise_type": exercise_type,
            "privacy_threshold": {"minimum_students": MIN_DIFFICULTY_STUDENTS,
                                  "minimum_attempts": effective},
            "definitions": {"success": "score >= 75 and unrelated = false",
                            "first_attempt": "first observed attempt in requested range"},
            "exercises": exercises, "returned": len(exercises)}


def system_error_reports(auth: Any, actor: dict[str, Any], *, from_date: object, to_date: object,
                         class_id: int | None = None, exercise: str | None = None,
                         exercise_type: str | None = None, report_type: str | None = None,
                         review_status: str | None = None, interval: object = "week",
                         limit: object = 20, min_attempts: object = 10,
                         today: date | None = None) -> dict[str, Any]:
    """Aggregate suspected scoring-error reports without treating reports as proven errors."""
    start, end, clean_interval = validate_range(from_date, to_date, interval, today=today)
    if exercise_type is not None and exercise_type not in EXERCISE_TYPES:
        raise MonitoringError("exercise_type אינו מוכר")
    if report_type is not None and report_type not in FLAG_CATEGORIES:
        raise MonitoringError("report_type אינו מוכר")
    if review_status is not None and review_status not in FLAG_STATUSES:
        raise MonitoringError("review_status אינו מוכר")
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= MAX_ANALYTICS_RESULTS:
        raise MonitoringError("limit חייב להיות מספר בין 1 ל-50")
    effective = _threshold(min_attempts, default=10)
    exercise = " ".join(str(exercise or "").split()) or None
    classes, scope = _scope(auth, actor, class_id)
    roster_emails = {str(email).strip().lower() for row in classes
                     for email in row.get("emails", ()) if email}
    email_classes: dict[str, list[dict]] = defaultdict(list)
    for row in classes:
        for email in row.get("emails", ()):
            email_classes[str(email).strip().lower()].append(row)
    since = datetime.combine(start, time.min, LOCAL_TZ).astimezone(timezone.utc)
    until = datetime.combine(end + timedelta(days=1), time.min, LOCAL_TZ).astimezone(timezone.utc)
    try:
        user_ids = _scoped_user_ids(auth, classes)
        raw_attempts, attempts_truncated = auth.scoped_attempts(user_ids, since, until)
        raw_flags, flags_truncated = auth.scoped_flags(roster_emails, since, until)
    except (AuthUnavailable, AttributeError, KeyError, TypeError, ValueError) as exc:
        raise MonitoringUnavailable("נתוני דיווחי המערכת אינם זמינים") from exc
    if attempts_truncated or flags_truncated:
        raise MonitoringError("יש יותר מדי נתונים לניתוח מלא. צמצמו את הטווח או בחרו כיתה אחת.")

    attempts = normalize_attempts(raw_attempts)
    flags = []
    seen_ids = set()
    for row in raw_flags:
        try:
            flag_id = int(row.get("id"))
            email = str(row.get("email") or "").strip().lower()
            category = str(row.get("cat") or "").strip()
            phrase = " ".join(str(row.get("phrase") or "").split())
            stamp = _stamp(row.get("created_at"))
            status = str(row.get("status") or "pending")
            kind = row.get("category")
            if flag_id in seen_ids or email not in roster_emails or not category or not phrase:
                continue
            seen_ids.add(flag_id)
            flags.append({"id": flag_id, "attempt_id": str(row.get("attempt_id") or "").strip() or None,
                          "email": email, "category": category, "phrase": phrase,
                          "status": status, "report_type": str(kind) if kind else None,
                          "stamp": stamp, "local_date": stamp.date(), **_metadata(category, phrase)})
        except (TypeError, ValueError, OverflowError):
            continue

    def selected(item: dict[str, Any]) -> bool:
        return ((exercise_type is None or item["exercise_type"] == exercise_type)
                and (exercise is None or exercise in {item["exercise_id"], item["phrase"]})
                and (report_type is None or item.get("report_type") == report_type)
                and (review_status is None or item.get("status") == review_status))

    # Attempt rows have no report type/status. Exercise filters can be applied to the denominator;
    # report filters cannot define a corresponding attempt population and are disclosed below.
    filtered_attempts = [item for item in attempts if
                         (exercise_type is None or item["exercise_type"] == exercise_type)
                         and (exercise is None or exercise in {item["exercise_id"], item["phrase"]})]
    filtered_flags = [item for item in flags if selected(item)]
    attempt_students = {item["user_id"] for item in filtered_attempts}
    attempts_visible = (len(filtered_attempts) >= MIN_DIFFICULTY_ATTEMPTS
                        and len(attempt_students) >= MIN_DIFFICULTY_STUDENTS)
    report_students = {item["email"] for item in filtered_flags}
    reports_visible = (not filtered_flags or
                       (len(filtered_flags) >= MIN_DIFFICULTY_ATTEMPTS
                        and len(report_students) >= MIN_DIFFICULTY_STUDENTS))

    base = {**scope, "from_date": start.isoformat(), "to_date": end.isoformat(),
            "timezone": "Asia/Jerusalem", "interval": clean_interval,
            "filters": {"exercise": exercise, "exercise_type": exercise_type,
                        "report_type": report_type, "review_status": review_status},
            "privacy_threshold": {"minimum_students": MIN_DIFFICULTY_STUDENTS,
                                  "minimum_reports_per_report_aggregate": MIN_DIFFICULTY_ATTEMPTS,
                                  "minimum_attempts": MIN_DIFFICULTY_ATTEMPTS,
                                  "minimum_attempts_for_ranking": effective},
            "definitions": {
                "report": "A learner-submitted suspicion of a system scoring error; it is not proof of an error.",
                "attempt": "One persisted row in attempts within the selected scope and date range.",
                "reported_failure": "A unique persisted attempt linked to one or more learner reports.",
                "reliability_index": "100 * (1 - unique reported-failure attempts / persisted attempts). This is report-based, not independently verified model accuracy.",
            },
            "limitations": [
                "Reports created before attempt_id linkage cannot contribute to an exact reliability index.",
                "The reliability index treats every linked flag as a reported failure and is not an independently reviewed accuracy estimate.",
                "Class breakdowns may overlap and must not be summed when a learner belongs to more than one class.",
            ]}
    if not attempts_visible:
        return {**base, "status": "no_data" if not filtered_attempts else "insufficient_data",
                "reason": "No attempts matched the filters." if not filtered_attempts else "The attempt cohort is below the privacy threshold.",
                "totals": {"total_attempts": None, "total_reports": None,
                           "unique_flagged_attempts": None, "flagged_attempt_rate": None},
                "review": None, "breakdowns": {}, "exercise_ranking": [],
                "reliability_index": {"status": "unavailable", "reason": "attempt_cohort_below_privacy_threshold"}}
    if not reports_visible:
        return {**base, "status": "insufficient_data", "reason": "Report aggregates are below the privacy threshold.",
                "totals": {"total_attempts": len(filtered_attempts), "total_reports": None,
                           "unique_flagged_attempts": None, "flagged_attempt_rate": None},
                "review": None, "breakdowns": {}, "exercise_ranking": [],
                "reliability_index": {"status": "unavailable", "reason": "report_aggregate_below_privacy_threshold"}}

    def safe_group(items: list[dict], key: str) -> list[dict[str, Any]]:
        groups: dict[str, list[dict]] = defaultdict(list)
        for item in items:
            value = item.get(key)
            if value is not None:
                groups[str(value)].append(item)
        return [{key: value, "reports": len(group)} for value, group in sorted(groups.items())
                if len(group) >= MIN_DIFFICULTY_ATTEMPTS
                and len({item["email"] for item in group}) >= MIN_DIFFICULTY_STUDENTS]

    reviewed = [item for item in filtered_flags if item["status"] != "pending"]
    confirmed_items = [item for item in reviewed if item["status"] in {"confirmed", "fixed"}]
    rejected_items = [item for item in reviewed if item["status"] == "rejected"]
    pending_items = [item for item in filtered_flags if item["status"] == "pending"]

    def private_count(items: list[dict]) -> int | None:
        if not items:
            return 0
        if (len(items) < MIN_DIFFICULTY_ATTEMPTS
                or len({item["email"] for item in items}) < MIN_DIFFICULTY_STUDENTS):
            return None
        return len(items)

    reviewed_count, confirmed, rejected = private_count(reviewed), private_count(confirmed_items), private_count(rejected_items)
    rate_available = reviewed_count is not None and confirmed is not None and rejected is not None
    review = {"reviewed_reports": reviewed_count, "verified_errors": confirmed,
              "rejected_reports": rejected, "unreviewed_reports": private_count(pending_items),
              "verified_error_rate_among_reviewed": round(confirmed * 100 / reviewed_count, 1)
              if rate_available and reviewed_count else None,
              "denominator_reviewed_reports": reviewed_count if rate_available else None,
              "verified_definition": "status is confirmed or fixed"}
    periods = []
    by_period: dict[date, list[dict]] = defaultdict(list)
    for item in filtered_flags:
        by_period[_period_key(item["local_date"], clean_interval)].append(item)
    for period, group in sorted(by_period.items()):
        if len(group) >= MIN_DIFFICULTY_ATTEMPTS and len({item["email"] for item in group}) >= MIN_DIFFICULTY_STUDENTS:
            periods.append({"period": period.isoformat(), "reports": len(group)})

    exercise_attempts: dict[str, list[dict]] = defaultdict(list)
    exercise_flags: dict[str, list[dict]] = defaultdict(list)
    for item in filtered_attempts:
        exercise_attempts[item["exercise_id"]].append(item)
    for item in filtered_flags:
        exercise_flags[item["exercise_id"]].append(item)
    ranking = []
    for exercise_id, group in exercise_attempts.items():
        reports = exercise_flags.get(exercise_id, [])
        if (len(group) < effective or len({item["user_id"] for item in group}) < MIN_DIFFICULTY_STUDENTS
                or (reports and (len(reports) < MIN_DIFFICULTY_ATTEMPTS
                    or len({item["email"] for item in reports}) < MIN_DIFFICULTY_STUDENTS))):
            continue
        first = group[0]
        ranking.append({"exercise_id": exercise_id, "exercise_name": first["exercise_name"],
                        "exercise_type": first["exercise_type"], "attempts": len(group),
                        "reports": len(reports), "report_rate_per_attempts": round(len(reports) * 100 / len(group), 1),
                        "flagged_attempts": None,
                        "note": "Report rate, not flagged-attempt rate or system error rate."})
    ranking.sort(key=lambda item: (-item["report_rate_per_attempts"], -item["reports"], item["exercise_id"]))
    ranking = ranking[:limit]
    for index, item in enumerate(ranking, 1):
        item["rank"] = index

    attempt_ids = {item["attempt_id"] for item in filtered_attempts if item.get("attempt_id")}
    missing_attempt_ids = sum(1 for item in filtered_attempts if not item.get("attempt_id"))
    linked_reports = [item for item in filtered_flags if item.get("attempt_id") in attempt_ids]
    unlinked_reports = len(filtered_flags) - len(linked_reports)
    reports_without_id = sum(1 for item in filtered_flags if not item.get("attempt_id"))
    identified = [item["stamp"] for item in filtered_attempts if item.get("attempt_id")]
    reported_failures = {item["attempt_id"] for item in linked_reports}
    exact_linkage = unlinked_reports == 0 and missing_attempt_ids == 0 and report_type is None and review_status is None
    unavailable_reason = ("filtered_report_scope" if report_type is not None or review_status is not None else
                          "attempts_without_attempt_id" if missing_attempt_ids else "reports_without_attempt_id")
    reliability = {
        "status": "complete" if exact_linkage else "unavailable",
        "value_percent": round((1 - len(reported_failures) / len(filtered_attempts)) * 100, 1)
        if exact_linkage and filtered_attempts else None,
        "reported_failure_attempts": len(reported_failures) if exact_linkage else None,
        "denominator_attempts": len(filtered_attempts),
        "linked_reports": len(linked_reports), "unlinked_reports": unlinked_reports,
        "attempts_without_attempt_id": missing_attempt_ids,
        # what the index is missing, so a caller can say why it is unavailable instead of estimating it
        "coverage": {
            "attempts_with_attempt_id": len(filtered_attempts) - missing_attempt_ids,
            "attempts_without_attempt_id": missing_attempt_ids,
            "attempt_id_coverage_percent": round((len(filtered_attempts) - missing_attempt_ids) * 100
                                                 / len(filtered_attempts), 1) if filtered_attempts else None,
            "first_identified_attempt_date": min(identified).date().isoformat() if identified else None,
            "reports_without_attempt_id": reports_without_id,
            "reports_with_attempt_not_in_scope": unlinked_reports - reports_without_id,
            "note": ("Attempts saved before attempt_id existed, and reports filed before linkage, cannot be "
                     "matched to each other; no reliability percentage is estimated from partial coverage."),
        },
        "reason": None if exact_linkage else unavailable_reason,
        "interpretation": "Report-based reliability; every uniquely linked flagged attempt counts as one reported failure.",
    }

    class_breakdown = []
    for row in classes:
        group = [item for item in filtered_flags if row in email_classes[item["email"]]]
        if len(group) >= MIN_DIFFICULTY_ATTEMPTS and len({item["email"] for item in group}) >= MIN_DIFFICULTY_STUDENTS:
            class_breakdown.append({"class_id": row["id"], "class_name": row.get("name", ""), "reports": len(group)})
    return {**base, "status": "complete", "reason": None,
            "totals": {"total_attempts": len(filtered_attempts), "total_reports": len(filtered_flags),
                       "unique_flagged_attempts": len(reported_failures) if exact_linkage else None,
                       "duplicate_reports_per_attempt": len(linked_reports) - len(reported_failures) if exact_linkage else None,
                       "flagged_attempt_rate": round(len(reported_failures) * 100 / len(filtered_attempts), 1)
                       if exact_linkage else None},
            "review": review,
            "breakdowns": {"exercise": safe_group(filtered_flags, "exercise_id"),
                           "exercise_type": safe_group(filtered_flags, "exercise_type"),
                           "report_type": safe_group(filtered_flags, "report_type"),
                           "review_status": safe_group(filtered_flags, "status"),
                           "period": periods, "class": class_breakdown,
                           "class_counts_are_additive": False},
            "exercise_ranking": ranking,
            "reliability_index": reliability}


def notification_coverage(auth: Any, actor: dict[str, Any], *, class_id: int | None = None,
                          checked_at: datetime | None = None, push_service: Any = None) -> dict[str, Any]:
    """Return scoped aggregate Push reach without exposing endpoints, keys, or identities."""
    classes, scope = _scope(auth, actor, class_id)
    now = (checked_at or datetime.now(timezone.utc)).astimezone(timezone.utc)
    checked = _utc_iso(now)
    threshold = {"minimum_users": MIN_DIFFICULTY_STUDENTS,
                 "minimum_active_subscriptions": MIN_DIFFICULTY_ATTEMPTS}
    definition = ("A unique scoped user with at least one stored, structurally complete Web Push subscription. "
                  "The application does not persist the browser permission state; delivery is not guaranteed.")
    base = {**scope, "checked_at": checked, "timezone": "UTC", "definition": definition,
            "privacy_threshold": threshold,
            "permission_state_stored": False,
            "permission_status_breakdown_available": False,
            "limitations": [
                "Browser notification permission state is not stored separately.",
                "A subscription is removed after a 404/410 response, so stale subscriptions may remain until a send is attempted.",
                "A stored subscription permits only an attempted send; it does not guarantee delivery or display.",
                "Users enrolled in multiple selected classes are counted once in combined totals.",
            ]}
    if push_service is None or not bool(getattr(push_service, "on", False)):
        return {**base, "status": "unavailable", "reason": "push_service_not_configured",
                "total_users": None, "reachable_users": None, "coverage_percent": None,
                "active_subscriptions": None, "users_without_active_subscription": None,
                "permission_confirmed_users": None, "permission_unknown_users": None}

    roster_emails = {str(email).strip().lower() for row in classes
                     for email in [*row.get("emails", ()), *row.get("teachers", ())] if email}
    try:
        registered_emails = {str(user.get("email") or "").strip().lower()
                             for user in auth.users() if user.get("id") and user.get("email")}
    except (AuthUnavailable, AttributeError, KeyError, TypeError, ValueError) as exc:
        raise MonitoringUnavailable("נתוני ההתראות אינם זמינים") from exc
    scoped_emails = roster_emails & registered_emails
    if len(scoped_emails) < MIN_DIFFICULTY_STUDENTS:
        return {**base, "status": "insufficient_data", "reason": "privacy_threshold",
                "total_users": None, "reachable_users": None, "coverage_percent": None,
                "active_subscriptions": None, "users_without_active_subscription": None,
                "permission_confirmed_users": None, "permission_unknown_users": None}
    try:
        rows = auth.scoped_push_subscriptions(scoped_emails)
    except (AuthUnavailable, AttributeError, KeyError, TypeError, ValueError) as exc:
        raise MonitoringUnavailable("נתוני ההתראות אינם זמינים") from exc

    endpoints, reachable = set(), set()
    for row in rows:
        email = str(row.get("email") or "").strip().lower()
        endpoint = str(row.get("endpoint") or "").strip()
        p256dh = str(row.get("p256dh") or "").strip()
        auth_key = str(row.get("auth") or "").strip()
        if (email in scoped_emails and endpoint.startswith("https://")
                and endpoint not in endpoints and p256dh and auth_key):
            endpoints.add(endpoint)
            reachable.add(email)
    if reachable and (len(reachable) < MIN_DIFFICULTY_STUDENTS
                      or len(endpoints) < MIN_DIFFICULTY_ATTEMPTS):
        return {**base, "status": "insufficient_data", "reason": "privacy_threshold",
                "total_users": len(scoped_emails), "reachable_users": None, "coverage_percent": None,
                "active_subscriptions": None, "users_without_active_subscription": None,
                "permission_confirmed_users": None, "permission_unknown_users": None}
    without = len(scoped_emails) - len(reachable)
    return {**base, "status": "complete", "reason": None,
            "total_users": len(scoped_emails), "reachable_users": len(reachable),
            "coverage_percent": round(len(reachable) * 100 / len(scoped_emails), 1),
            "active_subscriptions": len(endpoints),
            "users_without_active_subscription": without,
            "permission_confirmed_users": None,
            "permission_unknown_users": None,
            "permission_note": ("A stored subscription implies permission existed when it was created, but current "
                                "browser permission is not persisted or independently verified, so users cannot be "
                                "partitioned reliably by current permission state.")}


def pronunciation_difficulties(auth: Any, actor: dict[str, Any], *, from_date: object, to_date: object,
                               class_id: int | None = None, limit: object = 20,
                               min_attempts: object = 5, today: date | None = None) -> dict[str, Any]:
    start, end, _ = validate_range(from_date, to_date, "day", today=today)
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= MAX_ANALYTICS_RESULTS:
        raise MonitoringError("limit חייב להיות מספר בין 1 ל-50")
    effective = _threshold(min_attempts)
    classes, scope = _scope(auth, actor, class_id)
    try:
        user_ids = _scoped_user_ids(auth, classes)
        since = datetime.combine(start, time.min, LOCAL_TZ).astimezone(timezone.utc)
        until = datetime.combine(end + timedelta(days=1), time.min, LOCAL_TZ).astimezone(timezone.utc)
        result = auth.scoped_attempts(user_ids, since, until, include_diagnostics=True)
        rows, truncated, diagnostics = result
    except (AuthUnavailable, AttributeError, KeyError, TypeError, ValueError) as exc:
        raise MonitoringUnavailable("נתוני ההגייה אינם זמינים") from exc
    if truncated:
        raise MonitoringError("יש יותר מדי ניסיונות לניתוח מלא. צמצמו את הטווח או בחרו כיתה אחת.")
    base = {**scope, "from_date": start.isoformat(), "to_date": end.isoformat(),
            "privacy_threshold": {"minimum_students": MIN_DIFFICULTY_STUDENTS,
                                  "minimum_attempts": effective}}
    if not diagnostics:
        return {**base, "status": "insufficient_data", "diagnostics_available": False,
                "phonemes": [], "returned": 0}
    attempts = normalize_attempts(rows)
    evaluated = [item for item in attempts if not item["unrelated"] and item["model"]]
    groups: dict[str, dict[str, Any]] = defaultdict(lambda: {
        "attempts": set(), "students": set(), "scores": [], "examples": set(), "dates": defaultdict(int)})
    for item in evaluated:
        words = item["phrase"].split()
        for issue in item["issues"]:
            group = groups[issue["expected"]]
            group["attempts"].add((item["user_id"], item["id"]))
            group["students"].add(item["user_id"])
            group["dates"][_period_key(item["local_date"], "week")] += 1
            try:
                score = float(issue["score"])
                if math.isfinite(score):
                    group["scores"].append(max(0.0, min(100.0, score)))
            except (TypeError, ValueError):
                pass
            word = issue["word"]
            if word is not None and 0 <= word < len(words):
                group["examples"].add(words[word])
    phonemes = []
    for phoneme, group in groups.items():
        count, learners = len(group["attempts"]), len(group["students"])
        if count < effective or learners < MIN_DIFFICULTY_STUDENTS:
            continue
        dates = sorted(group["dates"])
        trend = (group["dates"][dates[-1]] - group["dates"][dates[0]]) if len(dates) >= 2 else None
        phonemes.append({"phoneme": phoneme, "example_words": sorted(group["examples"])[:5],
                         "total_evaluated_attempts": len(evaluated), "error_attempts": count,
                         "pronunciation_error_rate": None, "affected_students": learners,
                         "average_pronunciation_score": round(sum(group["scores"]) / len(group["scores"]), 1)
                         if group["scores"] else None,
                         "trend": {"interval": "week", "error_attempt_change": trend}})
    phonemes.sort(key=lambda item: (-item["affected_students"], -item["error_attempts"], item["phoneme"]))
    phonemes = phonemes[:limit]
    return {**base, "status": "complete" if phonemes else "insufficient_data",
            "diagnostics_available": True,
            "diagnostic_coverage": {"evaluated_attempts": len(evaluated), "scored_attempts": len(attempts)},
            "rate_note": "null: stored diagnostics contain flagged errors but not correct phoneme exposure",
            "phonemes": phonemes, "returned": len(phonemes)}


def _read_attempts(auth: Any, classes: list[dict], start: date, end: date) -> list[dict[str, Any]]:
    try:
        user_ids = _scoped_user_ids(auth, classes)
        since = datetime.combine(start, time.min, LOCAL_TZ).astimezone(timezone.utc)
        until = datetime.combine(end + timedelta(days=1), time.min, LOCAL_TZ).astimezone(timezone.utc)
        rows, truncated = auth.scoped_attempts(user_ids, since, until)
    except (AuthUnavailable, AttributeError, KeyError, TypeError, ValueError) as exc:
        raise MonitoringUnavailable("נתוני הלמידה אינם זמינים") from exc
    if truncated:
        raise MonitoringError("יש יותר מדי ניסיונות לניתוח מלא. צמצמו את הטווח או בחרו כיתה אחת.")
    return normalize_attempts(rows)


def _rate(numerator: int, denominator: int) -> float | None:
    return round(numerator * 100 / denominator, 1) if denominator else None


def learning_progress(auth: Any, actor: dict[str, Any], *, from_date: object, to_date: object,
                      class_id: int | None = None, exercise_id: str | None = None,
                      interval: object = "week", min_attempts: object = 5,
                      today: date | None = None) -> dict[str, Any]:
    start, end, clean_interval = validate_range(from_date, to_date, interval, today=today)
    effective = _threshold(min_attempts)
    classes, scope = _scope(auth, actor, class_id)
    attempts = _read_attempts(auth, classes, start, end)
    if exercise_id is not None:
        if not isinstance(exercise_id, str) or len(exercise_id) != 12:
            raise MonitoringError("התרגיל אינו זמין")
        attempts = [item for item in attempts if item["exercise_id"] == exercise_id]
        if not attempts:
            raise MonitoringError("התרגיל אינו זמין")

    ordered = sorted(attempts, key=lambda item: (item["stamp"], item["id"]))
    seen: set[tuple[str, str]] = set()
    for item in ordered:
        key = item["user_id"], item["exercise_id"]
        item["retry"] = key in seen
        seen.add(key)
    keys, cursor = [], start
    while cursor <= end:
        key = _period_key(cursor, clean_interval)
        if not keys or keys[-1] != key:
            keys.append(key)
        cursor += timedelta(days=1)
    grouped: dict[date, list[dict[str, Any]]] = {key: [] for key in keys}
    for item in ordered:
        key = _period_key(item["local_date"], clean_interval)
        if key in grouped:
            grouped[key].append(item)
    series = []
    for key, items in grouped.items():
        learners = {item["user_id"] for item in items}
        if len(items) < effective or len(learners) < MIN_DIFFICULTY_STUDENTS:
            series.append({"date": key.isoformat(), "status": "insufficient_data", "attempts": 0,
                           "unique_students": 0, "success_rate": None, "average_score": None,
                           "first_attempt_success_rate": None, "repeated_attempt_success_rate": None})
            continue
        first = [item for item in items if not item["retry"]]
        retries = [item for item in items if item["retry"]]
        success = lambda item: not item["unrelated"] and item["score"] >= SUCCESS_SCORE
        series.append({"date": key.isoformat(), "status": "complete", "attempts": len(items),
                       "unique_students": len(learners),
                       "success_rate": _rate(sum(success(item) for item in items), len(items)),
                       "average_score": round(sum(item["score"] for item in items) / len(items), 1),
                       "first_attempt_success_rate": _rate(sum(success(item) for item in first), len(first)),
                       "repeated_attempt_success_rate": _rate(sum(success(item) for item in retries), len(retries))})
    measured = [item for item in series if item["status"] == "complete"]
    trend = (round(measured[-1]["average_score"] - measured[0]["average_score"], 1)
             if len(measured) >= 2 else None)
    return {**scope, "from_date": start.isoformat(), "to_date": end.isoformat(),
            "interval": clean_interval, "exercise_id": exercise_id,
            "status": "complete" if measured else "insufficient_data",
            "privacy_threshold": {"minimum_students": MIN_DIFFICULTY_STUDENTS,
                                  "minimum_attempts": effective},
            "definitions": {"success": "score >= 75 and unrelated = false",
                            "first_attempt": "first observed attempt in requested range"},
            "series": series, "improvement_trend": trend}


def compare_class_difficulties(auth: Any, actor: dict[str, Any], *, from_date: object, to_date: object,
                               class_ids: list[int] | None = None, exercise_type: str | None = None,
                               min_attempts: object = 5, today: date | None = None) -> dict[str, Any]:
    start, end, _ = validate_range(from_date, to_date, "day", today=today)
    effective = _threshold(min_attempts)
    if exercise_type is not None and exercise_type not in EXERCISE_TYPES:
        raise MonitoringError("exercise_type אינו מוכר")
    visible, _ = _scope(auth, actor, None)
    by_id = {row.get("id"): row for row in visible}
    if class_ids is None:
        selected = visible
    else:
        if (not isinstance(class_ids, list) or not class_ids or
                any(not isinstance(item, int) or isinstance(item, bool) or item <= 0 for item in class_ids)):
            raise MonitoringError("class_ids אינה רשימה תקינה")
        if len(set(class_ids)) != len(class_ids) or any(item not in by_id for item in class_ids):
            raise MonitoringError("אחת הכיתות אינה זמינה")
        selected = [by_id[item] for item in class_ids]
    user_sets = {int(row["id"]): _scoped_user_ids(auth, [row]) for row in selected}
    overlap = any(user_sets[a] & user_sets[b] for at, a in enumerate(user_sets) for b in list(user_sets)[at + 1:])
    results = []
    for row in sorted(selected, key=lambda item: int(item["id"])):
        attempts = _read_attempts(auth, [row], start, end)
        if exercise_type:
            attempts = [item for item in attempts if item["exercise_type"] == exercise_type]
        learners, exercises = {item["user_id"] for item in attempts}, {item["exercise_id"] for item in attempts}
        if len(attempts) < effective or len(learners) < MIN_DIFFICULTY_STUDENTS:
            results.append({"class_id": row["id"], "class_name": row.get("name", ""),
                            "status": "insufficient_data"})
            continue
        successes = sum(not item["unrelated"] and item["score"] >= SUCCESS_SCORE for item in attempts)
        results.append({"class_id": row["id"], "class_name": row.get("name", ""), "status": "complete",
                        "total_attempts": len(attempts), "participating_students": len(learners),
                        "observed_exercises": len(exercises), "success_rate": _rate(successes, len(attempts)),
                        "average_score": round(sum(item["score"] for item in attempts) / len(attempts), 1),
                        "attempts_per_participant": round(len(attempts) / len(learners), 2),
                        "attempts_per_student_exercise_exposure":
                            round(len(attempts) / (len(learners) * len(exercises)), 2) if exercises else None})
    return {"from_date": start.isoformat(), "to_date": end.isoformat(), "exercise_type": exercise_type,
            "status": "complete" if any(row["status"] == "complete" for row in results) else "insufficient_data",
            "privacy_threshold": {"minimum_students": MIN_DIFFICULTY_STUDENTS,
                                  "minimum_attempts": effective},
            "overlapping_enrollment": overlap,
            "overlap_note": "class populations are not mutually exclusive" if overlap else None,
            "classes": results, "returned": len(results)}


def _bottleneck_item(items: list[dict[str, Any]], *, label: str, identifier: str,
                     level: str) -> dict[str, Any]:
    students: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in items:
        students[item["user_id"]].append(item)
    repeated_failures, first_success, changes, improved = 0, [], [], 0
    for learner_items in students.values():
        ordered = sorted(learner_items, key=lambda item: (item["stamp"], item["id"]))
        failures = [item for item in ordered if item["unrelated"] or item["score"] < SUCCESS_SCORE]
        if len(failures) >= 2:
            repeated_failures += 1
        successes = [at for at, item in enumerate(ordered, 1)
                     if not item["unrelated"] and item["score"] >= SUCCESS_SCORE]
        if successes:
            first_success.append(successes[0])
        if len(ordered) >= 2:
            change = ordered[-1]["score"] - ordered[0]["score"]
            changes.append(change)
            improved += change > 0
    affected, attempts = len(students), len(items)
    repeated_rate = _rate(repeated_failures, affected)
    improvement_rate = _rate(improved, len(changes))
    average_until = round(sum(first_success) / len(first_success), 2) if first_success else None
    basis = []
    if repeated_rate is not None and repeated_rate >= 60:
        basis.append("high_repeated_failure_rate")
    if improvement_rate is not None and improvement_rate < 40:
        basis.append("low_improvement_rate")
    if average_until is None or average_until >= 3:
        basis.append("slow_or_absent_success")
    severity = "high" if len(basis) >= 2 else "medium" if basis else "low"
    suggestion = ("לפרק את התרגיל לשלבים קצרים, להדגים שוב ולבצע תרגול מונחה"
                  if severity == "high" else "לשלב חזרה ממוקדת ומשוב מיידי")
    return {"level": level, "id": identifier, "name": label,
            "observed_metrics": {"affected_students": affected, "total_attempts": attempts,
                                 "repeated_failure_rate": repeated_rate,
                                 "average_attempts_until_success": average_until,
                                 "improvement_rate": improvement_rate,
                                 "average_score_change": round(sum(changes) / len(changes), 1) if changes else None},
            "severity": severity,
            "suggested_intervention": {"type": "recommendation", "text": suggestion, "basis": basis}}


def learning_bottlenecks(auth: Any, actor: dict[str, Any], *, from_date: object, to_date: object,
                         class_id: int | None = None, exercise_type: str | None = None,
                         limit: object = 20, min_attempts: object = 10,
                         today: date | None = None) -> dict[str, Any]:
    start, end, _ = validate_range(from_date, to_date, "day", today=today)
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= MAX_ANALYTICS_RESULTS:
        raise MonitoringError("limit חייב להיות מספר בין 1 ל-50")
    if exercise_type is not None and exercise_type not in EXERCISE_TYPES:
        raise MonitoringError("exercise_type אינו מוכר")
    effective = _threshold(min_attempts, default=10)
    classes, scope = _scope(auth, actor, class_id)
    attempts = _read_attempts(auth, classes, start, end)
    if exercise_type:
        attempts = [item for item in attempts if item["exercise_type"] == exercise_type]
    exercise_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    topic_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in attempts:
        exercise_groups[item["exercise_id"]].append(item)
        if item["topic"]:
            topic_groups[str(item["topic"])].append(item)
    results = []
    for exercise_id, items in exercise_groups.items():
        if len(items) >= effective and len({item["user_id"] for item in items}) >= MIN_DIFFICULTY_STUDENTS:
            results.append(_bottleneck_item(items, label=items[0]["exercise_name"],
                                            identifier=exercise_id, level="exercise"))
    for topic, items in topic_groups.items():
        if len(items) >= effective and len({item["user_id"] for item in items}) >= MIN_DIFFICULTY_STUDENTS:
            results.append(_bottleneck_item(items, label=topic,
                                            identifier=hashlib.sha256(topic.encode()).hexdigest()[:12],
                                            level="topic"))
    results = [item for item in results if item["severity"] != "low"]
    severity_order = {"high": 0, "medium": 1}
    results.sort(key=lambda item: (severity_order[item["severity"]],
                                   -(item["observed_metrics"]["repeated_failure_rate"] or 0), item["id"]))
    results = results[:limit]
    return {**scope, "from_date": start.isoformat(), "to_date": end.isoformat(),
            "exercise_type": exercise_type, "status": "complete" if results else "insufficient_data",
            "privacy_threshold": {"minimum_students": MIN_DIFFICULTY_STUDENTS,
                                  "minimum_attempts": effective},
            "bottlenecks": results, "returned": len(results)}


def system_health(app: Any, actor: dict[str, Any]) -> dict[str, Any]:
    if not has_permission(actor, "management.access"):
        raise MonitoringError("אין הרשאת ניהול")
    state = app.state
    auth = getattr(state, "auth", None)
    database = "not_configured" if auth is None else "healthy"
    if auth is not None:
        try:
            if hasattr(auth, "database_health"):
                if not auth.database_health():
                    database = "unavailable"
            else:
                auth.classes(fresh=True)
        except Exception:  # The response deliberately never carries infrastructure exception text.
            database = "unavailable"
    components = {
        "application": "healthy",
        "authentication": "healthy" if auth is not None else "not_configured",
        "database": database,
        "model": "healthy" if getattr(state, "scorer", None) is not None else "unavailable",
        "text_to_speech": "healthy" if getattr(state, "tts", None) is not None else "not_configured",
    }
    required = (components["application"], components["authentication"], components["database"], components["model"])
    overall = "healthy" if all(value == "healthy" for value in required) else "degraded"
    answer: dict[str, Any] = {"status": overall,
                              "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                              "components": components}
    if "developer" in actor.get("roles", ()):
        info = getattr(state, "mcp_build_info", {})
        if isinstance(info, dict):
            answer["build"] = {key: str(info[key])[:100] for key in ("version", "revision") if info.get(key)}
    return answer


# ---------------------------------------------------------------------------------------------------------------
# Game popularity
#
# What each game on the games tab leaves on the server (checked against app/main.py and static/index.html):
#   פועל זמני and any other workbook bubble game: one `attempts` row per scored spoken answer, cat = the game id.
#   פועל יוצא: one `system_events` row (kind game, label "פועל יוצא") per graded answer of levels 1–3, and one
#       `attempts` row (cat verb-game) per counted spoken answer of levels 4–5. Level-5 typed replies are not stored.
#   בונים פועל עם איתן: the same `system_events` row as פועל יוצא; only details.level (6–8) tells them apart, and
#       rows written before that level was recorded carry none, so they cannot be split.
#   יאללה נדבר: one `tutor_chats` row per conversation, with its number of answered student turns.
#   הפועל זכרון, אותיות נופלות: the result stays on the device (localStorage); nothing is stored on the server.
# ---------------------------------------------------------------------------------------------------------------

VERB_GAME_LEVELS = frozenset({1, 2, 3, 4, 5})
EITAN_GAME_LEVELS = frozenset({6, 7, 8})
VERB_GAME_IDS = ("verb-game", "eitan-verb-builder")


def _bubble_games() -> list[dict[str, str]]:
    try:
        from .phrases import GAMES
        return [{"id": str(row["id"]), "name": str(row.get("name") or row["id"])} for row in GAMES]
    except (ImportError, KeyError, TypeError):
        return []


def _game_catalog() -> list[dict[str, Any]]:
    games = [{"game_id": row["id"], "game_name": row["name"], "tracking": "server", "coverage": "complete",
              "sources": ["attempts"], "activity_unit": "scored_spoken_attempts", "sessions_recorded": False}
             for row in _bubble_games()]
    games += [
        {"game_id": "verb-game", "game_name": "פועל יוצא", "tracking": "server", "coverage": "partial",
         "sources": ["system_events", "attempts"], "activity_unit": "recorded_answers", "sessions_recorded": False,
         "coverage_note": ("Graded answers of levels 1–3 and counted spoken answers of levels 4–5 are stored; "
                           "level-5 typed replies and uncertain recordings are not, so counts are a lower bound.")},
        {"game_id": "eitan-verb-builder", "game_name": "בונים פועל עם איתן", "tracking": "server",
         "coverage": "complete", "sources": ["system_events"], "activity_unit": "recorded_answers",
         "sessions_recorded": False},
        {"game_id": "yalla-nedaber", "game_name": "יאללה נדבר", "tracking": "server", "coverage": "complete",
         "sources": ["tutor_chats"], "activity_unit": "student_turns", "sessions_recorded": True},
        {"game_id": "verb-memory", "game_name": "הפועל זכרון", "tracking": "server", "coverage": "partial",
         "sources": ["app_game_events"], "activity_unit": "finished_boards", "sessions_recorded": False,
         "coverage_note": (f"One event per board finished, recorded since {APP_GAMES_TRACKED_SINCE.isoformat()}; "
                           "earlier play and boards left unfinished left no record, so counts are a lower bound.")},
        {"game_id": "falling-letters", "game_name": "אותיות נופלות", "tracking": "server", "coverage": "partial",
         "sources": ["app_game_events"], "activity_unit": "verbs_opened", "sessions_recorded": False,
         "coverage_note": (f"One event per verb opened in the game, recorded since "
                           f"{APP_GAMES_TRACKED_SINCE.isoformat()}; earlier play left no record.")},
    ]
    return games


# the day הפועל זכרון and אותיות נופלות began to write an event (system_events, kind "game", details.game)
APP_GAMES_TRACKED_SINCE = date(2026, 11, 18)
APP_GAME_LABELS = {"verb-memory": "הפועל זכרון", "falling-letters": "אותיות נופלות"}
TRACKING_PROPOSALS: dict[str, str] = {}   # every game now writes an event; a new game without one is listed here


def _game_rows(auth: Any, source: str, user_ids: set[str], since: datetime, until: datetime,
               **kwargs: Any) -> tuple[list[dict], str | None]:
    """Read one source; return its rows or the safe reason it cannot be used."""
    try:
        rows, truncated = auth.scoped_game_rows(source, user_ids, since, until, **kwargs)
    except AuthUnavailable as exc:
        return [], "source_not_installed" if "answered 404" in str(exc) else "source_unavailable"
    except (AttributeError, KeyError, TypeError, ValueError):
        return [], "source_unavailable"
    if truncated:
        return [], "row_limit_exceeded"
    return (rows if isinstance(rows, list) else []), None


def _game_events(rows: list[dict], user_field: str, user_ids: set[str], since: datetime, until: datetime,
                 tz: ZoneInfo, prefix: str) -> tuple[list[dict[str, Any]], bool]:
    """Keep each stored row once, inside the scope and period; flag rows whose time cannot be read."""
    events, seen, unreliable = [], set(), False
    for row in rows:
        if not isinstance(row, dict):
            continue
        user_id = str(row.get(user_field) or "")
        stamp = _activity_stamp(row.get("created_at"))
        if stamp is None:
            unreliable = True
            continue
        key = f"{prefix}:{row.get('id')}" if row.get("id") is not None else None
        if not user_id or user_id not in user_ids or not since <= stamp < until or (key and key in seen):
            continue
        if key:
            seen.add(key)
        events.append({**row, "user_id": user_id, "local_date": stamp.astimezone(tz).date()})
    return events, unreliable


def _turns(row: dict) -> int:
    try:
        return max(0, int(row.get("turns") or 0))
    except (TypeError, ValueError, OverflowError):
        return 0


def _visible_count(people: int, rows: int) -> bool:
    return (people == 0 and rows == 0) or (people >= MIN_DIFFICULTY_STUDENTS and rows >= MIN_DIFFICULTY_ATTEMPTS)


def _game_metrics(events: list[dict[str, Any]], member_sets: list[set[str]]) -> tuple[str, dict[str, Any]]:
    """Return (status, metrics) for one game's events under the privacy rules."""
    players = {item["user_id"] for item in events}
    if not events:
        return "no_activity", {"distinct_active_players": 0, "returning_players": 0, "player_days": 0}
    if not _visible_count(len(players), len(events)):
        return "suppressed", {"reason": "privacy_threshold"}
    # A caller may also ask about each class alone; the rest of the scope must then not be a group that a
    # single-class answer subtracted from this one would reveal.
    for members in member_sets:
        rest = [item for item in events if item["user_id"] not in members]
        if not _visible_count(len({item["user_id"] for item in rest}), len(rest)):
            return "suppressed", {"reason": "privacy_threshold_complement"}
    days: dict[str, set[date]] = defaultdict(set)
    for item in events:
        days[item["user_id"]].add(item["local_date"])
    returning = sum(len(value) >= 2 for value in days.values())
    one_day = len(players) - returning
    returning_visible = all(value == 0 or value >= MIN_DIFFICULTY_STUDENTS for value in (returning, one_day))
    return "complete", {"distinct_active_players": len(players),
                        "returning_players": returning if returning_visible else None,
                        **({} if returning_visible else {"returning_players_status": "suppressed"}),
                        "player_days": sum(len(value) for value in days.values())}


def _rank(entries: list[dict[str, Any]], metric: str) -> list[dict[str, Any]]:
    """Competition ranking (1, 1, 3): equal values share a rank."""
    ordered = sorted(entries, key=lambda item: (-item[metric], item["game_id"]))
    ranked, previous, rank = [], None, 0
    for index, item in enumerate(ordered, 1):
        if item[metric] != previous:
            rank, previous = index, item[metric]
        ranked.append({"rank": rank, "game_id": item["game_id"], "game_name": item["game_name"],
                       metric: item[metric], "coverage": item["coverage"]})
    return ranked


def game_popularity(auth: Any, actor: dict[str, Any], *, from_date: object, to_date: object,
                    class_id: int | None = None, timezone_name: object = "Asia/Jerusalem",
                    today: date | None = None, retrieved_at: datetime | None = None) -> dict[str, Any]:
    """Rank the games whose play is stored on the server, by distinct players and by player-days."""
    if not isinstance(timezone_name, str):
        raise MonitoringError("timezone חייב להיות אזור זמן תקין של IANA")
    try:
        tz = ZoneInfo(timezone_name)
    except (KeyError, ValueError):
        raise MonitoringError("timezone חייב להיות אזור זמן תקין של IANA") from None
    start, end, _ = validate_range(from_date, to_date, "day", today=today or datetime.now(tz).date())
    classes, scope = _scope(auth, actor, class_id)
    since = datetime.combine(start, time.min, tz).astimezone(timezone.utc)
    until = datetime.combine(end + timedelta(days=1), time.min, tz).astimezone(timezone.utc)
    retrieved = (retrieved_at or datetime.now(timezone.utc)).astimezone(timezone.utc)

    try:
        email_to_id = {str(user.get("email") or "").strip().lower(): str(user["id"])
                       for user in auth.users() if user.get("id") and user.get("email")}
    except (AuthUnavailable, AttributeError, KeyError, TypeError) as exc:
        raise MonitoringUnavailable("נתוני המשחקים אינם זמינים") from exc

    def members(rows: list[dict]) -> set[str]:
        return {email_to_id[email] for row in rows for email in
                (str(value).strip().lower() for value in row.get("emails", ()) if value) if email in email_to_id}

    # One set of ids for the whole scope: a learner in several classes is one player, and every row is read once.
    user_ids = members(classes)
    member_sets = [members([row]) for row in classes] if class_id is None and len(classes) > 1 else []

    catalog = _game_catalog()
    bubble_ids = tuple(item["game_id"] for item in catalog if item["sources"] == ["attempts"])
    sources: dict[str, dict[str, Any]] = {}
    raw, reason = _game_rows(auth, "game_attempts", user_ids, since, until, cats=(*bubble_ids, "verb-game"))
    attempt_rows, attempts_bad = _game_events(raw, "user_id", user_ids, since, until, tz, "attempt")
    sources["attempts"] = {"status": "unavailable" if reason or attempts_bad else "available",
                           "reason": reason or ("unreliable_timestamps" if attempts_bad else None)}
    raw, reason = _game_rows(auth, "verb_game_events", user_ids, since, until)
    verb_rows, events_bad = _game_events(raw, "actor_id", user_ids, since, until, tz, "event")
    sources["system_events"] = {"status": "unavailable" if reason or events_bad else "available",
                                "reason": reason or ("unreliable_timestamps" if events_bad else None)}
    raw, reason = _game_rows(auth, "app_game_events", user_ids, since, until)
    app_rows, app_bad = _game_events(raw, "actor_id", user_ids, since, until, tz, "app")
    sources["app_game_events"] = {"status": "unavailable" if reason or app_bad else "available",
                                  "reason": reason or ("unreliable_timestamps" if app_bad else None)}
    raw, reason = _game_rows(auth, "tutor_chats", user_ids, since, until)
    tutor_rows, tutor_bad = _game_events(raw, "user_id", user_ids, since, until, tz, "chat")
    sources["tutor_chats"] = {"status": "unavailable" if reason or tutor_bad else "available",
                              "reason": reason or ("unreliable_timestamps" if tutor_bad else None)}
    available = {name for name, value in sources.items() if value["status"] == "available"}

    def level(row: dict) -> int | None:
        try:
            return int(row.get("level"))
        except (TypeError, ValueError):
            return None

    spoken_verb = [item for item in attempt_rows if item.get("cat") == "verb-game"]
    unattributed = [item for item in verb_rows
                    if level(item) not in VERB_GAME_LEVELS | EITAN_GAME_LEVELS]
    events_by_game: dict[str, list[dict[str, Any]]] = {
        **{game: [item for item in attempt_rows if item.get("cat") == game] for game in bubble_ids},
        "verb-game": [item for item in verb_rows if level(item) in VERB_GAME_LEVELS] + spoken_verb,
        "eitan-verb-builder": [item for item in verb_rows if level(item) in EITAN_GAME_LEVELS],
        "yalla-nedaber": tutor_rows,
        **{game: [item for item in app_rows if item.get("game") == game] for game in APP_GAME_LABELS},
    }

    games: list[dict[str, Any]] = []
    for item in catalog:
        entry = {key: item[key] for key in ("game_id", "game_name", "tracking", "coverage", "sources")}
        if item.get("coverage_note"):
            entry["coverage_note"] = item["coverage_note"]
        if item["tracking"] != "server":
            games.append({**entry, "status": "not_tracked", "reason": (
                "result_stored_on_device_only" if item["tracking"] == "device_only" else "no_server_record"),
                "popularity_measurable": False})
            continue
        missing = [name for name in item["sources"] if name not in available]
        if missing:
            games.append({**entry, "status": "unavailable", "reason": sources[missing[0]]["reason"],
                          "popularity_measurable": False})
            continue
        if item["game_id"] in VERB_GAME_IDS and unattributed:
            games.append({**entry, "status": "not_attributable", "reason": "verb_game_events_without_level",
                          "popularity_measurable": False})
            continue
        events = events_by_game.get(item["game_id"], [])
        status, metrics = _game_metrics(events, member_sets)
        result = {**entry, "status": status, "popularity_measurable": status in {"complete", "no_activity"},
                  "activity_unit": item["activity_unit"]}
        if status == "suppressed":
            games.append({**result, **metrics})
            continue
        if item["game_id"] == "yalla-nedaber":
            result.update(sessions=len(events), sessions_unit="conversations_started",
                          activity_count=sum(_turns(row) for row in events))
        else:
            result.update(sessions=None, sessions_reason="not_recorded", activity_count=len(events))
        games.append({**result, **metrics})

    unattributed_out = []
    if "system_events" in available and unattributed:
        combined = verb_rows + spoken_verb
        status, metrics = (_game_metrics(combined, member_sets) if "attempts" in available
                           else ("unavailable", {"reason": sources["attempts"]["reason"]}))
        unattributed_out.append({
            "game_ids": list(VERB_GAME_IDS), "game_names": ["פועל יוצא", "בונים פועל עם איתן"],
            "status": status, "activity_unit": "recorded_answers",
            **({"activity_count": len(combined)} if status == "complete" else {}), **metrics,
            "note": ("These games share one stored event, and rows without a recorded level cannot be split "
                     "between them, so the pair is reported together and not ranked. Events have recorded their level "
                     "since 2026-10-30: a range from split_possible_from on ranks the two apart."),
            "split_possible_from": (max(item["local_date"] for item in unattributed) + timedelta(days=1)).isoformat(),
        })

    measured = [game for game in games if game["popularity_measurable"]]
    by_players = _rank(measured, "distinct_active_players")
    by_volume = _rank(measured, "player_days")
    excluded = [{"game_id": game["game_id"], "game_name": game["game_name"], "status": game["status"],
                 "reason": game.get("reason")} for game in games if not game["popularity_measurable"]]
    tracked_excluded = [game for game in excluded if game["status"] != "not_tracked"]
    leaders = lambda ranking, metric: ([row["game_id"] for row in ranking if row["rank"] == 1]
                                       if ranking and ranking[0][metric] > 0 else [])
    top_players, top_volume = leaders(by_players, "distinct_active_players"), leaders(by_volume, "player_days")
    answer = {
        "most_distinct_players": top_players, "most_activity_volume": top_volume,
        "leaders_differ": top_players != top_volume,
        "orders_differ": [row["game_id"] for row in by_players] != [row["game_id"] for row in by_volume],
        "conclusive_among_tracked_games": bool(measured) and not tracked_excluded,
        "conclusive_among_all_games": bool(measured) and not excluded,
        "note": ("Only games with reliable server-side records are ranked. Games marked not_tracked, unavailable, "
                 "not_attributable or suppressed are excluded and are not zero."),
    }
    tracked = [game for game in games if game["tracking"] == "server"]
    status = ("unavailable" if all(game["status"] == "unavailable" for game in tracked) else
              "partial" if tracked_excluded else
              "complete" if any(game.get("distinct_active_players") for game in measured) else "no_activity")
    overall = None
    if not any(game["status"] in {"suppressed", "unavailable", "not_attributable"} for game in games):
        everyone = {item["user_id"] for events in events_by_game.values() for item in events}
        overall = {"distinct_players_any_tracked_game": len(everyone),
                   "note": "Distinct across tracked games; per-game counts overlap and must not be summed."}

    return {
        **scope, "status": status,
        "from_date": start.isoformat(), "to_date": end.isoformat(), "timezone": timezone_name,
        "days_included": (end - start).days + 1, "retrieved_at": _utc_iso(retrieved),
        "data_sources": [{"source": name, **value} for name, value in sources.items()],
        "privacy_threshold": {"minimum_players": MIN_DIFFICULTY_STUDENTS, "minimum_events": MIN_DIFFICULTY_ATTEMPTS,
                              "complement_checked_against_single_classes": bool(member_sets)},
        "definitions": {
            "distinct_active_players": ("Learners on the rosters of the selected classes with at least one stored event "
                                        "of the game in the period; each learner counts once, however many classes "
                                        "they are in."),
            "player_days": ("Distinct (player, local calendar day) pairs with at least one stored event of the game. "
                            "This is the cross-game activity-volume measure because event units differ between games."),
            "returning_players": "Players with stored events of the game on at least two different local days in the period.",
            "sessions": ("Only יאללה נדבר stores sessions: one conversation started in the period. Other games store no "
                         "session boundary, so sessions is null."),
            "activity_count": ("The game's own unit (activity_unit): scored_spoken_attempts, recorded_answers, "
                               "student_turns, finished_boards or verbs_opened. Not comparable across games and "
                               "never summed."),
            "player": "A learner on a selected class roster; teachers are not counted unless they are on a roster.",
        },
        "games": games,
        "rankings": {"by_distinct_players": by_players, "by_activity_volume": by_volume},
        "answer": answer, "excluded_from_ranking": excluded,
        "unattributed_activity": unattributed_out, "overall": overall,
        "tracking_gaps": [{"game_id": key, "proposed_change": value,
                           "historical_usage_recoverable": False} for key, value in TRACKING_PROPOSALS.items()],
        "limitations": [
            "Events are written in the background on a best-effort basis; a failed write is lost, so counts are a lower bound.",
            "A game is only reachable by accounts with the matching entitlement (games or tutor); player counts are not normalized by eligibility.",
            "Comparing answers for overlapping date ranges can narrow small groups; thresholds apply per answer.",
        ],
    }


# ---- what the conversations with the tutor used and cost (get_tutor_usage) ----

TUTOR_USAGE_TRACKED_SINCE = date(2026, 12, 29)   # each conversation's own usage entry (tutor.Chat.usage_entry)
TUTOR_GROUPS = frozenset({"none", "class", "lesson", "scenario"})
MAX_TUTOR_MINUTES = 120   # a conversation left open is not hours of talk


def _tutor_record(row: dict, tz: ZoneInfo) -> dict[str, Any] | None:
    """One stored conversation as the aggregates read it; None when its time cannot be read."""
    from .tutor import BY_ID
    created, updated = _activity_stamp(row.get("created_at")), _activity_stamp(row.get("updated_at"))
    if created is None or not row.get("user_id"):
        return None
    used = row.get("usage") if isinstance(row.get("usage"), dict) else {}
    began, ended = _activity_stamp(used.get("started")) or created, _activity_stamp(used.get("ended")) or updated or created
    num = lambda value: max(0, int(value or 0)) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0
    scenario = "rafiq" if used.get("partner") == "rafiq" else str(row.get("scenario") or "unknown")
    realtime = used.get("realtime") if isinstance(used.get("realtime"), dict) else None
    return {"user_id": str(row["user_id"]), "local_date": created.astimezone(tz).date(), "scenario": scenario,
            "lesson": str(used.get("lesson") or (BY_ID.get(scenario) or {}).get("lesson") or "") or None,
            "minutes": min(MAX_TUTOR_MINUTES, max(0.0, (ended - began).total_seconds() / 60)),
            "turns": _turns(row), "finished": row.get("finished") is True, "detailed": bool(used),
            "model": str(row.get("model") or "unknown"), "input_tokens": num(row.get("input_tokens")),
            "output_tokens": num(row.get("output_tokens")), "tts_chars": num(used.get("tts_chars")),
            "tts_cost": float(used.get("tts_cost") or 0) if isinstance(used.get("tts_cost"), (int, float)) else 0.0,
            "stt_seconds": float(used.get("stt_seconds") or 0) if isinstance(used.get("stt_seconds"), (int, float)) else 0.0,
            "realtime": realtime}


def _tutor_metrics(records: list[dict[str, Any]], *, threshold: bool = True) -> dict[str, Any]:
    """The aggregates of some conversations. Fewer than MIN_DIFFICULTY_STUDENTS people: insufficient_data, never
    numbers (and never zero)."""
    from statistics import median
    from . import tutor_realtime, tutor_usage
    people = {r["user_id"] for r in records}
    if threshold and 0 < len(people) < MIN_DIFFICULTY_STUDENTS:
        return {"status": "insufficient_data"}
    days: dict[str, set[date]] = {}
    for r in records:
        days.setdefault(r["user_id"], set()).add(r["local_date"])
    text: dict[str, dict[str, int]] = {}
    live: dict[str, dict[str, int]] = {}
    for r in records:
        t = text.setdefault(r["model"], {"conversations": 0, "text_input_tokens": 0, "text_output_tokens": 0})
        t["conversations"] += 1; t["text_input_tokens"] += r["input_tokens"]; t["text_output_tokens"] += r["output_tokens"]
        if r["realtime"]:
            m = live.setdefault(str(r["realtime"].get("model") or "unknown"), {"conversations": 0, **dict.fromkeys(tutor_realtime.KINDS, 0)})
            m["conversations"] += 1
            for kind in tutor_realtime.KINDS:
                value = r["realtime"].get(kind)
                m[kind] += max(0, int(value)) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0
    by_model: list[dict[str, Any]] = []
    for name, t in sorted(text.items(), key=lambda kv: -kv[1]["conversations"]):
        spent = tutor_usage.cost(name, t["text_input_tokens"], t["text_output_tokens"])
        by_model.append({"model": name, "kind": "text", **t, "priced": spent is not None,
                         "estimated_cost_usd": None if spent is None else round(spent, 4)})
    for name, m in sorted(live.items(), key=lambda kv: -kv[1]["conversations"]):
        by_model.append({"model": name, "kind": "realtime_voice", **m, "priced": True,
                         "estimated_cost_usd": round(tutor_realtime.cost_of(m, name), 4)})
    tts_chars, stt_seconds = sum(r["tts_chars"] for r in records), sum(r["stt_seconds"] for r in records)
    if tts_chars or stt_seconds:
        by_model.append({"model": "elevenlabs", "kind": "speech", "tts_characters": tts_chars,
                         "stt_seconds": round(stt_seconds, 1), "priced": True,
                         "estimated_cost_usd": round(sum(r["tts_cost"] for r in records) + tutor_usage.eleven_stt_cost(stt_seconds), 4)})
    n, minutes = len(records), [r["minutes"] for r in records]
    total = round(sum(item["estimated_cost_usd"] or 0 for item in by_model), 4)
    return {"status": "available", "conversations": n, "completed_conversations": sum(r["finished"] for r in records),
            "distinct_students": len(people), "returning_students": sum(len(d) > 1 for d in days.values()),
            "total_minutes": round(sum(minutes), 1),
            "avg_minutes_per_conversation": round(sum(minutes) / n, 1) if n else None,
            "median_minutes_per_conversation": round(median(minutes), 1) if n else None,
            "avg_turns_per_conversation": round(sum(r["turns"] for r in records) / n, 1) if n else None,
            "student_speech_minutes": round(stt_seconds / 60, 1) if stt_seconds else None,
            "tutor_speech_minutes": None,   # not measured: the voices are billed by characters or tokens
            "conversations_with_detailed_usage": sum(r["detailed"] for r in records),
            "by_model": by_model, "estimated_cost_usd": total,
            "avg_cost_per_conversation_usd": round(total / n, 4) if n else None,
            "unpriced_models": sorted(item["model"] for item in by_model if not item["priced"])}


def tutor_usage(auth: Any, actor: dict[str, Any], *, from_date: object, to_date: object, interval: object = "week",
                class_id: int | None = None, group_by: object = "none", timezone_name: object = "Asia/Jerusalem",
                today: date | None = None) -> dict[str, Any]:
    """How much the conversations with the tutor (יאללה נדבר, the daily talk, שיחה יומית עם רפיק) are used and what
    they cost, for the classes the manager may see: aggregates only, no identities, nothing of what was said."""
    from . import tutor_usage as prices
    from .tutor import BY_ID
    if not isinstance(timezone_name, str):
        raise MonitoringError("timezone חייב להיות אזור זמן תקין של IANA")
    try:
        tz = ZoneInfo(timezone_name)
    except (KeyError, ValueError):
        raise MonitoringError("timezone חייב להיות אזור זמן תקין של IANA") from None
    if group_by not in TUTOR_GROUPS:
        raise MonitoringError("group_by חייב להיות none, class, lesson או scenario")
    start, end, clean_interval = validate_range(from_date, to_date, interval, today=today or datetime.now(tz).date())
    classes, scope = _scope(auth, actor, class_id)
    since = datetime.combine(start, time.min, tz).astimezone(timezone.utc)
    until = datetime.combine(end + timedelta(days=1), time.min, tz).astimezone(timezone.utc)
    try:
        email_to_id = {str(user.get("email") or "").strip().lower(): str(user["id"])
                       for user in auth.users() if user.get("id") and user.get("email")}
        rows, truncated = auth.tutor_usage_detail_rows(since, until)
    except (AuthUnavailable, AttributeError, KeyError, TypeError, ValueError) as exc:
        raise MonitoringUnavailable("נתוני השיחות אינם זמינים") from exc
    if truncated:
        raise MonitoringError("יש יותר מדי שיחות בטווח הזה. בקשו טווח קצר יותר.")

    def members(some: list[dict]) -> set[str]:
        return {email_to_id[email] for row in some for email in
                (str(value).strip().lower() for value in row.get("emails", ()) if value) if email in email_to_id}

    user_ids = members(classes)
    every = [record for record in (_tutor_record(row, tz) for row in rows if isinstance(row, dict)) if record]
    records = [r for r in every if r["user_id"] in user_ids and start <= r["local_date"] <= end]

    keys: list[date] = []
    cursor = start
    while cursor <= end:
        key = _period_key(cursor, clean_interval)
        if not keys or keys[-1] != key:
            keys.append(key)
        cursor += timedelta(days=1)
    series = [{"date": key.isoformat(),
               **_tutor_metrics([r for r in records if _period_key(r["local_date"], clean_interval) == key])} for key in keys]

    groups: list[dict[str, Any]] | None = None
    if group_by == "class":
        groups = [{"class_id": row.get("id"), "class_name": row.get("name", ""),
                   **_tutor_metrics([r for r in records if r["user_id"] in members([row])])} for row in classes]
    elif group_by in ("lesson", "scenario"):
        titles = {"rafiq": "שיחה יומית עם רפיק", "morning": "השיחה היומית", **{k: v.get("title", k) for k, v in BY_ID.items()}}
        names = sorted({r[group_by] or "unknown" for r in records})
        groups = [{group_by: name, **({"title": titles.get(name, name)} if group_by == "scenario" else {}),
                   **_tutor_metrics([r for r in records if (r[group_by] or "unknown") == name])} for name in names]
    if groups is not None:
        groups.sort(key=lambda g: -(g.get("conversations") or 0))

    answer = {**scope, "from_date": start.isoformat(), "to_date": end.isoformat(), "interval": clean_interval,
              "timezone": timezone_name, "group_by": group_by,
              "tracked_since": TUTOR_USAGE_TRACKED_SINCE.isoformat(),
              "tracking_note": ("Conversations, turns and the text model's tokens are kept for every conversation. The "
                                "realtime (ChatGPT) tokens, the voice's characters, the recognized seconds and the exact "
                                "start and end are kept from tracked_since on; an earlier conversation counts its text "
                                "model only, and its minutes are from its first save to its last."),
              "summary": _tutor_metrics(records), "series": series,
              "price_table": prices.price_table(),
              "privacy_threshold": {"minimum_students": MIN_DIFFICULTY_STUDENTS},
              "cost_note": "הערכה לפי ספירת טוקנים ותווים ולפי המחירון שב-price_table; החשבונית של הספק (OpenAI, Anthropic, ElevenLabs) היא המספר הקובע."}
    if groups is not None:
        answer["groups"] = groups
    if class_id is None and has_permission(actor, "*"):
        # accounts in no class (the team's own trials, as שיחה יומית עם רפיק is now): what they used, without a head count
        outside = _tutor_metrics([r for r in every if r["user_id"] not in user_ids and start <= r["local_date"] <= end],
                                 threshold=False)
        for key in ("distinct_students", "returning_students", "status"):
            outside.pop(key, None)
        answer["accounts_outside_classes"] = outside
    return answer
