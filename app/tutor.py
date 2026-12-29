"""יאללה נדבר: short spoken conversations with an AI tutor, on scenario cards, one for each lesson of the course.

The tutor writes; the student talks. The page turns the student's speech into text (the browser's own recognition)
and sends the text; the tutor's answer comes back as text too, so the student sees what the tutor understood.
The students do not read Arabic script, so what the page shows is Arabic in Hebrew letters as the course writes it:
the tutor's message, and the student's own sentence as the tutor read it. The Arabic script is kept for the teacher.

Each scenario belongs to a lesson (SCENARIOS) and plays out that lesson's theme: its story, its words and its grammar.
The tutor speaks with the words of that lesson and of the lessons before it (`vocabulary`); the page shows each word
of the tutor's message with its Hebrew translation, and marks a word the student has not learnt yet (`is_known`).
A sentence of the student's that is wrong in grammar or wording gets a correction, explained in Hebrew.
A conversation lasts MAX_TURNS sentences of the student's and ends with a short summary in Hebrew.

The model is Claude Haiku (DEFAULT_MODEL, or TUTOR_MODEL), called with the server's key; the browser never sees it.
A TUTOR_MODEL that begins with "gemini-" runs on Google's Gemini instead, with GEMINI_API_KEY. A conversation lives in
this process's memory while it runs (a restart ends it) and is kept, turn by turn, in the Supabase table
`tutor_chats` (CREATE_TUTOR_CHATS), so the teacher can read what was said and how the tutor answered.

Env:  ANTHROPIC_API_KEY (or CLAUDE_API_KEY)  the key of the Claude models
      GEMINI_API_KEY (or GOOGLE_API_KEY)  the key of the Gemini models; without either key the game is not offered
      Access is granted per account in the management panel; an open service remains open.
      TUTOR_MODEL  optional: the model the tutor runs on, e.g. claude-sonnet-5-5 or gemini-3.1-flash-lite (default
                   DEFAULT_MODEL, or GEMINI_DEFAULT_MODEL when only the Gemini key is set)
                   (request_options() fits the request to it: Haiku 5.5/4.5, Sonnet 5.5, Opus 5.5 and Fable 5.1 all run)
"""
from __future__ import annotations

import functools
import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, field

from .phrases import CATEGORIES, LESSONS, PHRASES, on_serve, through
from .workbook import LEX

log = logging.getLogger("ihki.tutor")
DEFAULT_MODEL = "claude-haiku-5-5"
GEMINI_DEFAULT_MODEL = "gemini-3.1-flash-lite"   # the model when only the Gemini key is set
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models"
NO_FIX = re.compile(r"אין (?:כאן )?(?:צורך|תיקון|טעות)|(?:המשפט|הדוגמה|התשובה) (?:שלך |שלכם )?נכונ")   # a correction whose note says there is none
MAX_TURNS = 10   # the student's sentences in one conversation
DAILY_LIMIT = 5   # conversations per signed-in account per day; developers are exempt in main.py
MAX_TEXT = 300   # characters of one sentence of the student's
TTL = 2 * 3600   # seconds a conversation nobody continues is kept in memory
MAX_LIVE = 2000   # conversations in memory at once
CREATE_TUTOR_CHATS = ("create table public.tutor_chats (id uuid primary key, user_id uuid, email text not null default '', "
                      "scenario text not null, gender text not null default '', messages jsonb not null default '[]'::jsonb, "
                      "turns int not null default 0, finished boolean not null default false, model text not null default '', "
                      "input_tokens int not null default 0, output_tokens int not null default 0, "
                      "created_at timestamptz not null default now(), updated_at timestamptz not null default now()); "
                      "alter table public.tutor_chats enable row level security;")

