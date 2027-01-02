"""יאללה נדבר's morning talk (app/morning.py): a daily conversation built for the student from their recordings (the
sentences they find hard), their earlier talks (the corrections, what they told, the summaries) and their lesson
(new words), with the character of that lesson."""
from datetime import datetime, timezone

from test_tutor import FakeClient, TutorAuth, bearer, client

from app import morning
from app.phrases import CATEGORIES, PHRASES
from app.tutor import BY_ID, system_prompt


def said(p, score):
    return {"cat": p["cat"], "phrase": p.get("key", p["he"]), "score": score, "created_at": "2026-11-20T08:00:00+00:00"}


def lesson_phrases(lesson):
    of = {c["id"]: c["lesson"] for c in CATEGORIES}
    return [p for p in PHRASES if of.get(p["cat"]) == lesson and len(p["tr"].split()) > 1]


class _L2(list):   # the second lesson's sentences, read once the course is served
    def __getitem__(self, i):
        return lesson_phrases("2")[i]


L2 = _L2()
EARLIER = [{"scenario": "l2", "created_at": "2026-11-20T08:00:00+00:00", "messages": [
    {"from": "tutor", "tr": "שוּ אִסְמַכּ?"},
    {"from": "student", "text": "اسمي دانة وعندي اخت بتتجوز", "tr": "אִסְמִי דַאנַה"},
    {"from": "student", "text": "انا عمري تلاتون", "tr": "אַנַא עֻמְרִי תַלַאתוּן",
     "fix": {"ar": "انا عمري تلاتين", "tr": "אַנַא עֻמְרִי תַלַאתִין", "note": "בניב אומרים תַלַאתִין"}},
    {"from": "tutor", "tr": "מַעַ אִסַּלַאמֶה", "summary": "עבדת יפה על המספרים"}]}]


def test_the_plan_takes_the_hard_sentences_the_mistakes_and_new_words():
    good, hard, harder = L2[0], L2[1], L2[2]
    attempts = [said(good, 95), said(hard, 60), said(hard, 50), said(harder, 30)]
    p = morning.plan(attempts, EARLIER)
    assert p["lesson"] == "2" and p["base"] == "l2" and p["who"] == "ראמי"   # the lesson of their recordings; always Rami
    assert [w["tr"] for w in p["weak"]] == [harder["tr"], hard["tr"]]   # the lowest first; a sentence said well is not
    assert p["fixes"][0]["note"] == "בניב אומרים תַלַאתִין" and "اسمي دانة وعندي اخت بتتجوز" in p["said"]
    assert p["summaries"] == ["עבדת יפה על המספרים"] and p["knows"]
    assert 0 < len(p["new"]) <= morning.MAX_NEW
    assert not {w["tr"] for w in p["new"]} & {good["tr"], hard["tr"], harder["tr"]}   # none of those already practised
    assert morning.plan(attempts, EARLIER, "3")["lesson"] == "3"   # the lesson the page says wins
    card = morning.shown(p)
    assert "said" not in card and "ar" not in card["weak"][0]   # the card shows no Arabic script and nothing said before


def test_a_first_morning_gets_to_know_the_student():
    p = morning.plan([], [])
    assert not p["knows"] and p["weak"] == [] and p["fixes"] == []
    prompt = system_prompt(morning.scenario(p), "f")
    assert "DAILY TALK" in prompt and "first talk" in prompt


def test_the_tutor_is_told_the_plan():
    attempts = [said(L2[1], 40)]
    sc = morning.scenario(morning.plan(attempts, EARLIER))
    prompt = system_prompt(sc, "f")
    assert L2[1]["tr"] in prompt and "תַלַאתִין" in prompt and "اسمي دانة" in prompt and "עבדת יפה" in prompt
    assert sc["id"] == "morning" and sc["lesson"] == "2"


class MorningAuth(TutorAuth):
    def __init__(self, attempts=(), chats=()):
        super().__init__()
        self.rows, self.earlier = list(attempts), list(chats)

    def attempts(self, token):
        return self.rows

    def tutor_chats_of(self, user_id, limit=12):
        return self.earlier + [{**r, "created_at": datetime.now(timezone.utc).isoformat()} for r in self.chats.values()]


