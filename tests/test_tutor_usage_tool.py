"""get_tutor_usage: how much the conversations with the tutor are used and what they cost, without identities."""
from datetime import date

import pytest

from app import tutor_realtime
from app.monitoring import MonitoringError, tutor_usage
from test_game_popularity import GameAuth

TODAY = date(2026, 12, 30)
RANGE = {"from_date": "2026-12-01", "to_date": "2026-12-29", "today": TODAY}
ADMIN = {"id": "admin", "roles": ["admin"], "subject": "ערבית", "permissions": ["management.access"]}
BOSS = {**ADMIN, "permissions": ["*"]}
RT = {"model": "gpt-realtime-2.1", "text_input_tokens": 1000, "text_cached_input_tokens": 2000, "text_output_tokens": 40,
      "audio_input_tokens": 600, "audio_cached_input_tokens": 0, "audio_output_tokens": 1200}


def chat(user, day, row_id, *, scenario="l2", minutes=5, turns=10, finished=True, usage=True, rafiq=False, tts=0, stt=0.0):
    start = f"2026-12-{day:02d}T09:00:00+00:00"
    used = {"from": "usage", "partner": "rafiq" if rafiq else "", "lesson": "3" if rafiq else None,
            "started": f"2026-12-{day:02d}T09:00:00Z", "ended": f"2026-12-{day:02d}T09:{minutes:02d}:00Z",
            "tts_chars": tts, "tts_cost": tts * 0.05 / 1000, "stt_seconds": stt, "realtime": RT if rafiq else None}
    return {"id": row_id, "user_id": user, "scenario": "morning" if rafiq else scenario, "turns": turns, "finished": finished,
            "model": "claude-haiku-5-5", "input_tokens": 100_000, "output_tokens": 2_000, "created_at": start,
            "updated_at": f"2026-12-{day:02d}T09:{minutes:02d}:00+00:00", "usage": used if usage else None}


class UsageAuth(GameAuth):
    def __init__(self, rows, truncated=False):
        super().__init__()
        self.usage_rows, self.truncated = rows, truncated

    def tutor_usage_detail_rows(self, since, until):
        return list(self.usage_rows), self.truncated


def test_the_summary_counts_conversations_students_minutes_tokens_and_dollars_per_model():
    rows = [chat("u1", 2, 1, tts=1000, stt=60), chat("u1", 9, 2), chat("u2", 2, 3, finished=False, minutes=1, turns=3),
            chat("u3", 3, 4, rafiq=True), chat("um", 3, 5)]   # um: the math class, outside the manager's subject
    r = tutor_usage(UsageAuth(rows), ADMIN, **RANGE)
    s = r["summary"]
    assert (s["conversations"], s["completed_conversations"], s["distinct_students"], s["returning_students"]) == (4, 3, 3, 1)
    assert s["total_minutes"] == 16 and s["avg_minutes_per_conversation"] == 4 and s["median_minutes_per_conversation"] == 5
    assert s["avg_turns_per_conversation"] == 8.2 and s["student_speech_minutes"] == 1
    text, live, speech = s["by_model"]
    assert text == {"model": "claude-haiku-5-5", "kind": "text", "conversations": 4, "text_input_tokens": 400_000,
                    "text_output_tokens": 8_000, "priced": True, "estimated_cost_usd": 0.044}
    assert live["model"] == "gpt-realtime-2.1" and live["kind"] == "realtime_voice" and live["audio_output_tokens"] == 1200
    assert live["text_cached_input_tokens"] == 2000 and live["estimated_cost_usd"] == round(tutor_realtime.cost_of(RT), 4)
    assert speech == {"model": "elevenlabs", "kind": "speech", "tts_characters": 1000, "stt_seconds": 60.0, "priced": True,
                      "estimated_cost_usd": round(0.05 + 0.40 / 60, 4)}
    assert s["estimated_cost_usd"] == round(sum(m["estimated_cost_usd"] for m in s["by_model"]), 4)
    assert s["avg_cost_per_conversation_usd"] == round(s["estimated_cost_usd"] / 4, 4)
    assert r["tracked_since"] == "2026-12-29" and r["privacy_threshold"] == {"minimum_students": 3}
    assert r["price_table"]["realtime_models_per_million_tokens"]["gpt-realtime-2.1"]["audio_output_tokens"] == 64.0
    assert "החשבונית" in r["cost_note"] and "accounts_outside_classes" not in r   # a subject's manager: classes only
    dump = str(r)
    assert "example.com" not in dump and "u1" not in dump   # no identities


