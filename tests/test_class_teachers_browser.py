"""The class editor shows the class's own teachers (מנחים, מורים, מתרגלים) to a manager, whatever the class's edition, and sends them only when changed."""
from test_learner_home_browser import site  # noqa: F401

SCRIPT = """
await sleep(800);
CLASS={students:[{email:"dana@x.com",name:"דנה",classes:{}},{email:"t@x.com",name:"תמר",classes:{}}]};
const c={id:7,name:"א1",emails:["dana@x.com","t@x.com"],nicknames:{},teachers:["t@x.com"],lessons:["3"],edition:"ינואר 2027",homeworks:[],dailies:[],meetings:[]};
ME_PERMISSIONS=new Set(["*"]); ME_ROLES=["developer"];
try{ editClass(c); }catch(e){ out.err=String(e); }
await sleep(200);
out.shown=!$("editTeachersField").hidden; out.ticks=[...$("editTeachers").querySelectorAll("input")].map(i=>i.checked);
out.unchanged=[...editTeacherSet].sort().join(",")===editTeachersWas;
$("editTeachers").querySelectorAll("input")[0].click(); out.changed=[...editTeacherSet].sort().join(",")!==editTeachersWas;
$("editDlg").close();
ME_PERMISSIONS=new Set(["path.use"]); ME_ROLES=["student"]; editClass(c); await sleep(100); out.studentHidden=$("editTeachersField").hidden; $("editDlg").close();
"""


def test_a_manager_sets_the_class_teachers_in_any_edition(site):
    r = site("dana@x.com", SCRIPT)
    assert r.get("shown") and r["ticks"] == [False, True] and r["unchanged"] and r["changed"] and r["studentHidden"], r