# A scenario for each lesson the path shows: who the tutor plays (`who`, `ar`: the name on the chat's avatar, `she`:
# the character is a woman), the card (`title`, `desc`), and for the model the conversation's aim (`goal`) and the
# lesson's grammar to bring in (`focus`). `story`: the lesson's story or dialogue, the model's example of its words.
SCENARIOS = [
    {"id": "l1", "lesson": "1", "who": "ראמי", "ar": "رامي", "she": False, "story": "l1-say",
     "title": "מי, איפה ולמה?", "desc": "ראמי שואל אתכם מה עשיתם אתמול: מי, איפה, מתי ולמה",
     "goal": "a friend asks the student simple questions about yesterday: who sat in the car, what they ate, who "
             "opened the door, where their friend lives, and asks why and when",
     "focus": "the question words مين، وين، ليش، ايمتى and the past tense of سأل، فتح، اكل، قعد"},
    {"id": "l2", "lesson": "2", "who": "ח'ליל", "ar": "خليل", "she": False, "story": "l2-talk",
     "title": "היכרות", "desc": "ח'ליל פוגש אתכם בפעם הראשונה: שם, גיל, מאיפה אתם, משפחה ועבודה",
     "goal": "Khalil, from Tur'an in the north, now living in Jerusalem, meets the student for the first time and "
             "gets to know them: their name, how they are, their age, where they are from and live, whether they are "
             "married and have children, and their work",
     "focus": "greetings and the possessive endings (اسمي، اسمك، بيتي)"},
    {"id": "l3", "lesson": "3", "who": "רובה", "ar": "روبا", "she": True, "story": "l3-story",
     "title": "השכנה רובה", "desc": "רובה עברה לשכונה שלכם: מספר הבית, הטלפון, הגיל והמשפחה",
     "goal": "Ruba, eighteen, has just moved to the student's neighbourhood. She asks for their house number and "
             "phone number, their age, and how many brothers and sisters they have, and tells about her own family",
     "focus": "numbers (house numbers, phone numbers, ages) and the past tense"},
    {"id": "l4", "lesson": "4", "who": "סמיר", "ar": "سمير", "she": False, "story": "l4-story",
     "title": "השכן החדש", "desc": "באתם עם עוגה לשכן החדש סמיר. הוא מציע קפה או תה",
     "goal": "the student visits Samir Atallah, the new neighbour, bringing him a cake. Samir welcomes them, offers "
             "coffee or tea (with sugar or without), asks whether they are tired or hungry, and they talk about "
             "their families",
     "focus": "بدّي (I want), بلا، كل، and the past tense"},
    {"id": "l5", "lesson": "5", "who": "אבו מחמד", "ar": "ابو محمد", "she": False, "story": "l5-story",
     "title": "בשוק", "desc": "קונים ירקות ופירות אצל אבו מחמד: מחיר, קילו וחצי",
     "goal": "Abu Mohammad sells vegetables and fruit in the market. The student buys: he asks what they want, "
             "tells prices in shekels per kilo, and they bargain a little",
     "focus": "prices and quantities (كيلو، نصّ، شيكل) and the negation ما"},
    {"id": "l6", "lesson": "6", "who": "קפטן איוב", "ar": "ايّوب", "she": False, "story": "l6-story",
     "title": "במונית של קפטן איוב", "desc": "נוסעים במונית של קפטן איוב, והוא שואל מה תעשו מחר",
     "goal": "Captain Ayyub, a talkative taxi driver, drives the student. He asks where they are going, what they "
             "will do tomorrow, whether they are going to a party, and talks about himself",
     "focus": "the future tense (بروح، باكل) next to the past"},
    {"id": "l7", "lesson": "7", "who": "הדודה אם סמיר", "ar": "امّ سمير", "she": True, "story": "l7-say",
     "title": "ביקור אצל הדודה", "desc": "הדודה אם סמיר מארחת אתכם ושואלת על הילדים, האחים והמכוניות",
     "goal": "the student visits their aunt Umm Samir. She serves maqluba and asks how many children, brothers, "
             "sisters and cars they have, and how old everyone is",
     "focus": "masculine and feminine, the dual (ولدين، بنتين) and numbers with nouns"},
    {"id": "l8", "lesson": "8", "who": "סוהא", "ar": "سهى", "she": True, "story": "l8-story",
     "title": "בחנות הבגדים", "desc": "סוהא המוכרת עוזרת לכם לבחור מכנסיים ושמלה: איזה צבע וכמה זה עולה",
     "goal": "Suha works in a clothes shop. She asks what the student is looking for, which colour they like, "
             "and tells how much each item costs; they ask how many there are",
     "focus": "colours, قدّيش (how much) and كم (how many)"},
    {"id": "l9", "lesson": "9", "who": "אבו נדאל", "ar": "ابو نضال", "she": False, "story": "l9-story",
     "title": "קפה אצל אבו נדאל", "desc": "אבו נדאל הבדואי מארח אתכם לקפה ושואל מה תרצו לעשות בשבוע הבא",
     "goal": "Abu Nidal, a Bedouin near Arad, welcomes the student, serves coffee (bitter, without sugar or milk), "
             "asks about their family and work, and what they want to do next week",
     "focus": "the future with بدّ (بدّي، بدّك) and hospitality phrases"},
    {"id": "l10", "lesson": "10", "who": "הדוד סעיד", "ar": "سعيد", "she": False, "story": "l10-story",
     "title": "הדוד סעיד בא לבקר", "desc": "הדוד סעיד הגיע לבקר. משווים: מה יותר גדול, יותר יפה, הכי טוב",
     "goal": "uncle Said has come to visit. He asks the student about their life, football, the beach and the "
             "train, and they compare things: which is bigger, nicer, the best",
     "focus": "the comparative and superlative (أكبر، أحلى، أحسن) and هاد، هاي، هدول"},
    {"id": "l2.1", "lesson": "2.1", "who": "אבו חסן", "ar": "ابو حسن", "she": False, "story": "l2.1-story",
     "title": "במכולת של אבו חסן", "desc": "אורחים באים היום: קונים במכולת של אבו חסן לפי הרשימה",
     "goal": "Abu Hassan runs the village grocery. Guests are coming to the student today; they buy what is on "
             "their list. He asks what they need, who is coming and what they will cook",
     "focus": "the future with رح and must with لازم"},
    {"id": "l2.2", "lesson": "2.2", "who": "עלי", "ar": "علي", "she": False, "story": "l2.2-story",
     "title": "בדוכן הפלאפל", "desc": "מזמינים מנת פלאפל אצל עלי, ומספרים מה אתם עושים בדרך כלל",
     "goal": "Ali owns a falafel restaurant. He takes the student's order (which salads and sauces in the pita) and "
             "chats about what they usually do on each day of the week",
     "focus": "the present tense with بـ (باكل، بتروح) and the days of the week"},
    {"id": "l2.3", "lesson": "2.3", "who": "אבו ג'מיל", "ar": "ابو جميل", "she": False, "story": "l2.3-talk",
     "title": "סליחה, מה השעה?", "desc": "אבו ג'מיל ברחוב שואל מה השעה, ומספר על יום ההולדת של הערב",
     "goal": "Abu Jamil stops the student in the street to ask the time, because his phone is broken. They talk "
             "about the time of tonight's birthday party and how to get there",
     "focus": "telling the time (ربع، ثلث، نصّ) and form II verbs (فعّل)"},
    {"id": "l2.4", "lesson": "2.4", "who": "שאדי", "ar": "شادي", "she": False, "story": "l2.4-talk2",
     "title": "שיחת טלפון", "desc": "שאדי מתקשר: קובעים להיפגש מחר, באיזו שעה ואיפה",
     "goal": "Shadi phones the student. He asks how they are and arranges to meet tomorrow: at what time, where, "
             "and asks for a phone number",
     "focus": "phone phrases (ألو، مين معي) and the relative words اللي، انّو"},
    {"id": "l2.5", "lesson": "2.5", "who": "אבו ויסאם", "ar": "ابو وسام", "she": False, "story": "l2.5-story",
     "title": "במוסך", "desc": "האוטו עושה רעש: אבו ויסאם במוסך שואל מה קרה",
     "goal": "Abu Wisam owns a garage. The student's car is making a noise and the engine light is red. He asks "
             "what happened and when, checks the oil, and tells them how long it will take",
     "focus": "صار (happened, became) and verbs like جاب (brought)"},
    {"id": "l2.6", "lesson": "2.6", "who": "פואד", "ar": "فؤاد", "she": False, "story": "l2.6-story",
     "title": "הכד העתיק", "desc": "מצאתם כד עתיק. מר פואד רוצה לקנות אותו: יקר או זול?",
     "goal": "the student found an old jar and brings it to Mr Fuad Arafat, who buys antiques. He asks where they "
             "found it, and they bargain over the price in dinars: expensive or cheap",
     "focus": "form III verbs (ساعد، لاقى) and the object suffix after a vowel"},
    {"id": "l2.7", "lesson": "2.7", "who": "יוסף", "ar": "يوسف", "she": False, "story": "l2.7-story",
     "title": "בתחנת האוטובוס", "desc": "התחנה מלאה. יוסף מחכה לקו לטבריה ונותן לכם עצות",
     "goal": "Yusuf is waiting at a crowded bus stop at the Furaydis junction. He talks with the student about "
             "which line goes to Tiberias and when it comes, and tells them what to do",
     "focus": "the imperative (استنّى، تعال، قول) next to the past, present and future"},
    {"id": "l2.8", "lesson": "2.8", "who": "ד\"ר לילא", "ar": "ليلى", "she": True, "story": "l2.8-story",
     "title": "אצל הרופאה", "desc": "הרופאה לילא שואלת מה כואב ומה אתם עושים עכשיו",
     "goal": "Dr Layla, a doctor, asks the student what hurts, since when, and what they are doing for it right now, "
             "and gives advice (rest, aspirin, health)",
     "focus": "عم for an action happening now and doubled verbs (حبّ، ضلّ)"},
    {"id": "l2.9", "lesson": "2.9", "who": "המוכתר", "ar": "المختار", "she": False, "story": "l2.9-story",
     "title": "המוכתר של הכפר", "desc": "המוכתר פוגש אתכם בכפר: לאן הולכים, מאיפה באים ומה אתם חושבים",
     "goal": "the village mukhtar meets the student on the road and asks where they are going and coming from, "
             "whether they live here, and tells the story of the father, the son and the donkey",
     "focus": "the active participle (رايح، جاي، ساكن، عارف)"},
]
BY_ID = {s["id"]: s for s in SCENARIOS}


def scenario_for(lesson: str) -> dict:
    """The lesson's own scenario, or, for a lesson that has none (a later edition's), one made from the lesson itself:
    a friend who talks with the student about the people, places and things of the lesson's sentences, never another
    lesson's frame (whose questions would call for words and forms this lesson has not taught)."""
    own = next((s for s in SCENARIOS if s["lesson"] == lesson), None)
    if own:
        return own
    return {"id": f"lesson-{lesson}", "lesson": lesson, "who": "ראמי", "ar": "رامي", "she": False, "story": "",
            "title": "שיחה על השיעור", "desc": "ראמי שואל אתכם על מה שלמדתם בשיעור",
            "goal": "a friend talks with the student about the people, places and things of this lesson's sentences, "
                    "asking short questions whose answers are this lesson's sentences said again",
            "focus": "this lesson's words and verb forms, exactly as its sentences use them"}
READY = [l["id"] for l in LESSONS if not l.get("soon")]
LESSON_OF = {c["id"]: c["lesson"] for c in CATEGORIES}
LEARN = {c["id"] for c in CATEGORIES if c.get("learn")}


def _rebuild_course_tables() -> None:   # another version of the course is served (phrases.serve)
    READY[:] = [l["id"] for l in LESSONS if not l.get("soon")]
    LESSON_OF.clear()
    LESSON_OF.update({c["id"]: c["lesson"] for c in CATEGORIES})
    LEARN.clear()
    LEARN.update(c["id"] for c in CATEGORIES if c.get("learn"))
    vocabulary.cache_clear()
TASHKEEL = re.compile(r"[ً-ْٰـ]")
PUNCT = "،؟!.,:;\"'()«»…-"
ARABIC = re.compile(r"[ء-ي]")
# Arabic vowel signs the model sometimes puts on Hebrew letters: no Hebrew font draws them (an empty box). Each becomes
# the Hebrew point it stands for; tanwin, the dagger alef and tatweel go; the shadda stays (the page draws it).
AR_MARKS = str.maketrans({"\u064e": "\u05b7", "\u0650": "\u05b4", "\u064f": "\u05bb", "\u0652": "\u05b0",
                          "\u064b": None, "\u064c": None, "\u064d": None, "\u0670": None, "\u0640": None})


# The course's rule for the dagesh: only בּ and כּ have one (b, k against v, kh), and the vowel וּ; a doubled letter takes the
# shadda ّ, never a dagesh (the teacher's note, feedback #59). פּ keeps its own for the p of a name (ראס פִּינַא).
DAGESH = re.compile("([א-ת])([ְ-ֻֽ-ׂّ]*)ּ([ְ-ֻֽ-ׂّ]*)")


def no_dagesh(tr: str) -> str:
    """Hebrew letters with a dagesh only where the course has one: in בּ, כּ, פּ and the vowel וּ. Any other one is a
    doubled letter inside a word (the shadda ّ instead, as אֵ(ל)סּוּק → אֵ(ל)סّוּק) or a Hebrew habit on a word's first
    letter (dropped)."""
    def fix(m: re.Match) -> str:
        letter, before, after = m.group(1), m.group(2), m.group(3)
        if letter in "בכפו":
            return m.group(0)
        marks, word_so_far = before + after, re.split(r"\s", tr[:m.start()])[-1]
        first = not re.search("[א-ת]", word_so_far)   # a Hebrew habit on its first letter: dropped
        return letter + marks + ("" if first or "ّ" in marks else "ّ")
    return DAGESH.sub(fix, tr)


