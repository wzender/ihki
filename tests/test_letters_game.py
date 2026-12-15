"""אותיות הגרון (app/letters.py): its letters and words, what the scorer heard in the letter's place, and the API:
the managers have it first, the students not until it is switched on for them."""
import re

from fastapi.testclient import TestClient

from app import lab, letters
from tests.test_access_tiers import MANAGER, STUDENT, TierAuth
from tests.test_lab import tone_wav
from tests.test_scoring import emissions, scorer_for

ARABIC = re.compile(r"[؀-ۿ]")


def test_every_word_is_a_lab_item_with_the_letter_and_no_arabic_script_is_sent():
    for l in letters.LETTERS:
        assert l["instead"] and len(l["how"]) == 3 and l["hear"] and l["say"]
        for item in l["say"]:
            assert lab.BY_ID[item]["focus"] == l["key"], item   # every word to say tests this letter
        for pair in l["hear"]:
            assert any(lab.BY_ID[i]["focus"] == l["key"] for i in pair) and len({lab.BY_ID[i]["focus"] for i in pair}) == len(pair)
    public = letters.public()
    assert not ARABIC.search(str(public)), "the student reads Hebrew letters only"
    assert public["items"]["pair-ħaal"]["tr"] == "חַאל" and public["items"]["pair-xaal"]["tr"] == "חַ'אל"


def word(*phonemes):
    return {"words": [{"phonemes": list(phonemes)}]}


def test_the_letters_own_sound_and_what_was_heard_in_its_place():
    said = letters.focus_of(word({"ipa": "ħ", "score": 91}), "ħ")
    assert said == {"expected": "ħ", "heard": "ħ", "score": 91, "ok": True, "change": ""}
    as_he = letters.focus_of(word({"ipa": "ħ", "score": 30, "flagged": True, "heard": "h"}), "ħ")
    assert as_he["heard"] == "h" and not as_he["ok"] and "הגרון נשאר פתוח" in as_he["change"]
    weakest = letters.focus_of(word({"ipa": "tˤ", "score": 90}, {"ipa": "a", "score": 99}, {"ipa": "tˤ", "score": 40, "realised": "t"}), "tˤ")
    assert weakest["score"] == 40 and weakest["heard"] == "t"
    missing = letters.focus_of(word({"ipa": "a", "score": 90}), "ħ")
    assert missing["ok"] is False and missing["heard"] is None


def test_the_managers_have_it_and_the_students_do_not_yet():
    with TestClient(create := __import__("app.main", fromlist=["create_app"]).create_app(
            scorer_for(emissions(["ħ", "aː"])), auth=TierAuth())) as c:
        mine = c.get("/api/letters", headers=MANAGER)
        theirs = c.get("/api/letters", headers=STUDENT)
        scored = c.post("/api/letters/score", data={"item": "syl-ħ", "letter": "ħ"},
                        files={"audio": ("a.wav", tone_wav(), "audio/wav")}, headers=MANAGER)
        unknown = c.post("/api/letters/score", data={"item": "vow-kalb", "letter": "ħ"},
                         files={"audio": ("a.wav", tone_wav(), "audio/wav")}, headers=MANAGER)
        no_voice = c.get("/api/letters/audio/syl-ħ", headers=MANAGER)
    assert mine.status_code == 200 and len(mine.json()["letters"]) == 7
    assert theirs.status_code == 403
    body = scored.json()
    assert scored.status_code == 200 and body["focus"]["expected"] == "ħ" and body["tr"] == "חַא", body
    assert unknown.status_code == 404   # a lab word outside the game
    assert no_voice.status_code == 503   # no TTS on this server: the page says there is no voice
