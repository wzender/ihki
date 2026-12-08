"""The panel's חוברת tab in a real browser: a topic opened from the tree, a sentence edited in the draft with its
rule-read words shown, the draft bar's counts, preview as a learner, publishing, and publishing version 1 again."""
import pytest

from test_learner_home_browser import CHROME, PageAuth, serve
from tests.test_course_draft import DraftAuth, topic
from tests.test_course_store import served, store  # noqa: F401 (served: a fixture)

pytestmark = pytest.mark.skipif(not CHROME, reason="Chrome is not installed")


@pytest.fixture
def course_site(monkeypatch, tmp_path, served):
    auth = DraftAuth()
    s = store(auth, tmp_path)
    s.load()
    page = PageAuth()
    for run in serve(page, monkeypatch, tmp_path, course_store=s):
        run.versions, run.store, run.page = auth, s, page
        yield run


OPEN = """
window.confirm=()=>true;
await sleep(800); showManage(); await sleep(300);
const tab=document.querySelector('#mModes [data-mode="course"]'); out.tabShown=!tab.hidden; tab.click();
await until(()=>document.querySelector("#mCourse .course-editions button"),8000);
out.editions=[...document.querySelectorAll("#mCourse .course-editions button")].map(b=>b.firstChild.textContent);
out.treeBefore=!!document.querySelector("#mCourse .course-tree");   // the tab opens on its editions
document.querySelector("#mCourse .course-editions button").click();
await until(()=>document.querySelector("#mCourse .course-tree"),8000);
out.levels=[...document.querySelectorAll("#mCourse .course-tree>details>summary")].length;
out.closed=[...document.querySelectorAll("#mCourse .course-tree>details")].every(d=>!d.open);
document.querySelector('#mCourse .course-topic-btn[data-cat="l1-say"]').click();
await until(()=>document.querySelector("#mCourse .course-items li .course-item-actions"),8000);
const first=()=>document.querySelector("#mCourse .course-items li");
"""

EDIT = OPEN + """
out.before=first().querySelector("b").textContent;
first().querySelector('.course-item-actions button').click();   // ✏️
const form=first().querySelector("form"); out.focused=form.contains(document.activeElement);
form.querySelector("[name=he]").value="משפט מתוקן"; form.querySelector("[name=ar]").value="אַנַא זַרַאפֵה";
form.requestSubmit();
await until(()=>first()&&first().querySelector("b")&&first().querySelector("b").textContent==="משפט מתוקן",8000);
await until(()=>document.querySelector("#mCourse .course-guessed"),5000);
out.guessed=document.querySelector("#mCourse .course-guessed").textContent;
await until(()=>/שונו: 1/.test(document.querySelector("#mCourse .course-diff").textContent),8000);
out.bar=document.querySelector("#mCourse .course-diff").textContent;
out.buttons=[...document.querySelectorAll("#mCourse .course-bar-actions button")].map(b=>b.textContent);
// "תצוגה כתלמיד" asks for the draft on this device (the reload itself is not driven here)
window.setCoursePreview=on=>{ out.preview=on; };
[...document.querySelectorAll("#mCourse .course-bar-actions button")].find(b=>b.textContent==="תצוגה כתלמיד").click();
out.noOverflow=document.documentElement.scrollWidth<=innerWidth;
"""


def test_an_edit_is_saved_to_the_draft_and_its_rule_read_words_are_shown(course_site):
    auth = course_site.versions
    before = topic(auth.rows[1]["document"], "l1-say")["items"][0]
    r = course_site("boss@x.com", EDIT)
    assert r["tabShown"] and r["levels"] >= 2 and r["closed"]
    assert r["before"] == before["he"] and r["focused"]
    assert "זַרַאפֵה" in r["guessed"] and "שונו: 1" in r["bar"]
    assert r["buttons"] == ["תצוגה כתלמיד", "פרסום"] and r["preview"] is True and r["noOverflow"]
    after = topic(auth.rows[2]["document"], "l1-say")["items"][0]
    assert auth.rows[2]["status"] == "draft" and auth.rows[1]["status"] == "published"
    assert (after["id"], after["key"], after["he"]) == (before["id"], before["key"], "משפט מתוקן")