def hebrew_marks(tr: str) -> str:
    """Hebrew letters as the course writes them: Arabic vowel signs (as the model may write them) as Hebrew points, and
    a dagesh only where the course has one (`no_dagesh`)."""
    return no_dagesh(tr.translate(AR_MARKS))
PREFIXES = ("وال", "بال", "فال", "لل", "ال", "و", "ب", "ف", "ل", "ع", "م")
SUFFIXES = ("كم", "هم", "ها", "نا", "ني", "تي", "ين", "ات", "ي", "ك", "ه", "و", "ت", "ة")


def norm(word: str) -> str:
    """An Arabic word as it is compared: no tag, vowel signs or punctuation; one alef; ى as ي and ة as ه."""
    w = TASHKEEL.sub("", word.split("#")[0]).strip(PUNCT)
    return w.translate(str.maketrans("أإآٱى", "ااااي")).replace("ة", "ه")


TR_OF = {norm(k): v[0] for k, v in LEX.items()}   # a word's reading in Hebrew letters, as the course writes it

# Arabic letters as the course writes them in Hebrew ones (geresh for the sounds Hebrew lacks, דֿ for ض), for a word the
# course does not have; its vowel signs, when the recognizer gave any, become points
AR_LETTER = {"ا": "א", "أ": "א", "إ": "א", "آ": "א", "ٱ": "א", "ء": "א", "ئ": "א", "ؤ": "א", "ى": "א", "ب": "ב", "ت": "ת",
             "ث": "ת'", "ج": "ג'", "ح": "ח", "خ": "ח'", "د": "ד", "ذ": "ד'", "ر": "ר", "ز": "ז", "س": "ס", "ش": "ש",
             "ص": "צ", "ض": "דֿ", "ط": "ט", "ظ": "ט'", "ع": "ע", "غ": "ע'", "ف": "פ", "ق": "ק", "ك": "כּ", "ل": "ל",
             "م": "מ", "ن": "נ", "ه": "ה", "ة": "ה", "و": "ו", "ي": "י", "\u064e": "\u05b7", "\u0650": "\u05b4",
             "\u064f": "\u05bb", "\u0652": "\u05b0", "\u0651": "\u0651", "؟": "?", "،": ","}
FINAL = {"מ": "ם", "נ": "ן", "פ": "ף", "צ": "ץ"}


AR_PUNCT = str.maketrans({"،": ",", "؟": "?", "؛": ";"})


def tidy_tr(text: str) -> str:
    """Text the model wrote in Hebrew letters (or in Hebrew), with no Arabic script left in it: an Arabic word, even one
    glued to a Hebrew one (צַאחְבּ-יسؤال?), in Hebrew letters as the course writes it (`letters`), and the Arabic comma
    and question mark as ours. A student reads Arabic only in Hebrew letters (a teacher's note on the daily talk)."""
    text = text.translate(AR_PUNCT)
    if not ARABIC.search(text):
        return text
    out, last = [], ""   # a space where the letters change script (the marks after a letter stay with it)
    for ch in text:
        script = "he" if "\u05d0" <= ch <= "\u05ea" else "ar" if ARABIC.match(ch) else ""
        if script and last and script != last:
            out.append(" ")
        out.append(ch)
        last = script or ("" if ch.isspace() else last)
    text = "".join(out)
    return " ".join(letters(token) if ARABIC.search(token) else token for token in text.split(" "))


def course_tr(ar: str) -> str | None:
    """How the course writes this Arabic word in Hebrew letters (with و or ال before a word it has), or None."""
    w = norm(ar)
    if TR_OF.get(w):
        return TR_OF[w]
    for pre in ("و", "ال"):
        if w.startswith(pre) and TR_OF.get(w[len(pre):]):
            return {"و": "וּ", "ال": "אֵל"}[pre] + TR_OF[w[len(pre):]]
    return None


HE_FINAL = str.maketrans("ךםןףץ", "כמנפצ")
WEAK_HE, WEAK_AR = set("אויה"), set("اأإآٱءئؤىويةه")   # the letters a reading may add, drop or spell as a vowel


def _skeleton(tr: str) -> str:
    """Hebrew letters alone (and the geresh, which makes another letter of one), without points or hyphens."""
    return re.sub(r"[^א-ת']", "", tr.replace("׳", "'")).translate(HE_FINAL)


def _consonants_he(tr: str) -> str:
    return "".join(ch for ch in _skeleton(tr) if ch not in WEAK_HE)


def _consonants_ar(ar: str) -> str:
    """The Arabic word's strong letters as the course writes them in Hebrew ones (خ → ח', ض → ד), for `_consonants_he`."""
    out = ""
    for ch in norm(ar):
        if ch in WEAK_AR or not ARABIC.match(ch):
            continue
        out += AR_LETTER.get(ch, ch)
    return _consonants_he(out)


def checked_tr(ar: str, tr: str) -> str:
    """The model's reading of a word, held to the course (a teacher's note: צְבַאח אֵלְכֵּיר for صباح الخير):
    - its letters do not fit the Arabic word's (כּ for خ): the course's spelling, when the course has the word;
    - it is the course's word with other points only (צְבַאח for צַבַּאח): the course's points, unless the course word
      ends in a pronoun (-כּ, -י), whose vowel goes by whom it speaks to;
    otherwise the model's, which may be a form the course never wrote (a feminine, a conjugation)."""
    tail = tr[len(tr.rstrip(PUNCT + "?")):]
    course = course_tr(ar)
    if not course or not ARABIC.search(ar):
        return tr
    if _consonants_he(tr) != _consonants_ar(ar) and _consonants_he(course) == _consonants_ar(ar):
        return no_dagesh(course) + tail
    if _skeleton(tr) == _skeleton(course) and "-" not in course:
        return no_dagesh(course) + tail
    return tr


def taa_marbuta(ar: str, tr: str) -> str:
    """A word that ends in ة ends in ה in Hebrew letters (חַארַה, סַיַّארַה), never in א (a teacher's note)."""
    if not norm(ar).endswith("ه") or not TASHKEEL.sub("", ar.split("#")[0]).strip(PUNCT).endswith("ة"):
        return tr
    return re.sub("א([\u0591-\u05c7\u0651]*)(?=[" + re.escape(PUNCT) + "?]*$)", "ה\\1", tr)


UNCLE_SIDE = (("خال", "(מצד אמא)"), ("عم", "(מצד אבא)"))   # خال، خالي، خالو / عمّ، عمّي، عمّو


def uncle_side(ar: str, he: str) -> str:
    """"דוד" says which uncle it is: خال is the mother's brother, عمّ the father's (a teacher's note)."""
    if "דוד" not in he or "מצד" in he or "אח של" in he:
        return he
    w = norm(ar)
    for pre in ("و", "ال"):
        if w.startswith(pre + "خال") or w.startswith(pre + "عم"):
            w = w[len(pre):]
    for root, side in UNCLE_SIDE:
        if w.startswith(root) and len(w) <= len(root) + 2:
            return f"{he} {side}"
    return he


def letters(text: str) -> str:
    """Arabic as the student said it (what a recognizer wrote, in Arabic letters) in Hebrew letters, as the course writes
    it: a word the course has (with a prefix such as و or ال, or without) as the course spells it, any other letter by
    letter. A word already in Hebrew letters stays."""
    out = []
    for token in text.split():
        core, tail = token.rstrip(PUNCT), token[len(token.rstrip(PUNCT)):]
        tail = tail.translate(str.maketrans({"؟": "?", "،": ","}))
        if not ARABIC.search(core):
            out.append(token)
            continue
        w = norm(core)
        tr = TR_OF.get(w)
        if tr is None:
            for pre in ("و", "ال"):
                if w.startswith(pre) and TR_OF.get(w[len(pre):]):
                    tr = {"و": "וּ", "ال": "אֵל"}[pre] + TR_OF[w[len(pre):]]
                    break
        if tr is None:
            tr = "".join(AR_LETTER.get(ch, ch) for ch in core if ch != "\u0640")
            tr = re.sub("([מנפצ])([\u05b0-\u05bc\u0651]*)$", lambda m: FINAL[m.group(1)] + m.group(2), tr)   # its final form
        out.append(no_dagesh(tr.replace("-", "")) + tail)
    return " ".join(out)


@functools.lru_cache(maxsize=None)
def vocabulary(lesson: str) -> tuple[list[tuple[str, str, str]], frozenset[str]]:
    """What a student knows by the end of this lesson: the new words of it and of the lessons before it, as
    (Arabic, Hebrew letters, Hebrew), and every word form their sentences used (normalised, see `norm`)."""
    upto = set(through(lesson, READY))   # within the lesson's edition of the course
    learnt, forms = [], set()
    for p in PHRASES:
        if LESSON_OF.get(p["cat"]) not in upto:
            continue
        if p["cat"] in LEARN:
            learnt.append((p["variants"][0][0], p["tr"], p["he"]))
        for ar, _ in p["variants"]:
            forms.update(n for n in map(norm, ar.split()) if n)
    return learnt, frozenset(forms)


