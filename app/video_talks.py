"""A talk about a video: after the student has watched a lesson's video, the partner asks them the school's fixed
questions about it, in order, one at a time (the school writes the questions; a trial with the managers' Rafiq).

TALKS lists them: {"id", "lesson" (the lesson the video belongs to), "title",
"questions": [(Arabic, Hebrew, a short sample answer or "")], "words": [(Arabic, Hebrew)] of the video,
"story": what happens in the video, for judging an answer's content (empty: only its Arabic is judged),
"videos": [(title, url)], which the student watches before the talk}.
The school writes its own in the course's workbook, as a topic of kind "talk" (course.py; through the MCP's course
tools): `talks` reads them from a compiled course and puts them before the ones written here, which stay only for a
lesson the course has no talk for.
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
     # the school's questions, each with its short sample answer ("" where any sensible answer is right)
     "questions": [
         ("ليش أشرف فات على خاله؟", "למה אשרף נכנס אל דודו?", "زمان ما شافه، وبدّه يطمّن عليه."),
         ("كيف كان وجه الخال لمّا فتح الباب؟", "איך נראו פני הדוד כשפתח את הדלת?", "كان وجهه شاحب."),
         ("شو قال الخال عن مرته؟", "מה אמר הדוד על אשתו?", "قال إنه مرته إلها فترة ما بتهتمّ فيه، وبتلفّ له ظهرها."),
         ("شو عمل أشرف لخاله عشان يصير متكتك؟", "מה עשה אשרף לדודו כדי שיהיה מטופח?",
          "حلق له، واشترى له أواعي جديدة، وحطّ له عطر."),
         ("ليش مرة الخال كانت بتبكي؟ وانت، شو بتعمل لمّا صاحبك زعلان؟", "למה אשת הדוד בכתה? ומה אתה עושה כשחבר שלך עצוב?",
          "كانت بتبكي لأنه جوزها بيدوّر على عروس. (the second part is about the student's own life: any sensible answer "
          "is right, e.g. بسأله شو في.)"),
         ("شو كان شرط الخال؟", "מה היה התנאי של הדוד?", "بدّه أشرف يدبّر له عروس حلوة."),
         ("لو كنت مكان أشرف، شو بتعمل؟", "אם היית במקום אשרף, מה היית עושה?",
          "(an open question: any sensible answer is right, e.g. بحكي مع الخال وبقول له لازم تحكي مع مرتك.)"),
     ],
     # the video's words, which the student has learnt with it: (Arabic, Hebrew)
     "words": [("شاحب", "חיוור"), ("تودّد / يتودّد", "ניסה להתחבב"), ("ظهر، ظهور", "גב"), ("دقن، دقون", "זקן"),
               ("متكتك", "מטופח"), ("أفا عليك", "נו באמת"), ("حلق / يحلق", "גילח"), ("عطر، عطور", "בושם"),
               ("عينك على", "תשגיח על"), ("زلمة سكّرة", "איש נפלא"), ("جمر", "גחלים"), ("حالتها حالة", "מצבה בכי רע"),
               ("مات / يموت على", "אהב מאוד"), ("بلع / يبلع ريقه", "בלע רוק"), ("بشرط", "בתנאי"),
               ("دبّر / يدبّر", "השיג, סידר"), ("شاف / يشوف حاله", "נהיה מרוצה מעצמו"), ("راحت عليك", "הפסדת")]},
]


def talks(compiled=None) -> list[dict]:
    """Every talk: the course's talk topics (of `compiled`, a course.Compiled: the published course, or the draft a
    manager previews), then the ones written here for lessons the course has no talk for. A talk topic with no
    question yet is not offered."""
    out = []
    if compiled is not None:
        by_cat: dict[str, list[dict]] = {}
        for p in compiled.phrases:
            by_cat.setdefault(p["cat"], []).append(p)
        for c in compiled.talk_categories:
            questions = [(p["variants"][0][0], p["he"], p.get("answer", "")) for p in compiled.talk_phrases if p["cat"] == c["id"]]
            if not questions:
                continue
            out.append({"id": c["id"], "lesson": c["lesson"], "title": c["name"], "story": c["talk"]["story"],
                        "videos": [(v["title"], v["url"]) for v in c["talk"]["videos"]], "questions": questions,
                        "words": [(p["variants"][0][0], p["he"]) for cat in c["talk"]["words"] for p in by_cat.get(cat, ())]})
    written = {t["lesson"] for t in out}
    return out + [t for t in TALKS if t["lesson"] not in written]


def find(talk_id: str, compiled=None) -> dict | None:
    return next((t for t in talks(compiled) if t["id"] == talk_id), None)


def shown(embed=lambda url: url, compiled=None) -> list[dict]:
    """The talks as the page lists them; `embed` makes a video's player address of its link."""
    return [{"id": t["id"], "lesson": t["lesson"], "title": t["title"], "questions": len(t["questions"]),
             "videos": [{"id": f"talk-{t['id']}-{i}", "title": title, "url": url, "embed": embed(url)}
                        for i, (title, url) in enumerate(t.get("videos", ()), 1)]} for t in talks(compiled)]


