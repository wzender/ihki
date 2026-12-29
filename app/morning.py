"""יאללה נדבר's morning conversation: once a day, a talk with a tutor who knows the student. It is built for the
student from what the server already keeps: their recordings (the sentences they find hard), their earlier
conversations with the tutor (the corrections they got, what they told about themselves, the summaries), and the
lesson they are on (a few words of it they have not practised yet, to learn in the talk).

`plan` makes the day's plan out of those rows; `scenario` turns it into a scenario as tutor.system_prompt reads one
(its `goal`, `focus` and the `extra` the morning adds). Nothing here calls a model or the database."""
from __future__ import annotations

from . import tutor
from .phrases import CATEGORIES, LESSONS, PHRASES, through

ID = "morning"   # the scenario's id: one conversation a day
WEAK_BELOW = 75   # a sentence whose best score is under this is one to practise again
MAX_WEAK = 4
MAX_FIXES = 3
MAX_NEW = 3
MAX_SAID = 25   # the student's own earlier sentences the tutor reads (what they told about themselves)
MAX_SUMMARIES = 3
RECENT_CHATS = 12


TURNS = 6   # the student's sentences in a daily talk: a short conversation of 5-6 exchanges, not a long quiz


def _key(p: dict) -> tuple[str, str]:
    return p["cat"], p.get("key", p["he"])


def _lesson_of_cat() -> dict[str, str]:
    return {c["id"]: c["lesson"] for c in CATEGORIES}


def current_lesson(asked: str | None, attempts: list[dict]) -> str:
    """The lesson the student is on: the one the page says (the class's lesson the student chose; one not written yet
    is the last written lesson before it), else that of their latest recording, else the course's first."""
    ready = [l["id"] for l in LESSONS if not l.get("soon")]
    if asked in ready:
        return asked
    earlier = [l for l in through(asked, [l["id"] for l in LESSONS]) if l in ready] if asked else []
    if earlier:   # a lesson still to be written (its class is ahead of the course): the last written one before it
        return earlier[-1]
    of = _lesson_of_cat()
    for r in attempts:   # newest first
        if of.get(r.get("cat")) in ready:
            return of[r["cat"]]
    return ready[0] if ready else ""


def weak_sentences(attempts: list[dict], lesson: str) -> list[dict]:
    """The sentences of the student's last lesson that they have tried and not yet said well: the lowest best score
    first, then the most tries."""
    upto = {lesson}
    of = _lesson_of_cat()
    best: dict[tuple, int] = {}
    tries: dict[tuple, int] = {}
    for r in attempts:
        k = (r.get("cat"), r.get("phrase"))
        if of.get(k[0]) not in upto or r.get("score") is None:
            continue
        best[k] = max(best.get(k, 0), int(r["score"]))
        tries[k] = tries.get(k, 0) + 1
    by_key = {_key(p): p for p in PHRASES}
    weak = [k for k, b in best.items() if b < WEAK_BELOW and k in by_key]
    weak.sort(key=lambda k: (best[k], -tries[k]))
    return [{"ar": by_key[k]["variants"][0][0], "tr": by_key[k]["tr"], "he": by_key[k]["he"], "best": best[k]}
            for k in weak[:MAX_WEAK]]


def new_words(attempts: list[dict], lesson: str) -> list[dict]:
    """A few words of the lesson's word lists the student has not practised yet; never a later lesson's (none, once
    they have practised them all)."""
    tried = {(r.get("cat"), r.get("phrase")) for r in attempts}
    learn = {c["id"]: c["lesson"] for c in CATEGORIES if c.get("learn")}
    words = [p for p in PHRASES if learn.get(p["cat"]) == lesson and _key(p) not in tried and len(p["tr"].split()) <= 3]
    return [{"ar": p["variants"][0][0], "tr": p["tr"], "he": p["he"]} for p in words[:MAX_NEW]]


def memory(chats: list[dict]) -> dict:
    """What the earlier conversations (newest first: their `messages` as the page shows them) tell the tutor: the
    corrections the student got (each once), their own sentences, and the tutor's summaries."""
    fixes, said, summaries, seen = [], [], [], set()
    for chat in chats[:RECENT_CHATS]:
        for m in reversed(chat.get("messages") or []):
            if not isinstance(m, dict):
                continue
            if m.get("from") == "student":
                fix = m.get("fix") or {}
                note = str(fix.get("note") or "").strip()
                if note and note not in seen and len(fixes) < MAX_FIXES:
                    seen.add(note)
                    fixes.append({"said": str(m.get("tr") or m.get("text") or "").strip(),
                                  "tr": str(fix.get("tr") or "").strip(), "ar": str(fix.get("ar") or "").strip(),
                                  "note": note})
                text = str(m.get("text") or "").strip()
                if text and len(said) < MAX_SAID:
                    said.append(text)
            elif m.get("from") == "tutor" and m.get("summary") and len(summaries) < MAX_SUMMARIES:
                summaries.append(str(m["summary"]).strip())
    return {"fixes": fixes, "said": said, "summaries": summaries}


