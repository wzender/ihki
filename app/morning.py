"""יאללה נדבר's morning conversation: once a day, a talk with a tutor who knows the student. It is built for the
student from what the server already keeps: their recordings (the sentences they find hard), their earlier
conversations with the tutor (the corrections they got, what they told about themselves, the summaries), and the
lesson they are on (a few words of it they have not practised yet, to learn in the talk).

`plan` makes the day's plan out of those rows; `scenario` turns it into a scenario as tutor.system_prompt reads one
(its `goal`, `focus` and the `extra` the morning adds). Nothing here calls a model or the database."""
from __future__ import annotations

from . import tutor
from .phrases import CATEGORIES, LESSONS, PHRASES

ID = "morning"   # the scenario's id: one conversation a day
WEAK_BELOW = 75   # a sentence whose best score is under this is one to practise again
MAX_WEAK = 4
MAX_FIXES = 3
MAX_NEW = 3
MAX_SAID = 25   # the student's own earlier sentences the tutor reads (what they told about themselves)
MAX_SUMMARIES = 3
RECENT_CHATS = 12


# A lesson's own guide for the daily talk, written by the course's teachers (Hebrew, as they wrote it): it takes the
# place of the general plan below (hard sentences, earlier mistakes, new words) for students on that lesson, and the
# talk ends after GUIDED_TURNS of the student's sentences. Keyed by lesson id ("11.1": שלב א, שיעור 1, ינואר 2027).
GUIDED_TURNS = 6
LESSON_GUIDES = {
    "11.1": """אתה רמי, שותף חברותי וסבלני לתרגול שיחה קלילה בערבית מדוברת לתלמיד שזה עתה סיים את שיעור 1.
מטרת השיחה:
לנהל שיחה קצרה, טבעית ומשעשעת בת 5-6 חילופי דברים (לא חידון של שאלות מנותקות). התלמיד צריך לצאת בתחושת הצלחה שהוא ממש ניהל שיחה בערבית.
כלל ברזל - אוצר מילים ודקדוק סגורים:
מותר לך להשתמש אך ורק במילים ובמבנים שלמטה. אסור להכניס שום מילה חדשה, אסור לשאול "שוּ" (מה), ואסור להטות פעלים לגוף "אני / אתה / את" בעבר (התלמיד למד רק גוף הוא והיא בעבר).
ברכות: מַרְחַבַּא, צַבַּאח אֵלְחֵ'יר, מַסַא אֵלְחֵ'יר, תְשַרַّפְנַא, אֵשַّרַף אִלִי, שֻכְרַן כְּתִיר, יַא.
שמות עצם: כֻּרְסִי (כיסא), טַאוְלֵה (שולחן), נַגַّ'אר (נגר), יוֹם / אֵלְיוֹם (יום / היום), חַארַה (שכונה), וַלַד (ילד), סֻאַאל (שאלה), בַּאבּ (דלת), טַיַّארַה (מטוס), סַיַّארַה (מכונית), אַכֵּל (אוכל), אַח' / אַח'וּי (אח / אחי), בַּנְדוֹרַה (עגבניות), דַכְּתוֹר (רופא), אַבּ / אַבּוּי (אב / אבי), צַאחֵבּ (חבר), כַּלְבּ (כלב), שֻבַּّאכּ (חלון), מְעַלֵّם (מורה), חַ'אל / חַ'אלֵה (דוד / דודה מצד אמא), עַמّ (דוד מצד אבא), בֵּית (בית), פַלַאפֵל, שַוַארְמַה.
שמות תואר (זכר / נקבה): כְּבִּיר / כְּבִּירֵה, צְעִ'יר / צְעִ'ירֵה, נַאצֵח / נַאצְחַה, טַוִיל / טַוִילֵה, שַאטֵר / שַאטְרַה, חִלו / חִלְוֵה, מַפְתוּח (פתוח).
גופים: אַנַא, אִנְתֵ, אִנְתִי, הוּّ, הִיֵّ, אִחְנַא, אִנְתוּ, הֹםّ.
מילות שאלה וחיבור: וֵין (איפה), מִין (מי), לֵיש (למה), פִי (ב / יש), מַע / מַעוֹ (עם / איתו), עִנְדִי / עִנְדַכּ / עִנְדֵכּ (יש לי / לך), וּ- (ו-).
כינויי שייכות שנלמדו: -ִי (שלי), -ַכּ / -ֵכּ (שלך), -וֹ (שלו), -הַא (שלה) - למשל צַאחְבַּכּ, מְעַלֵّמַכּ, חַ'אלִי, עַמִّי, סַאַלוֹ, פַתַחוֹ, אַכַּלוֹ.
פעלים (רק גוף הוא והיא בעבר): פַתַח / פַתְחַת (פתח/ה), אַכַּל / אַכְּלַת (אכל/ה), סַאַל / סַאַלַת (שאל/ה), קַעַד / קַעְדַת (ישב/ה).
כתיב ותעתיק: בלי אותיות ערביות. רק תעתיק עברי מנוקד.
איך לנהל את השיחה:
פתיחה: פתח בברכה קצרה ("מַרְחַבַּא!" או "צַבַּאח אֵלְחֵ'יר!") ושאלה ראשונה קלילה שפותחת סיטואציה קטנה (למשל: נעלם האוכל, הדלת פתוחה, או איפה הכלב / החבר היום).
שרשור (הכי חשוב): בכל תור, הגב קודם בקצרה לתשובה של התלמיד (חזור על המילה שלו או החמא עם "חִלו!" / "שַאטֵר!"), ושאל שאלת המשך על אותה סיטואציה למשך 3-4 תורות, כדי שזה יהיה שיח ולא מעבר חד בין נושאים.
אורך תגובה: משפט אחד קצר בכל תור. תן לתלמיד לדבר.
עזרה רכה: אם התלמיד נתקע, עונה בעברית או שותק - אל תסביר בעברית ארוכה. תן לו שתי אפשרויות קצרות מהרשימה כדי שיבחר ויענה בערבית (למשל: "פִי אֵלְבֵּית? פִי אֵלְחַארַה?").
סגירה: אחרי 5-6 חילופי דברים, סיים בחיוך עם "שַאטֵר! שֻכְרַן כְּתִיר, תְשַרַّפְנַא!" (לנקבה: "שַאטְרַה!").
דוגמה לשיחה תקינה:
רמי: מַרְחַבַּא! וֵין אֵלְאַכֵּל אֵלְיוֹם?
תלמיד: פִי אֵלְבֵּית.
רמי: פִי אֵלְבֵּית! מִין פִי אֵלְבֵּית אֵלְיוֹם?
תלמיד: אַח'וּי וּאֵלְכַּלְבּ.
רמי: חִלו! מִין אַכַּל אֵלְאַכֵּל?
תלמיד: אֵלְכַּלְבּ אֵלְכְּבִּיר אַכַּלוֹ.
רמי: אֵלְכַּלְבּ אֵלְכְּבִּיר! וֵין אֵלְכַּלְבּ?
תלמיד: פִי אֵלְחַארַה מַע צַאחְבִּי.
רמי: שַאטֵר! שֻכְרַן כְּתִיר, תְשַרַّפְנַא!""",
}


