"""The game שיחה יומית עם רפיק (the managers' only, a trial; app/tutor_realtime.py): the daily talk as a live ChatGPT
voice call. The page gets
a short-lived secret made with the server's OpenAI key for a session built from the conversation itself (its
instructions as a voice call, the part's voice, a calm turn detection), connects to OpenAI, and sends each exchange
back; the tutor writes the turn (Hebrew letters, translation, correction, summary) and what the call cost is counted."""
import io
import json

import pytest

from app import tutor_realtime
from test_tutor import FakeClient, TutorAuth, answer, bearer, client, start
from test_morning import MorningAuth


class Answer(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeOpenAI:
    def __init__(self, status=200):
        self.seen, self.status = [], status

    def __call__(self, req, timeout=None):
        self.seen.append((req.full_url, req.headers.get("Authorization"), json.loads(req.data)))
        if self.status != 200:
            import urllib.error
            raise urllib.error.HTTPError(req.full_url, self.status, "no", {},
                                         io.BytesIO(b'{"error":{"message":"Incorrect API key"}}'))
        return Answer(json.dumps({"value": "ek_123", "expires_at": 1}).encode())


@pytest.fixture
def openai(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    fake = FakeOpenAI()
    monkeypatch.setattr(tutor_realtime.urllib.request, "urlopen", fake)
    return fake


USAGE = {"input_token_details": {"text_tokens": 3000, "audio_tokens": 600,
                                 "cached_tokens_details": {"text_tokens": 2000, "audio_tokens": 0}},
         "output_token_details": {"text_tokens": 40, "audio_tokens": 1200}}


def test_the_call_is_chatgpts_with_the_conversations_own_session_and_the_key_kept_here(openai):
    with client(TutorAuth(), FakeClient()) as c:
        info = c.get("/api/tutor", headers=bearer("teacher")).json()
        assert info["chatgpt"] is True and info["chatgpt_key"] is True
        chat = start(c, scenario="l3").json()   # רובה: a woman's part
        d = c.post("/api/tutor/live", json={"id": chat["id"], "engine": "openai"}, headers=bearer("teacher")).json()
        assert d == {"engine": "openai", "client_secret": "ek_123", "calls_url": "https://api.openai.com/v1/realtime/calls",
                     "model": "gpt-realtime-2.1", "chat_id": chat["id"], "since": 0, "turns": d["turns"], "turn": 0,
                     "transcription": d["transcription"]}
        assert d["transcription"]["language"] == "ar" and d["transcription"]["prompt"].startswith("حوار قصير")
        assert d["turns"] >= 1
        ((url, auth, body),) = openai.seen
        s = body["session"]
        assert url.endswith("/realtime/client_secrets") and auth == "Bearer sk-test" and "sk-test" not in json.dumps(d)
        assert s["audio"]["output"]["voice"] == "marin" and s["audio"]["input"]["turn_detection"]["eagerness"] == "low"
        assert s["audio"]["input"]["transcription"]["language"] == "ar"
        assert s["audio"]["input"]["noise_reduction"] == {"type": "far_field"}   # a phone on its speaker, a laptop
        # the recognizer is told what is being said, in words, with a few of the lesson's (not a bare list of words)
        assert s["audio"]["input"]["transcription"]["prompt"].startswith("حوار قصير بالعامية الفلسطينية")
        assert s["audio"]["input"]["transcription"]["prompt"].count("،") <= 11
        assert "LIVE VOICE CALL" in s["instructions"] and chat["message"]["ar"] in s["instructions"].split("exactly this")[-1]
        assert "never ask them to repeat" in s["instructions"]
        # the voice speaks the spoken Palestinian dialect only: said as a rule, with its words, verbs and sounds, and again at the end
        voice = s["instructions"].split("LIVE VOICE CALL")[-1]
        assert "SPOKEN PALESTINIAN DIALECT ONLY" in voice and "never ماذا" in voice and "never the bare form of the book" in voice
        assert "no case endings" in voice and voice.rstrip().rsplit("Remember", 1)[-1].startswith(", in every sentence")


def test_each_exchange_becomes_a_turn_written_by_the_tutor_and_its_cost_is_counted(openai):
    with client(TutorAuth(), FakeClient(script={2: answer(fix="انا مبسوط كتير", note="כך אומרים")})) as c:
        chat = start(c).json()
        opening = c.post(f"/api/tutor/live/{chat['id']}/said", json={"said": "", "reply": "", "usage": USAGE},
                         headers=bearer("teacher"))
        assert opening.json() == {"turn": 0}   # the opening line: only its cost
        r = c.post(f"/api/tutor/live/{chat['id']}/said", headers=bearer("teacher"),
                   json={"said": "انا مبسوط", "reply": "كيف حالك؟", "usage": USAGE})
        assert r.json() == {"turn": 1}
        ((turn,),) = [c.get(f"/api/tutor/live/{chat['id']}?since=0", headers=bearer("teacher")).json()["turns"]]
        assert turn["heard"] == "אַנַא מַבְּסוּט" and turn["reply"]["tr"] == "כִּיף חַאלַ-כּ?" and turn["fix"]["note"] == "כך אומרים"
        live = c.app.state.tutor.get_any(chat["id"])
        assert live.rt_cost == pytest.approx(2 * tutor_realtime.cost(USAGE))
        assert "«كيف حالك؟»" in json.dumps(live.messages[-2], ensure_ascii=False)   # the tutor fills the spoken answer


def test_the_cost_of_a_response_follows_the_prices_and_a_page_cannot_inflate_it():
    # 1000 text in at $4/M, 2000 cached at $0.4/M, 600 audio in at $32/M, 40 text out at $16/M, 1200 audio out at $64/M
    assert tutor_realtime.cost(USAGE, "gpt-realtime-2.1") == pytest.approx((4000 + 800 + 19200 + 640 + 76800) / 1e6)
    assert tutor_realtime.cost({"output_token_details": {"audio_tokens": 10 ** 12}}) == 5.0
    assert tutor_realtime.cost("junk") == 0.0


def test_only_managers_have_it_and_without_the_key_it_says_what_is_missing(monkeypatch, openai):
    with client(TutorAuth(), FakeClient()) as c:
        assert c.get("/api/tutor", headers=bearer("dana")).json().get("chatgpt") is not True   # a student
        chat = start(c).json()
        assert c.post("/api/tutor/live", json={"id": chat["id"], "engine": "openai"}, headers=bearer("dana")).status_code == 403
        assert c.post(f"/api/tutor/live/{chat['id']}/said", json={"said": "x", "reply": "y"},
                      headers=bearer("dana")).status_code == 403
        monkeypatch.delenv("OPENAI_API_KEY")
        assert c.get("/api/tutor", headers=bearer("teacher")).json()["chatgpt_key"] is False
        mine = start(c).json()
        r = c.post("/api/tutor/live", json={"id": mine["id"], "engine": "openai"}, headers=bearer("teacher"))
        assert r.status_code == 503 and "OPENAI_API_KEY" in r.json()["detail"] and not openai.seen


def test_openai_refusing_says_why(monkeypatch, openai):
    openai.status = 401
    with client(TutorAuth(), FakeClient()) as c:
        chat = start(c).json()
        r = c.post("/api/tutor/live", json={"id": chat["id"], "engine": "openai"}, headers=bearer("teacher"))
        assert r.status_code == 503 and "OpenAI" in r.json()["detail"] and "Incorrect API key" in r.json()["detail"]


def test_the_chatgpt_daily_talk_is_with_rafiq_and_the_daily_talk_stays_ramis(openai):
    with client(MorningAuth(), FakeClient()) as c:
        def opened(**extra):
            r = c.post("/api/tutor/start", json={"scenario": "morning", "gender": "m", **extra}, headers=bearer("teacher"))
            assert r.status_code == 200, r.text
            return c.app.state.tutor.get_any(r.json()["id"])
        rafiq, rami = opened(partner="rafiq"), opened()
        assert "رفيق" in rafiq.system and "رامي" not in rafiq.system.split("YOUR ROLE NOW")[-1]
        assert "رامي" in rami.system.split("YOUR ROLE NOW")[-1]


def test_chatgpt_opens_rafiqs_call_itself_and_the_tutor_only_writes_it_for_the_screen(openai):
    """The voice partner carries the call: it writes its own opening (the tutor does not write one first), and its
    judgement of a sentence stands on the screen too."""
    with client(MorningAuth(), FakeClient()) as c:
        r = c.post("/api/tutor/start", json={"scenario": "morning", "gender": "m", "partner": "rafiq"}, headers=bearer("teacher"))
        assert r.status_code == 200 and r.json()["message"] is None
        chat = c.app.state.tutor.get_any(r.json()["id"])
        assert chat.input_tokens == 0 and not chat.log   # no model was asked for an opening
        c.post("/api/tutor/live", json={"id": chat.id, "engine": "openai"}, headers=bearer("teacher"))
        instructions = openai.seen[-1][2]["session"]["instructions"]
        assert "Begin the call yourself, now" in instructions and "exactly this" not in instructions
        c.post(f"/api/tutor/live/{chat.id}/said", json={"said": "", "reply": "مرحبا! انا رفيق. مين فتح الباب؟",
                                                       "usage": USAGE, "opening": True}, headers=bearer("teacher"))
        ((first,),) = [c.get(f"/api/tutor/live/{chat.id}?since=0", headers=bearer("teacher")).json()["turns"]]
        assert first["opening"]["tr"] and first["model"] and chat.turns == 0 and chat.log[0]["from"] == "tutor"
        assert "«مرحبا! انا رفيق. مين فتح الباب؟»" in json.dumps(chat.messages, ensure_ascii=False)
        c.post(f"/api/tutor/live/{chat.id}/said", json={"said": "انا فتحت", "reply": "حلو! وين قعدت؟", "usage": USAGE},
               headers=bearer("teacher"))
        assert "its judgement stands" in json.dumps(chat.messages[-2], ensure_ascii=False)
        # the daily talk with Rami still opens with the tutor's message
        rami = c.post("/api/tutor/start", json={"scenario": "morning", "gender": "m"}, headers=bearer("teacher")).json()
        assert rami["message"]["tr"]


def test_an_answer_to_words_the_machine_did_not_write_down_is_a_turn_too_so_the_call_ends(openai):
    with client(TutorAuth(), FakeClient()) as c:
        chat = start(c).json()
        r = c.post(f"/api/tutor/live/{chat['id']}/said", json={"said": "", "reply": "كيف حالك؟", "usage": USAGE},
                   headers=bearer("teacher"))
        assert r.json() == {"turn": 1}
        live = c.app.state.tutor.get_any(chat["id"])
        assert "did not write down the student's words" in json.dumps(live.messages[-2], ensure_ascii=False)
        gone = c.post("/api/tutor/live/no-such-chat/said", json={"said": "x", "reply": "y"}, headers=bearer("teacher"))
        assert gone.status_code == 410   # the page then ends the call


def test_a_voice_calls_instructions_are_arabic_only_and_bounded_for_a_long_course(openai, monkeypatch):
    """A later stage's student has learnt thousands of words: the voice model gets the rules, the lesson's sentences
    and the newest words and forms that fit, in Arabic only (it only speaks), never the screen's Hebrew letters."""
    import re
    from app import tutor
    from app.tutor import BY_ID, system_prompt
    sc = BY_ID["l10"] if "l10" in BY_ID else next(iter(BY_ID.values()))
    full, voice = system_prompt(sc, "m"), system_prompt(sc, "m", voice=True)
    lists = voice.split("Lines of this lesson")[1].split("YOUR ROLE NOW")[0]
    assert not re.search(r"[\u05d0-\u05ea]", lists) and "heard_tr:" not in voice and "heard_tr:" in full
    assert "YOU lead the conversation" in voice and "YOUR ROLE NOW" in voice and len(voice) < len(full) * 0.7
    monkeypatch.setattr(tutor, "VOICE_WORDS", 200)
    monkeypatch.setattr(tutor, "VOICE_FORMS", 300)
    small = system_prompt(sc, "m", voice=True)
    forms = small.split("known too):\n")[2].split("\n\n")[0]
    newest = tutor.forms_by_lesson(sc["lesson"])[-1]
    assert len(forms) <= 300 and newest in forms.split() and len(small) < len(voice)   # the newest are kept
    with client(TutorAuth(), FakeClient()) as c:   # the call is made with it
        chat = start(c).json()
        c.post("/api/tutor/live", json={"id": chat["id"], "engine": "openai"}, headers=bearer("teacher"))
        assert "heard_tr:" not in openai.seen[-1][2]["session"]["instructions"]


def test_the_students_sentence_is_the_voice_models_own_hearing_when_it_wrote_it_down(openai):
    """ChatGPT does not say the student's words back: the page asks it to write them down, silently, and sends them
    as the turn's `said`; where it did not, `said` is the transcription's."""
    with client(TutorAuth(), FakeClient()) as c:
        chat = start(c).json()
        c.post("/api/tutor/live", json={"id": chat["id"], "engine": "openai"}, headers=bearer("teacher"))
        rules = openai.seen[-1][2]["session"]["instructions"]
        assert "SAY BACK" not in rules and "قلت" not in rules
        assert "Never think aloud" in rules and "CORRECT ONLY WHAT YOU ARE SURE YOU HEARD WRONG" in rules
        c.post(f"/api/tutor/live/{chat['id']}/said", headers=bearer("teacher"),
               json={"said": "انا بدّي كيس حليب", "reply": "قلت لك: حلو! وين الدكّان؟", "usage": USAGE,
                     "heard_by": "voice", "heard_usage": USAGE})
        live = c.app.state.tutor.get_any(chat["id"])
        asked = json.dumps(live.messages[-3:-1], ensure_ascii=False)
        assert "انا بدّي كيس حليب" in asked and "«قلت لك: حلو! وين الدكّان؟»" in asked   # the answer whole, as said
        assert live.live[-1]["heard_by"] == "voice"
        assert live.rt_tokens == {k: 2 * v for k, v in tutor_realtime.tokens(USAGE).items()}   # both requests cost
        c.post(f"/api/tutor/live/{chat['id']}/said", headers=bearer("teacher"),
               json={"said": "في البيت", "reply": "حلو!", "usage": USAGE})
        assert live.live[-1]["heard_by"] == "transcription"


def test_a_talk_of_the_schools_fixed_questions_about_a_video(openai):
    """The managers' Rafiq asks the school's questions about a video, in order; the call ends on his goodbye once every
    question has had its answer, not before."""
    from app import video_talks
    talk = video_talks.TALKS[0]
    n = len(talk["questions"])
    with client(MorningAuth(), FakeClient()) as c:
        listed = c.get("/api/tutor", headers=bearer("teacher")).json()["video_talks"]
        assert [(t["id"], t["lesson"], t["title"], t["questions"]) for t in listed] == [(talk["id"], "6.2", talk["title"], n)]
        videos = listed[0]["videos"]   # watched before the talk, in the page's own player
        assert [v["url"] for v in videos] == [u for _, u in talk["videos"]] and len(videos) == 3
        assert videos[0]["embed"].startswith("https://player.vimeo.com/video/1258592918?") and "h=5ad885294a" in videos[0]["embed"]
        chat = c.post("/api/tutor/start", headers=bearer("teacher"),
                      json={"scenario": "morning", "gender": "m", "partner": "rafiq", "talk": talk["id"]}).json()
        assert chat["turns"] == 2 * n and chat["message"] is None
        d = c.post("/api/tutor/live", json={"id": chat["id"], "engine": "openai"}, headers=bearer("teacher")).json()
        assert d["closes_on"] == "مع السلامة" and d["least"] == n and d["turns"] == 2 * n
        rules = openai.seen[-1][2]["session"]["instructions"]
        assert "THIS TALK HAS FIXED QUESTIONS" in rules and all(q[0] in rules for q in talk["questions"])
        # the school's sample answers and the video's words: the content is judged by them, in the student's own words
        assert "كان وجهه شاحب." in rules and "never read one out before the student" in rules and "any sensible answer is right" in rules
        assert "- متكتك | מטופח" in rules and "- راحت عليك | הפסדת" in rules and "You have not been given" not in rules
        assert "ASK THEM TO\n  SAY IT AGAIN" in rules and "never ask them to repeat it" not in rules
        assert "NEVER GO ON TO THE NEXT QUESTION BEFORE THE STUDENT HAS ANSWERED" in rules and "a short, natural and fun" not in rules
        say = lambda reply: c.post(f"/api/tutor/live/{chat['id']}/said", headers=bearer("teacher"),
                                   json={"said": "اه", "reply": reply, "usage": USAGE})
        live = c.app.state.tutor.get_any(chat["id"])
        say("ممتاز! مع السلامة")   # a goodbye before every question was asked does not end it
        assert not live.done
        for _ in range(n - 2):
            say("تمام!")
        assert not live.done and live.turns == n - 1
        say("ممتاز! شاطر كتير. مع السلامة")
        assert live.done and live.live[-1]["summary"] and say("x").status_code == 409
    with client(MorningAuth(), FakeClient()) as c:   # the daily talk itself is as it was
        chat = c.post("/api/tutor/start", headers=bearer("teacher"),
                      json={"scenario": "morning", "gender": "m", "partner": "rafiq"}).json()
        d = c.post("/api/tutor/live", json={"id": chat["id"], "engine": "openai"}, headers=bearer("teacher")).json()
        assert "closes_on" not in d and "never ask them to repeat it" in openai.seen[-1][2]["session"]["instructions"]


def test_a_talk_written_in_the_course_is_offered_and_asked_by_rafiq(openai):
    """A topic of kind "talk" in the course (written through the MCP's course tools) is a talk as the one in code is:
    listed for the managers' Rafiq with its videos, and asked with its questions, sample answers and word topics."""
    import copy
    from app import course, course_draft
    doc, was = copy.deepcopy(course.document()), course.current()
    new, _ = course_draft.apply(doc, {"op": "add_topic", "level": 1, "n": 1, "tid": "talk", "name": "הדוד והסיפור", "kind": "talk",
                                      "talk": {"videos": [{"title": "חלק 1", "url": "https://vimeo.com/1258592918/5ad885294a"}],
                                               "story": "הדוד פותח את הדלת ופניו חיוורות.", "words": ["new"]}})
    new, _ = course_draft.apply(new, {"op": "add_items", "cat": "l1-talk", "items": [
        {"he": "איך היו פני הדוד?", "ar": "كيف كان وجه الخال؟", "answer": "كان وجهه شاحب."},
        {"he": "ומה אתה עושה?", "ar": "وانت شو بتعمل؟", "answer": "כל תשובה הגיונית מתקבלת"}]})
    course.use(new, course.compile_course(new))
    try:
        with client(MorningAuth(), FakeClient()) as c:
            listed = c.get("/api/tutor", headers=bearer("teacher")).json()["video_talks"]
            assert [(t["id"], t["lesson"], t["questions"]) for t in listed] == [("l1-talk", "1", 2), ("hakawati-uncle", "6.2", 7)]
            assert listed[0]["videos"][0]["embed"].startswith("https://player.vimeo.com/video/1258592918?")
            chat = c.post("/api/tutor/start", headers=bearer("teacher"),
                          json={"scenario": "morning", "gender": "m", "partner": "rafiq", "talk": "l1-talk"}).json()
            assert chat["turns"] == 4
            d = c.post("/api/tutor/live", json={"id": chat["id"], "engine": "openai"}, headers=bearer("teacher")).json()
            assert d["least"] == 2
            rules = openai.seen[-1][2]["session"]["instructions"]
            assert "1. كيف كان وجه الخال؟   (in Hebrew: איך היו פני הדוד?)" in rules and "1. كان وجهه شاحب." in rules
            assert "WHAT HAPPENS IN THE VIDEO:\nהדוד פותח את הדלת ופניו חיוורות." in rules and "THE VIDEO'S WORDS" in rules
            assert "«הדוד והסיפור»" in rules and "THE 2 QUESTIONS" in rules
    finally:
        course.use(doc, was)
