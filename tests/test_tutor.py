"""בחכי ערבי (app/tutor.py): the scenarios, the words, the conversation's turns, who may play, the day's limit.
The model is a stub."""
import io
import json
import re
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from test_lab import FakeAuth, NoTTS
from test_scoring import emissions, scorer_for

from app.main import create_app
from app.tutor import (BY_ID, DAILY_LIMIT, DEFAULT_MODEL, MAX_TURNS, OPEN, READY, SCENARIOS, Tutor, _lines, is_known,
                       load_tutor, vocabulary)


def answer(words=(("كيف", "כִּיף", "איך"), ("حالك", "חַאלַ-כּ", "מצבך"), ("؟", "?", "")), fix="", note="",
           summary=""):
    return {"heard_tr": "אַנַא מַבְּסוּט",
            "words": [{"ar": a, "tr": t, "he": h, "name": False} for a, t, h in words],
            "he": "מה שלומך?", "fix_ar": fix, "fix_tr": "תיקון" if fix else "", "fix_note": note, "summary": summary}


class FakeClient:
    """Answers as the model would; `script` gives the answer to each call by its number (from 1). Keeps every request."""

    def __init__(self, stop="end_turn", script=None):
        self.calls, self.stop, self.script = [], stop, script or {}
        self.messages = SimpleNamespace(create=self.create)

    def create(self, **kw):
        self.calls.append(kw)
        last = kw["messages"][-1]["role"] == "system"
        data = self.script.get(len(self.calls)) or answer(summary="כל הכבוד" if last else "")
        return SimpleNamespace(stop_reason=self.stop, stop_details=None,
                               content=[SimpleNamespace(type="text", text=json.dumps(data))],
                               usage=SimpleNamespace(input_tokens=100, output_tokens=20, cache_read_input_tokens=0,
                                                     cache_creation_input_tokens=0))


class TutorAuth(FakeAuth):
    """Each token is its own account; "teacher" is a teacher. Keeps the conversations it is given."""

    def __init__(self, kept_today=0):
        super().__init__()
        self.chats, self.kept_today = {}, kept_today

    def user(self, token):
        return {"id": f"id-{token}", "email": "T@b.c" if token == "teacher" else f"{token}@b.c"}

    def save_tutor_chat(self, row):
        self.chats[row["id"]] = row

    def tutor_chats_since(self, user_id, since):
        return self.kept_today


def client(auth, model):
    return TestClient(create_app(scorer_for(emissions(["ħ", "aː", "l"])), NoTTS(), auth=auth, tutor=Tutor(model)))


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def start(c, token="teacher", scenario="l2", gender="m"):
    return c.post("/api/tutor/start", json={"scenario": scenario, "gender": gender}, headers=bearer(token))


def test_every_lesson_has_a_scenario_with_its_lines():
    assert [s["lesson"] for s in SCENARIOS] == READY
    assert all(_lines(s["story"]) for s in SCENARIOS)


def test_the_vocabulary_grows_lesson_by_lesson():
    first, later = vocabulary("1"), vocabulary("2")
    assert len(first[0]) < len(later[0]) and first[1] < later[1]
    forms = later[1]
    assert is_known("اسمي", forms) and is_known("وعليكم", forms) and is_known("السّلام!", forms)
    assert is_known("خليل", forms) and is_known("25", forms)
    assert not is_known("دوا", first[1])                       # medicine: not in the first lessons


def test_a_conversation_runs_its_turns_and_ends_with_a_summary(monkeypatch):
    monkeypatch.delenv("TUTOR_OPEN", raising=False)
    auth, model = TutorAuth(), FakeClient(script={3: answer(fix="عمري تلاتين", note="בניב אומרים תַלַאתִין")})
    with client(auth, model) as c:
        opened = start(c, gender="f").json()
        assert opened["message"]["tr"] == "כִּיף חַאלַ-כּ?"           # the punctuation joins the word before it
        assert [w["he"] for w in opened["message"]["words"]] == ["איך", "מצבך"]
        assert opened["left"] is None                                  # a teacher has no limit
        turns = [c.post("/api/tutor/turn", json={"id": opened["id"], "text": f"جملة {k}"}, headers=bearer("teacher")).json()
                 for k in range(MAX_TURNS)]
        assert turns[0]["fix"] is None and turns[1]["fix"]["ar"] == "عمري تلاتين"
        assert turns[0]["heard"] == "אַנַא מַבְּסוּט"                # the student's sentence as the tutor read it
        assert [t["done"] for t in turns] == [False] * (MAX_TURNS - 1) + [True]
        assert turns[-1]["summary"] == "כל הכבוד" and turns[0]["summary"] is None
        assert c.post("/api/tutor/turn", json={"id": opened["id"], "text": "كمان"}, headers=bearer("teacher")).status_code == 409
    first, last = model.calls[0], model.calls[-1]
    assert first["model"].startswith("claude-") and "خليل" in first["system"] and first["messages"][0]["content"] == OPEN
    assert "feminine" in first["system"]
    assert last["messages"][-1]["role"] == "system"                   # told this is the last sentence
    assert len(last["messages"]) == 2 + 2 * MAX_TURNS                 # the opening, then each turn: nothing rewritten
    kept = auth.chats[opened["id"]]
    assert kept["finished"] and kept["turns"] == MAX_TURNS and len(kept["messages"]) == 2 + 2 * MAX_TURNS   # and what it used
    used = kept["messages"][0]   # first, for get_tutor_usage: nothing of what was said
    assert used["from"] == "usage" and used["lesson"] and used["started"] <= used["ended"] and used["realtime"] is None
    assert set(used) == {"from", "partner", "lesson", "started", "ended", "tts_chars", "tts_cost", "stt_seconds", "realtime"}