PUBLISH = OPEN + """
const pub=()=>[...document.querySelectorAll("#mCourse .course-bar-actions button")].find(b=>b.textContent==="פרסום");
await until(()=>pub(),8000); pub().click();
await until(()=>[...document.querySelectorAll("#mCourse .course-version-list li")].some(li=>/גרסה 2 · מפורסמת/.test(li.textContent)),8000);
out.afterPublish=[...document.querySelectorAll("#mCourse .course-version-list li")].map(li=>li.textContent);
const again=[...document.querySelectorAll("#mCourse .course-version-list li")].find(li=>/גרסה 1/.test(li.textContent)).querySelector("button");
out.again=again.textContent; again.click();
await until(()=>[...document.querySelectorAll("#mCourse .course-version-list li")].some(li=>/גרסה 1 · מפורסמת/.test(li.textContent)),8000);
out.afterRollback=[...document.querySelectorAll("#mCourse .course-version-list li")].map(li=>li.textContent);
"""


def test_publishing_the_draft_and_rolling_back_to_version_1(course_site):
    auth, s = course_site.versions, course_site.store
    s.change({"op": "delete_items", "cat": "l1-say", "ids": [topic(auth.rows[1]["document"], "l1-say")["items"][0]["id"]]},
             "boss@x.com")
    r = course_site("boss@x.com", PUBLISH)
    assert any(t.startswith("גרסה 2 · מפורסמת") for t in r["afterPublish"])
    assert r["again"] == "פרסום מחדש"
    assert any(t.startswith("גרסה 1 · מפורסמת") for t in r["afterRollback"])
    assert auth.rows[1]["status"] == "published" and auth.rows[2]["status"] == "history" and s.number == 1


PREVIEW = """
await sleep(800);
const d=await (await api("/api/phrases")).json();
out.preview=d.preview||""; out.banner=!!document.querySelector(".course-preview-banner");
out.text=(document.querySelector(".course-preview-banner")||{}).textContent||"";
out.has=d.phrases.some(p=>p.he==="שלום לכם");
"""


def test_a_manager_in_preview_sees_the_draft_and_a_banner_and_a_learner_does_not(course_site):
    s = course_site.store
    s.change({"op": "add_items", "cat": "l1-say", "items": [{"he": "שלום לכם", "ar": "مرحبا"}]}, "boss@x.com")
    flag = 'localStorage.setItem("ihki.coursePreview","true");'
    boss = course_site("boss@x.com", PREVIEW, preload=flag)
    dana = course_site("dana@x.com", PREVIEW, preload=flag)
    assert boss["preview"] == "draft" and boss["banner"] and "תצוגת הטיוטה" in boss["text"] and boss["has"]
    assert dana["preview"] == "" and not dana["banner"] and not dana["has"]


LEVEL = OPEN + """
const form=document.querySelector("#mCourse .course-level-add form");
form.closest("details").open=true;
form.querySelector("input").value="שלב ג"; form.querySelector("input[type=number]").value="4";
form.requestSubmit();
const levels=()=>[...document.querySelectorAll("#mCourse .course-tree>details.sec>summary")].map(s=>s.firstChild.textContent);
await until(()=>levels().includes("שלב ג"),8000);
out.levels=levels();
await until(()=>/שלבים נוספו: 1/.test(document.querySelector("#mCourse .course-diff").textContent),8000);
const third=[...document.querySelectorAll("#mCourse .course-tree>details.sec")].find(d=>d.querySelector("summary").firstChild.textContent==="שלב ג");
out.planned=[...third.querySelectorAll(".course-missing button")].map(b=>b.textContent);
third.querySelector(".course-missing button").click();   // כתיבת שיעור 1
await until(()=>[...document.querySelectorAll("#mCourse .course-tree>details.sec")].some(d=>/שלב ג/.test(d.querySelector("summary").textContent)&&d.querySelector(".course-lesson")),8000);
const again=[...document.querySelectorAll("#mCourse .course-tree>details.sec")].find(d=>/שלב ג/.test(d.querySelector("summary").textContent));
out.lesson=again.querySelector(".course-lesson summary").firstChild.textContent;
"""


def test_a_level_is_added_from_the_panel_and_its_first_lesson_written(course_site):
    auth = course_site.versions
    r = course_site("boss@x.com", LEVEL, width=1280)
    assert r["levels"][-1] == "שלב ג"
    assert r["planned"] == ["כתיבת שיעור 19", "כתיבת שיעור 20", "כתיבת שיעור 21", "כתיבת שיעור 22"]
    assert r["lesson"] == "שיעור 19"   # the course's number, as learners see it
    lv = auth.rows[2]["document"]["levels"][-1]
    assert (lv["name"], lv["count"], lv["first"], [l["n"] for l in lv["lessons"]]) == ("שלב ג", 4, 19, [1])