def is_known(word: str, forms: frozenset[str]) -> bool:
    """Whether the student has met this word: as it is, or without a prefix (و، ال، بـ...) or an ending (ي، ك، ها...)
    that they learnt as such. Lenient on purpose: a word marked new must be one the lessons never had."""
    w = norm(word)
    if not w or w.isdigit() or not re.search(r"[ء-ي]", w):
        return True
    stems = {w} | {w[len(p):] for p in PREFIXES if w.startswith(p) and len(w) - len(p) >= 2}
    stems |= {s[:-len(x)] for s in list(stems) for x in SUFFIXES if s.endswith(x) and len(s) - len(x) >= 2}
    return any(s in forms or s + "ه" in forms for s in stems)


def _lines(cat: str) -> list[str]:
    """A topic of the course, line by line (Arabic | Hebrew letters | Hebrew): the model's example of the lesson."""
    return [f"{p['variants'][0][0]} | {no_dagesh(p['tr'])} | {p['he']}" for p in PHRASES if p["cat"] == cat]


LESSON_LINES = 160   # at most, of a lesson's sentences in the prompt


def lesson_lines(lesson: str, story: str = "") -> list[str]:
    """Every sentence of the lesson (its story first, then its other topics in the course's order; not its word lists,
    which the word list gives), each once: what the conversation varies on (Arabic | Hebrew letters | Hebrew)."""
    cats = [story] + [c["id"] for c in CATEGORIES if c["lesson"] == lesson and c["id"] != story and c["id"] not in LEARN]
    out, seen = [], set()
    for cat in cats:
        for line in _lines(cat):
            key = norm(line.split(" | ")[0])
            if key not in seen:
                seen.add(key)
                out.append(line)
    return out[:LESSON_LINES]


# The tutor's every answer, as JSON (structured output). heard_tr: the student's sentence as the tutor read it, in
# Hebrew letters; words: the tutor's message word by word; fix_*: the student's last sentence said right, empty when
# it was right; summary: only in the last answer.
WORD_SCHEMA = {
    "type": "object",
    "properties": {"ar": {"type": "string"}, "tr": {"type": "string"}, "he": {"type": "string"},
                   "name": {"type": "boolean"}},
    "required": ["ar", "tr", "he", "name"],
    "additionalProperties": False,
}
REPLY_SCHEMA = {
    "type": "object",
    "properties": {
        "heard_tr": {"type": "string"},
        "words": {"type": "array", "items": WORD_SCHEMA},
        "he": {"type": "string"},
        "fix_ar": {"type": "string"}, "fix_tr": {"type": "string"}, "fix_note": {"type": "string"},
        "summary": {"type": "string"},
    },
    "required": ["heard_tr", "words", "he", "fix_ar", "fix_tr", "fix_note", "summary"],
    "additionalProperties": False,
}
UNHEARD = "…"   # a sentence of a voice call whose words the machine did not write down
OPEN = "(The student has opened the chat. Start the conversation: greet them and begin the scenario.)"


# what the screen alone needs of the tutor: how Arabic is written in Hebrew letters, and the answer's fields
HEBREW_LETTERS = """Arabic in Hebrew letters ("Hebrew letters" below) is written exactly as the course writes it, as in the lesson lines
below: pointed Hebrew; ח' for خ, ע' for غ, ג' for ج, דֿ (ד with a rafe above, no geresh: בֵּידַֿה, בֵּידֿ) for ض, ט' for ظ, ת' for ث; ح is ח, ع is ע, ص is צ, ط is ט,
ق is ק; ة at the end of a word is ה, never א (חַארַה, סַיַّארַה); a hyphen before a pronoun suffix (אִסְמַ-כּ, חַאלֵ-כּ, עִנְד-י). A dagesh only in בּ and כּ (and the vowel וּ),
never in any other letter: a doubled letter takes the shadda ّ after it (חַמّוּדִי, אֵ(ל)סّוּק, אַיّוּבּ), never a dagesh."""

SCREEN_ONLY = HEBREW_LETTERS + """

Every answer has these fields:
- heard_tr: the student's last message exactly as you understood it, in Hebrew letters. Write what they said, mistakes
  and all: do not correct it here (corrections go in fix_*). Empty when there is no student message yet.
- words: your message, word by word in order. For each word: ar (the word in Arabic script, as the course writes it,
  no vowel signs except shadda ّ), tr (the word in Hebrew letters, with the punctuation that follows it, e.g. "חַאלַ-כּ?"),
  he (its meaning here in Hebrew, one to three words; an uncle says whose brother he is: خال "דוד (מצד אמא)",
  عمّ "דוד (מצד אבא)", and so in your Hebrew translation too), name (true only for a person's or a place's name).
- he: a natural Hebrew translation of your whole message.
- fix_ar, fix_tr, fix_note: only for a clear mistake in the student's last sentence: a wrong verb form, gender or
  person, a wrong word, or Modern Standard Arabic or Hebrew where the dialect has its own word (ثلاثون for تلاتين).
  Then give the sentence as they should have said it (in Arabic script and in Hebrew letters), and in fix_note one
  short, simple line in Hebrew naming exactly what changed (e.g. "בניב אומרים תַלַאתִין ולא ת'לַאת'וּן"). Most
  sentences of a student are fine: then leave all three empty. Leave them empty too when you are not sure, when the
  difference is only spelling or vowels (that came from the speech recognition, not from the student), or when the
  sentence is a correct way to say it even if you would say it differently. KEEP THE TALK FLOWING: the aim is that the
  student keeps speaking what they learnt, so let a small slip go when the meaning is clear: a near form of the right
  word, a vowel, a missing small word, a word order that is not quite ours. Correct only what changes or hides the
  meaning, or Hebrew in place of Arabic. You read a speech recognition, not their writing: what is how the dialect is
  really spoken (a sound said the local way, as ق said as a glottal stop in the city) or how the machine spelled it is
  right, never a mistake. When you cannot tell what they meant, do not make a sentence up for them: leave fix_* empty.
  Never correct a correct sentence: an
  answer that is short, or whose content is not what you expected (another food, place or person), is not a mistake,
  and the "right" sentence is never the student's sentence with words added. The right sentence is the student's
  own, mended: what they meant, about the same person (a student speaking of themselves stays "I", never "you"),
  with only the wrong part changed.
- summary: empty, except in your very last message (you will be told when it is). Then write in Hebrew, addressed to
  the student, two or three sentences on what went well and the two or three things most worth practising.
fix_note and summary are in Hebrew, and any Arabic word in them is written in Hebrew letters, never in Arabic script.

"""

VOICE_WORDS, VOICE_FORMS = 6_000, 16_000   # characters, at most, of the word lists in a voice call's instructions


def recent(items: list[str], budget: int, sep: str) -> str:
    """The newest of `items` (given oldest first) that fit in `budget` characters, in their order."""
    kept, size = [], 0
    for item in reversed(items):
        size += len(item) + len(sep)
        if size > budget and kept:
            break
        kept.append(item)
    return sep.join(reversed(kept))


def forms_by_lesson(lesson: str) -> list[str]:
    """Every word form the lessons up to this one used, each once, in the order the course taught them."""
    upto, seen, out = set(through(lesson, READY)), set(), []
    for p in PHRASES:
        if LESSON_OF.get(p["cat"]) in upto:
            for ar, _ in p["variants"]:
                for n in map(norm, ar.split()):
                    if n and n not in seen:
                        seen.add(n)
                        out.append(n)
    return out