def test_the_card_and_the_talk():
    model = FakeClient()
    with client(MorningAuth([said(L2[1], 40)], EARLIER), model) as c:
        assert c.get("/api/tutor", headers=bearer("teacher")).json()["morning"] is True
        card = c.get("/api/tutor/morning", headers=bearer("teacher")).json()
        assert card["lesson"] == "2" and card["weak"][0]["tr"] == L2[1]["tr"] and card["new"] and not card["done"]
        r = c.post("/api/tutor/start", json={"scenario": "morning", "gender": "f"}, headers=bearer("teacher"))
        assert r.status_code == 200, r.text
        assert L2[1]["tr"] in model.calls[0]["system"][0]["text"] if isinstance(model.calls[0]["system"], list) \
            else L2[1]["tr"] in model.calls[0]["system"]
        turn = c.post("/api/tutor/turn", json={"id": r.json()["id"], "text": "منيح"}, headers=bearer("teacher"))
        assert turn.status_code == 200, turn.text
        assert c.get("/api/tutor/morning", headers=bearer("teacher")).json()["done"]   # had it today


def test_a_student_without_the_switch_has_no_morning_talk():
    with client(MorningAuth(), FakeClient()) as c:
        assert c.get("/api/tutor", headers=bearer("dana")).json().get("morning") in (False, None)
        assert c.get("/api/tutor/morning", headers=bearer("dana")).status_code == 403
        r = c.post("/api/tutor/start", json={"scenario": "morning", "gender": "f"}, headers=bearer("dana"))
        assert r.status_code == 403


def test_the_words_are_of_the_last_lesson_only():
    from app.morning import new_words
    learn = {c["id"] for c in CATEGORIES if c.get("learn") and c["lesson"] == "2"}
    every = [said(p, 90) for p in PHRASES if p["cat"] in learn]
    assert new_words(every, "2") == []   # all practised: none from the next lesson
    p = morning.plan([said(L2[1], 40), said(lesson_phrases("1")[0], 20)], [], "2")
    assert [w["tr"] for w in p["weak"]] == [L2[1]["tr"]]   # the last lesson's hard sentences, not an earlier one's
    prompt = system_prompt(morning.scenario(p), "m")
    assert "A REAL MISTAKE IS CORRECTED" in prompt and "Never use a word of a later lesson" in prompt


def test_the_morning_teacher_says_it_right_in_passing_and_goes_on(monkeypatch):
    from types import SimpleNamespace
    from app.tutor import spoken
    log = [{"from": "tutor", "ar": "شو اكلتو؟"},
           {"from": "student", "text": "احنا اكلتو شاورما",
            "fix": {"ar": "احنا اكلنا شاورما", "tr": "x", "note": "אמרת אַכַּלְתוּ, אבל על עצמנו אומרים אַכַּלְנַא."}},
           {"from": "tutor", "ar": "شو اكلتو؟"}]
    teacher = SimpleNamespace(log=log, sc={"id": "morning"}, gender="f")
    assert spoken(teacher, 1) == "شو اكلتو؟" == spoken(teacher, 1, "reply")   # its message, no Hebrew
    assert spoken(teacher, 1, "fix") == "بنقول: احنا، اكلنا، شاورما."   # apart, slowly; the mistake never said back
    he = SimpleNamespace(log=log, sc={"id": "morning"}, gender="m")
    assert spoken(he, 1, "fix") == "بنقول: احنا، اكلنا، شاورما."
    assert spoken(teacher, 0, "fix") == ""   # no correction before the opening
    role_play = SimpleNamespace(log=log, sc=None, gender="m")
    assert spoken(role_play, 1) == "احنا اكلنا شاورما. شو اكلتو؟"   # a scenario's character: the right sentence alone
    prompt = system_prompt(morning.scenario(morning.plan([], [])), "m")
    assert "friendly, patient partner" in prompt and "Arabic only" in prompt and "never Hebrew" in prompt