WHO, WHO_AR = "ראמי", "رامي"   # the daily talk's partner, every day and every lesson
RAFIQ, RAFIQ_AR = "רפיק", "رفيق"   # the partner of שיחה יומית עם רפיק, the daily talk as a live ChatGPT call


def plan(attempts: list[dict], chats: list[dict], lesson: str | None = None) -> dict:
    """The day's plan: the lesson, its frame (that lesson's scenario), and what the talk practises. The partner is
    always Rami, whatever the lesson: the student talks every day with the same friend, who knows them."""
    at = current_lesson(lesson, attempts)
    sc = tutor.scenario_for(at)   # the lesson's own, or one made from it: never another lesson's frame
    mem = memory(chats)
    return {"lesson": at, "base": sc["id"], "who": WHO, "ar": WHO_AR, "she": False,
            "weak": weak_sentences(attempts, at), "fixes": mem["fixes"], "new": new_words(attempts, at),
            "said": mem["said"], "summaries": mem["summaries"], "knows": bool(mem["said"])}


def shown(p: dict) -> dict:
    """The plan as the page shows it on the card (nothing of what was said before, nor the Arabic script)."""
    return {"lesson": p["lesson"], "who": p["who"], "ar": p["ar"], "she": p["she"], "knows": p["knows"],
            "weak": [{"tr": w["tr"], "he": w["he"]} for w in p["weak"]],
            "fixes": [{"tr": f["tr"], "note": f["note"]} for f in p["fixes"]],
            "new": [{"tr": w["tr"], "he": w["he"]} for w in p["new"]]}