def turns(talk: dict) -> int:
    """The student's sentences the talk may take: an answer to each question, and a right sentence said again."""
    return 2 * len(talk["questions"])


def scenario(p: dict, talk: dict) -> dict:
    """The day's plan `p` (morning.plan: the partner, the lesson whose words the student knows) with the talk's
    fixed questions in place of the free conversation."""
    base = morning.scenario(p)
    n = len(talk["questions"])
    questions = "\n".join(f"{i}. {q[0]}   (in Hebrew: {q[1]})" for i, q in enumerate(talk["questions"], 1))
    answers = "\n".join(f"{i}. {q[2]}" for i, q in enumerate(talk["questions"], 1) if len(q) > 2 and q[2])
    known = (f"WHAT HAPPENS IN THE VIDEO:\n{talk['story']}\n\n" if talk.get("story") else "") + (
        "A SHORT SAMPLE ANSWER TO EACH QUESTION, from the video (for you alone: never read one out before the student "
        f"has answered):\n{answers}\n" if answers else "")
    story = (known + """THE CONTENT OF AN ANSWER: the student says it in their own words, shorter or longer, and it is right when it agrees
with the video: never ask for the sample's words. Where the sample says any sensible answer is right, it is. An answer
that is wrong about the video (not its Arabic): say the right answer in one short sentence, kindly ("في الفيديو ..."),
and go on to the next question; do not ask them to say it again.""" if known else
             "You have not been given what happens in the video: judge the ARABIC of each answer only, never its "
             "content. Any answer that fits the question is accepted; never tell the student what happened in the "
             "video, and never say an answer is wrong about the story.")
    words = "\n".join(f"- {ar} | {he}" for ar, he in talk.get("words", ()))
    video_words = f"""
THE VIDEO'S WORDS, which the student learnt with it (they are theirs now, as the words of their lessons: a student who
uses one has done well, and you may use them):
{words}

""" if words else ""
    extra = f"""THIS TALK HAS FIXED QUESTIONS ABOUT A VIDEO THE STUDENT HAS JUST WATCHED: «{talk["title"]}». You ask the student
the school's {n} questions below, in this order, each exactly as it is written, ONE AT A TIME, and nothing else: no
other subject, no question of your own.

THE {n} QUESTIONS:
{questions}

HOW THE TALK GOES:
- Opening: one short greeting, and at once question 1.
- NEVER GO ON TO THE NEXT QUESTION BEFORE THE STUDENT HAS ANSWERED THE ONE YOU ASKED. A question that has two parts
  is asked whole; if they answered one part only, ask the other part before going on.
- After each answer, react in one or two words of encouragement (ممتاز! تمام! حلو! شاطر!) and ask the next question.
- A MISTAKE in their Arabic is corrected gently: say the right sentence once, slowly ("بنقول: ..."), and ASK THEM TO
  SAY IT AGAIN (قول كمان مرّة / قولي كمان مرّة). When they have said it again, however it came out, praise them in a
  word and go on to the next question: never ask for it a third time. Fill fix_ar, fix_tr and fix_note for the
  mistake (fix_note: one short Hebrew sentence with the right form and its rule, without the mistake). A sentence
  that is right, or whose slip does not change the meaning, is not corrected: react and go on.
- THEY DID NOT UNDERSTAND (they say so, answer in Hebrew, or answer something else): say the same question again,
  slowly, in the same words. If they still do not understand, say its Hebrew translation (given beside it above)
  once, then the question in Arabic again. This is the only Hebrew you ever say.
- Use only the words of the questions and of the video (below), the words of the student's lessons (the lists
  below) and words they have said themselves. No new subject.
- THE END: when question {n} has been answered (and its right sentence said again, if there was a mistake), close in
  ONE sentence that sums up and praises the student, and end with the words {BYE}. Ask nothing more. Say {BYE} at no
  other time.

{story}
{video_words}YOU READ A SPEECH RECOGNITION, NOT THEIR WRITING: what you get is how a machine wrote down their speech. Before you
call anything a mistake, ask whether it is how the dialect is really spoken or how the machine spelled it; then it
is right. Spelling and vowels that came from the speech recognition are not mistakes, and a correct sentence is never
corrected. THE RIGHT SENTENCE IS THE STUDENT'S OWN, MENDED: it says what they meant and changes only what was wrong."""
    return {**base, "turns": turns(talk), "script": talk["id"], "questions": n, "title": talk["title"],
            "desc": "שיחה על הסרטון, בשאלות קבועות",
            "goal": f"{p['ar']}, a friendly and patient partner, asks the student the school's {n} fixed questions about "
                    f"a video they watched, one at a time and in order, encourages them and corrects their Arabic gently",
            "extra": extra}