def test_fewer_than_three_students_is_insufficient_data_never_numbers_or_zero():
    rows = [chat("u1", 2, 1), chat("u2", 2, 2), chat("u3", 10, 3), chat("u6", 10, 4), chat("u7", 10, 5), chat("u8", 10, 6)]
    r = tutor_usage(UsageAuth(rows), ADMIN, **RANGE, interval="week", group_by="class")
    weeks = {w["date"]: w for w in r["series"]}
    assert weeks["2026-11-30"] == {"date": "2026-11-30", "status": "insufficient_data"}   # two students that week
    assert weeks["2026-12-07"]["conversations"] == 4 and weeks["2026-12-14"]["conversations"] == 0   # an empty week is zero
    a, b = (next(g for g in r["groups"] if g["class_id"] == i) for i in (1, 2))
    assert b["conversations"] == 3 and a["distinct_students"] == 3 and {g["class_id"] for g in r["groups"]} == {1, 2}
    one = tutor_usage(UsageAuth(rows[:1]), ADMIN, **RANGE)
    assert one["summary"] == {"status": "insufficient_data"}


def test_groups_by_scenario_and_lesson_and_a_full_manager_sees_what_accounts_outside_classes_used():
    rows = [chat(f"u{i}", 5, i, rafiq=True) for i in (1, 2, 3)] + [chat(f"u{i}", 6, 10 + i, scenario="l3") for i in (1, 2, 3)]
    rows += [chat("staff", 7, 99, rafiq=True, usage=True)]   # in no class: the team's own trial
    by_scenario = tutor_usage(UsageAuth(rows), BOSS, **RANGE, group_by="scenario")
    assert [(g["scenario"], g["title"], g["conversations"]) for g in by_scenario["groups"]][0][0] in ("rafiq", "l3")
    assert {g["scenario"]: g["title"] for g in by_scenario["groups"]}["rafiq"] == "שיחה יומית עם רפיק"
    outside = by_scenario["accounts_outside_classes"]
    assert outside["conversations"] == 1 and outside["estimated_cost_usd"] > 0 and "distinct_students" not in outside
    by_lesson = tutor_usage(UsageAuth(rows), BOSS, **RANGE, group_by="lesson")
    assert {g["lesson"] for g in by_lesson["groups"]} == {"3"}   # the scenario's lesson, and the daily talk's own


def test_a_conversation_from_before_the_usage_entry_counts_its_text_model_and_its_saved_times():
    r = tutor_usage(UsageAuth([chat(f"u{i}", 5, i, usage=False, minutes=7) for i in (1, 2, 3)]), ADMIN, **RANGE)
    s = r["summary"]
    assert s["conversations_with_detailed_usage"] == 0 and s["total_minutes"] == 21 and len(s["by_model"]) == 1


def test_it_refuses_a_bad_request_and_a_range_with_too_many_rows(monkeypatch):
    for bad in ({"group_by": "student"}, {"interval": "hour"}, {"timezone_name": "Mars/Base"}, {"class_id": 3}):
        with pytest.raises(MonitoringError):
            tutor_usage(UsageAuth([]), ADMIN, **{**RANGE, **bad})
    with pytest.raises(MonitoringError):
        tutor_usage(UsageAuth([], truncated=True), ADMIN, **RANGE)
    with pytest.raises(MonitoringError):
        tutor_usage(UsageAuth([]), {"id": "x", "permissions": []}, **RANGE)
    # the server's own price list changes the estimate without new code
    monkeypatch.setenv("TUTOR_PRICES_JSON", '{"updated":"2027-01-05","text":{"claude-haiku-5-5":[1,5]}}')
    r = tutor_usage(UsageAuth([chat(f"u{i}", 5, i) for i in (1, 2, 3)]), ADMIN, **RANGE)
    assert r["price_table"]["updated"] == "2027-01-05" and r["summary"]["by_model"][0]["estimated_cost_usd"] == 0.33


def test_storage_reads_only_the_usage_entry_of_the_messages_and_drops_an_old_first_message():
    from datetime import datetime, timezone
    from app.auth import SupabaseAuth
    auth = SupabaseAuth("https://example.supabase.co", "public", secret="secret")
    paths = []

    def admin(path, *args, **kwargs):
        paths.append(path)
        return [{"id": 1, "usage": {"from": "usage", "tts_chars": 5}}, {"id": 2, "usage": {"from": "tutor", "ar": "مرحبا"}}]

    auth._admin = admin
    rows, truncated = auth.tutor_usage_detail_rows(datetime(2026, 12, 1, tzinfo=timezone.utc), datetime(2026, 12, 30, tzinfo=timezone.utc))
    assert truncated is False and rows[0]["usage"]["tts_chars"] == 5 and rows[1]["usage"] is None   # what was said is dropped
    assert "usage%3Amessages-%3E0" in paths[0] and "email" not in paths[0] and "select=id%2Cuser_id%2Cscenario" in paths[0]