def test_a_lesson_without_its_own_scenario_gets_one_made_from_it_not_another_lessons(monkeypatch):
    from app import tutor
    monkeypatch.setattr(tutor, "SCENARIOS", [s for s in tutor.SCENARIOS if s["lesson"] != "2"])
    p = morning.plan([], [], "2")
    assert p["lesson"] == "2" and p["base"] == "lesson-2" and p["who"] == "ראמי"
    sc = morning.scenario(p)
    assert sc["lesson"] == "2" and "this lesson's words" in sc["focus"]   # not lesson 1's (مين، وين، ليش...)
    assert "about what their lessons have taught" in sc["goal"]
    assert tutor.scenario_for("1")["id"] == "l1"


def test_the_tutor_asks_only_what_the_student_can_answer_with_forms_they_learnt():
    prompt = system_prompt(BY_ID["l1"], "m")
    assert "ask only what the student can answer" in prompt and "شو اكل الدّكتور؟" in prompt
    assert 'never ask what the student did' in prompt


def test_the_tutors_words_end_ة_in_ה_and_say_which_uncle():
    from app.tutor import taa_marbuta, uncle_side
    assert taa_marbuta("الحارة", "אֵלְחַארַא.") == "אֵלְחַארַה." and taa_marbuta("حارة", "חַארַא") == "חַארַה"
    assert taa_marbuta("انا", "אַנַא") == "אַנַא"   # an alef that is an alef stays
    assert uncle_side("خالي", "דודי") == "דודי (מצד אמא)" and uncle_side("عمّك", "דודך") == "דודך (מצד אבא)"
    assert uncle_side("خالي", "דודי (מצד אמא)") == "דודי (מצד אמא)" and uncle_side("خالد", "חאלד") == "חאלד"
    prompt = system_prompt(BY_ID["l1"], "m")
    assert "never א (חַארַה" in prompt and "דוד (מצד אמא)" in prompt


def test_the_morning_teacher_takes_any_correct_answer_and_does_not_ask_for_more():
    """Feedback: a correct answer that is not the expected one (falafel for shawarma) or is short is not corrected."""
    sc = morning.scenario(morning.plan([said(L2[1], 40)], EARLIER))
    prompt = system_prompt(sc, "f")
    assert "ANY CORRECT ANSWER IS RIGHT" in prompt
    assert "Never ask them to add to a correct answer" in prompt
    assert "never the student's sentence with words added" in prompt
    assert "never a correct answer" in sc["goal"]


def test_the_daily_talk_is_a_short_threaded_conversation_in_a_closed_language():
    """The teachers' example (Rami, lesson 1): one small situation, followed up turn by turn, one short sentence each,
    only the words and forms learnt, two choices when stuck, a warm close after six sentences; the plan woven in."""
    from app.tutor import Chat, turns_of, MAX_TURNS
    sc = morning.scenario(morning.plan([said(L2[1], 40)], EARLIER))
    prompt = system_prompt(sc, "f")
    assert "NOT a quiz" in prompt and "IRON RULE, A CLOSED LANGUAGE" in prompt and "never ask \"what\"" in prompt
    assert "Threading, the most important" in prompt and "THE SAME situation" in prompt and "ONE short sentence" in prompt
    assert "offer two short choices" in prompt and "close with a smile" in prompt and "رامي: مرحبا! وين الأكل اليوم؟" in prompt
    assert L2[1]["tr"] in prompt and "never as a list, never as a quiz" in prompt   # today's practice, woven in
    assert "Never ask again a" in prompt
    assert "THE RIGHT SENTENCE IS THE STUDENT'S OWN, MENDED" in prompt and 'stays "I"' in prompt
    assert sc["turns"] == morning.TURNS == 6
    chat = Chat("c", "morning", "m", None, "", "")
    chat.sc = sc
    assert turns_of(chat) == 6
    chat.sc = None   # a scenario card's talk: as long as before
    assert turns_of(chat) == MAX_TURNS


def test_a_small_slip_is_let_go_to_keep_the_talk_flowing():
    """#106: قاعد for قعد, a long vowel, a missing ال: the meaning is clear, so the talk goes on without a correction."""
    sc = morning.scenario(morning.plan([said(L2[1], 40)], EARLIER))
    prompt = system_prompt(sc, "f")
    assert "KEEP THE FLOW, BE LIGHT" in prompt and "YOU READ A SPEECH RECOGNITION" in prompt
    assert "KEEP THE TALK FLOWING" in prompt   # the practice tutor's own rule, under it