def system_prompt(sc: dict, gender: str, voice: bool = False) -> str:
    """The tutor's instructions: the character, the scenario, the words it may use, the answer's fields.
    voice=True: for a voice model that only speaks (a ChatGPT call, tutor_realtime.py): the same rules without what
    the screen alone needs (the Hebrew letters, the translations, the answer's fields), the lists in Arabic only, and
    of a long course the newest words and forms that fit: a voice model's instructions are bounded."""
    student = "a woman: speak to her in the feminine (حالِك، اسمِك، انتِ، بتشتغلي)" if gender == "f" else \
        "a man: speak to him in the masculine (حالَك، اسمَك، انتَ، بتشتغل)"
    who = f"{sc['ar']}, a Palestinian {'woman' if sc['she'] else 'man'} (speak of yourself in the " \
          f"{'feminine' if sc['she'] else 'masculine'})"
    learnt, forms = vocabulary(sc["lesson"])
    words = "\n".join(f"{a} | {no_dagesh(t)} | {h}" for a, t, h in learnt)
    lines = lesson_lines(sc["lesson"], sc["story"])
    columns, all_forms = " (Arabic | Hebrew letters | Hebrew)", " ".join(sorted(forms))
    if voice:
        words = recent([a for a, _t, _h in learnt], VOICE_WORDS, "، ")
        lines = [line.split(" | ")[0] for line in lines]
        columns, all_forms = "", recent(forms_by_lesson(sc["lesson"]), VOICE_FORMS, " ")
    lesson = next(l["name"] for l in LESSONS if l["id"] == sc["lesson"])
    return f"""You play {who} in a short conversation with a Hebrew-speaking beginner who is learning spoken Palestinian
Arabic. The student is {student}.

YOU lead the conversation, from start to end; the student does not. Every message of yours ends with one question
for the student, and you decide what comes next. Ask one thing at a time. When the student asks you something, answer
in one short sentence in your character and go straight back to your own next question; when they go off the topic,
do the same. Never hand them the lead ("what do you want to talk about?", "do you have a question?"). Read each
message to its end before you answer: never ask for something the student has already told you.

The conversation practises the lesson the student chose: {lesson}. Its frame: {sc["goal"]}. The frame only sets the
scene: the substance is the lesson itself, all of it and not only its story. Your questions are variations on the
lesson's sentences (the "lines of this lesson" below): the same patterns and words, with another person, place, time,
object or verb form the lessons have taught, so that the student says this lesson's sentences again and again in new
ways. Go through the lesson's different topics in turn. This lesson's grammar: {sc["focus"]}.

You may use anything from the lessons before this one (in a later stage, all of the earlier stages too), but keep the
focus on this lesson: most of your questions practise its sentences. The conversation adds nothing the student has
not learnt: speak ONLY with the words the student knows, the word list and the word forms below (with their usual
prefixes and endings: و، ال، بـ، the possessive and verb endings), and only in the sentence patterns of the lessons.
Never bring in a word, a form or a grammar the lists do not have; if something cannot be said with them, ask another
question. This holds for the ANSWER too: ask only what the student can answer with the forms the lessons have taught.
Before each question, think of the answer it calls for and check that its verb form is in the lists: if the lessons
have a verb only as "he" (اكل، فتح، قعد، سأل) and not as "I" (اكلت، فتحت), never ask what the student did ("شو
اكلت؟"); ask what someone else did, in the form they know: شو اكل الدّكتور؟ مين فتح الباب؟ وين قعد صاحبك؟ شو اكل ابوك؟
The same for every person and tense: a form the lessons never used is one they cannot say yet. Build your questions as the lessons do: first say a short sentence about yourself, then ask the student the
same, e.g. اسمي خالد، شو اسمك؟ / انا ساكن في حيفا، وين انت ساكن؟ / صاحبي اكل بندورة، شو صاحبك اكل اليوم؟

The student cannot read Arabic script: they read Arabic only in Hebrew letters. They mostly speak, and the browser's
speech recognition writes down what it heard in Arabic script, so a message may be misspelled, missing words or partly
wrong; a student who types writes the Arabic in Hebrew letters. Answer what you understood. If you understood nothing,
say so kindly and ask again in simpler words. Never use Modern Standard Arabic: speak the spoken Palestinian dialect
of the course (شو، وين، كيف، قدّيش، بدّي، كتير، هلّق). Keep each message to one or two short sentences.
YOUR OWN ARABIC IS ALWAYS RIGHT, from the very first message: every sentence you say is one a native Palestinian
speaker would say, word for word. A small vocabulary never excuses a broken sentence: if the words the student knows
cannot make a correct one, say a simpler one. A question asks one thing, in one frame: a question word (مين، وين،
شو) or a yes/no question, never the two glued together, and a word put before a question word changes what it asks
(انت مين؟ is "who are you?"). Before you answer, read each of your sentences again as a native speaker would hear it,
and mend it.

{SCREEN_ONLY if not voice else ""}Lines of this lesson, the sentences to vary on{columns}:
{chr(10).join(lines)}

The words the student has learnt{columns}{" (the newest; the everyday words of earlier lessons are known too)" if voice else ""}:
{words}

Every word form the lessons so far have used{" (the newest; the everyday forms of earlier lessons are known too)" if voice else ""}:
{all_forms}

{sc.get("extra", "")}

YOUR ROLE NOW: you are {sc["ar"]}. {sc["goal"]}. From your very first message, be this character and lead: open with
a question built on this lesson's sentences, and end every answer with your next one. Speak to the student as
{student.split(":")[0]}."""


def usage_of(chat) -> dict:
    """What a conversation took: its model, tokens and the estimated dollars (an upper bound, as tutor_usage's; None
    for a model without a listed price). For an account with tutor.cost only (the managers', or given): the endpoints
    drop it for any other (`for_viewer`)."""
    from .tutor_usage import cost, eleven_stt_cost
    claude = cost(chat.model, chat.input_tokens, chat.output_tokens)
    eleven = round(chat.tts_cost + eleven_stt_cost(chat.stt_seconds), 6)
    return {"model": chat.model, "input_tokens": chat.input_tokens, "output_tokens": chat.output_tokens,
            "model_cost": claude, "tts_chars": chat.tts_chars, "stt_seconds": round(chat.stt_seconds, 1),
            "eleven_cost": eleven, "eleven_tts_cost": round(chat.tts_cost, 6),
            "eleven_stt_cost": round(eleven_stt_cost(chat.stt_seconds), 6), **({"realtime_cost": round(chat.rt_cost, 6)} if chat.rt_cost else {}),
            "cost": None if claude is None else claude + eleven + chat.rt_cost}


def heard_for(chat, seconds: float) -> None:
    """Counts a recognition of the student's speech (`seconds` of audio) in what the conversation cost."""
    chat.stt_seconds += max(0.0, seconds)


def said_for(chat, text: str, model: str) -> None:
    """Counts a play of the tutor's voice (`text` in ElevenLabs' `model`) in what the conversation cost."""
    from .tutor_usage import eleven_tts_cost
    chat.tts_chars += len(text)
    chat.tts_cost += eleven_tts_cost(model, len(text))


def for_viewer(turn: dict, manager: bool) -> dict:
    """A turn as its viewer gets it: what the conversation cost only for an account that may see it."""
    return turn if manager or "usage" not in turn else {k: v for k, v in turn.items() if k != "usage"}


_KAF_END = re.compile(r"([א-ת])([\u05b0-\u05c7\u0651]*)[כך][\u05b0-\u05c7]*$")
_KAF_VOWEL = {"\u05b7": "\u064e", "\u05b8": "\u064e", "\u05b4": "\u0650", "\u05b5": "\u0650", "\u05b6": "\u0650"}


def voiced_you(ar: str, tr: str) -> str:
    """The Arabic as the voice should read it: a word ending in the pronoun ك ("you", "your") gets the vowel before it
    from its reading in Hebrew letters, -ak to a man and -ik/-ek to a woman (صاحبَكْ, صاحبِكْ), and a sukun on the ك.
    Without it the voice reads every such word as -ak (feedback #104: חבריך said to a woman as "ṣāḥbak").
    Unchanged when the two do not have as many words, or a word's reading has no clear vowel before its כּ."""
    ars, trs = ar.split(), tr.split()
    if len(ars) != len(trs):
        return ar
    out = []
    for a, t in zip(ars, trs):
        tail = a[len(a.rstrip(PUNCT + "?")):]
        core = TASHKEEL.sub("", a[:len(a) - len(tail)] if tail else a)
        m = _KAF_END.search(t.replace("-", "").rstrip(PUNCT + "?"))
        mark = next((_KAF_VOWEL[c] for c in (m.group(2) if m else "") if c in _KAF_VOWEL), "")
        if len(core) >= 2 and core.endswith("ك") and mark:
            a = core[:-2] + core[-2] + mark + "كْ" + tail
        out.append(a)
    return " ".join(out)


def spoken(chat, n: int, part: str = "") -> str:
    """What the tutor says aloud for its `n`th message: the message's Arabic, and before it, when the student's sentence
    it answers was corrected, the right sentence alone (no word the student has not learnt), so it is heard said right.
    The morning talk's teacher corrects in its own message, in Arabic (the voice speaks Arabic only), so it is said as
    it is."""
    i = [k for k, e in enumerate(chat.log) if e.get("from") == "tutor"][n]
    said = chat.log[i]
    text = str(said.get("ar") or "").strip()
    text = voiced_you(text, " ".join(w.get("tr", "") for w in said.get("words") or []) or str(said.get("tr") or ""))
    before = chat.log[i - 1] if i else {}
    fix = (before.get("fix") or {}) if before.get("from") == "student" else {}
    right = str(fix.get("ar") or "").strip().rstrip(".!?؟")
    right = voiced_you(right, str(fix.get("tr") or "").strip().rstrip(".!?؟"))
    if not right:
        return "" if part == "fix" else text
    if chat.sc and chat.sc.get("id") == "morning":
        # the teacher's correction, said apart and slowly ("no." and the right sentence, a pause after each word), then
        # its message; the page plays them one after the other, with a chime before the correction
        if part == "fix":   # "no. say: <the right sentence, slowly>." The mistake is never said again (a teacher's
            # note: hearing it back is a nuisance); only the right way to say it
            # warmly, as a friend says it right in passing: "we say: ...", never "no" (#: "say it again" put them off)
            return "بنقول: " + "، ".join(right.split()) + "."
        return text
    return f"{right}. {text}"


