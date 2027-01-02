"""Phrase bank.

Each phrase: Hebrew prompt, Hebrew transliteration hint, category, and accepted variants.
A variant is (arabic, ipa). IPA phonemes are space-separated and words are separated by " | ".
The Arabic text and the IPA must have the same number of words (checked in tests).

Conventions (Palestinian urban speech as the main form):
  ق -> ʔ (urban); a variant with q or k is listed where the rural form is common.
  ث -> t, ذ -> d (normal in the dialect).
  ج -> dʒ.
  Emphatics are written with ˤ (sˤ tˤ dˤ ðˤ), long vowels with ː.
  Geminates are written doubled; the tokenizer collapses them for CTC.
"""
import re

from .arabic_diacritics import point_arabic
from .grammar import day2_phrases
from . import course
from .workbook import GAMES as WORKBOOK_GAMES, game_phrases

PHRASES = [
    # ---- היכרות ----
    dict(cat="meet", he="שלום", tr="מַרְחַבַּא", variants=[
        ("مرحبا", "m a r ħ a b a"),
        ("اهلا", "ʔ a h l a"),
        ("اهلين", "ʔ a h l eː n"),
    ]),
    dict(cat="meet", he="מה שלומך? (לגבר)", tr="כִּיפַכּ", variants=[
        ("كيفك", "k iː f a k"),
        ("كيف حالك", "k iː f | ħ aː l a k"),
    ]),
    dict(cat="meet", he="אני בסדר, ברוך השם", tr="מְנִיח, אִלְחַמְדִלַّה", variants=[
        ("منيح الحمد للّه", "m n iː ħ | i l ħ a m d | i l l a"),
        ("منيح والحمد للّه", "m n iː ħ | w i l ħ a m d | i l l a"),
        ("تمام الحمد للّه", "t a m aː m | i l ħ a m d | i l l a"),
    ]),
    dict(cat="meet", he="איך קוראים לך? (לגבר)", tr="שוּ אִסְמַכּ", variants=[
        ("شو اسمك", "ʃ u | ʔ i s m a k"),
        ("شو اسمك", "ʃ u | s m a k"),
        ("ايش اسمك", "ʔ eː ʃ | ʔ i s m a k"),
    ]),
    dict(cat="meet", he="אני מירושלים", tr="אַנַא מִן אִלְקֻדְס", variants=[
        ("انا من القدس", "ʔ a n a | m i n | i l ʔ u d s"),
        ("انا من القدس", "ʔ a n a | m i n | i l q u d s"),
    ]),
    dict(cat="meet", he="בוקר טוב", tr="צַבַּאח אִלְח'ֵיר", variants=[
        ("صباح الخير", "sˤ a b aː ħ | i l x eː r"),
    ]),
    dict(cat="meet", he="לילה טוב (לגבר)", tr="תִצְבַּח עַלַא ח'ֵיר", variants=[
        ("تصبح على خير", "t i sˤ b a ħ | ʕ a l a | x eː r"),
    ]),
    dict(cat="meet", he="תודה רבה", tr="שֻכְּרַן כְּתִיר", variants=[
        ("شكرا كتير", "ʃ u k r a n | k t iː r"),
        ("مشكور كتير", "m a ʃ k uː r | k t iː r"),
    ]),
    dict(cat="meet", he="להתראות", tr="מַע אִ(ל)סַّלַאמֶה", variants=[
        ("مع السّلامة", "m a ʕ | i s s a l aː m e"),
        ("يلّا باي", "j a l l a | b aː j"),
    ]),
    dict(cat="meet", he="סליחה, תסלח לי", tr="סַאמְחְנִי", variants=[
        ("سامحني", "s aː m ħ i n i"),
        ("اسف", "ʔ aː s i f"),
    ]),
    # ---- שיחה ----
    dict(cat="talk", he="מה אתה עושה? (עכשיו)", tr="שוּ בְּתִעְמַל", variants=[
        ("شو بتعمل", "ʃ u | b t i ʕ m a l"),
        ("شو بتسوّي", "ʃ u | b t s a w w i"),
    ]),
    dict(cat="talk", he="אני עובד בבית חולים", tr="בַּשְתְע'ִל בִּלְמֻסְתַשְפַא", variants=[
        ("بشتغل بالمستشفى", "b a ʃ t ɣ i l | b i l m u s t a ʃ f a"),
        ("بشتغل في المستشفى", "b a ʃ t ɣ i l | f i | l m u s t a ʃ f a"),
    ]),
    dict(cat="talk", he="אני לא מבין (גבר)", tr="מִש פַאהֵם", variants=[
        ("مش فاهم", "m i ʃ | f aː h i m"),
        ("ما فهمت", "m aː | f h i m t"),
    ]),
    dict(cat="talk", he="אתה יכול לדבר לאט?", tr="מֻמְכִּן תִחְכִּי שְוַיّ שְוַיّ", variants=[
        ("ممكن تحكي شويّ شويّ", "m u m k i n | t i ħ k i | ʃ w a j j | ʃ w a j j"),
        ("ممكن تحكي شويّ", "m u m k i n | t i ħ k i | ʃ w a j j"),
    ]),
    dict(cat="talk", he="אין בעיה", tr="מִש מֻשְכִּלֶה", variants=[
        ("مش مشكلة", "m i ʃ | m u ʃ k i l e"),
        ("ما في مشكلة", "m aː | f i | m u ʃ k i l e"),
    ]),
    dict(cat="talk", he="נתראה מחר", tr="בְּנְשוּף בַּעְדֿ בֻּכְּרַה", variants=[
        ("بنشوف بعض بكرة", "b n ʃ uː f | b a ʕ dˤ | b u k r a"),
        ("منشوف بعض بكرة", "m n ʃ uː f | b a ʕ dˤ | b u k r a"),
        ("بنشوفك بكرة", "b n ʃ uː f a k | b u k r a"),
    ]),
    dict(cat="talk", he="היום חם מאוד", tr="אִלְיוֹם שוֹבּ כְּתִיר", variants=[
        ("اليوم شوب كتير", "i l j oː m | ʃ oː b | k t iː r"),
        ("اليوم حرّ كتير", "i l j oː m | ħ a r r | k t iː r"),
        ("الجوّ حرّ كتير", "i l dʒ a w w | ħ a r r | k t iː r"),
    ]),
    # ---- בעיר ----
    dict(cat="city", he="איפה התחנה?", tr="וֵין אִלְמַחַטַّה", variants=[
        ("وين المحطّة", "w eː n | i l m a ħ a tˤ tˤ a"),
    ]),
    dict(cat="city", he="איפה השירותים?", tr="וֵין אִלְחַמַّאם", variants=[
        ("وين الحمّام", "w eː n | i l ħ a m m aː m"),
    ]),
    dict(cat="city", he="מה השעה?", tr="קַדֵّיש אִ(ל)סַّאעַה", variants=[
        ("قدّيش السّاعة", "ʔ a d d eː ʃ | i s s aː ʕ a"),
        ("قدّيش السّاعة", "q a d d eː ʃ | i s s aː ʕ a"),
        ("كم السّاعة", "k a m | i s s aː ʕ a"),
    ]),
    # ---- אוכל וקניות ----
    dict(cat="food", he="אני רוצה כוס קפה", tr="בִּדִّי פִנְג'אן קַהְוֶה", variants=[
        ("بدّي فنجان قهوة", "b i d d i | f i n dʒ aː n | ʔ a h w e"),
        ("بدّي فنجان قهوة", "b i d d i | f i n dʒ aː n | q a h w e"),
        ("بدّي كاسة قهوة", "b i d d i | k aː s e t | ʔ a h w e"),
    ]),
    dict(cat="food", he="תן לי מים, בבקשה", tr="אַעְטִינִי מַיّ לַוּ סַמַחְת", variants=[
        ("اعطيني ميّ لو سمحت", "ʔ a ʕ tˤ iː n i | m a j j | l a w | s a m a ħ t"),
        ("عطيني ميّ لو سمحت", "ʕ tˤ iː n i | m a j j | l a w | s a m a ħ t"),
    ]),
    dict(cat="food", he="אני אוהב אוכל ערבי", tr="בַּחִבּّ אִלְאַכְּל אִלְעַרַבִּי", variants=[
        ("بحبّ الأكل العربي", "b a ħ i b b | i l ʔ a k l | i l ʕ a r a b i"),
    ]),
    dict(cat="food", he="כמה זה עולה?", tr="קַדֵّיש חַקّוֹ", variants=[
        ("قدّيش حقّه", "ʔ a d d eː ʃ | ħ a ʔ ʔ o"),
        ("قدّيش حقّه", "q a d d eː ʃ | ħ a q q o"),
        ("بقدّيش", "b i ʔ a d d eː ʃ"),
    ]),
    dict(cat="food", he="החשבון, בבקשה", tr="אִלְחְסַאבּ לַוּ סַמַחְת", variants=[
        ("الحساب لو سمحت", "i l ħ s aː b | l a w | s a m a ħ t"),
        ("الحساب لو سمحت", "i l ħ i s aː b | l a w | s a m a ħ t"),
    ]),
]
# ---- יום 2 ---- generated: every sentence pattern x pronoun x positive/negative (see grammar.py)
PHRASES += day2_phrases()
for _id, _p in enumerate(PHRASES):   # these phrases' ids are their places, as they have always been
    _p["id"] = _id
