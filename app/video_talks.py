"""A talk about a video: after the student has watched a lesson's video, the partner asks them the school's fixed
questions about it, in order, one at a time (the school writes the questions; a trial with the managers' Rafiq).

TALKS lists them: {"id", "lesson" (the lesson the video belongs to), "title", "questions": [(Arabic, Hebrew)],
"story": what happens in the video, for judging an answer's content (empty: only its Arabic is judged),
"videos": [(title, url)], which the student watches before the talk}.
`scenario` turns the day's plan and a talk into a scenario as tutor.system_prompt reads one, in place of the daily
talk's free conversation."""
from __future__ import annotations

from . import morning

BYE = "مع السلامة"   # the partner's last words: the call ends on them

TALKS = [
    {"id": "hakawati-uncle", "lesson": "6.2", "title": "אלחִכּואתי והדוד, חלקים 1-3", "story": "",
     "videos": [("אלחִכּואתי והדוד, חלק 1", "https://vimeo.com/1258592918/5ad885294a"),
                ("אלחִכּואתי והדוד, חלק 2", "https://vimeo.com/1258593007/f00387df47"),
                ("אלחִכּואתי והדוד, חלק 3", "https://vimeo.com/1258593067/658702ea66")],
     "questions": [
         ("ليش أشرف فات على خاله؟", "למה אשרף נכנס אל דודו?"),
         ("كيف كان وجه الخال لمّا فتح الباب؟", "איך נראו פני הדוד כשפתח את הדלת?"),
         ("شو قال الخال عن مرته؟", "מה אמר הדוד על אשתו?"),
         ("شو عمل أشرف لخاله عشان يصير متكتك؟", "מה עשה אשרף לדודו כדי שיהיה מטופח?"),
         ("ليش مرة الخال كانت بتبكي؟ وانت، شو بتعمل لمّا صاحبك زعلان؟", "למה אשת הדוד בכתה? ומה אתה עושה כשחבר שלך עצוב?"),
         ("شو كان شرط الخال؟", "מה היה התנאי של הדוד?"),
         ("لو كنت مكان أشرف، شو بتعمل؟", "אם היית במקום אשרף, מה היית עושה?"),
     ]},
]
BY_ID = {t["id"]: t for t in TALKS}


def shown(embed=lambda url: url) -> list[dict]:
    """The talks as the page lists them; `embed` makes a video's player address of its link."""
    return [{"id": t["id"], "lesson": t["lesson"], "title": t["title"], "questions": len(t["questions"]),
             "videos": [{"id": f"talk-{t['id']}-{i}", "title": title, "url": url, "embed": embed(url)}
                        for i, (title, url) in enumerate(t.get("videos", ()), 1)]} for t in TALKS]


def turns(talk: dict) -> int:
    """The student's sentences the talk may take: an answer to each question, and a right sentence said again."""
    return 2 * len(talk["questions"])


def scenario(p: dict, talk: dict) -> dict:
    """The day's plan `p` (morning.plan: the partner, the lesson whose words the student knows) with the talk's
    fixed questions in place of the free conversation."""
    base = morning.scenario(p)
    n = len(talk["questions"])
    questions = "\n".join(f"{i}. {ar}   (in Hebrew: {he})" for i, (ar, he) in enumerate(talk["questions"], 1))
    story = (f"WHAT HAPPENS IN THE VIDEO (judge the content of an answer by it):\n{talk['story']}" if talk["story"] else
             "You have not been given what happens in the video: judge the ARABIC of each answer only, never its "
             "content. Any answer that fits the question is accepted; never tell the student what happened in the "
             "video, and never say an answer is wrong about the story.")
    extra = f"""THIS TALK HAS FIXED QUESTIONS ABOUT A VIDEO THE STUDENT HAS JUST WATCHED: «{talk["title"]}». You ask the student
the school's {n} questions below, in this order, each exactly as it is written, ONE AT A TIME, and nothing else: no
other subject, no question of your own.

THE {n} QUESTIONS:
{questions}

HOW THE TALK GOES:
- Opening: one short greeting, and at once question 1.
- NEVER GO ON TO THE NEXT QUESTION BEFORE THE STUDENT HAS ANSWERED THE ONE YOU ASKED. A question that has two parts
  (5) is asked whole; if they answered one part only, ask the other part before going on.
- After each answer, react in one or two words of encouragement (ممتاز! تمام! حلو! شاطر!) and ask the next question.
- A MISTAKE in their Arabic is corrected gently: say the right sentence once, slowly ("بنقول: ..."), and ASK THEM TO
  SAY IT AGAIN (قول كمان مرّة / قولي كمان مرّة). When they have said it again, however it came out, praise them in a
  word and go on to the next question: never ask for it a third time. Fill fix_ar, fix_tr and fix_note for the
  mistake (fix_note: one short Hebrew sentence with the right form and its rule, without the mistake). A sentence
  that is right, or whose slip does not change the meaning, is not corrected: react and go on.
- THEY DID NOT UNDERSTAND (they say so, answer in Hebrew, or answer something else): say the same question again,
  slowly, in the same words. If they still do not understand, say its Hebrew translation (given beside it above)
  once, then the question in Arabic again. This is the only Hebrew you ever say.
- Use only the words of the questions, the words of the student's lessons (the lists below) and words they have
  said themselves. No new subject.
- THE END: when question {n} has been answered (and its right sentence said again, if there was a mistake), close in
  ONE sentence that sums up and praises the student, and end with the words {BYE}. Ask nothing more. Say {BYE} at no
  other time.

{story}

YOU READ A SPEECH RECOGNITION, NOT THEIR WRITING: what you get is how a machine wrote down their speech. Before you
call anything a mistake, ask whether it is how the dialect is really spoken or how the machine spelled it; then it
is right. Spelling and vowels that came from the speech recognition are not mistakes, and a correct sentence is never
corrected. THE RIGHT SENTENCE IS THE STUDENT'S OWN, MENDED: it says what they meant and changes only what was wrong."""
    return {**base, "turns": turns(talk), "script": talk["id"], "questions": n, "title": talk["title"],
            "desc": "שיחה על הסרטון, בשאלות קבועות",
            "goal": f"{p['ar']}, a friendly and patient partner, asks the student the school's {n} fixed questions about "
                    f"a video they watched, one at a time and in order, encourages them and corrects their Arabic gently",
            "extra": extra}
