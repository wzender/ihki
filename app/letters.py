"""אותיות הגרון: a game for the sounds a Hebrew speaker says as another (ح as ה, ع as א, the heavy letters as their light
neighbours). Each letter has three steps:
  - see:    a side view of the head (drawn in the page) moving from the sound the student knows to the letter's
  - hear:   minimal pairs: a word is played, and the student picks which of the pair it was
  - say:    the student says the letter in a syllable and in words; the scorer grades the letter's sound alone, and the
            sound it heard in its place is shown on the head beside the right one, with what to change

The words are the lab's (lab.py: its syllables, minimal pairs and positions), so the scorer and the TTS already know
them; the student sees them in Hebrew letters only (translit.to_hebrew), never in Arabic script.
"""
from __future__ import annotations

from . import lab
from .tips import TIPS
from .translit import to_hebrew

PASS = 75   # the letter's own sound scoring this or more in a word: said right (scorer.LETTER_GOOD)
SAYS_TO_PASS = 3   # the letter is gold after this many words said right

# key: the sound (IPA); name: as the course writes the letter; title: what it is called; like: words with it;
# instead: the sounds a Hebrew speaker says in its place (each one is a pose on the head, drawn in the page);
# how: what to do, a line each; hear: sets of items that differ in this sound only; say: the items to say, easy first
LETTERS = [
    {"key": "ħ", "name": "ח", "title": "ח גרונית", "like": ["pos-ħ-1", "pos-ħ-3", "pair-ħaal"], "instead": ["h", "x"],
     "how": ["שורש הלשון נסוג אחורה, אל הדופן האחורית של הגרון.",
             "הגרון נעשה צר, אבל לא נסגר: האוויר עובר בחיכוך יבש, בלי קול.",
             "החך הרך למעלה והלשון לא נוגעת בו: זו לא ח' של „חלב” בעברית."],
     "hear": [["pair-ħaal", "pair-haal", "pair-xaal"], ["syl-ħ", "syl-h", "syl-x"]],
     "say": ["syl-ħ", "pair-ħaal", "pos-ħ-1", "pos-ħ-2", "pos-ħ-3"]},
    {"key": "ʕ", "name": "ע", "title": "ע גרונית", "like": ["pos-ʕ-1", "pos-ʕ-2", "pair-ʕalam"], "instead": ["ʔ"],
     "how": ["אותה תנוחה כמו ח גרונית: שורש הלשון נסוג אחורה והגרון צר.",
             "אבל עם קול: מיתרי הקול רוטטים, כמו בתנועה.",
             "הגרון לא נסגר לגמרי: אם יש „קפיצה” לפני התנועה, יצאה א."],
     "hear": [["pair-ʕalam", "pair-ʔalam"], ["syl-ʕ", "syl-ʔ"]],
     "say": ["syl-ʕ", "pair-ʕalam", "pos-ʕ-1", "pos-ʕ-2", "pos-ʕ-3"]},
    {"key": "x", "name": "ח'", "title": "ח' (כמו ח בעברית)", "like": ["pos-x-1", "pos-x-2", "pos-x-3"], "instead": ["ħ", "k"],
     "how": ["גב הלשון עולה אל החך הרך, כמעט נוגע בו.",
             "האוויר עובר ברווח הצר בחיכוך, כמו ח' של „חלב” בעברית.",
             "הגרון נשאר פתוח: את החיכוך עושה הלשון, לא הגרון."],
     "hear": [["pair-xaal", "pair-ħaal"], ["pair-xaali", "pair-ɣaali"], ["syl-x", "syl-ħ"]],
     "say": ["syl-x", "pair-xaal", "pos-x-1", "pos-x-2", "pos-x-3"]},
    {"key": "ɣ", "name": "ע'", "title": "ע' (ר גרונית)", "like": ["pos-ɣ-1", "pos-ɣ-2", "pair-ɣaali"], "instead": ["x", "r"],
     "how": ["אותה תנוחה כמו ח': גב הלשון עולה אל החך הרך.",
             "אבל עם קול: מיתרי הקול רוטטים, והצליל קרוב לר' של העברית.",
             "בלי לגלגל את קצה הלשון: הוא נשאר למטה."],
     "hear": [["pair-ɣaali", "pair-xaali"], ["syl-ɣ", "syl-x"], ["syl-ɣ", "syl-r"]],
     "say": ["syl-ɣ", "pair-ɣaali", "pos-ɣ-1", "pos-ɣ-2"]},
    {"key": "sˤ", "name": "צ", "title": "צ (ס כבדה)", "like": ["pair-sˤeef", "pos-sˤ-2", "pos-sˤ-3"], "instead": ["s"],
     "how": ["קצה הלשון במקום של ס, מאחורי השיניים.",
             "גב הלשון יורד ושורשה נסוג אחורה: הפה „מתמלא” והצליל כבד.",
             "התנועות סביבה נשמעות כהות יותר: צַא ולא סַא."],
     "hear": [["pair-sˤeef", "pair-seef"], ["syl-sˤ", "syl-s"]],
     "say": ["syl-sˤ", "pair-sˤeef", "pos-sˤ-2", "pos-sˤ-3"]},
    {"key": "tˤ", "name": "ט", "title": "ט (ת כבדה)", "like": ["pos-tˤ-1", "pos-tˤ-2", "pair-tˤiin"], "instead": ["t"],
     "how": ["קצה הלשון נוגע מאחורי השיניים, כמו ב־ת.",
             "גב הלשון יורד ושורשה נסוג אחורה: הצליל כבד ועמוק.",
             "התנועות סביבה כהות: טִין נשמעת אחרת מ־תִין."],
     "hear": [["pair-tˤiin", "pair-tiin"], ["syl-tˤ", "syl-t"]],
     "say": ["syl-tˤ", "pair-tˤiin", "pos-tˤ-1", "pos-tˤ-2"]},
    {"key": "dˤ", "name": "דֿ", "title": "דֿ (ד כבדה)", "like": ["pos-dˤ-2", "pos-dˤ-3", "pair-dˤaar"], "instead": ["d"],
     "how": ["קצה הלשון נוגע מאחורי השיניים, כמו ב־ד, עם קול.",
             "גב הלשון יורד ושורשה נסוג אחורה: הצליל כבד ועמוק.",
             "התנועות סביבה כהות: דַֿאר נשמעת אחרת מ־דַאר."],
     "hear": [["pair-dˤaar", "pair-daar"], ["syl-dˤ", "syl-d"]],
     "say": ["syl-dˤ", "pair-dˤaar", "pos-dˤ-2", "pos-dˤ-3"]},
]
BY_KEY = {letter["key"]: letter for letter in LETTERS}

