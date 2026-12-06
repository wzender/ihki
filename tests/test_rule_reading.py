"""Words the course's dictionary lacks are read by rule (app/texts.py). "Him" after a hyphen, -וֹ, is ه, as the
dictionary writes it (גַ'אוַבְּת-וֹ, جاوبته), not the vowel's و: a teacher's report of lesson 26's object pronouns."""
import pytest

from app.texts import read_line


@pytest.mark.parametrize("tr, ar", [
    ("תְשוּפוּ-וֹ", "تشوفوه"), ("סַאעַדְנַא-וֹ", "ساعدناه"), ("לַאקַת-וֹ", "لاقته"), ("נְסַאעֵד-וֹ", "نساعده"),
    ("תִפְהַם-וֹ", "تفهمه"), ("תְלַאקִי-וֹ", "تلاقيه"), ("בִּתְחֻטّ-וֹ", "بتحطّه"), ("בִּיעַאלְג'-וֹ", "بيعالجه"),
    ("חֻטّ-וֹ", "حطّه"), ("שַאיְפִין-וֹ", "شايفينه"), ("גַ'אוַבְּת-וֹ", "جاوبته"), ("חֻטّ-וֹ?", "حطّه؟"),
])
def test_him_after_a_hyphen_is_written_with_ha(tr, ar):
    (word,), _ = read_line(tr)
    assert word[0] == ar


def test_after_a_vowel_the_ha_is_not_heard_and_after_a_consonant_it_is_o():
    (long,), _ = read_line("סַאעַדְנַא-וֹ")
    (short,), _ = read_line("חֻטّ-וֹ")
    assert long[2][0].endswith("n aː") and short[2][0].endswith("tˤ tˤ o")


def test_a_vav_with_holam_inside_or_without_a_hyphen_is_still_the_vowel():
    (word,), _ = read_line("יוֹם")
    assert word[0] == "يوم"