# ---- שיעורים ---- the course: lesson by lesson, as a document compiled by course.py (until course versions are
# stored, the code workbook's, see workbook.py). Each phrase carries its own id and key, fixed when its item was made.
# ---- משחקים ---- the games' phrases stay in code, in the range the course document reserves for them.
_FIXED = list(PHRASES)   # the phrases outside the course, ids 0 to len - 1
COURSE_FIRST_ID = len(_FIXED)   # the code workbook's first phrase id: version 1 is exported from here (course_store.py)
_COURSE_START = course.start(first_id=COURSE_FIRST_ID)
_GAMES = game_phrases()
_game_ids = range(*course.document()["reserved"][0])
assert len(_GAMES) == len(_game_ids), "the games' phrases no longer fit the range the course reserves for them"
for _id, _p in zip(_game_ids, _GAMES):
    _p["id"] = _id

# What the rest of the app imports. `serve` changes their contents in place, so that every module holding them sees
# the course being served.
PHRASES: list[dict] = []
PHRASE_BY_ID: dict[int, dict] = {}
LEVELS: list[dict] = []
LESSONS: list[dict] = []   # every planned lesson; one not written yet is `soon` and has no categories
CATEGORIES: list[dict] = []
GAMES = [*WORKBOOK_GAMES]


