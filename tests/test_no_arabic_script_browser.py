"""The practice result shows the student Arabic only in Hebrew letters: the answer, the cheer, the pronunciation tips
and the letter names carry no Arabic script (feedback: Arabic words in stage ג)."""
from test_learner_home_browser import site  # noqa: F401

SCRIPT = """
await sleep(1500);
for(const c of CATS.filter(c=>!c.story&&!c.learn&&!c.match&&!c.write&&!c.text)){ pickCat(c.id); await sleep(400); if(cur&&!cur.read&&document.getElementById("wordReveals").firstElementChild) break; }
out.sentence=!!cur&&!cur.read;
const word=cur.tr.trim().split(/\\s+/)[0];
try{ render({score:96,unrelated:false,variant:{tr:cur.tr},heard_tr:cur.tr,
  words:[{tr:word,heard_tr:word,score:96,letters:[{why:"נ (ن) נשמעה כמו מ (م)",tip:"ح נוצרת בלוע"}]}],
  tips:[{title:"נ (ن) נשמעה כמו מ (م)",word:"وينك؟",word_tr:"וֵינַכּ",text:"עצירה סותמית (ء / ق): ح נוצרת בלוע"}],
  issues:[{sound:"ע (ع)",word_tr:"וֵינַכּ",score:40,heard:"ء"}]}); }catch(e){ out.err=String(e); }
await sleep(300);
const shown=[...["result","wordReveals","cheer","tips"]].map(id=>document.getElementById(id).innerText).join(" ");
out.arabic=(shown.match(/[\\u0600-\\u06FF]+/g)||[]);
out.tips=document.getElementById("tips").innerText;
"""


def test_the_practice_result_has_no_arabic_script(site):
    r = site("dana@x.com", SCRIPT)
    assert r["sentence"] and not r.get("err"), r
    assert r["arabic"] == [], r
    assert "נ נשמעה כמו מ במילה וֵינַכּ" in r["tips"] and "ח נוצרת בלוע" in r["tips"], r


GAMES = """
await sleep(1500);
out.learn=!!document.getElementById("learnAr"); out.past=!!document.getElementById("bubblePastAr");
out.initials=[tcInitial({who:"ראמי",ar:"رامي"}),tcInitial({who:"אבו סמיר",ar:"ابو سمير"})];
"""


def test_the_word_card_the_verb_hint_and_the_avatars_have_no_arabic_script(site):
    r = site("dana@x.com", GAMES)
    assert r["learn"] is False and r["past"] is False and r["initials"] == ["ר", "ס"], r