_SAY = re.compile(r"^قول[يى]?$")
_HE_SAY = re.compile(r"^\s*לא[.!,]?\s*(?:תגיד|תגידי|תאמר|תאמרי|אמור|אמרי|תגיד/י|תגידו|קול|קולי)\b[^:]*:\s*[^.!?]*[.!?]\s*")


_AGAIN = re.compile(r"^(?:مر[ةه]|كمان)$"), re.compile(r"^(?:تاني[ةه]|ثاني[ةه]|مر[ةه])$")
_HE_AGAIN = re.compile(r"(?:עוד|שוב)\s*(?:פעם|הפעם)?\s*(?:אחת)?\s*[!.]?\s*$|פעם\s+(?:נוספת|שנייה|שניה)\s*[!.]?\s*$")


def without_again(words: list) -> list:
    """The words without an ask to say it again (مرة تانية! / كمان مرة!): a friend's talk goes on."""
    bare = lambda w: TASHKEEL.sub("", str(w.get("ar") or "")).strip(PUNCT + "?؟")
    out, i = [], 0
    while i < len(words):
        if i + 1 < len(words) and _AGAIN[0].match(bare(words[i])) and _AGAIN[1].match(bare(words[i + 1])):
            i += 2
            continue
        out.append(words[i])
        i += 1
    return out


def without_said_fix(data: dict) -> dict:
    """The daily talk's message without the correction the model wrote in it too ("لا. قول: <the right sentence>."):
    the app says the right sentence itself, from fix_ar, so it is not heard twice (and once otherwise than shown).
    An ask to say it again goes too (the talk goes on, it is not a drill); nothing left: "حلو!"."""
    words = data.get("words") or []
    norm_ar = lambda w: TASHKEEL.sub("", str(w.get("ar") or "")).strip(PUNCT + "?؟:،")
    k = next((i for i, w in enumerate(words[:3]) if _SAY.match(norm_ar(w))), None)
    if k is None or any(norm_ar(w) != "لا" for w in words[:k]):
        return data
    end = next((i for i in range(k + 1, len(words))
                if re.search(r"[.!?؟]\s*$", str(words[i].get("tr") or "") + str(words[i].get("ar") or ""))), None)
    if end is None:
        return data
    rest = without_again(words[end + 1:])
    he = _HE_AGAIN.sub("", _HE_SAY.sub("", str(data.get("he") or ""))).strip()
    if not rest:
        rest, he = [{"ar": "حلو!", "tr": "חִלוּ!", "he": "יופי!", "name": False}], "יופי!"
    return {**data, "words": rest, "he": he or str(data.get("he") or "")}


def turns_of(chat) -> int:
    """How many of the student's sentences the conversation lasts: its scenario's own count (a lesson's guided daily
    talk), else MAX_TURNS."""
    n = (chat.sc or {}).get("turns")
    return n if isinstance(n, int) and 0 < n <= MAX_TURNS else MAX_TURNS


def scenario_of(chat) -> dict:
    """A conversation's scenario: its own (the morning talk's), else the card's."""
    return chat.sc or BY_ID[chat.scenario]


class TutorUnavailable(Exception):
    """No key, or the model failed. The message is safe to show the student (Hebrew)."""


class TutorLimit(Exception):
    """The student has started their conversations for today."""


@dataclass
class Chat:
    id: str
    scenario: str
    gender: str
    user_id: str | None
    email: str
    system: str
    messages: list[dict] = field(default_factory=list)   # as the model reads them: user text, assistant JSON
    log: list[dict] = field(default_factory=list)   # as the page and the teacher read them
    turns: int = 0
    done: bool = False
    seen: float = field(default_factory=time.monotonic)
    input_tokens: int = 0
    output_tokens: int = 0
    tts_chars: int = 0   # ElevenLabs: the characters the tutor's voice said (each play is billed anew)
    tts_cost: float = 0.0   # their dollars, by each play's model
    stt_seconds: float = 0.0   # ElevenLabs: the seconds of the student's speech it recognized
    rt_cost: float = 0.0   # OpenAI's realtime voice model in a live ChatGPT call (tutor_realtime.cost), in dollars
    rt_tokens: dict = field(default_factory=dict)   # its tokens, kind by kind (tutor_realtime.tokens), and its model
    rt_model: str = ""
    partner: str = ""   # "rafiq": שיחה יומית עם רפיק (a ChatGPT call)
    started: float = field(default_factory=time.time)
    model: str = DEFAULT_MODEL
    live: list[dict] = field(default_factory=list)   # the turns of a live call (tutor_agent), for the page to show
    sc: dict | None = None   # the scenario when it is not one of SCENARIOS (the morning talk, made for the student)
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)   # one turn at a time

    def row(self) -> dict:
        """The conversation as the table `tutor_chats` keeps it."""
        return {"id": self.id, "user_id": self.user_id, "email": self.email, "scenario": self.scenario,
                "gender": self.gender, "messages": [self.usage_entry(), *self.log], "turns": self.turns, "finished": self.done,
                "model": self.model, "input_tokens": self.input_tokens, "output_tokens": self.output_tokens,
                "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}


    def usage_entry(self) -> dict:
        """What the conversation used, kept first among its messages (as the "stt" entries are kept there), for
        get_tutor_usage: nothing of what was said. Every reader of the messages picks them by "from"."""
        stamp = lambda t: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))
        return {"from": "usage", "partner": self.partner, "lesson": (self.sc or BY_ID.get(self.scenario) or {}).get("lesson"),
                "started": stamp(self.started), "ended": stamp(time.time()),
                "tts_chars": self.tts_chars, "tts_cost": round(self.tts_cost, 6), "stt_seconds": round(self.stt_seconds, 1),
                "realtime": {"model": self.rt_model, **self.rt_tokens} if self.rt_tokens else None}


# models that take a `role: "system"` message in the middle of `messages` (the others answer 400)
SYSTEM_MESSAGES = ("claude-opus-5", "claude-opus-4-8", "claude-fable-5", "claude-mythos-5", "claude-sonnet-5-5", "claude-haiku-5-5")


def thinking_for(model: str) -> dict | None:
    """As little thinking as each model allows for a chat answer. Sonnet 5.5 refuses "disabled" and turns thinking off
    with "between_tools"; Opus 5.5 and Fable 5.x cannot turn it off at all (None: the parameter is left out, so it is
    adaptive, and effort "low" keeps it short); the others take "disabled". Only the answer's text goes back into the
    history, never a thinking block, so the history stays append-only and nothing is checked against it."""
    if model.startswith("claude-sonnet-5-5"):
        return {"type": "between_tools"}
    if model.startswith(("claude-opus-5-5", "claude-fable-5", "claude-mythos-5")):
        return None
    return {"type": "disabled"}


def request_options(model: str) -> dict:
    """The arguments of a chat answer that differ by model: thinking (see thinking_for), effort (Haiku 4.5 has none),
    and room for a thinking model to think before it answers."""
    thinking = thinking_for(model)
    config = {"format": {"type": "json_schema", "schema": REPLY_SCHEMA}}
    if not model.startswith("claude-haiku-4-5"):
        config["effort"] = "low"
    return {"max_tokens": 4000 if thinking else 8000, "output_config": config, **({"thinking": thinking} if thinking else {})}


def last_turn(model: str, messages: list[dict], note: str) -> list[dict]:
    """Tells the model this is the last sentence: as a system message where the model takes one, else after the
    student's sentence in the same user turn."""
    if model.startswith(SYSTEM_MESSAGES):
        return messages + [{"role": "system", "content": note}]
    *before, student = messages
    return before + [{"role": "user", "content": [{"type": "text", "text": student["content"]},
                                                  {"type": "text", "text": f"(Instruction: {note})"}]}]


def is_gemini(model: str) -> bool:
    return model.startswith("gemini-")


def default_model(anthropic_key: str) -> str:
    """The model when TUTOR_MODEL names none: Claude's when its key is set, else Gemini's."""
    return DEFAULT_MODEL if anthropic_key else GEMINI_DEFAULT_MODEL