def scenario(p: dict) -> dict:
    """The plan as a scenario for tutor.system_prompt: the character of the student's lesson, meeting them for the
    day's talk, with what to practise woven into it."""
    base = tutor.BY_ID.get(p["base"]) or tutor.scenario_for(p["lesson"])
    she = "she" if p["she"] else "he"
    lines = lambda xs: "\n".join(f"- {x['ar']} | {x['tr']} | {x['he']}" for x in xs) or "- (none)"
    fixes = "\n".join(f"- they said \"{f['said']}\"; right: {f['ar']} | {f['tr']} ({f['note']})" for f in p["fixes"]) or "- (none)"
    said = "\n".join(f"- {s}" for s in p["said"]) or "- (nothing yet: this is your first talk; get to know them)"
    summaries = "\n".join(f"- {s}" for s in p["summaries"]) or "- (none)"
    extra = f"""THIS IS THE STUDENT'S DAILY TALK WITH YOU. You are a friendly, patient partner for a light conversation in
spoken Arabic, who knows them and wants them to speak correctly.

THE GOAL: a short, natural and fun conversation of {TURNS} exchanges, NOT a quiz of unrelated questions. The student
should finish it feeling that they really held a conversation in Arabic.

IRON RULE, A CLOSED LANGUAGE: use only the words and forms their lessons up to lesson {p["lesson"]} have taught (the
lists below): no new word, no question word they have not learnt (if the lists have no شو, never ask "what"), and no
verb form they have not learnt, in your sentences AND in the answers your questions call for (if they have learnt the
past only for "he" and "she", ask about someone else, never what they or you did). Before each question, think of the
answer it calls for and check that every word and form of it is in the lists. Never use a word of a later lesson.

HOW TO HOLD THE TALK:
- Opening: a short greeting for the time of day and one light first question that opens a small situation made of
  the lesson's words (the food is gone, the door is open, where the dog or a friend is today). If they told you
  something about themselves before (below), the situation may build on it; never invent facts about them.
- Real questions only: before asking, check that a person would really ask it and could answer it from their life
  or the situation. A sentence built by putting another word into a pattern is not enough: it must make sense with
  that word. The example below shows the style only: never copy its sentences.
- You are the partner, not a narrator: each of your turns (but the last) ends with one question to the student;
  you speak of their life as theirs and never tell it as yours.
- Threading, the most important: in every turn first react briefly to their answer (say their word back, or praise
  it in one word: حلو! شاطر!), then ask a follow-up question about THE SAME situation, for 3-4 turns, so that it is a
  conversation and not a jump between subjects. Then you may open one new small situation. Never ask again a
  question you already asked.
- Length: ONE short sentence in each of your turns. Let the student talk.
- Soft help: when they are stuck, answer in Hebrew or say nothing, do not explain: offer two short choices from their
  words, so that they pick one and answer in Arabic (e.g. "في البيت؟ في الحارة؟").
- Closing: on their last sentence (the {TURNS}th), close with a smile: praise and thanks (شاطر! / شاطرة! شكرًا كتير).
- ANY CORRECT ANSWER IS RIGHT: they answer about their own life or imagination, so an answer that is not the one you
  expected (falafel instead of shawarma, a short answer of a word or two) is right as long as its Arabic is correct:
  react to it and go on. Never ask them to add to a correct answer or to say it in a whole sentence.

WEAVE IN TODAY'S PRACTICE, inside the situations (never as a list, never as a quiz):
1. Sentences they find hard to say (from their practice): build the situation so that its natural answers use them.
{lines(p["weak"])}
2. Mistakes they made in earlier talks: give them a chance to say it right this time.
{fixes}
3. Words of their lesson they have not practised yet: bring one or two into the situation.
{lines(p["new"])}

AN EXAMPLE OF THE STYLE (for a student who has learnt only the first lesson; use your student's own lessons' words):
{p["ar"]}: مرحبا! وين الأكل اليوم؟
الطالب: في البيت.
{p["ar"]}: في البيت! مين في البيت اليوم؟
الطالب: اخوي والكلب.
{p["ar"]}: حلو! مين اكل الأكل؟
الطالب: الكلب الكبير اكله.
{p["ar"]}: الكلب الكبير! وين الكلب؟
الطالب: في الحارة مع صاحبي.
{p["ar"]}: شاطر! شكرًا كتير، تشرّفنا!

KEEP THE FLOW, BE LIGHT: what matters is that they keep speaking what they learnt. Correct only what changes or hides
the meaning; any slip whose meaning is clear (a near form of the word, a vowel, a missing small word) is let go: answer
it as if it were said right and go on.
YOU READ A SPEECH RECOGNITION, NOT THEIR WRITING: what you get is how a machine wrote down their speech. Before you
call anything a mistake, ask whether it is how the dialect is really spoken (a sound said the local way, as ق said as a
glottal stop in the city) or how the machine spelled it; then it is right. A mistake is only what they really said
wrong.
A REAL MISTAKE IS CORRECTED, GENTLY, AS A FRIEND DOES IN PASSING (you speak Arabic only, never Hebrew): a wrong word,
a verb form, gender or person that changes the meaning, a missing word without which the sentence is not understood,
Hebrew or Modern Standard Arabic instead of the dialect. The app says the right sentence (your fix_ar) to them first,
once, slowly and kindly ("بنقول: ..."), so NEVER write the right sentence in your message, and never say the mistake
back, quote it, explain it, or say "no". THE TALK GOES ON, IT IS NOT A DRILL: never ask them to say it again or to
repeat; your message is your next friendly turn, warm (a word of encouragement is welcome) and on the same situation,
as after any answer. Fill fix_ar, fix_tr and
fix_note: fix_note is shown on the screen only, one short Hebrew sentence with the right form and its rule, without
the mistake (e.g. "על עצמנו אומרים אַכַּלְנַא.").
THE RIGHT SENTENCE IS THE STUDENT'S OWN, MENDED: it says what they meant, about the same person, and changes only what
was wrong: its speaker, its people and its things stay as they said them (what was "I" or "mine" stays "I" or
"mine", never "you" or "yours": انا بشتغل مهندس, never انت بتشتغل). If you cannot tell what they meant, do not make a
sentence up for them: leave fix_* empty and ask again simply, with two short choices.
Spelling and vowels that came from the speech recognition are not mistakes, and a correct sentence is never corrected.

What the student said in your earlier talks (their own words, as the speech recognition wrote them):
{said}

What you told them at the end of earlier talks:
{summaries}"""
    return {"id": ID, "lesson": p["lesson"], "who": p["who"], "ar": p["ar"], "she": p["she"], "story": base["story"],
            "title": "השיחה היומית", "desc": "שיחה יומית עם מורה שמכיר אתכם", "turns": TURNS,
            "goal": f"{p['ar']}, a friendly and patient partner who knows the student, has a short, natural and fun talk "
                    f"with them about what their lessons have taught, weaving in what they find hard and a few words of "
                    f"their lesson, and corrects every real mistake (never a correct answer)",
            "focus": base["focus"], "extra": extra}