_SERVED: list = []   # what other modules compute from the course at import: rebuilt each time a course is served


def on_serve(rebuild) -> None:
    """Runs `rebuild()` each time a course is served from now on (a module that keeps tables built from the lessons
    or the phrases registers here, and rebuilds them in place)."""
    _SERVED.append(rebuild)


def bank_of(compiled: "course.Compiled") -> list[dict]:
    """Every phrase of the bank with this course's: the ones outside it, its own, the games'."""
    return sorted(_FIXED + compiled.phrases + _GAMES, key=lambda p: p["id"])


def serve(compiled: "course.Compiled") -> None:
    """Serves a compiled course: its lessons, topics and phrases, with the phrases outside it and the games' (whose
    ids its document reserves). The page asks for a lesson first, then one of its categories. The phrases that
    belong to no lesson (meet, talk, city, food, day2) have no tab; they stay in the bank, so their ids and the
    attempts recorded on them hold, and public_phrases leaves them out."""
    PHRASES[:] = bank_of(compiled)
    PHRASE_BY_ID.clear()
    PHRASE_BY_ID.update((p["id"], p) for p in PHRASES)
    LEVELS[:], LESSONS[:], CATEGORIES[:] = compiled.levels, compiled.lessons, compiled.categories
    for rebuild in _SERVED:
        rebuild()


