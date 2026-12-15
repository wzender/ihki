"""אותיות הגרון in the page: a manager opens it from the games tab; the three steps draw the head (the letter and
the sound the student knows), the hearing quiz, and after a recording the sound that was heard beside the right one.
Nothing in it is in Arabic script."""
from test_learner_home_browser import site  # noqa: F401

SCRIPT = """
await sleep(1200);
document.querySelector('#nav [data-view="games"]')?.click(); await sleep(400);
out.tile=[...document.querySelectorAll("#vids button")].some(b=>b.textContent.includes("אותיות הגרון"));
await openLettersGame(); await until(()=>document.querySelectorAll("#ltBeads .lt-bead").length>0);
const arabic=()=>(document.getElementById("lettersDlg").innerText.match(/[\\u0600-\\u06FF]+/g)||[]);
out.beads=[...document.querySelectorAll("#ltBeads .lt-bead")].map(b=>b.textContent);
out.seeHeads=document.querySelectorAll("#ltBody svg.head").length;
out.how=document.querySelectorAll("#ltBody .lt-how li").length;
out.chips=[...document.querySelectorAll("#ltBody .lt-chip")].map(c=>c.textContent);
await sleep(2300);   // the head moves once by itself, from ה to ח
out.badge=[...document.querySelectorAll("#ltBody .lt-fig.want .hd-badge-t")].map(t=>t.textContent);
out.arabic1=arabic();
document.querySelectorAll("#ltSteps .lt-step")[1].click(); await sleep(300);
out.choices=[...document.querySelectorAll("#ltBody .lt-choice .lt-word")].map(w=>w.textContent);
const q=ltQuiz.q; document.querySelector(`#ltBody .lt-choice[data-id="${q.answer}"]`).click(); await sleep(200);
out.right=[ltQuiz.right,ltQuiz.n,!!document.querySelector("#ltBody .lt-fb")];
out.arabic2=arabic();
document.querySelectorAll("#ltSteps .lt-step")[2].click(); await sleep(300);
out.say=document.querySelector("#ltBody .lt-say").textContent; out.mic=!!document.querySelector("#ltBody .lt-mic");
ltSayDraw({score:52,focus:{expected:"ħ",heard:"h",score:40,ok:false,change:"יצאה ה: הגרון נשאר פתוח."},heard_tr:"הַא",unrelated:false},null);
await sleep(200);
out.compare=[...document.querySelectorAll("#ltBody .lt-result figcaption")].map(f=>f.textContent);
out.fb=document.querySelector("#ltBody .lt-result .lt-fb").textContent;
ltSayDraw({score:90,focus:{expected:"ħ",heard:"ħ",score:88,ok:true,change:""},heard_tr:"חַא",unrelated:false},null);
out.good=document.querySelector("#ltBody .lt-result .lt-fb").textContent;
out.arabic3=arabic();
out.noOverflow=document.getElementById("lettersDlg").scrollWidth<=document.getElementById("lettersDlg").clientWidth+1;
"""


def test_a_manager_plays_the_letters_game(site):
    r = site("boss@x.com", SCRIPT)
    assert r["beads"] == ["ח", "ע", "ח'", "ע'", "צ", "ט", "דֿ"], r
    assert r["seeHeads"] == 2 and r["how"] == 3 and r["chips"] == ["ה", "ח'"], r
    assert r["badge"] == ["צר!"], r
    assert sorted(r["choices"]) == sorted(["חַאל", "הַאל", "חַ'אל"]) or sorted(r["choices"]) == sorted(["חַא", "הַא", "חַ'א"]), r
    assert r["right"] == [1, 1, True], r
    assert r["say"] == "חַא" and r["mic"], r
    assert r["compare"] == ["מה שצריך: ח", "מה שיצא: ה"] and "הגרון נשאר פתוח" in r["fb"], r
    assert "יצאה נכון" in r["good"], r
    assert r["arabic1"] == r["arabic2"] == r["arabic3"] == [], r
    assert r["noOverflow"], r


STUDENT = """
await sleep(1200);
out.can=can("games.letters");
"""


def test_a_student_does_not_have_it_yet(site):
    assert site("dana@x.com", STUDENT)["can"] is False