def test_the_model_comes_from_the_environment_haiku_by_default(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.delenv("TUTOR_MODEL", raising=False)
    assert load_tutor().model == DEFAULT_MODEL == "claude-haiku-5-5"
    monkeypatch.setenv("TUTOR_MODEL", "claude-sonnet-5-5")   # read when the tutor is made, after .env is loaded
    assert load_tutor().model == "claude-sonnet-5-5"
    model = FakeClient()
    with TestClient(create_app(scorer_for(emissions(["ħ"])), NoTTS(), auth=TutorAuth(),
                               tutor=Tutor(model, "claude-sonnet-5-5"))) as c:
        start(c)
    assert model.calls[0]["model"] == "claude-sonnet-5-5" and model.calls[0]["thinking"] == {"type": "between_tools"}
    with client(TutorAuth(), FakeClient()) as c:
        start(c)
    assert Tutor(FakeClient()).model == DEFAULT_MODEL


def test_a_word_the_lessons_never_had_is_marked_new():
    model = FakeClient(script={1: answer(words=[("شو", "שוּ", "מה"), ("دوا", "דַוַא", "תרופה"), ("ليلى", "לֵילַא", "לילא")])})
    with client(TutorAuth(), model) as c:
        words = start(c, scenario="l1").json()["message"]["words"]
    assert [w["new"] for w in words] == [False, True, True]           # a name the model marks is not new...
    model = FakeClient(script={1: {**answer(words=[("ليلى", "לֵילַא", "לילא")]),
                                   "words": [{"ar": "ليلى", "tr": "לֵילַא", "he": "לילא", "name": True}]}})
    with client(TutorAuth(), model) as c:
        assert not start(c, scenario="l1").json()["message"]["words"][0]["new"]


def test_a_reading_with_arabic_letters_takes_the_courses_own():
    model = FakeClient(script={1: answer(words=[("ستّة", "סِتَّة", "שישה"), ("شيكل؟", "שֵיכֵּל?", "שקל")])})
    with client(TutorAuth(), model) as c:
        assert start(c, scenario="l5").json()["message"]["tr"] == "סִתֵّה שֵיכֵּל?"


@pytest.mark.parametrize("fix,note", [("جملة 0", "צריך לומר כך"), ("عمري تلاتين", "אין כאן תיקון, המשפט נכון"),
                                      ("عمري تلاتين", "")])
def test_a_correction_that_changes_nothing_is_dropped(fix, note):
    with client(TutorAuth(), FakeClient(script={2: answer(fix=fix, note=note)})) as c:
        chat = start(c).json()
        assert c.post("/api/tutor/turn", json={"id": chat["id"], "text": "جملة 0"}, headers=bearer("teacher")).json()["fix"] is None


def students_have_the_tutor(monkeypatch):
    """יאללה נדבר is off for the student tier by default (access.FEATURES): these tests switch it on, as a manager does."""
    monkeypatch.setenv("FEATURE_PINS", "games.yalla_nedaber:student=on")


def test_only_managers_play_until_the_students_tier_has_it(monkeypatch):
    monkeypatch.delenv("FEATURE_PINS", raising=False)
    with client(TutorAuth(), FakeClient()) as c:
        refused = c.get("/api/tutor", headers=bearer("student"))
        assert refused.status_code == 403 and "יאללה נדבר אינו זמין" in refused.json()["detail"]
        assert start(c, "student").status_code == 403
        assert c.get("/api/tutor", headers=bearer("teacher")).json()["available"]
    students_have_the_tutor(monkeypatch)
    with client(TutorAuth(), FakeClient()) as c:
        info = c.get("/api/tutor", headers=bearer("student")).json()
        assert info["available"] and info["left"] == DAILY_LIMIT
        assert [s["lesson"] for s in info["scenarios"]] == READY and info["scenarios"][1]["who"] == BY_ID["l2"]["who"]


def test_the_days_limit_counts_what_supabase_kept(monkeypatch):
    students_have_the_tutor(monkeypatch)
    with client(TutorAuth(kept_today=DAILY_LIMIT - 1), FakeClient()) as c:   # a restart: the count comes from the table
        ok = start(c, "student")
        assert ok.status_code == 200 and ok.json()["left"] == 0
        assert start(c, "student").status_code == 429
        assert start(c, "other").status_code == 200


def test_a_conversation_is_its_students_only(monkeypatch):
    students_have_the_tutor(monkeypatch)
    with client(TutorAuth(), FakeClient()) as c:
        chat = start(c, "student").json()
        assert c.post("/api/tutor/turn", json={"id": chat["id"], "text": "مرحبا"}, headers=bearer("other")).status_code == 410


@pytest.mark.parametrize("bad", [{"scenario": "nope", "gender": "m"}, {"scenario": "l2", "gender": "x"}])
def test_start_checks_its_input(bad):
    with client(TutorAuth(), FakeClient()) as c:
        assert c.post("/api/tutor/start", json=bad, headers=bearer("teacher")).status_code == 400


def test_a_refused_answer_does_not_count():
    with client(TutorAuth(), FakeClient(stop="refusal")) as c:
        r = start(c)
        assert r.status_code == 502 and "המורה" in r.json()["detail"]
        assert c.get("/api/tutor", headers=bearer("teacher")).json()["left"] is None
    model = FakeClient()
    with client(TutorAuth(), model) as c:
        chat = start(c).json()
        model.stop = "refusal"
        assert c.post("/api/tutor/turn", json={"id": chat["id"], "text": "مرحبا"}, headers=bearer("teacher")).status_code == 502
        model.stop = "end_turn"
        assert c.post("/api/tutor/turn", json={"id": chat["id"], "text": "مرحبا"}, headers=bearer("teacher")).json()["turn"] == 1
        assert c.post("/api/tutor/turn", json={"id": chat["id"], "text": ""}, headers=bearer("teacher")).status_code == 400


@pytest.mark.parametrize("model, thinking, effort", [
    ("claude-haiku-5-5", {"type": "disabled"}, "low"),
    ("claude-sonnet-5-5", {"type": "between_tools"}, "low"),
    ("claude-opus-5-5", None, "low"),          # cannot turn thinking off: left adaptive, kept short by effort
    ("claude-fable-5-1", None, "low"),
    ("claude-haiku-4-5", {"type": "disabled"}, None),   # no effort parameter
])
def test_each_model_gets_only_what_it_accepts(model, thinking, effort):
    from app.tutor import request_options
    opts = request_options(model)
    assert opts.get("thinking") == thinking and opts["output_config"].get("effort") == effort
    assert opts["output_config"]["format"]["type"] == "json_schema"
    assert opts["max_tokens"] == (8000 if thinking is None else 4000)   # room to think before the answer


def test_the_last_turn_note_fits_the_model():
    from app.tutor import last_turn
    history = [{"role": "user", "content": "פתיחה"}, {"role": "assistant", "content": "{}"}, {"role": "user", "content": "مرحبا"}]
    assert last_turn("claude-haiku-5-5", history, "last")[-1] == {"role": "system", "content": "last"}
    folded = last_turn("claude-haiku-4-5", history, "last")   # no system messages there: one user turn, two blocks
    assert len(folded) == 3 and folded[-1]["role"] == "user" and folded[-1]["content"][0]["text"] == "مرحبا"
    assert "last" in folded[-1]["content"][1]["text"]


class GeminiHTTP:
    """Stands in for urllib's urlopen: answers as Gemini's generateContent would, and keeps every request."""

    def __init__(self, finish="STOP"):
        self.requests, self.finish = [], finish

    def __call__(self, req, timeout=None):
        import io
        self.requests.append((req.full_url, dict(req.header_items()), json.loads(req.data)))
        body = {"candidates": [{"content": {"parts": [{"text": json.dumps(answer(summary="כל הכבוד"))}]}, "finishReason": self.finish}],
                "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 20, "thoughtsTokenCount": 5}}
        return io.BytesIO(json.dumps(body).encode())


def test_a_gemini_model_runs_on_the_gemini_key(monkeypatch):
    http = GeminiHTTP()
    monkeypatch.setattr("app.tutor.urllib.request.urlopen", http)
    claude = FakeClient()
    tutor = Tutor(claude, "gemini-3.1-flash-lite", gemini_key="AIza-test")
    chat, opening = tutor.start("l2", "m", None, "", "s", "d", None)
    assert opening["tr"] and not claude.calls
    chat.turns = MAX_TURNS - 1
    out = tutor.turn(chat, "مرحبا")
    url, headers, body = http.requests[-1]
    assert url.endswith("/models/gemini-3.1-flash-lite:generateContent") and headers["X-goog-api-key"] == "AIza-test"
    assert [c["role"] for c in body["contents"]] == ["user", "model", "user"]
    assert [p["text"] for p in body["contents"][-1]["parts"]][0] == "مرحبا" and len(body["contents"][-1]["parts"]) == 2   # the last-turn note
    assert body["systemInstruction"]["parts"][0]["text"] == chat.system and "responseJsonSchema" in body["generationConfig"]
    assert out["done"] and out["summary"] == "כל הכבוד"
    assert (chat.input_tokens, chat.output_tokens, chat.model) == (200, 50, "gemini-3.1-flash-lite")   # thoughts are output
    tutor.model = DEFAULT_MODEL   # switched back in the panel: the next conversation is Claude's
    tutor.start("l2", "m", None, "", "s", "d", None)
    assert len(claude.calls) == 1


def test_a_model_without_its_key_or_a_blocked_answer_fails_politely(monkeypatch):
    from app.tutor import TutorUnavailable
    with pytest.raises(TutorUnavailable):
        Tutor(FakeClient(), "gemini-3.1-flash-lite").start("l2", "m", None, "", "s", "d", None)
    with pytest.raises(TutorUnavailable):
        Tutor(None, DEFAULT_MODEL, gemini_key="AIza-test").start("l2", "m", None, "", "s", "d", None)
    monkeypatch.setattr("app.tutor.urllib.request.urlopen", GeminiHTTP(finish="SAFETY"))
    with pytest.raises(TutorUnavailable):
        Tutor(None, "gemini-3.1-flash-lite", gemini_key="AIza-test").start("l2", "m", None, "", "s", "d", None)


def test_the_gemini_key_alone_turns_the_game_on(monkeypatch):
    from app.tutor import GEMINI_DEFAULT_MODEL
    for name in ("ANTHROPIC_API_KEY", "CLAUDE_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "TUTOR_MODEL"):
        monkeypatch.delenv(name, raising=False)
    assert load_tutor() is None
    monkeypatch.setenv("GEMINI_API_KEY", "AIza-test")
    tutor = load_tutor()
    assert (tutor.client, tutor.gemini_key, tutor.model) == (None, "AIza-test", GEMINI_DEFAULT_MODEL)
    assert load_tutor("sk-ant-x", "", "AIza-test").model == DEFAULT_MODEL   # with both keys, Claude stays the default


# --- the feedback form at a conversation's end --------------------------------------------------------------------

class NotesAuth(TutorAuth):
    """Keeps the feedback notes; `old_table`: the table's kind check is the one from before the tutor's own kind."""

    def __init__(self, old_table=False):
        super().__init__()
        self.notes, self.old_table = [], old_table

    def add_feedback(self, row):
        from app.auth import AuthUnavailable
        if self.old_table and row["kind"] == "tutor":
            raise AuthUnavailable('supabase answered 400: new row violates check constraint "feedback_kind_check" (23514)')
        self.notes.append(dict(row))


def test_a_note_on_a_finished_conversation_joins_the_feedback_with_its_scenario_and_model(monkeypatch):
    monkeypatch.delenv("TUTOR_OPEN", raising=False)
    auth = NotesAuth()
    with client(auth, FakeClient()) as c:
        chat = start(c).json()
        sent = c.post("/api/tutor/feedback", json={"id": chat["id"], "quality": 4, "spoken": 2, "message": " יותר  מדי פורמלי "},
                      headers=bearer("teacher"))
        assert sent.status_code == 200 and sent.json() == {"ok": True}
        (note,) = auth.notes
        assert (note["kind"], note["rating"], note["screen"], note["message"]) == ("tutor", 4, "tutor", "יותר מדי פורמלי")
        assert note["item"] == f"{BY_ID['l2']['title']} · ערבית מדוברת 2/5 · {DEFAULT_MODEL}" and note["email"] == "t@b.c"
        bad = [c.post("/api/tutor/feedback", json={"id": chat["id"], **body}, headers=bearer("teacher")).status_code
               for body in ({"quality": 0, "spoken": 3}, {"quality": 3}, {"quality": True, "spoken": 3},
                            {"quality": 3, "spoken": 3, "message": "x" * 1001})]
        assert bad == [400, 400, 400, 400]
        assert c.post("/api/tutor/feedback", json={"id": chat["id"], "quality": 3, "spoken": 3},
                      headers=bearer("other")).status_code in (403, 410)   # not theirs to tell about
        assert c.post("/api/tutor/feedback", json={"id": "gone", "quality": 3, "spoken": 3},
                      headers=bearer("teacher")).status_code == 410
        assert len(auth.notes) == 1


def test_before_the_table_has_the_tutor_kind_the_note_is_kept_as_an_idea(monkeypatch):
    monkeypatch.delenv("TUTOR_OPEN", raising=False)
    auth = NotesAuth(old_table=True)
    with client(auth, FakeClient()) as c:
        chat = start(c).json()
        assert c.post("/api/tutor/feedback", json={"id": chat["id"], "quality": 5, "spoken": 5},
                      headers=bearer("teacher")).status_code == 200
    (note,) = auth.notes
    assert note["kind"] == "idea" and note["screen"] == "tutor" and note["rating"] == 5


def test_a_long_scenario_name_is_shortened_and_the_model_is_kept_whole():
    from app import feedback
    row = feedback.tutor_note({"quality": 3, "spoken": 4}, "תרחיש " * 40, "claude-sonnet-5-5")
    assert len(row["item"]) <= feedback.MAX_CONTEXT and row["item"].endswith(" · ערבית מדוברת 4/5 · claude-sonnet-5-5")
    assert feedback.tutor_note({"quality": 3, "spoken": 4}, "שוק", "")["item"].endswith("· unknown")


# ---- the tutor's voice: ElevenLabs only, a Palestinian voice for a man's part and one for a woman's --------------------

@pytest.fixture
def voices(monkeypatch):
    """ElevenLabs set for יאללה נדבר through the environment, its speech faked: the (text, voice) it was asked."""
    from app import tts
    said = []
    monkeypatch.setenv("ELEVEN_LABS_API_KEY", "el-key")
    monkeypatch.setenv("ELEVEN_LABS_TUTOR_VOICE_ID", "palman01")
    monkeypatch.setenv("ELEVEN_LABS_TUTOR_FEMALE_VOICE_ID", "palwoman1")
    monkeypatch.setattr(tts.ElevenLabsTTS, "speak_clear", lambda self, text, voice, model=tts.TUTOR_MODEL:
                        said.append((text, voice)) or b"RIFF-" + voice.encode())
    return said


def test_the_tutors_messages_are_said_by_elevenlabs_in_the_parts_voice_each_time(voices):
    with client(TutorAuth(), FakeClient()) as c:
        assert c.get("/api/tutor", headers=bearer("teacher")).json()["voice"] is True
        man = start(c, scenario="l2").json()   # ח'ליל
        r = c.get(f"/api/tutor/say/{man['id']}/0", headers=bearer("teacher"))
        assert r.status_code == 200 and r.content == b"RIFF-palman01" and r.headers["x-tts-provider"] == "elevenlabs.io"
        assert r.headers["content-type"] == "audio/mpeg"   # the full model in 44.1 kHz MP3, as the voice's own sample
        assert voices == [("كيف حالَكْ؟", "palman01")]   # the message's own Arabic, the "you" voiced as its reading has it
        again = c.get(f"/api/tutor/say/{man['id']}/0", headers=bearer("teacher"))
        assert len(voices) == 2 and "no-store" in again.headers["cache-control"]   # no cache: said anew each time
        assert c.get(f"/api/tutor/say/{man['id']}/1", headers=bearer("teacher")).status_code == 404   # no such message yet
        kept = c.app.state.tutor._chats[man["id"]]
        assert kept.tts_chars == 2 * len("كيف حالَكْ؟") and kept.tts_cost > 0   # each play is billed: both are counted
        assert "x-tutor-usage" not in again.headers   # the summary's line is brought up to date only once it has ended
        kept.done = True   # the goodbye, said after the summary: a manager's line counts its voice too
        import json
        late = json.loads(c.get(f"/api/tutor/say/{man['id']}/0", headers=bearer("teacher")).headers["x-tutor-usage"])
        assert late["tts_chars"] == 3 * len("كيف حالَكْ؟") and late["eleven_cost"] > 0
        woman = start(c, scenario="l3").json()   # רובה
        assert c.get(f"/api/tutor/say/{woman['id']}/0", headers=bearer("teacher")).content == b"RIFF-palwoman1"


def test_only_the_conversations_own_account_hears_it(voices):
    with client(TutorAuth(), FakeClient()) as c:
        chat = start(c).json()
        t = c.app.state.tutor
        t._chats[chat["id"]].user_id = "someone-else"   # the conversation of another account
        assert c.get(f"/api/tutor/say/{chat['id']}/0", headers=bearer("teacher")).status_code == 410
        assert c.get("/api/tutor/say/no-such-chat/0", headers=bearer("teacher")).status_code == 410
        assert voices == []


def test_without_a_voice_the_tutor_stays_silent_and_never_uses_sawtak(monkeypatch):
    from app import tts
    for k in ("ELEVEN_LABS_API_KEY", "ELEVEN_LABS_TUTOR_VOICE_ID", "ELEVEN_LABS_TUTOR_FEMALE_VOICE_ID"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(tts.ElevenLabsTTS, "speak_clear", lambda *a: pytest.fail("no voice set"))
    with client(TutorAuth(), FakeClient()) as c:
        assert c.get("/api/tutor", headers=bearer("teacher")).json()["voice"] is False
        chat = start(c).json()
        assert c.get(f"/api/tutor/say/{chat['id']}/0", headers=bearer("teacher")).status_code == 503


def test_a_part_whose_own_voice_is_not_chosen_takes_the_other(voices, monkeypatch):
    monkeypatch.delenv("ELEVEN_LABS_TUTOR_FEMALE_VOICE_ID")
    with client(TutorAuth(), FakeClient()) as c:
        woman = start(c, scenario="l3").json()
        assert c.get(f"/api/tutor/say/{woman['id']}/0", headers=bearer("teacher")).content == b"RIFF-palman01"


# ---- ElevenLabs hears the student, when the tier's switch is on ------------------------------------------------------

@pytest.fixture
def hearing(monkeypatch):
    """The switch on for managers (FEATURE_PINS), the key set, ElevenLabs' speech to text faked: what it was given."""
    from app import main as main_module
    got = []
    monkeypatch.setenv("FEATURE_PINS", "tutor.eleven_stt:admin=on")
    monkeypatch.setenv("ELEVEN_LABS_API_KEY", "el-key")

    def transcribe(key, audio, mime, keyterms=None):
        got.append({"key": key, "audio": audio, "mime": mime, "terms": keyterms})
        main_module.last_stt["seconds"] = 1.5   # where its last word ended
        return "مرحبا كيفك"
    monkeypatch.setattr(main_module, "eleven_transcribe", transcribe)
    return got


def test_with_the_switch_on_elevenlabs_hears_the_student_with_the_lessons_words(hearing):
    with client(TutorAuth(), FakeClient()) as c:
        assert c.get("/api/tutor", headers=bearer("teacher")).json()["stt"] is True
        chat = start(c, scenario="l2").json()
        r = c.post("/api/tutor/hear", data={"id": chat["id"]}, files={"audio": ("speech", b"OggS" * 500, "audio/webm")},
                   headers=bearer("teacher"))
        assert r.status_code == 200 and r.json()["text"] == "مرحبا كيفك" and r.json()["tr"] == "מַרְחַבַּא כִּיפַכּ"
        (call,) = hearing
        assert c.app.state.tutor._chats[chat["id"]].stt_seconds == 1.5   # in what the conversation cost
        assert call["key"] == "el-key" and call["mime"] == "audio/webm" and call["audio"].startswith(b"OggS")
        from app.tutor import vocabulary
        learnt, _ = vocabulary("2")
        assert call["terms"][0] == learnt[-1][0] and len(call["terms"]) == len(learnt)   # the latest lesson's words first
        assert c.post("/api/tutor/hear", data={"id": "nope"}, files={"audio": ("speech", b"x" * 2000, "audio/webm")},
                      headers=bearer("teacher")).status_code == 410
        big = b"x" * (2 * 1024 * 1024 + 10)
        assert c.post("/api/tutor/hear", data={"id": chat["id"]}, files={"audio": ("speech", big, "audio/webm")},
                      headers=bearer("teacher")).status_code == 413


def test_with_the_switch_off_the_browser_hears_as_before(hearing, monkeypatch):
    monkeypatch.setenv("FEATURE_PINS", "tutor.eleven_stt:admin=off")
    with client(TutorAuth(), FakeClient()) as c:
        assert c.get("/api/tutor", headers=bearer("teacher")).json()["stt"] is False
        chat = start(c).json()
        r = c.post("/api/tutor/hear", data={"id": chat["id"]}, files={"audio": ("speech", b"x" * 2000, "audio/webm")},
                   headers=bearer("teacher"))
        assert r.status_code == 403 and hearing == []


def recognizer(monkeypatch, refuse):
    """ElevenLabs' speech to text, faked: refuses (422) the requests `refuse` says no to; the requests' form fields."""
    from app import tts
    sent = []
    monkeypatch.setattr(tts, "_stt_works", [])

    class Answer(io.BytesIO):
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def field(data, name):
        m = re.search(rb'name="' + name.encode() + rb'"\r\n\r\n([^\r]*)', data)
        return m and m.group(1).decode()

    def urlopen(req, timeout=None):
        form = {"model": field(req.data, "model_id"), "language": field(req.data, "language_code"),
                "terms": req.data.count(b'name="keyterms"')}
        sent.append(form)
        if refuse(form):
            raise tts.urllib.error.HTTPError(req.full_url, 422, "no", {}, io.BytesIO(b"{}"))
        return Answer(json.dumps({"text": " شو اسمك "}).encode())
    monkeypatch.setattr(tts.urllib.request, "urlopen", urlopen)
    return sent


def test_the_recognizer_asks_for_scribe_v3_in_levantine_arabic_with_at_most_100_words(monkeypatch):
    from app import tts
    sent = recognizer(monkeypatch, lambda f: False)
    words = ["شو", "اسم", "شو", "x" * 60] + [f"كلمة{i}" for i in range(150)]
    assert tts.eleven_transcribe("k", b"audio", "audio/webm", words) == "شو اسمك"
    assert sent == [{"model": "scribe_v3", "language": "ajp", "terms": 100}]   # deduped, too long dropped, 100 at most


def test_a_refused_model_or_dialect_falls_back_and_the_one_taken_is_kept(monkeypatch):
    from app import tts
    sent = recognizer(monkeypatch, lambda f: f["language"] == "ajp")   # the dialect is not taken
    assert tts.eleven_transcribe("k", b"audio", "audio/webm", ["شو"]) == "شو اسمك"
    assert [(f["model"], f["language"]) for f in sent] == [("scribe_v3", "ajp"), ("scribe_v3", "ar")]
    sent.clear()
    tts.eleven_transcribe("k", b"audio", "audio/webm", ["شو"])
    assert [(f["model"], f["language"]) for f in sent] == [("scribe_v3", "ar")]   # remembered: no second try


def test_when_every_try_is_refused_the_last_resort_has_no_words(monkeypatch):
    from app import tts
    sent = recognizer(monkeypatch, lambda f: f["terms"] > 0)   # the words themselves are refused
    assert tts.eleven_transcribe("k", b"audio", "audio/webm", ["شو"]) == "شو اسمك"
    assert sent[-1] == {"model": "scribe_v2", "language": "ar", "terms": 0} and len(sent) == 4


def test_the_tutor_says_what_of_elevenlabs_is_missing_by_name_only(voices, monkeypatch):
    with client(TutorAuth(), FakeClient()) as c:
        assert c.get("/api/tutor", headers=bearer("teacher")).json()["voice_missing"] == []
        monkeypatch.delenv("ELEVEN_LABS_TUTOR_FEMALE_VOICE_ID")
        assert c.get("/api/tutor", headers=bearer("teacher")).json()["voice_missing"] == ["ELEVEN_LABS_TUTOR_FEMALE_VOICE_ID"]
        monkeypatch.delenv("ELEVEN_LABS_API_KEY")
        info = c.get("/api/tutor", headers=bearer("teacher")).json()
        assert info["voice_missing"] == ["ELEVEN_LABS_API_KEY", "ELEVEN_LABS_TUTOR_FEMALE_VOICE_ID"] and info["voice"] is False
        assert "el-key" not in str(info) and "palman01" not in str(info)   # names, never values


@pytest.mark.parametrize("status, says", [(401, "דחה את המפתח"), (403, "הרשאת Text to Speech"),
                                          (404, "לא נמצא בחשבון"), (422, "המודל eleven_v3"),
                                          (402, "קרדיט"), (500, "לא זמין כרגע")])
def test_an_elevenlabs_failure_names_the_setting_to_look_at(voices, monkeypatch, status, says):
    from app import tts
    def fail(self, text, voice, model=tts.TUTOR_MODEL):
        raise tts.TTSUnavailable(f"elevenlabs error {status}: x", status)
    monkeypatch.setattr(tts.ElevenLabsTTS, "speak_clear", fail)
    with client(TutorAuth(), FakeClient()) as c:
        chat = start(c).json()
        r = c.get(f"/api/tutor/say/{chat['id']}/0", headers=bearer("teacher"))
        assert r.status_code == 503 and says in r.json()["detail"]


def test_a_missing_key_or_voice_is_named_in_the_answer(voices, monkeypatch):
    with client(TutorAuth(), FakeClient()) as c:
        chat = start(c).json()
        monkeypatch.delenv("ELEVEN_LABS_TUTOR_VOICE_ID"); monkeypatch.delenv("ELEVEN_LABS_TUTOR_FEMALE_VOICE_ID")
        assert "ELEVEN_LABS_TUTOR_VOICE_ID" in c.get(f"/api/tutor/say/{chat['id']}/0", headers=bearer("teacher")).json()["detail"]
        monkeypatch.delenv("ELEVEN_LABS_API_KEY")
        assert "ELEVEN_LABS_API_KEY" in c.get(f"/api/tutor/say/{chat['id']}/0", headers=bearer("teacher")).json()["detail"]


def test_what_was_recognized_is_written_in_hebrew_letters_as_the_course_writes_it():
    from app.tutor import letters
    assert letters("منيح الحمد لله") == "מְנִיח אֵלְחַמְדֻ לִלַّה"   # words of the course, as it spells them
    assert letters("كيفك؟") == "כִּיפַכּ?"
    assert letters("ويسام") == "ויסאם"   # not the course's: letter by letter, a final letter at the end
    assert letters("خليل") == "חַ'לִיל"   # the course has the name
    assert letters("غسيل") == "ע'סיל" and letters("ثلج") == "ת'לג'" and letters("ضيف") == "דֿיף"   # geresh, and דֿ for ض
    assert letters("מְנִיח بس") == "מְנִיח בַּסّ"   # Hebrew letters stay
    with client(TutorAuth(), FakeClient()) as c:
        r = c.post("/api/tutor/letters", json={"text": "انا مبسوط"}, headers=bearer("teacher"))
        assert r.status_code == 200 and r.json() == {"tr": "אַנַא מַבְּסוּט"}
        assert c.post("/api/tutor/letters", json={"text": "x" * 400}, headers=bearer("teacher")).status_code == 400


def test_the_trials_comparison_is_kept_with_the_conversation():
    auth = TutorAuth()
    with client(auth, FakeClient()) as c:
        chat = start(c).json()
        body = {"id": chat["id"], "chosen": "eleven",
                "browser": {"text": "منيح", "tr": "מְנִיח", "engine": "Android Chrome · ar-PS"},
                "eleven": {"text": "منيح الحمد لله", "tr": "מְנִיח…", "model": "scribe_v3", "language": "ajp", "hints": 57}}
        assert c.post("/api/tutor/stt-choice", json=body, headers=bearer("teacher")).json() == {"ok": True}
        entry = c.app.state.tutor.get_any(chat["id"]).log[-1]
        assert entry["from"] == "stt" and entry["chosen"] == "eleven" and entry["browser"]["engine"] == "Android Chrome · ar-PS"
        assert entry["eleven"] == {"text": "منيح الحمد لله", "tr": "מְנִיח…", "model": "scribe_v3", "language": "ajp", "hints": 57}
        assert auth.chats[chat["id"]]["messages"][-1]["from"] == "stt"   # in its row of tutor_chats
        assert c.post("/api/tutor/stt-choice", json={**body, "chosen": "x"}, headers=bearer("teacher")).status_code == 400
        assert c.post("/api/tutor/stt-choice", json={**body, "id": "nope"}, headers=bearer("teacher")).status_code == 410
        # the tutor's own messages are the ones it says: the comparison is not one of them
        assert [e["from"] for e in c.app.state.tutor.get_any(chat["id"]).log].count("tutor") == 1


def test_the_panel_counts_the_choices_by_browser_and_by_model():
    auth = TutorAuth()
    auth.tutor_stt_choices = lambda since: [
        {"from": "stt", "at": "2026-11-23T06:00:00+00:00", "chosen": "eleven", "browser": {"engine": "Android Chrome"}, "eleven": {"model": "scribe_v3"}},
        {"from": "stt", "at": "2026-11-23T06:01:00+00:00", "chosen": "browser", "browser": {"engine": "Android Chrome"}, "eleven": {"model": "scribe_v3"}},
        {"from": "stt", "at": "2026-11-23T06:02:00+00:00", "chosen": "eleven", "browser": {"engine": "Windows Chrome"}, "eleven": {"model": "scribe_v2"}}]
    with client(auth, FakeClient()) as c:
        d = c.get("/api/admin/stt-compare", headers=bearer("teacher")).json()
    assert d["total"] == 3 and d["chosen"] == {"browser": 1, "eleven": 2, "same": 0, "neither": 0}
    assert d["by_engine"]["Android Chrome"] == {"browser": 1, "eleven": 1, "same": 0, "neither": 0}
    assert d["by_model"]["scribe_v2"]["eleven"] == 1 and d["latest"][0]["at"].endswith("06:02:00+00:00")


def test_arabic_vowel_signs_on_hebrew_letters_become_hebrew_points():
    from app.tutor import hebrew_marks
    marked = "עَלَיْכُם"   # the model's עلَيْكُم: Arabic signs on Hebrew letters (empty boxes)
    assert hebrew_marks(marked) == "עַלַיְכֻם" and hebrew_marks("סַّ") == "סַّ"   # the shadda stays
    words = (("السلام", "אֵ(ל)סַּלַאם", "שלום"), ("عليكم", marked, "עליכם"))
    with client(TutorAuth(), FakeClient(script={1: answer(words=words)})) as c:
        reply = start(c).json()["message"]
    from app.tutor import TR_OF, norm   # words the course has: written as the course writes them
    assert reply["tr"] == f"{TR_OF[norm('السلام')]} {TR_OF[norm('عليكم')]}" and not any("ً" <= ch <= "ْ" and ch != "ّ" for ch in reply["tr"])


def test_the_chosen_voices_own_sample_is_given_for_each_part(voices, monkeypatch):
    from app import main as main_module
    asked = []

    def api(path, key, body=None):
        asked.append(path)
        return {"name": path.rsplit("/", 1)[1].upper(), "preview_url": f"https://storage.example/{path.rsplit('/', 1)[1]}.mp3"}
    monkeypatch.setattr(main_module, "eleven_api", api)
    with client(TutorAuth(), FakeClient()) as c:
        man = c.get("/api/tutor/voice-sample", headers=bearer("teacher")).json()
        woman = c.get("/api/tutor/voice-sample?she=true", headers=bearer("teacher")).json()
        c.get("/api/tutor/voice-sample", headers=bearer("teacher"))
    assert man == {"voice_id": "palman01", "name": "PALMAN01", "preview_url": "https://storage.example/palman01.mp3"}
    assert woman["voice_id"] == "palwoman1" and asked == ["/voices/palman01", "/voices/palwoman1"]   # asked once each


def test_the_trial_says_a_message_with_the_model_the_device_chose(voices, monkeypatch):
    from app import tts
    models = []
    monkeypatch.setattr(tts.ElevenLabsTTS, "speak_clear", lambda self, text, voice, model=tts.TUTOR_MODEL: models.append(model) or b"ID3")
    with client(TutorAuth(), FakeClient()) as c:
        chat = start(c).json()
        for q in ("", "?model=eleven_v4", "?model=eleven_multilingual_v2", "?model=../../x"):
            assert c.get(f"/api/tutor/say/{chat['id']}/0{q}", headers=bearer("teacher")).status_code == 200
    assert models == ["eleven_v3", "eleven_v4", "eleven_multilingual_v2", "eleven_v3"]   # the default is v3; an unknown one: it


def test_a_corrected_sentence_is_said_right_before_the_reply(voices):
    with client(TutorAuth(), FakeClient(script={2: answer(fix="انا اكلت شاورما", note="בניב אומרים אַכַּלְת")})) as c:
        chat = start(c).json()
        c.post("/api/tutor/turn", json={"id": chat["id"], "text": "انا اكلتي شاورمه"}, headers=bearer("teacher"))
        c.post("/api/tutor/turn", json={"id": chat["id"], "text": "شكرا"}, headers=bearer("teacher"))
        c.get(f"/api/tutor/say/{chat['id']}/1", headers=bearer("teacher"))
        c.get(f"/api/tutor/say/{chat['id']}/2", headers=bearer("teacher"))
    assert voices[0][0] == "انا اكلت شاورما. كيف حالَكْ؟"   # the correction heard, then the reply
    assert voices[1][0] == "كيف حالَكْ؟"   # a sentence without a mistake: the reply alone


def test_a_dagesh_only_in_bet_kaf_and_the_vowel_vav_a_doubled_letter_takes_the_shadda():
    """The teacher's rule (feedback #59): no dagesh but in בּ and כּ; where a letter is doubled, the shadda."""
    from app.tutor import hebrew_marks, letters, no_dagesh, system_prompt, SCENARIOS

    assert no_dagesh("חַמּוּדִי") == "חַמّוּדִי" and no_dagesh("אֵ(ל)סּוּק") == "אֵ(ל)סّוּק"   # doubled: the shadda
    assert no_dagesh("תּוּפַّאחַה תּוּם") == "תוּפַّאחַה תוּם"   # a word's first letter: just dropped
    assert no_dagesh("כַּבְּתֵן אַיּוּבּ וּאִשְתַרֵינַא") == "כַּבְּתֵן אַיّוּבּ וּאִשְתַרֵינַא"   # בּ כּ וּ stay
    assert hebrew_marks("אַסַּ") == "אַסַّ" and "ּ" not in letters("الصّف").replace("כּ", "").replace("בּ", "")
    prompt = system_prompt(SCENARIOS[0], "m")
    assert "never a dagesh" in prompt and "adds nothing the student has" in prompt


def test_the_character_leads_and_varies_on_the_whole_lesson():
    """The teacher's guidance: the character leads; the talk varies on the chosen lesson's sentences (all its topics,
    not only the story), may use every earlier lesson, and keeps to this one."""
    from app.phrases import CATEGORIES, PHRASES
    from app.tutor import LEARN, SCENARIOS, lesson_lines, system_prompt

    sc = SCENARIOS[0]
    lines = lesson_lines(sc["lesson"], sc["story"])
    topics = {c["id"] for c in CATEGORIES if c["lesson"] == sc["lesson"] and c["id"] not in LEARN}
    ar = {line.split(" | ")[0] for line in lines}
    assert len(lines) == len(ar) and lines[0].split(" | ")[0] == next(p for p in PHRASES if p["cat"] == sc["story"])["variants"][0][0]
    assert {p["cat"] for p in PHRASES if p["variants"][0][0] in ar} >= topics - {sc["story"]} - {
        c for c in topics if not any(p["cat"] == c for p in PHRASES)}   # every topic of the lesson, not only the story
    prompt = system_prompt(sc, "f")
    assert "YOU lead the conversation" in prompt and "variations on the" in prompt and lines[-1] in prompt


def test_the_last_turn_tells_a_manager_what_the_conversation_cost_and_a_student_never():
    from app.tutor import DEFAULT_MODEL, for_viewer
    from app.tutor_usage import cost

    with client(TutorAuth(), FakeClient()) as c:
        opened = start(c).json()
        turns = [c.post("/api/tutor/turn", json={"id": opened["id"], "text": f"جملة {k}"}, headers=bearer("teacher")).json()
                 for k in range(MAX_TURNS)]
    assert all("usage" not in t for t in turns[:-1])   # only the end says it
    calls = MAX_TURNS + 1   # the opening and each sentence, 100 tokens in and 20 out each
    model = cost(DEFAULT_MODEL, 100 * calls, 20 * calls)
    assert turns[-1]["usage"] == {"model": DEFAULT_MODEL, "input_tokens": 100 * calls, "output_tokens": 20 * calls,
                                  "model_cost": model, "tts_chars": 0, "stt_seconds": 0, "eleven_cost": 0, "eleven_tts_cost": 0, "eleven_stt_cost": 0, "cost": model}
    assert "usage" not in for_viewer(turns[-1], manager=False) and for_viewer(turns[-1], manager=True) == turns[-1]


@pytest.mark.parametrize("ar, model, shown", [
    ("الخير", "אֵלְכֵּיר", "אֵלְחֵ'יר"),       # a wrong letter (כּ for خ): the course's spelling
    ("صباح", "צְבַאח", "צַבַּאח"),             # the course's word with other points: the course's
    ("اسمك؟", "אִסְמַ-כּ?", "אִסְמַ-כּ?"),     # a pronoun ending: its vowel goes by the student, the model's stays
    ("انتِ", "אִנְתִי", "אִנְתִי"),            # a form the course has another way (the feminine): the model's
    ("رامي", "רַאמִי", "רַאמִי"),              # a word the course does not have: the model's
])
def test_a_word_the_course_has_is_shown_as_the_course_writes_it(ar, model, shown):
    """A teacher's note: צְבַאח אֵלְכֵּיר for صباح الخير."""
    from app.tutor import checked_tr
    assert checked_tr(ar, model) == shown


@pytest.mark.parametrize("given, shown", [
    ("לַא، קֻל אַנַא סַאְלַת צַאחְבּ-יسؤال?", "לַא, קֻל אַנַא סַאְלַת צַאחְבּ-י סאאל?"),   # glued, and the Arabic comma
    ("בניב אומרים تلاتين", "בניב אומרים תַלַאתִין"),   # an Arabic word the course has: as the course writes it
    ("حطّه", "חטّה"),                                 # the shadda stays with its letter
    ("אַיّוּבּ, מַרְחַבַּא", "אַיّוּבּ, מַרְחַבַּא"),      # nothing in Arabic script: as it is
])
def test_no_arabic_script_is_left_in_hebrew_letters(given, shown):
    """A teacher's note on the daily talk: 'לַא، קֻל אַנַא סַאְלַת צַאחְבּ-יسؤال?'."""
    from app.tutor import tidy_tr
    assert tidy_tr(given) == shown


def test_the_reply_correction_and_summary_have_no_arabic_script(monkeypatch):
    words = (("لا", "לַא،", "לא"), ("صاحبي", "צַאחְבּ-יسؤال?", "חבר שלי"))
    fixed = {**answer(fix="انا سألت", note="אומרים سألت"), "fix_tr": "אַנַא سألت"}
    with client(TutorAuth(), FakeClient(script={1: answer(words=words), 2: fixed})) as c:
        opened = start(c).json()
        turn = c.post("/api/tutor/turn", json={"id": opened["id"], "text": "انا سالو"}, headers=bearer("teacher")).json()
    arabic = re.compile(r"[ء-ي،؟]")
    assert not arabic.search(opened["message"]["tr"]) and opened["message"]["tr"].startswith("לַא, צַאחְבּ-י ")
    assert turn["fix"] and not arabic.search(turn["fix"]["tr"] + turn["fix"]["note"])


def test_what_elevenlabs_said_and_heard_is_in_the_conversations_cost(monkeypatch):
    from app.tutor import Chat, heard_for, said_for, usage_of
    from app.tutor_usage import cost, eleven_stt_cost, eleven_tts_cost

    monkeypatch.delenv("ELEVEN_TTS_PER_1K_USD", raising=False)
    monkeypatch.delenv("ELEVEN_STT_PER_HOUR_USD", raising=False)
    chat = Chat("c", "l1", "f", None, "", "")
    chat.input_tokens, chat.output_tokens = 10_000, 1_000
    said_for(chat, "ا" * 1000, "eleven_v3")          # $0.10 per 1,000 characters
    said_for(chat, "ا" * 1000, "eleven_v4_turbo")    # $0.05
    heard_for(chat, 90)                              # $0.40 an hour
    u = usage_of(chat)
    assert u["tts_chars"] == 2000 and u["stt_seconds"] == 90
    assert u["eleven_cost"] == pytest.approx(0.10 + 0.05 + 0.01)
    assert u["cost"] == pytest.approx(cost(chat.model, 10_000, 1_000) + 0.16)
    monkeypatch.setenv("ELEVEN_TTS_PER_1K_USD", "0.08")
    monkeypatch.setenv("ELEVEN_STT_PER_HOUR_USD", "0.22")
    assert eleven_tts_cost("eleven_v3", 1000) == pytest.approx(0.08) and eleven_stt_cost(3600) == pytest.approx(0.22)


def test_a_recordings_billed_length_is_where_its_last_word_ended():
    from app.tts import audio_seconds
    assert audio_seconds({"words": [{"text": "مرحبا", "end": 0.8}, {"text": " ", "end": 1.0}, {"text": "كيفك", "end": 2.35}]}, 99) == 2.35
    assert audio_seconds({"text": ""}, 12_000) == 3.0   # no timings: the size at a browser recording's rate


def test_the_you_pronoun_is_said_as_its_reading_has_it_to_a_man_or_a_woman():
    """#104: חבריך written to a woman was said "ṣāḥbak": the voice reads a bare ك as -ak."""
    from app.tutor import voiced_you
    assert voiced_you("كيف صاحبك؟", "כִּיף צַאחְבִּ-כּ?") == "كيف صاحبِكْ؟"
    assert voiced_you("كيف حالك", "כִּיף חַאלַ-כּ") == "كيف حالَكْ"
    assert voiced_you("شو اسمك", "שוּ אִסְמֵכּ") == "شو اسمِكْ"
    assert voiced_you("كمان مرّة", "כַּמַאן מַרّה") == "كمان مرّة"   # a ك that is no pronoun: as it was
    assert voiced_you("كيف حالك", "כִּיף") == "كيف حالك"   # not as many words: as it was


def test_the_daily_talks_correction_is_not_said_twice():
    """The talk of 17.12: the app said "لا. قول: انا اكلت شاورمة" from fix_ar, and the message said it again, otherwise
    (شوهاما). The message keeps only its ask to say it again."""
    from app.tutor import without_said_fix
    w = lambda ar, tr, he="": {"ar": ar, "tr": tr, "he": he, "name": False}
    data = {"words": [w("لا.", "לַא."), w("قول:", "קוּל:"), w("انا", "אַנַא"), w("اكلت", "אַכַּלְת"),
                      w("شوهاما.", "שוּהַאמַא."), w("مرة", "מַרַّה"), w("تانية!", "תַאנְיֵה!")],
            "he": "לא. תגיד: אני אכלתי שווארמה. עוד פעם!"}
    out = without_said_fix(data)   # and no "say it again": the talk goes on
    assert [x["ar"] for x in out["words"]] == ["حلو!"] and out["he"] == "יופי!"
    on = without_said_fix({**data, "words": data["words"] + [w("مين", "מִין"), w("اكل؟", "אַכַּל?")],
                           "he": "לא. תגיד: אני אכלתי שווארמה. עוד פעם! מי אכל?"})
    assert [x["ar"] for x in on["words"]] == ["مين", "اكل؟"]
    plain = {"words": [w("حلو!", "חִלוּ!"), w("مين", "מִין"), w("اكل؟", "אַכַּל?")], "he": "יופי! מי אכל?"}
    assert without_said_fix(plain) == plain   # a message with no correction in it is left as it is


def test_how_the_dialect_is_spoken_or_spelled_is_never_a_mistake():
    """What the recognizer wrote of a sound said the local way (a glottal ق), or how it spelled it, is right."""
    from app.tutor import system_prompt
    prompt = system_prompt(SCENARIOS[0], "m")
    assert "You read a speech recognition, not their writing" in prompt and "ق said as a glottal stop" in prompt
    assert "do not make a sentence up for" in prompt


def test_the_tutors_own_arabic_must_be_a_natives_sentence_from_the_first_message():
    """A broken opening (انت مين فتح الباب؟, two questions glued together) is ruled out as a principle, for every
    character and lesson."""
    from app.tutor import system_prompt
    p = system_prompt(BY_ID[next(iter(BY_ID))], "m")
    assert "YOUR OWN ARABIC IS ALWAYS RIGHT, from the very first message" in p
    assert "never the two glued together" in p


def test_a_manager_has_no_daily_limit_and_a_student_keeps_theirs(monkeypatch):
    students_have_the_tutor(monkeypatch)
    with client(TutorAuth(kept_today=DAILY_LIMIT), FakeClient()) as c:
        assert c.get("/api/tutor", headers=bearer("teacher")).json()["left"] is None
        for _ in range(2):
            r = start(c)
            assert r.status_code == 200 and r.json()["left"] is None
        assert start(c, "student").status_code == 429   # a student: the day's conversations are over
