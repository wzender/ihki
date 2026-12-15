"""The class editor shows a manager a checkbox for the daily talk (a class's features), sends them only when changed,
and the class card says what the class opens."""
from test_learner_home_browser import site  # noqa: F401

SCRIPT = """
await sleep(800);
CLASS={students:[{email:"dana@x.com",name:"דנה",classes:{}}]};
const c={id:7,name:"א1",emails:["dana@x.com"],nicknames:{},teachers:[],lessons:["3"],homeworks:[],dailies:[],meetings:[],features:[]};
ME_PERMISSIONS=new Set(["*"]); ME_ROLES=["developer"];
try{ editClass(c); }catch(e){ out.err=String(e); }
await sleep(200);
out.shown=!$("editFeaturesField").hidden; out.text=$("editFeatures").textContent;
out.unchanged=editFeatureValue().join(",")===editFeaturesWas;
$("editFeatures").querySelector("input").click(); out.value=editFeatureValue();
out.changed=editFeatureValue().join(",")!==editFeaturesWas;
$("editDlg").close();
ME_PERMISSIONS=new Set(["path.use"]); ME_ROLES=["student"]; editClass(c); await sleep(100); out.studentHidden=$("editFeaturesField").hidden; $("editDlg").close();
"""


def test_a_manager_turns_on_the_daily_talk_for_a_class(site):
    r = site("dana@x.com", SCRIPT)
    assert r.get("shown") and "השיחה היומית" in r["text"] and r["unchanged"], r
    assert r["value"] == ["tutor.morning"] and r["changed"] and r["studentHidden"], r
