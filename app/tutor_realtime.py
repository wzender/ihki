"""The game שיחה יומית עם רפיק (a trial, the managers' only): the daily talk as a live voice call with ChatGPT. OpenAI's realtime model
hears the student, answers and speaks in one go, as ChatGPT's voice mode does, so the talk flows. Our tutor still
writes the rest of each turn after it: the page sends what was said both ways (POST /api/tutor/live/{id}/said) and the
tutor (Tutor.annotate) gives the Hebrew letters, the translation, a correction and, at the end, the summary, shown in
the chat as a typed turn is. The student never sees Arabic script: the page shows the tutor's Hebrew letters only.

The page talks to OpenAI directly (WebRTC), with a short-lived client secret this server makes with OPENAI_API_KEY
(POST /v1/realtime/client_secrets), so the key stays here. The session is made here too: the conversation's own
instructions (its scenario, the lesson's words, the daily talk's plan) with a voice-call ending, the part's voice,
OpenAI's transcription of the student in Arabic, and a calm turn detection that gives the student time to answer."""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request

API = "https://api.openai.com/v1"
CALLS_URL = API + "/realtime/calls"   # where the page sends its WebRTC offer, with the client secret
DEFAULT_MODEL = "gpt-realtime-2.1"
VOICES = {False: "cedar", True: "marin"}   # a man's part, a woman's
TRANSCRIBE_MODEL = "gpt-4o-transcribe"
TIMEOUT = 20
# dollars per million tokens: (text in, cached text in, text out, audio in, cached audio in, audio out). An estimate
# from the published prices, for the summary's cost line; a model not listed has the full model's.
PRICES = {"gpt-realtime-2.1": (4.0, 0.4, 16.0, 32.0, 0.4, 64.0),
          "gpt-realtime-2.1-mini": (0.6, 0.06, 2.4, 10.0, 0.3, 20.0)}