PATH = """
await until(()=>ALL_LESSONS.length&&ALL_LEVELS.length,8000); await sleep(800);
out.levels=ALL_LEVELS.map(l=>l.name);
if(typeof showView==="function") showView("home"); await sleep(800);
out.heads=[...document.querySelectorAll("#path h2.level")].map(h=>h.getAttribute("aria-label"));
out.lessons=ALL_LESSONS.filter(l=>l.level==="3").map(l=>l.name);
"""


def test_a_published_level_is_on_the_path(course_site):
    s = course_site.store
    s.change({"op": "add_level", "name": "שלב ג", "count": 2}, "boss@x.com")
    for op in ({"op": "add_lesson", "level": 3, "n": 1},
               {"op": "add_topic", "level": 3, "n": 1, "tid": "say", "name": "בשוק", "kind": "say"},
               {"op": "add_items", "cat": "l3.1-say", "items": [{"he": "שלום", "ar": "مرحبا"}]}):
        s.change(op, "boss@x.com", course_site.versions.course_draft()["updated_at"])
    s.publish(2, "boss@x.com")
    r = course_site("boss@x.com", PATH, width=1280)
    assert r["lessons"] == ["שיעור 19", "שיעור 20"] and r["levels"][-1] == "שלב ג"
    assert any("שלב ג" in h for h in r["heads"]), r["heads"]


EMPTY = """
window.confirm=()=>true;
await sleep(800); showManage(); await sleep(300);
document.querySelector('#mModes [data-mode="course"]').click();
await until(()=>document.querySelector("#mCourse .course-edition-add form"),8000);
const form=document.querySelector("#mCourse .course-edition-add form");
form.closest("details").open=true; form.querySelector("input").value="ינואר 2027"; form.requestSubmit();
const tabs=()=>[...document.querySelectorAll("#mCourse .course-editions button")];
await until(()=>tabs().some(b=>/ינואר 2027/.test(b.textContent))&&document.querySelector("#mCourse .course-empty-edition"),8000);
out.editions=tabs().map(b=>b.textContent);
out.empty=document.querySelector("#mCourse .course-empty-edition").textContent;
out.versions=!!document.querySelector("#mCourse .course-versions-card");
const add=document.querySelector("#mCourse .course-level-add");
out.addOpen=add.open; out.edition=add.querySelector('[aria-label="מהדורה"]').value;
"""


def test_an_edition_named_before_its_first_level_is_chosen_and_says_it_is_empty(course_site):
    first = course_site("boss@x.com", OPEN, width=1280)
    assert first["editions"] == ["פברואר 2026"] and not first["treeBefore"] and first["levels"] >= 2
    r = course_site("boss@x.com", EMPTY, width=1280)
    assert r["editions"] == ["פברואר 2026שלב א, שלב ב · 19/19 שיעורים כתובים", "ינואר 2027עוד אין שלבים"], r["editions"]
    assert "עוד אין שלבים ושיעורים" in r["empty"] and r["addOpen"] and r["edition"] == "ינואר 2027" and r["versions"]
    assert course_site.versions.course_draft()["document"]["editions"] == ["ינואר 2027"]


TOGGLE = """
await sleep(800); showManage(); await sleep(300);
document.querySelector('#mModes [data-mode="course"]').click();
await until(()=>document.querySelector("#mCourse .course-editions button"),8000);
const tree=()=>!!document.querySelector("#mCourse .course-tree"), feb=()=>document.querySelector("#mCourse .course-editions button");
out.steps=[];
feb().click(); await sleep(150); out.steps.push(tree());
feb().click(); await sleep(150); out.steps.push(tree());   // a second click closes it
feb().click(); await sleep(150); out.steps.push(tree());
document.querySelector("#mCourse .course-editions-title").click(); await sleep(150); out.steps.push(tree());   // the heading closes it
feb().click(); await sleep(150); out.steps.push(tree());
const add=document.querySelector("#mCourse .course-edition-add"); add.open=true; await sleep(300);
out.steps.push(tree()); out.addOpen=document.querySelector("#mCourse .course-edition-add").open;
"""


