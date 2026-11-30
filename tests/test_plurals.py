"""The plurals of the lessons' nouns (app/plurals.json): only those a teacher approved reach the page."""
import json

from app.main import PLURALS_FILE, approved_plurals
from app.phrases import CATEGORIES, PHRASES


def test_only_approved_plurals_are_given_and_each_belongs_to_a_word_of_the_lessons():
    rows = json.loads(PLURALS_FILE.read_text(encoding="utf-8"))["plurals"]
    given = approved_plurals()
    assert given and set(given) == {tr for tr, p in rows.items() if p["status"] == "approved"}
    assert given["בַּאבּ"] == "אַבְּוַאבּ"
    assert all(p["status"] in ("approved", "draft") and p["tr"] and p["ar"] for p in rows.values())
    learn = {c["id"] for c in CATEGORIES if c.get("learn")}
    words = {p["tr"] for p in PHRASES if p["cat"] in learn}
    assert set(rows) <= words   # every singular is a word of a lesson's list, as the page names it