class RealtimeUnavailable(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def model() -> str:
    return os.environ.get("OPENAI_REALTIME_MODEL", "").strip() or DEFAULT_MODEL


def voice_call(system: str, opening: str, turns: int, done: int) -> str:
    """The conversation's instructions for a voice call: the same tutor, speaking instead of writing JSON."""
    left = max(1, turns - done)
    fixed = "THIS TALK HAS FIXED QUESTIONS" in system   # the school's questions about a video (video_talks.py)
    return f"""{system}

THIS CONVERSATION IS NOW A LIVE VOICE CALL. Forget the answer's fields above (heard_tr, words, fix_*, summary): never
say or write JSON, field names or Hebrew letters. Just speak, as {"she" if "woman" in system[:300] else "he"} would on the phone:
your message in spoken Palestinian Arabic only, one or two short sentences, warm and natural, at an easy pace for a
beginner. Everything above about the lesson, the words the student knows, leading with one question at a time and
correcting gently still holds. A real mistake: say the right sentence once in passing, as a friend does ("بنقول ..."),
and {"ask them to say it again, once, as the talk's rules above say" if fixed else "go on; never ask them to repeat it"}. If you did not catch what they said, say so kindly in simple words.
The app shows the student the Hebrew letters, the translation and the corrections on screen: you only speak.
EVERY WORD YOU SAY IS SAID TO THE STUDENT, as part of the talk itself: a reaction to what they said and your next
question, in the words they learnt. Never think aloud, never talk about the conversation, the lesson or how you will
go on ("let me think", "let us make it simpler", "how shall we continue"), never explain what you are doing. When you
are not sure what to say next, ask a simple question from the lesson's words.
CORRECT ONLY WHAT YOU ARE SURE YOU HEARD WRONG: a sentence that is right, or right but for a small word, gets no
"بنقول": react to it and go on.{" The question's Hebrew translation, where the talk's rules above allow it, is the only Hebrew you say." if fixed else ""}
YOUR ARABIC IS THE SPOKEN PALESTINIAN DIALECT ONLY, in every word and every sound: you are a Palestinian talking to a
friend at home, never a newsreader, a teacher of grammar or a book. Not one word, form or pronunciation of Modern
Standard Arabic (فصحى), and none of another dialect (Egyptian, Gulf, Iraqi). Before each sentence leaves your mouth,
ask yourself how it is said in the street in Jerusalem or Haifa, and say that:
- the words: شو (never ماذا or ما), ليش (never لماذا), وين (never أين), كيف, قدّيش (never كم), هلّق (never الآن),
  بدّي (never أريد), كتير (never جدًّا or كثيرًا), منيح (never جيّد), اه or ايوه (never نعم), مش (never ليس or لا before
  a noun or an adjective), هاد / هاي / هدول (never هذا / هذه / هؤلاء), هيك (never هكذا), احنا (never نحن), انتو, هون
  and هناك (never هنا and هنالك), اشي (never شيء), كمان (never أيضًا), بسّ (never لكن or فقط), لازم, عشان (never لأنّ or لكي),
  في for "there is" (never يوجد), مع السّلامة and يعطيك العافية.
- the verbs: the present with بـ (بحكي، بتروح، بيشرب، بنعرف), never the bare form of the book (أتكلّم، تذهب); the future
  with رح (رح اروح), never سوف or سـ; "not" as ما before the verb (ما بعرف); "want" as بدّي، بدّك، بدّه.
- the sounds: no case endings and no tanween at the ends of words (كتاب, never كتابٌ; بيت كبير, never بيتٌ كبيرٌ);
  ة at the end is a short "e" or "a" (مدرسة: madrase); the vowels and the rhythm of the dialect, light and quick.
The words above are examples of the rule, not its limit: whatever you say, say it as the dialect does. The word lists
above are in the dialect already: say their words as they are written there.

{"The call ends when the last of the fixed questions has been answered: close as the talk's rules above say. It lasts"
 if fixed else "The call lasts"} {left} more sentence{"s" if left != 1 else ""} of the student{" at most" if fixed else ""}. After their last one, answer it and say goodbye
warmly in one sentence, and ask nothing more.

Remember, in every sentence to the very last: the spoken Palestinian dialect only, never Modern Standard Arabic.

{f"Begin the call by saying exactly this, and nothing else: {opening}" if opening else
 "Begin the call yourself, now: a short greeting for the time of day, your name, and your first question, as the rules "
 "above say (one light question that opens a small situation, in words the student knows)."}"""


def session(system: str, opening: str, turns: int, done: int, she: bool, keywords: list[str]) -> dict:
    """The realtime session the client secret is made for."""
    # what is being said, in words (a bare list of words makes the recognizer write one of them for unclear speech)
    prompt = "حوار قصير بالعامية الفلسطينية بين طالب مبتدئ ومعلّمه." + \
        (" كلمات من الدرس: " + "، ".join(keywords[:12]) + "." if keywords else "")
    return {"type": "realtime", "model": model(), "instructions": voice_call(system, opening, turns, done),
            "output_modalities": ["audio"],
            "audio": {"input": {"transcription": {"model": TRANSCRIBE_MODEL, "language": "ar",
                                                  **({"prompt": prompt} if prompt else {})},
                                # a phone on its speaker or a laptop: the microphone is far from the mouth; the
                                # page says near_field when the microphone is a headset's
                                "noise_reduction": {"type": "far_field"},
                                # a beginner thinks before answering (#106): wait for the sentence to end
                                "turn_detection": {"type": "semantic_vad", "eagerness": "low"}},
                      "output": {"voice": VOICES[bool(she)]}}}


def client_secret(key: str, body: dict) -> dict:
    """A short-lived secret for the page's call: {"value", "expires_at"}. RealtimeUnavailable when OpenAI refuses."""
    req = urllib.request.Request(API + "/realtime/client_secrets",
                                 data=json.dumps({"session": body}).encode(),
                                 headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                                          "User-Agent": "ihki/1.0"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as res:
            data = json.load(res)
    except urllib.error.HTTPError as e:
        detail = e.read()[:1000].decode("utf-8", "replace")
        try:
            detail = json.loads(detail).get("error", {}).get("message") or detail
        except (ValueError, AttributeError):
            pass
        raise RealtimeUnavailable(detail.strip()[:300] or "refused", e.code) from None
    except (OSError, ValueError) as e:
        raise RealtimeUnavailable(f"no answer ({e})") from None
    if not isinstance(data, dict) or not data.get("value"):
        raise RealtimeUnavailable("no client secret in the answer")
    return {"value": data["value"], "expires_at": data.get("expires_at")}


def _n(d, *path) -> int:
    for k in path:
        d = d.get(k) if isinstance(d, dict) else None
    return d if isinstance(d, int) and d > 0 else 0


KINDS = ("text_input_tokens", "text_cached_input_tokens", "text_output_tokens",
         "audio_input_tokens", "audio_cached_input_tokens", "audio_output_tokens")   # in PRICES' order
MAX_RESPONSE_TOKENS = 2_000_000   # a page's report is not trusted beyond a sane bound


def price(name: str = "") -> tuple:
    """The model's six prices: the server's setting (tutor_usage.overrides) where it has them, else the list above."""
    from .tutor_usage import overrides
    name = name or model()
    set_ = (overrides().get("realtime") or {}).get(name)
    if isinstance(set_, list) and len(set_) == 6 and all(isinstance(x, (int, float)) and x >= 0 for x in set_):
        return tuple(set_)
    return PRICES.get(name, PRICES[DEFAULT_MODEL])


def tokens(usage: dict | None) -> dict:
    """One response's tokens, kind by kind (KINDS), from response.done's usage: the cached ones apart from the rest."""
    if not isinstance(usage, dict):
        return dict.fromkeys(KINDS, 0)
    i, o = usage.get("input_token_details") or {}, usage.get("output_token_details") or {}
    text_cached, audio_cached = _n(i, "cached_tokens_details", "text_tokens"), _n(i, "cached_tokens_details", "audio_tokens")
    counts = (max(0, _n(i, "text_tokens") - text_cached), text_cached, _n(o, "text_tokens"),
              max(0, _n(i, "audio_tokens") - audio_cached), audio_cached, _n(o, "audio_tokens"))
    return {k: min(v, MAX_RESPONSE_TOKENS) for k, v in zip(KINDS, counts)}


def cost_of(counts: dict, name: str = "") -> float:
    """The dollars of tokens counted kind by kind (KINDS)."""
    return sum(max(0, int(counts.get(k) or 0)) * p for k, p in zip(KINDS, price(name))) / 1e6


def cost(usage: dict | None, name: str = "") -> float:
    """The dollars of one response of the realtime model, from response.done's usage (an estimate)."""
    if not isinstance(usage, dict):
        return 0.0
    return round(min(cost_of(tokens(usage), name), 5.0), 6)   # a page's report is not trusted beyond a sane bound