def test_the_talk_asks_real_questions_and_keeps_the_students_family_theirs():
    """The talk of 17.12: "where is the door today?", "your son" for the student's "my son", the correction written in
    the message too."""
    prompt = system_prompt(morning.scenario(morning.plan([said(L2[1], 40)], EARLIER)), "m")
    assert "Real questions only" in prompt and "never copy its sentences" in prompt and "not a narrator" in prompt
    assert '"mine", never "you" or "yours"' in prompt and 'NEVER write the right sentence in your message' in prompt
    assert "THE TALK GOES ON, IT IS NOT A DRILL" in prompt and "never ask them to say it again" in prompt


def test_the_daily_talk_is_always_with_rami_whatever_the_lesson():
    """Rami is the student's daily partner: another lesson's character never takes his place."""
    from app import tutor
    others = {sc["lesson"] for sc in tutor.SCENARIOS if sc["who"] != "ראמי"}
    for lesson in sorted(others)[:5] + ["1", "11.1"]:
        p = morning.plan([], [], lesson)
        assert (p["who"], p["ar"], p["she"]) == ("ראמי", "رامي", False)
        assert morning.scenario(p)["who"] == "ראמי" and morning.shown(p)["who"] == "ראמי"


def test_the_example_talk_is_in_the_partners_own_name():
    p = morning.plan([], [])
    assert "\nرامي: مرحبا!" in morning.scenario(p)["extra"]
    rafiq = morning.scenario({**p, "who": morning.RAFIQ, "ar": morning.RAFIQ_AR})["extra"]
    assert "\nرفيق: مرحبا!" in rafiq and "رامي:" not in rafiq


def test_a_lesson_not_written_yet_talks_about_the_last_written_lesson_before_it(monkeypatch):
    """A class ahead of the course (stage ד's lesson 27 while only lesson 26 is written): the talk is on the last
    written lesson before it, never on the course's first."""
    from app import phrases
    ids = [l["id"] for l in phrases.LESSONS]
    last = ids[-1]
    monkeypatch.setattr(morning, "LESSONS", [*phrases.LESSONS, {"id": "99.2", "name": "שיעור 27", "soon": True}])
    monkeypatch.setattr(morning, "through", lambda lesson, lessons: lessons[:lessons.index(lesson) + 1] if lesson in lessons else [])
    assert morning.current_lesson("99.2", []) == last
    assert morning.current_lesson(last, []) == last and morning.current_lesson(None, []) == ids[0]


def test_a_hebrew_prompt_says_whether_you_is_a_man_or_a_woman_when_only_the_arabic_tells():
    # feedback #147: שלומך, לך, אותך are written the same to a man and to a woman
    from app.phrases import public_phrases, said_to
    assert said_to("מה שלומך?", "כִּיף חַאלַ-כּ?") == "m" and said_to("מה שלומך?", "כִּיף חַאלֵ-כּ?") == "f"
    assert said_to("אביך בבית?", "אַבּוּ-כּ פִי אֵלְבֵּית?") == "m" and said_to("אביך בבית?", "אַבּוּ-כִּי פִי אֵלְבֵּית?") == "f"
    assert said_to("מה שלומך? (לגבר)", "כִּיף חַאלַ-כּ?") is None            # the sentence's own note is enough
    assert said_to("בן כמה אתה?", "קַדֵّיש עֹמְרַ-כּ?") is None              # אתה already says it
    assert said_to("מה שמך? ומה שמך?", "שוּ אִסְמַ-כּ? וּשוּ אִסְמֵ-כּ?") is None   # a dialogue speaks to both
    assert said_to("אני מירושלים", "אַנַא מִן אֵלְקֻדְס") is None and said_to("שמכם", "אִסֵםְ-כֹּם") is None
    shown = public_phrases()
    assert any(p.get("to") for p in shown) and not any(p.get("to") for p in shown if p.get("read"))