# what the head shows for a sound heard in the letter's place, and what to change (a line, Hebrew only)
CHANGE = {
    ("ħ", "h"): "יצאה ה: הגרון נשאר פתוח. משכו את שורש הלשון אחורה וכווצו את הגרון.",
    ("ħ", "x"): "יצאה ח' (כמו „חלב”): הלשון עלתה אל החך. השאירו אותה למטה, ואת החיכוך עשו בגרון.",
    ("ħ", "ʕ"): "יצאה ע: היה קול. אותה תנוחה, רק בלי קול, בלחישה.",
    ("ʕ", "ʔ"): "יצאה א: הגרון נסגר לרגע. אל תסגרו אותו: כווצו אותו והשמיעו קול.",
    ("ʕ", "ħ"): "יצאה ח גרונית: בלי קול. אותה תנוחה, עם קול.",
    ("ʕ", "_"): "הע נבלעה. כווצו את הגרון בבירור לפני התנועה.",
    ("x", "ħ"): "יצאה ח גרונית: הלשון נשארה למטה והגרון נסגר. הרימו את גב הלשון אל החך הרך.",
    ("x", "k"): "יצאה כ: הלשון נגעה בחך וסגרה. השאירו רווח צר, בלי לגעת.",
    ("x", "h"): "יצאה ה: אין חיכוך. הרימו את גב הלשון אל החך הרך.",
    ("ɣ", "x"): "יצאה ח': בלי קול. אותה תנוחה, עם קול.",
    ("ɣ", "r"): "יצאה ר מתגלגלת: קצה הלשון רטט. השאירו אותו למטה ועבדו עם גב הלשון.",
    ("ɣ", "ʁ"): "קרוב מאוד. השאירו את גב הלשון קרוב לחך, בלי שהענבל ירעד.",
    ("sˤ", "s"): "יצאה ס: הלשון נשארה גבוהה וקדמית. הורידו את גב הלשון ומשכו את שורשה אחורה.",
    ("tˤ", "t"): "יצאה ת: הלשון נשארה גבוהה וקדמית. הורידו את גב הלשון ומשכו את שורשה אחורה.",
    ("dˤ", "d"): "יצאה ד: הלשון נשארה גבוהה וקדמית. הורידו את גב הלשון ומשכו את שורשה אחורה.",
}

ITEM_IDS = {i for letter in LETTERS for i in (*letter["like"], *letter["say"], *(x for s in letter["hear"] for x in s))}


def tr_of(item: dict) -> str:
    return " ".join(to_hebrew(item["variants"][0][1], item["variants"][0][0]))


def public_item(item_id: str) -> dict:
    item = lab.BY_ID[item_id]
    return {"id": item_id, "tr": tr_of(item), "he": item["he"], "focus": item["focus"]}


def public() -> dict:
    """The game for the page: the letters with their items in Hebrew letters (never the Arabic script)."""
    return {"pass": PASS, "says_to_pass": SAYS_TO_PASS,
            "items": {i: public_item(i) for i in sorted(ITEM_IDS)},
            "letters": [{"key": l["key"], "name": l["name"], "title": l["title"], "like": l["like"], "instead": l["instead"],
                         "how": l["how"], "hear": l["hear"], "say": l["say"]} for l in LETTERS],
            "change": {f"{a}>{b}": text for (a, b), text in CHANGE.items()}}


def focus_of(result: dict, focus: str) -> dict:
    """The letter's own sound in a scored recording: its score, and what was heard in its place ("_": nothing; the
    letter itself when it was said right). The weakest, when the word has it twice (בַּטַאטַא)."""
    found = [p for w in result.get("words") or [] for p in w.get("phonemes") or []
             if focus in (p.get("ipa"), p.get("sound"))]
    if not found:
        return {"expected": focus, "heard": None, "score": None, "ok": False}
    p = min(found, key=lambda x: x.get("score") or 0)
    score = round(p.get("score") or 0)
    heard = focus if score >= PASS else (p.get("heard") or p.get("realised") or None)
    if heard and heard != focus and heard != "_":
        heard = heard.rstrip("ː")
    text = CHANGE.get((focus, heard)) or TIPS.get((focus, heard)) or ""
    return {"expected": focus, "heard": heard, "score": score, "ok": score >= PASS, "change": text}