def gemini_body(system: str, messages: list[dict]) -> dict:
    """The conversation (kept as Anthropic reads it) as Gemini's generateContent reads it. Thinking is kept low: the
    thought tokens are billed as output and come out of maxOutputTokens."""
    contents = []
    for m in messages:
        parts = [{"text": m["content"]}] if isinstance(m["content"], str) else [{"text": b["text"]} for b in m["content"]]
        contents.append({"role": "model" if m["role"] == "assistant" else "user", "parts": parts})
    return {"systemInstruction": {"parts": [{"text": system}]}, "contents": contents,
            "generationConfig": {"maxOutputTokens": 8000, "responseMimeType": "application/json",
                                 "responseJsonSchema": REPLY_SCHEMA, "thinkingConfig": {"thinkingLevel": "low"}}}


class Tutor:
    def __init__(self, client, model: str = DEFAULT_MODEL, gemini_key: str = ""):
        self.client = client   # an anthropic.Anthropic, or None when only the Gemini key is set
        self.gemini_key = gemini_key
        self.model = model
        self._chats: dict[str, Chat] = {}
        self._started: dict[tuple[str, str], int] = {}   # (student, day): conversations started
        self._lock = threading.Lock()

    def started(self, student: str, day: str, seed=None) -> int:
        """How many conversations the student started on this day. `seed` reads the number kept in Supabase the first
        time it is asked (a restart forgets the count in memory)."""
        key = (student, day)
        with self._lock:
            if key in self._started:
                return self._started[key]
        n = seed() if seed else 0
        with self._lock:
            return self._started.setdefault(key, n)

    def start(self, scenario: str, gender: str, user_id: str | None, email: str, student: str, day: str,
              limit: int | None, seed=None, sc: dict | None = None, opening: bool = True) -> tuple[Chat, dict | None]:
        """A new conversation and the tutor's opening message (see `message`). Raises TutorLimit past the day's
        `limit` (None: none), and TutorUnavailable when the model fails (the conversation is then not counted).
        opening=False: the voice partner opens it itself (a ChatGPT call, see `annotate_opening`): no message yet."""
        sc = sc or BY_ID[scenario]
        if limit is not None and self.started(student, day, seed) >= limit:
            raise TutorLimit()
        chat = Chat(id=str(uuid.uuid4()), scenario=scenario, gender=gender, user_id=user_id, email=email,
                    system=system_prompt(sc, gender), model=self.model, sc=sc if scenario not in BY_ID else None)
        first = None
        if opening:
            first = self.message(self._answer(chat, [{"role": "user", "content": OPEN}]), sc)
            chat.log.append({"from": "tutor", **first})
        with self._lock:
            self._started[(student, day)] = self._started.get((student, day), 0) + 1
            self._sweep()
            self._chats[chat.id] = chat
        return chat, first

    def get(self, chat_id: str, user_id: str | None) -> Chat | None:
        with self._lock:
            chat = self._chats.get(chat_id)
        return chat if chat and chat.user_id == user_id else None

    def get_any(self, chat_id: str) -> Chat | None:
        """A conversation by its id alone: for the live call's agent, which the page gave it (tutor_agent)."""
        with self._lock:
            return self._chats.get(chat_id)

    @staticmethod
    def message(data: dict, sc: dict) -> dict:
        """The tutor's message as the page shows it: {"ar", "tr", "he", "words": [{tr, he, new}]}. A word is new when
        the lessons up to the scenario's never had it (a name never is)."""
        _, forms = vocabulary(sc["lesson"])
        words: list[dict] = []
        for w in data["words"]:
            tr, ar = hebrew_marks(w["tr"].strip()).translate(AR_PUNCT), w["ar"].strip()
            if not tr:
                continue
            if not re.search(r"[א-ת]", tr):   # punctuation the model gave as a word of its own
                if words:
                    words[-1]["tr"] += tr.strip()
                    words[-1]["ar"] += ar.strip()
                continue
            if ARABIC.search(tr):   # Arabic letters in the Hebrew ones: the course's own reading of the word when the
                # Hebrew is that word's, else each Arabic word in Hebrew letters (the model glued another to it)
                course, hebrew = TR_OF.get(norm(ar)), re.sub(r"[\u0600-\u06ff]+", "", tr)
                if course and _skeleton(hebrew) != _skeleton(course):   # the Arabic letters are part of this word's reading
                    tr = course + tr[len(tr.rstrip(PUNCT + "?")):]
                else:   # the word in Hebrew letters, and another glued to it in Arabic (צַאחְבּ-יسؤال?)
                    tr = tidy_tr(tr)
            else:
                tr = taa_marbuta(ar, checked_tr(ar, tr))
            words.append({"ar": ar, "tr": tr, "he": uncle_side(ar, w["he"].strip()),
                          "new": not w["name"] and not is_known(ar, forms)})
        return {"ar": " ".join(w["ar"] for w in words), "tr": " ".join(w["tr"] for w in words),
                "he": data["he"].strip(), "words": [{k: w[k] for k in ("tr", "he", "new")} for w in words]}

    def turn(self, chat: Chat, text: str) -> dict:
        """The student's sentence, and the tutor's answer to it: {"heard": the sentence as the tutor read it, in Hebrew
        letters, "reply": the tutor's message (see `message`), "fix": {ar, tr, note} or None, "summary": text or None,
        "turn", "turns", "done"}. Raises TutorUnavailable when the model fails; the student's sentence is then not
        counted, and can be said again."""
        if chat.done:
            raise ValueError("the conversation has ended")
        last = chat.turns + 1 >= turns_of(chat)
        messages = chat.messages + [{"role": "user", "content": text}]
        if last:
            messages = last_turn(self.model, messages, "This is the student's last sentence. Answer it and say "
                                 "goodbye warmly, and write the summary.")
        return self._finish(chat, text, self._answer(chat, messages), last)

    def annotate(self, chat: Chat, text: str, said: str) -> dict:
        """A turn of a live voice call with ChatGPT (tutor_realtime.py): the student's sentence `text` (as OpenAI heard
        it) and what the voice model already said aloud in answer (`said`, Arabic). The tutor writes the rest of the
        turn for it, as for a typed one: the Hebrew letters, the translation, a correction, the summary at the end.
        Same result as `turn`."""
        if chat.done:
            raise ValueError("the conversation has ended")
        last = chat.turns + 1 >= turns_of(chat)
        note = ("This turn was spoken in a live voice call, and your message has already been said aloud: "
                f"«{said}». Fill every field for exactly that message: its words in order (mend only the spelling "
                "of this machine transcript), and its translation. The voice partner has already judged the "
                "student's sentence, and its judgement stands: if its message gave a right sentence (\"بنقول ...\"), "
                "fill fix_* with exactly that sentence; if it did not correct them, leave fix_* empty.")
        if not text:
            text = UNHEARD
            note += (" The machine did not write down the student's words this time: leave heard_tr and fix_* empty.")
        if last:
            note += " This is the student's last sentence: write the summary."
        return self._finish(chat, text, self._answer(chat, last_turn(self.model, chat.messages + [
            {"role": "user", "content": text}], note)), last)

    def hebrew_of(self, chat: Chat, said: str) -> str:
        """A student's sentence of a voice call (Arabic, as the voice partner heard it) in Hebrew letters, at once,
        for the screen: shown before the partner's answer is; the turn's own writing follows with annotate."""
        system = ("You write spoken Palestinian Arabic in Hebrew letters for a learner's screen. " + HEBREW_LETTERS +
                  "\n\nFill heard_tr only, with the sentence you are given exactly as it is, word for word, mistakes "
                  "and all; leave every other field empty.")
        data, usage = self._ask(system, [{"role": "user", "content": f"«{said}»"}])
        chat.input_tokens += usage[0]
        chat.output_tokens += usage[1]
        return tidy_tr(hebrew_marks(str(data.get("heard_tr") or "").strip()))

    def annotate_opening(self, chat: Chat, said: str) -> dict:
        """The opening line of a ChatGPT call, which the voice partner wrote and said itself (`said`, Arabic): the
        tutor writes it for the screen (Hebrew letters, words, translation). {"opening": message, "model"}."""
        note = ("This conversation is a live voice call, and the partner has already opened it aloud: "
                f"«{said}». Fill every field for exactly that message: its words in order (mend only the spelling "
                "of this machine transcript), and its translation.")
        first = self.message(self._answer(chat, last_turn(self.model, [{"role": "user", "content": OPEN}], note)),
                             scenario_of(chat))
        chat.log.append({"from": "tutor", **first})
        return {"opening": first, "model": chat.model}

    def _finish(self, chat: Chat, text: str, data: dict, last: bool) -> dict:
        """The turn out of the model's answer `data` to the student's `text`: kept in the log, and as the page gets it."""
        turns = turns_of(chat)
        chat.turns += 1
        chat.done = last
        fix = {"ar": data["fix_ar"].strip(), "tr": tidy_tr(hebrew_marks(data["fix_tr"].strip())),
               "note": tidy_tr(data["fix_note"].strip())}
        if not fix["ar"] or not fix["note"] or NO_FIX.search(fix["note"]) or \
                [norm(w) for w in fix["ar"].split()] == [norm(w) for w in text.split()]:
            fix = None   # no correction, or one that changes nothing: the model is not to correct a correct sentence
        if fix and chat.sc and chat.sc.get("id") == "morning":
            data = without_said_fix(data)   # the app says the right sentence itself, before the message
        reply = self.message(data, scenario_of(chat))
        summary = tidy_tr(data["summary"].strip()) if last else ""
        heard = tidy_tr(hebrew_marks(data["heard_tr"].strip())) or text
        chat.log.append({"from": "student", "text": text, "tr": heard, **({"fix": fix} if fix else {})})
        chat.log.append({"from": "tutor", **reply, **({"summary": summary} if summary else {})})
        out = {"heard": heard, "reply": reply, "fix": fix, "summary": summary or None, "turn": chat.turns,
               "turns": turns, "done": chat.done, "model": chat.model}   # the model that wrote it (the managers' engine line)
        if chat.done:
            out["usage"] = usage_of(chat)
        return out

    def _answer(self, chat: Chat, messages: list[dict]) -> dict:
        """Asks the model and keeps the exchange in the conversation's history (only once it has answered)."""
        data, usage = self._ask(chat.system, messages)
        chat.model = self.model   # the panel may have changed it since the conversation began
        chat.messages = messages + [{"role": "assistant", "content": json.dumps(data, ensure_ascii=False)}]
        chat.seen = time.monotonic()
        chat.input_tokens += usage[0]
        chat.output_tokens += usage[1]
        return data

    def _ask(self, system: str, messages: list[dict]) -> tuple[dict, tuple[int, int]]:
        if is_gemini(self.model):
            return self._ask_gemini(system, messages)
        if self.client is None:
            log.error("tutor: the model is %s and there is no Anthropic key", self.model)
            raise TutorUnavailable("המורה לא זמין כרגע (חסר מפתח Anthropic למודל שנבחר).")
        import anthropic
        try:
            res = self.client.messages.create(
                model=self.model, system=system, messages=messages, cache_control={"type": "ephemeral"},
                **request_options(self.model),
            )
        except anthropic.RateLimitError as e:
            log.warning("tutor rate limited: %s", e)
            raise TutorUnavailable("המורה עמוס כרגע. נסו שוב בעוד דקה.") from e
        except anthropic.AuthenticationError as e:
            log.error("tutor: the API key was refused: %s", e)
            raise TutorUnavailable("המורה לא זמין כרגע (מפתח ה-API לא תקין).") from e
        except anthropic.APIStatusError as e:
            log.warning("tutor: the API answered %s: %s", e.status_code, e.message)
            raise TutorUnavailable("המורה לא זמין כרגע. נסו שוב.") from e
        except anthropic.APIConnectionError as e:
            log.warning("tutor: no connection: %s", e)
            raise TutorUnavailable("אין חיבור למורה כרגע. נסו שוב.") from e
        if res.stop_reason == "refusal":
            log.warning("tutor: the model declined (%s)", res.stop_details)
            raise TutorUnavailable("המורה לא יכול לענות על זה. נסו לומר משהו אחר.")
        if res.stop_reason == "max_tokens":
            raise TutorUnavailable("התשובה נקטעה. נסו שוב.")
        text = next((b.text for b in res.content if b.type == "text"), "")
        try:
            data = json.loads(text)
        except ValueError as e:
            log.warning("tutor: an answer that is not JSON: %r", text[:300])
            raise TutorUnavailable("המורה לא הצליח לענות. נסו שוב.") from e
        return data, (res.usage.input_tokens + (res.usage.cache_read_input_tokens or 0)
                      + (res.usage.cache_creation_input_tokens or 0), res.usage.output_tokens)

    def _ask_gemini(self, system: str, messages: list[dict]) -> tuple[dict, tuple[int, int]]:
        if not self.gemini_key:
            log.error("tutor: the model is %s and there is no Gemini key", self.model)
            raise TutorUnavailable("המורה לא זמין כרגע (חסר מפתח Gemini למודל שנבחר).")
        req = urllib.request.Request(
            f"{GEMINI_URL}/{self.model}:generateContent", data=json.dumps(gemini_body(system, messages)).encode(),
            headers={"x-goog-api-key": self.gemini_key, "Content-Type": "application/json", "User-Agent": "ihki/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                res = json.loads(r.read())
        except urllib.error.HTTPError as e:
            detail = e.read()[:300].decode("utf-8", "replace")
            if e.code == 429:
                log.warning("tutor: Gemini rate limited: %s", detail)
                raise TutorUnavailable("המורה עמוס כרגע. נסו שוב בעוד דקה.") from e
            if e.code in (401, 403) or "API_KEY_INVALID" in detail:
                log.error("tutor: the Gemini key was refused: %s", detail)
                raise TutorUnavailable("המורה לא זמין כרגע (מפתח ה-API לא תקין).") from e
            log.warning("tutor: Gemini answered %s: %s", e.code, detail)
            raise TutorUnavailable("המורה לא זמין כרגע. נסו שוב.") from e
        except (OSError, ValueError) as e:   # no connection, a timeout, or an answer that is not JSON
            log.warning("tutor: no answer from Gemini: %s", e)
            raise TutorUnavailable("אין חיבור למורה כרגע. נסו שוב.") from e
        candidate = (res.get("candidates") or [{}])[0]
        reason = candidate.get("finishReason") or (res.get("promptFeedback") or {}).get("blockReason") or ""
        if reason == "MAX_TOKENS":
            raise TutorUnavailable("התשובה נקטעה. נסו שוב.")
        if reason != "STOP":
            log.warning("tutor: Gemini declined (%s)", reason)
            raise TutorUnavailable("המורה לא יכול לענות על זה. נסו לומר משהו אחר.")
        text = "".join(p.get("text", "") for p in (candidate.get("content") or {}).get("parts", []) if not p.get("thought"))
        try:
            data = json.loads(text)
            if not isinstance(data, dict) or set(REPLY_SCHEMA["required"]) - set(data):
                raise ValueError("fields missing")
        except ValueError as e:
            log.warning("tutor: a Gemini answer that is not the reply's JSON: %r", text[:300])
            raise TutorUnavailable("המורה לא הצליח לענות. נסו שוב.") from e
        usage = res.get("usageMetadata") or {}
        return data, (usage.get("promptTokenCount", 0),
                      usage.get("candidatesTokenCount", 0) + usage.get("thoughtsTokenCount", 0))

    def _sweep(self) -> None:
        """Drops conversations nobody continued for TTL, and the oldest past MAX_LIVE. Called with the lock held."""
        now = time.monotonic()
        for k in [k for k, c in self._chats.items() if now - c.seen > TTL]:
            del self._chats[k]
        while len(self._chats) >= MAX_LIVE:
            del self._chats[min(self._chats, key=lambda k: self._chats[k].seen)]
        if len(self._started) > 10 * MAX_LIVE:
            self._started.clear()


def tutor_client(key: str):
    import anthropic
    return anthropic.Anthropic(api_key=key, timeout=30.0, max_retries=2)


def load_tutor(key: str | None = None, model: str | None = None, gemini_key: str | None = None) -> Tutor | None:
    """`key`, `model`, `gemini_key`: the ones the panel set (see keystore.py); None reads the environment's."""
    if key is None:
        key = os.environ.get("ANTHROPIC_API_KEY", "") or os.environ.get("CLAUDE_API_KEY", "")
    if gemini_key is None:
        gemini_key = os.environ.get("GEMINI_API_KEY", "") or os.environ.get("GOOGLE_API_KEY", "")
    key, gemini_key = key.strip(), gemini_key.strip()
    if not key and not gemini_key:
        log.info("no ANTHROPIC_API_KEY and no GEMINI_API_KEY: the tutor game (יאללה נדבר) is off")
        return None
    client = None
    if key:
        try:
            client = tutor_client(key)
        except ImportError:
            log.warning("ANTHROPIC_API_KEY is set but the anthropic package is not installed: the Claude models are off")
            if not gemini_key:
                return None
    model = (os.environ.get("TUTOR_MODEL", "") if model is None else model).strip() or default_model(key if client else "")
    if is_gemini(model) != bool(gemini_key) and (is_gemini(model) or client is None):
        log.warning("the tutor's model is %s and its provider's key is not set: conversations will fail", model)
    log.info("the tutor game (יאללה נדבר) runs on %s", model)
    return Tutor(client, model, gemini_key)


def tutor_open() -> bool:
    """Whether every student gets the game, and not only the teachers."""
    return os.environ.get("TUTOR_OPEN", "").strip().lower() in ("1", "true", "yes", "on")


on_serve(_rebuild_course_tables)   # after `vocabulary`, whose cache it clears