def edition_of_lesson(lesson: str) -> str:
    """The edition of a lesson's level (פברואר 2026, דצמבר 2026…); "" for a lesson the course does not have."""
    level = next((l["level"] for l in LESSONS if l["id"] == lesson), None)
    return next((v.get("edition") or "" for v in LEVELS if v["id"] == level), "")


def through(lesson: str, lessons: list[str]) -> list[str]:
    """Of `lessons` (in the course's order), those up to `lesson` within its edition: what a learner there has learnt.
    A דצמבר 2026 class's lesson reaches back to that edition's start, never into פברואר 2026's lessons."""
    if lesson not in lessons:
        return []
    edition = edition_of_lesson(lesson)
    return [l for l in lessons[:lessons.index(lesson) + 1] if edition_of_lesson(l) == edition]


def phrase_by_id(phrase_id: int) -> dict | None:
    """A phrase of the bank by its id (not by its place: an id is fixed, a place is not), or None."""
    return PHRASE_BY_ID.get(phrase_id)


serve(_COURSE_START)


_TO_NOTE = re.compile(r"\((לגבר|לאישה|לאשה|לרבים)")
_TO_M = re.compile(r"(?:\u05b7|[אוי][\u05bc\u05b9]?)-כּ(?![\u05b0-\u05c7א-ת])")          # חַאלַ-כּ, אַבּוּ-כּ
_TO_F = re.compile(r"(?:[\u05b5\u05b4]-כּ(?![\u05b0-\u05c7א-ת])|-כִּי(?![א-ת]))")          # חַאלֵ-כּ, אַבּוּ-כִּי
_YOU_M = re.compile(r"(?<![א-ת\u05b0-\u05c7])אִנְתֵ(?![א-ת\u05b0-\u05c7])")
_YOU_F = re.compile(r"(?<![א-ת\u05b0-\u05c7])אִנְתִי(?![א-ת])")


def said_to(he: str, tr: str) -> str | None:
    """"m" or "f" when the Hebrew does not say whether "you" is a man or a woman and the Arabic does.

    Hebrew without niqqud writes שלומך, לך, אותך the same to both; the Arabic ending (-ַכּ to a man, -ֵכּ to a woman)
    tells them apart. None when the Hebrew already carries its note, when the Arabic speaks to both (a dialogue) or
    to neither."""
    if not tr or _TO_NOTE.search(he):
        return None
    m, f = bool(_TO_M.search(tr)), bool(_TO_F.search(tr))
    if m == f or (m and _YOU_F.search(tr)) or (f and _YOU_M.search(tr)):      # the pronoun alone is no reason: את is clear
        return None
    return None if m and re.search(r"(?<![א-ת])אתה(?![א-ת])", he) else "m" if m else "f"


def public_phrases(compiled: "course.Compiled | None" = None):
    """What the frontend needs: no IPA, first variant's Arabic as the model answer.

    Grammar-built phrases also carry grp / pron / neg / listed / seq (see grammar.py); the page lists a
    category's `listed` phrases, in `seq` order, and reaches the others with its negation and
    conjugation buttons. Workbook phrases carry seq and read (see workbook.py).
    """
    bank, categories = (bank_of(compiled), compiled.categories) if compiled else (PHRASES, CATEGORIES)
    shown = {c["id"] for c in categories + GAMES}
    return [
        {"id": p["id"], "cat": p["cat"], "he": p["he"], "tr": p["tr"], "ar": p["variants"][0][0],
         "ar_pointed": point_arabic(*p["variants"][0]),
         **{k: p[k] for k in ("grp", "pron", "neg", "listed", "seq", "read", "unlock", "binyan", "gizra", "speaker", "he_say") if k in p},
         **({"to": to} if (to := None if p.get("read") else said_to(p["he"], p["tr"])) else {})}
        for p in bank if p["cat"] in shown
    ]