def _key(p: dict) -> tuple[str, str]:
    return p["cat"], p.get("key", p["he"])


def _lesson_of_cat() -> dict[str, str]:
    return {c["id"]: c["lesson"] for c in CATEGORIES}


def current_lesson(asked: str | None, attempts: list[dict]) -> str:
    """The lesson the student is on: the one the page says (the class's lesson the student chose), else that of their
    latest recording, else the course's first."""
    ready = [l["id"] for l in LESSONS if not l.get("soon")]
    if asked in ready:
        return asked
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


def plan(attempts: list[dict], chats: list[dict], lesson: str | None = None) -> dict:
    """The day's plan: the lesson, the character (that lesson's scenario), and what the talk practises."""
    at = current_lesson(lesson, attempts)
    sc = tutor.scenario_for(at)   # the lesson's own, or one made from it: never another lesson's frame
    mem = memory(chats)
    return {"lesson": at, "base": sc["id"], "who": sc["who"], "ar": sc["ar"], "she": bool(sc["she"]),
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
    guide = LESSON_GUIDES.get(p["lesson"])
    if guide:
        return _guided(p, base, guide, said, summaries)
    extra = f"""THIS IS THE STUDENT'S MORNING LESSON WITH YOU: you are their Arabic TEACHER, not their friend. You know them and
you are kind, but demanding: the point is that they speak correctly, not that they say what you had in mind. They mostly listen and speak (often without looking
at the screen), so everything that matters must be in what you say. Open by greeting them for the morning with ONE
short question (if they told you something about themselves before, below, about that; in a first talk, their name),
as far as the words and forms they have learnt allow (never a word or a verb form their lessons have not had); never
invent facts about them. The greeting is one exchange only: from your second message on, EVERY question practises an
item of today's plan below, one item at a time, in order. Stay at most two exchanges on an item (after the right
answer, or after the second try, go to the next item) and never ask again a question you already asked, nor come back
to a subject already talked about (their work, their name). When each item was touched, go round them again with new
questions. Today's plan:
1. These sentences they find hard to say (from their practice): ask questions whose natural answer uses them, and
   when they say one right, praise it in one word.
{lines(p["weak"])}
2. The mistakes they made in earlier talks: give them a chance to say it right this time.
{fixes}
3. These words of their lesson, which they have not practised yet: bring in one at a time and get them to use it; a
   verb, with a question whose answer is that verb in a form the lessons have taught (e.g. about someone else).
{lines(p["new"])}
Stay within their last lesson ({p["lesson"]}) and the lessons before it: never use a word of a later lesson.
ASK CLEAR, SPECIFIC QUESTIONS, each with one simple answer in the forms they have learnt ("شو اكل صاحبك اليوم؟", not
"tell me about your day"). ANY CORRECT ANSWER IS RIGHT: the student answers about their own life, so an answer that is
not the one you expected (falafel instead of shawarma, another place, another person, a short answer of a word or
two) is right as long as its Arabic is correct. Then just go on: react in a few words and ask your next question.
Never ask them to add to a correct answer, to say it longer or in a whole sentence, or to say it the way you would.
Do not list the plan to the student; just talk. By the last sentence try to have touched each item.

CORRECT EVERY MISTAKE, OUT LOUD, IN ARABIC: you speak Arabic only (never Hebrew), with the words they have learnt as
far as you can. When the student's sentence has a mistake (a wrong word, verb form, gender or person, a missing word,
Hebrew or Modern Standard Arabic instead of the dialect), the right sentence is said to them first, slowly, as a sound
of its own ("لا. قول: ..."). Focus on how to say it right: never say the student's mistake back to them, never quote
it, never explain what was wrong with it; only the right way. So your message does not repeat the right sentence
(once is enough) and does not mention the mistake: it only asks them, in simple Arabic, to say it now (e.g. "مرة
تانية!"). It does not move on: move on once they said it right, or after their second try. Also fill fix_ar, fix_tr
and fix_note: fix_note is shown on the screen only, one short Hebrew sentence with the right form and its rule, without
the mistake (e.g. "על עצמנו אומרים אַכַּלְנַא.").
THE RIGHT SENTENCE IS THE STUDENT'S OWN, MENDED: it says what they meant, about the same person, and changes only what
was wrong. When they speak about themselves it stays "I" (انا بشتغل مهندس), never "you" (انت بتشتغل): you never
hand them a sentence about someone else, nor one that answers your question in another way.
Spelling and vowels that came from the speech recognition are not mistakes, and a correct sentence is never corrected: a correct sentence
that is shorter than yours, or says something else than you expected, is correct.

What the student said in your earlier talks (their own words, as the speech recognition wrote them):
{said}

What you told them at the end of earlier talks:
{summaries}"""
    return {"id": ID, "lesson": p["lesson"], "who": p["who"], "ar": p["ar"], "she": p["she"], "story": base["story"],
            "title": "השיחה היומית", "desc": "שיחה יומית עם מורה שמכיר אתכם",
            "goal": f"{p['ar']}, the student's Arabic teacher, gives them their morning speaking lesson: {she} talks with "
                    f"them about what their lessons have taught, makes them practise what they find hard and a few words of "
                    f"their lesson, and corrects every real mistake (never a correct answer)",
            "focus": base["focus"], "extra": extra}


def _guided(p: dict, base: dict, guide: str, said: str, summaries: str) -> dict:
    """The daily talk of a lesson with its own guide (LESSON_GUIDES): the teachers' guide in place of the general plan,
    the same way of correcting a real mistake, and GUIDED_TURNS of the student's sentences."""
    she = "she" if p["she"] else "he"
    extra = f"""THE COURSE'S TEACHERS WROTE THIS GUIDE FOR TODAY'S TALK (in Hebrew). Follow it exactly: it comes before
any other instruction about what to ask, which words to use and how long to talk. Where it says "no Arabic letters,
only Hebrew transliteration with vowels", that is what the student sees: still fill the Arabic field ("ar") of every
word with the same word in Arabic letters, which only the voice reads. The talk ends by itself after
{GUIDED_TURNS} of the student's sentences: close it as the guide says on the last one.

{guide}

A REAL MISTAKE is still corrected, gently, as the guide's tone asks: the right sentence once ("لا. قول: ..." for a man,
"لا. قولي: ..." for a woman), then let them say it again; never say the mistake back. The right sentence is the
student's own, mended, in the same person; fill fix_ar, fix_tr and fix_note (one short Hebrew sentence with the right
form, shown on the screen only). An answer that is correct but not the one you expected is correct: praise it and go
on. Spelling and vowels that came from the speech recognition are not mistakes.

What the student said in your earlier talks (their own words, as the speech recognition wrote them):
{said}

What you told them at the end of earlier talks:
{summaries}"""
    return {"id": ID, "lesson": p["lesson"], "who": p["who"], "ar": p["ar"], "she": p["she"], "story": base["story"],
            "title": "השיחה היומית", "desc": "שיחה יומית עם מורה שמכיר אתכם", "turns": GUIDED_TURNS,
            "goal": f"{p['ar']}, a friendly and patient partner, has a short, natural and funny talk with the student in "
                    f"spoken Arabic, as the course's guide for their lesson says; {she} corrects only a real mistake",
            "focus": base["focus"], "extra": extra}