def test_an_open_edition_closes_on_a_second_click_on_the_heading_and_on_adding_an_edition(course_site):
    r = course_site("boss@x.com", TOGGLE, width=1280)
    assert r["steps"] == [True, False, True, False, True, False] and r["addOpen"], r


WIZARD = """
await until(()=>ALL_LEVELS.length,8000); await sleep(800); showManage(); await sleep(300);
document.querySelector('#mModes [data-mode="classes"]').click(); await until(()=>typeof CLASS!=="undefined"&&CLASS&&CLASS.students,8000);
newClass(); document.getElementById("newName").value="ינואר"; document.getElementById("newNext").click(); await sleep(200);
const shown=()=>[...document.querySelectorAll("#newLevels label")].filter(l=>!l.hidden).map(l=>l.querySelector("span").firstChild.textContent);
out.asked=!document.getElementById("newEdBox").hidden; out.editions=[...document.querySelectorAll("#newEditions label")].map(l=>l.querySelector("span").firstChild.textContent);
out.levelsBefore=document.getElementById("newLevels").closest("fieldset").hidden;
document.getElementById("newNext").click(); await sleep(200);
out.refused=document.getElementById("newMsg").textContent; out.stillAsking=!document.getElementById("newEdBox").closest("section").hidden;
document.querySelectorAll("#newEditions input")[1].click(); await sleep(100);
out.msgAfter=document.getElementById("newMsg").textContent; out.levels=shown();
out.level=wizLevel().id;
"""


def test_a_new_class_is_asked_its_edition_first_and_given_only_that_editions_levels(course_site):
    s = course_site.store
    s.change({"op": "add_level", "name": "שלב א", "count": 2, "edition": "ינואר 2027"}, "boss@x.com")
    for op in ({"op": "add_lesson", "level": 11, "n": 1},
               {"op": "add_topic", "level": 11, "n": 1, "tid": "say", "name": "בשוק", "kind": "say"},
               {"op": "add_items", "cat": "l11.1-say", "items": [{"he": "שלום", "ar": "مرحبا"}]}):
        s.change(op, "boss@x.com", course_site.versions.course_draft()["updated_at"])
    s.publish(2, "boss@x.com")
    page = course_site.page   # the panel's classes need the accounts it lists
    page.users = lambda fresh=False: [{"id": f"id-{e}", "email": e, "name": e.split("@")[0]} for e in ("boss@x.com", "dana@x.com")]
    page.access_rows = lambda: []
    page.access_for = lambda user_id, fresh=False: None
    r = course_site("boss@x.com", WIZARD, width=1280)
    assert r["asked"] and r["editions"] == ["פברואר 2026", "ינואר 2027"] and r["levelsBefore"], r
    assert r["refused"] == "בחרו באיזו מהדורה הכיתה לומדת." and r["stillAsking"]
    assert r["msgAfter"] == "" and r["levels"] == ["שלב א"] and r["level"] == "11"


NAME_LESSON = """
window.confirm=()=>true;
await sleep(800); showManage(); await sleep(300);
document.querySelector('#mModes [data-mode="course"]').click();
await until(()=>document.querySelector("#mCourse .course-editions button"),8000);
document.querySelector("#mCourse .course-editions button").click();
await until(()=>document.querySelector("#mCourse .course-tree"),8000);
const lessonOf=id=>[...document.querySelectorAll("#mCourse .course-lesson")].find(d=>d.querySelector("summary small").textContent.startsWith(id+" "));
out.before=lessonOf("2.1").querySelector("summary span").textContent;
const box=lessonOf("2.1").querySelector(".course-lesson-label"); box.open=true;
box.querySelector("input").value="שיעור הכנה"; box.querySelector("form").requestSubmit();
await until(()=>lessonOf("2.1")&&lessonOf("2.1").querySelector("summary span").textContent==="שיעור הכנה",8000);
out.after=[lessonOf("2.1"),lessonOf("2.2")].map(d=>d.querySelector("summary span").textContent);
"""


def test_a_lesson_is_named_in_place_of_its_number_from_the_panel(course_site):
    r = course_site("boss@x.com", NAME_LESSON)
    assert r["before"] == "שיעור 10" and r["after"] == ["שיעור הכנה", "שיעור 10"]
    levels = course_site.versions.rows[2]["document"]["levels"]
    assert levels[1]["labels"] == {"1": "שיעור הכנה"}   # in the draft; the published version is untouched
    assert "labels" not in course_site.versions.rows[1]["document"]["levels"][1]
