"""Editing the digital library after it is made: renaming a section, moving one under another parent, deleting an empty
one, moving a video to another section, and deleting library videos (softly: deleted_at) and restoring them.

Each operation is a plan and an application. A plan reads the sections, the videos and the classes, changes nothing, and
returns an exact preview (full path before and after, what is carried along, who gains or loses access) with a `state`:
what the plan looked at. Applying a plan builds the plan again from the arguments it kept; if its `state` is no longer
the same, nothing is written.

Access, as the server already has it (library.Tree.visible): a permission "lib:<id>" exists only for the seeded sections
and covers the section and everything below it, wherever it stands now. A sub-section added later has none of its own and
is covered through its ancestors. So a section keeps its own permission through a rename or a move, and gains or loses
the permissions of the parents it moves under or away from. Nothing here adds a rule."""
from __future__ import annotations

from typing import Any

from . import library, teacher_operations
from .access import TIER_NAMES, TIERS, class_sections, effective_features, feature_table
from .auth import AuthUnavailable, ClassConflict
from .library import ENTITLEMENT_PREFIX, LibraryError, LibraryUnavailable, Tree, MAX_DEPTH

OPERATIONS = ("rename_library_section", "move_library_section", "delete_library_section", "move_library_video",
              "delete_library_videos", "restore_library_videos")
MAX_VIDEOS_AT_ONCE = 50


def _context(auth) -> tuple[Tree, list[dict], list[dict]]:
    """The sections, the videos and the classes as they are now (a LibraryError when the sections cannot be edited)."""
    if auth is None or not hasattr(auth, "update_library_section"):
        raise LibraryUnavailable("עריכת מדורים אינה זמינה: " + library._missing_table())
    library.refresh(auth, fresh=True, strict=True)
    try:
        if auth.library_sections(True) is None:
            raise LibraryUnavailable(library._missing_table())
        videos = library.rows(auth, fresh=True)
        classes = auth.classes(True) if hasattr(auth, "classes") else []
    except AuthUnavailable as exc:
        raise LibraryUnavailable(f"מדורי הספרייה אינם זמינים: {exc}") from exc
    return library.tree(), videos, classes


def _edit(tree: Tree, changes: dict[str, dict]) -> Tree:
    """The tree as it would be with these changes to rows ({id: fields})."""
    return Tree([{**row, **changes.get(row["id"], {})} for row in tree.rows])


def _siblings(tree: Tree, parent: str) -> list[str]:
    return list(tree.nodes[parent]["children"]) if parent else list(tree.roots)


def _around(tree: Tree, parent: str) -> list[str]:
    """A section's parent and its siblings' parent's children: whose names and places a plan depends on."""
    return ([parent] if parent else []) + _siblings(tree, parent)


def _need_deleted_column(auth) -> None:
    rows = auth.library_sections(True) or []
    if rows and "deleted" not in rows[0]:
        raise LibraryUnavailable("כדי למחוק מדורים צריך להוסיף עמודה לטבלה. הריצו ב-SQL Editor של Supabase: "
                                 + library.MIGRATE_LIBRARY_SECTIONS)


def _name_taken(tree: Tree, parent: str, name: str, *, besides: str = "") -> bool:
    wanted = library._plain(name)
    return any(library._plain(tree.nodes[s]["name"]) == wanted for s in _siblings(tree, parent) if s != besides)


def _tiers(auth) -> list[str]:
    """The tiers that see every section whatever a class opens (the feature library.all_sections): a change here does
    not touch them."""
    try:
        state = effective_features(feature_table(auth))
        return [TIER_NAMES[t] for t in TIERS if state[t]["library.all_sections"]["enabled"]]
    except Exception:   # the feature table is optional; the preview then says nothing about tiers
        return []


def _access(auth, before: Tree, after: Tree, classes: list[dict], watch: list[str], videos: list[dict]) -> dict[str, Any]:
    """Who gains or loses which sections: each class's view through its sections, before and after; the accounts whose own
    exception names one of `watch`; and the tiers that see everything."""
    changed = []
    with_videos = {before.section_of(v) for v in videos}
    # an empty section that only stops (or starts) being a place to upload to - it got its first sub-section, lost its
    # last one, or was deleted - gives nobody anything to watch: not an access change
    flipped = {i for i in set(before.holders()) | set(after.holders())
               if i not in with_videos and (i not in before.nodes or i not in after.nodes
                                            or before.nodes[i]["holds"] != after.nodes[i]["holds"])}
    for c in classes:
        entitlements = {ENTITLEMENT_PREFIX + s for s in class_sections(c)}
        was, now = set(before.visible(entitlements)) - flipped, set(after.visible(entitlements)) - flipped
        gains = [after.label(i) for i in after.holders() if i in now - was]
        loses = [before.label(i) for i in before.holders() if i in was - now]
        if gains or loses:
            changed.append({"id": c.get("id"), "name": c.get("name"), "students": len(c.get("emails") or []),
                            "gains": gains, "loses": loses})
    own = 0
    try:
        for row in (auth.access_rows() or []) if hasattr(auth, "access_rows") else []:
            if any(k.startswith(ENTITLEMENT_PREFIX) and k[len(ENTITLEMENT_PREFIX):] in watch
                   for k in (row.get("overrides") or {})):
                own += 1
    except AuthUnavailable:
        own = 0
    return {"classes": changed, "accounts_with_own_exception": own, "tiers_that_see_every_section": _tiers(auth),
            "rule": "הרשאה למדור חלה גם על כל תתי-המדורים שלו. הרשאה נשארת צמודה למזהה של המדור, ולכן שינוי שם או "
                    "העברה לא מוחקים אותה, אבל מדור שעבר מקבל גם את ההרשאות של ההורה החדש ומאבד את אלה של הישן."}


def _fingerprint(tree: Tree, videos: list[dict], sections: list[str], video_sections: list[str]) -> dict[str, Any]:
    """What a plan looked at: these sections' rows (name, parent, sub-sections, whether they hold videos) and the videos
    that stand in `video_sections`."""
    rows = [(i, tree.nodes[i]["name"], tree.nodes[i]["parent"], tuple(tree.nodes[i]["children"]), tree.nodes[i]["holds"]) if i in tree.nodes else (i, None) for i in dict.fromkeys(sections)]
    held = sorted((v["id"], tree.section_of(v), v.get("title"), v.get("url")) for v in videos
                  if tree.section_of(v) in set(video_sections))
    return {"sections": rows, "videos": held}


def _finish(auth, op: str, tree: Tree, after: Tree, videos: list[dict], classes: list[dict], sid: str, args: dict,
            watch: list[str], extra: dict[str, Any]) -> dict[str, Any]:
    subtree = tree.subtree(sid)
    impact = _access(auth, tree, after, classes, subtree, videos)
    plan = {"operation": op, "args": args, "section": sid, "before": tree.label(sid),
            "after": after.label(sid) if sid in after.nodes else None,
            "videos_affected": sum(1 for v in videos if tree.section_of(v) in subtree),
            "sub_sections_affected": len(subtree) - 1, "sub_sections": [tree.label(i) for i in subtree[1:]],
            "access": impact, **extra}
    plan["state"] = {**_fingerprint(tree, videos, [*subtree, *watch], subtree), "classes": impact["classes"]}
    return plan


def public(plan: dict) -> dict:
    """The preview a manager is shown: the plan without what only the server needs."""
    return {k: v for k, v in plan.items() if k not in ("args", "state")}


def plan_rename(auth, section: object, name: object) -> dict:
    tree, videos, classes = _context(auth)
    sid = library.resolve_node(section)
    clean = library.normalize_section_name(name)
    node = tree.nodes[sid]
    if clean == node["name"]:
        raise LibraryError(f"זה כבר שם המדור {tree.label(sid)}")
    if _name_taken(tree, node["parent"], clean, besides=sid):
        raise LibraryError(f"כבר יש מדור בשם {clean} באותו מקום, תחת "
                           + (tree.label(node["parent"]) if node["parent"] else "הרמה העליונה"))
    if library._plain(clean) in tree.nodes:
        raise LibraryError("השם הזה זהה למזהה של מדור קיים. בחרו שם אחר")
    after = _edit(tree, {sid: {"name": clean}})
    return _finish(auth, "rename_library_section", tree, after, videos, classes, sid,
                   {"section": sid, "name": clean}, _around(tree, node["parent"]),
                   {"id": sid, "new_name": clean, "id_unchanged": True})


def plan_move_section(auth, section: object, new_parent: object) -> dict:
    tree, videos, classes = _context(auth)
    sid = library.resolve_node(section)
    top = not str(new_parent or "").strip()
    pid = "" if top else library.resolve_node(new_parent)
    node = tree.nodes[sid]
    if pid == node["parent"]:
        raise LibraryError(f"{tree.label(sid)} כבר נמצא שם")
    if pid and pid in tree.subtree(sid):
        raise LibraryError("אי אפשר להעביר מדור לתוך עצמו או לתוך אחד מתתי-המדורים שלו")
    depth = 1 if top else tree.nodes[pid]["depth"] + 1
    if depth + tree.height(sid) - 1 > MAX_DEPTH:
        raise LibraryError(f"ההעברה תגרום ליותר מ-{MAX_DEPTH} רמות: {tree.label(sid)} כולל תתי-המדורים שלו "
                           f"לוקח {tree.height(sid)} רמות, ומתחת ל{tree.label(pid) if pid else 'הרמה העליונה'} "
                           f"נשארות {MAX_DEPTH - depth + 1}")
    if _name_taken(tree, pid, node["name"]):
        raise LibraryError(f"כבר יש מדור בשם {node['name']} תחת {tree.label(pid) if pid else 'הרמה העליונה'}")
    changes: dict[str, dict] = {sid: {"parent_id": pid or None, "ord": len(_siblings(tree, pid))}}
    videos_in_parent = sum(1 for v in videos if pid and tree.section_of(v) == pid)
    extra: dict[str, Any] = {"id": sid, "id_unchanged": True, "new_parent": pid or None,
                             "new_parent_name": tree.label(pid) if pid else "הרמה העליונה",
                             "old_parent": node["parent"] or None,
                             "old_parent_name": tree.label(node["parent"]) if node["parent"] else "הרמה העליונה",
                             "new_level": depth, "carries_videos_and_sub_sections": True,
                             "videos_staying_in_new_parent": videos_in_parent}
    old = node["parent"]
    after = _edit(tree, changes)
    watch = [x for x in (old, *_around(tree, pid)) if x]
    return _finish(auth, "move_library_section", tree, after, videos, classes, sid,
                   {"section": sid, "new_parent": pid}, watch, extra)


def plan_delete(auth, section: object) -> dict:
    tree, videos, classes = _context(auth)
    sid = library.resolve_node(section)
    node = tree.nodes[sid]
    held = [v for v in videos if tree.section_of(v) == sid or str(v.get("level") or "") == sid]
    if held or node["children"]:
        still = []
        if held:
            still.append(f"{len(held)} סרטונים")
        if node["children"]:
            still.append(f"{len(node['children'])} תתי-מדורים (" + ", ".join(tree.nodes[c]["name"] for c in node["children"]) + ")")
        raise LibraryError(f"אי אפשר למחוק את {tree.label(sid)}: עדיין יש בו " + " ו-".join(still)
                           + ". מוחקים רק מדור ריק. העבירו את הסרטונים והסירו את תתי-המדורים קודם.")
    _need_deleted_column(auth)
    after = _edit(tree, {sid: {"deleted": True}})
    assigned = [{"id": c.get("id"), "name": c.get("name"), "students": len(c.get("emails") or [])}
                for c in classes if sid in (c.get("library_sections") or [])]
    parent = node["parent"]
    plan = _finish(auth, "delete_library_section", tree, after, videos, classes, sid, {"section": sid},
                   _around(tree, parent),
                   {"id": sid, "id_is_retired": True, "removed_from_class_assignments": assigned,
                    "removed_from_feature_access": "אין: הגדרות הגישה לפי שכבה אינן לפי מדור (רק library.all_sections, לכל המדורים)"})
    plan["state"]["assigned"] = assigned
    return plan


def plan_move_video(auth, video_id: object, destination: object) -> dict:
    tree, videos, classes = _context(auth)
    if not isinstance(video_id, int) or isinstance(video_id, bool) or video_id <= 0:
        raise LibraryError("מזהה הסרטון אינו תקין")
    video = next((v for v in videos if v.get("id") == video_id), None)
    if video is None:
        raise LibraryError("הסרטון אינו נמצא בספרייה")
    dest = library.resolve_section(destination)   # only a section that holds videos
    src = tree.section_of(video)
    if dest == src:
        raise LibraryError(f"הסרטון כבר במדור {tree.label(dest)}")
    changed = []
    for c in classes:
        sees = set(tree.visible({ENTITLEMENT_PREFIX + s for s in class_sections(c)}))
        if (dest in sees) != (src in sees):
            changed.append({"id": c.get("id"), "name": c.get("name"), "students": len(c.get("emails") or []),
                            "gains" if dest in sees else "loses": [video["title"]]})
    placed = sum(1 for v in videos if tree.section_of(v) == dest)
    plan = {"operation": "move_library_video", "args": {"video_id": video_id, "section": dest}, "video_id": video_id,
            "title": video["title"], "url": video["url"], "section": dest, "from": src, "before": tree.label(src),
            "after": tree.label(dest), "videos_affected": 1, "sub_sections_affected": 0,
            "position_in_destination": placed + 1, "keeps_title_and_url": True,
            "access": {"classes": changed, "tiers_that_see_every_section": _tiers(auth),
                       "rule": "כיתה רואה את הסרטון לפי המדור שבו הוא עומד"}}
    plan["state"] = {**_fingerprint(tree, videos, [src, dest], [src, dest]), "video": (video["title"], video["url"], src),
                     "classes": changed}
    return plan


def _video_ids(video_ids: object) -> list[int]:
    ids = [video_ids] if isinstance(video_ids, int) and not isinstance(video_ids, bool) else video_ids
    if not isinstance(ids, list) or not ids:
        raise LibraryError("כתבו את מספרי הסרטונים (video_ids), כמו ש-list_library_videos מחזיר")
    if any(not isinstance(i, int) or isinstance(i, bool) or i <= 0 for i in ids):
        raise LibraryError("מספר סרטון אינו תקין: " + ", ".join(str(i) for i in ids
                                                              if not isinstance(i, int) or isinstance(i, bool) or i <= 0))
    if len(set(ids)) != len(ids):
        raise LibraryError("סרטון מופיע ברשימה יותר מפעם אחת")
    if len(ids) > MAX_VIDEOS_AT_ONCE:
        raise LibraryError(f"אפשר עד {MAX_VIDEOS_AT_ONCE} סרטונים בבת אחת")
    return ids


def _need_deleted_at(rows: list[dict]) -> None:
    if rows and "deleted_at" not in rows[0]:
        raise LibraryUnavailable("כדי למחוק סרטונים מהספרייה (מחיקה שאפשר לשחזר) צריך להוסיף עמודה לטבלה. הריצו "
                                 "ב-SQL Editor של Supabase: " + library.MIGRATE_LIBRARY_VIDEOS)


def _class_view(tree: Tree, classes: list[dict], section: str) -> list[dict]:
    """The classes that see a section: those its own or a section above it is assigned to."""
    out = []
    for c in classes:
        if section in set(tree.visible({ENTITLEMENT_PREFIX + s for s in class_sections(c)})):
            out.append({"id": c.get("id"), "name": c.get("name"), "students": len(c.get("emails") or [])})
    return out


def _outside(auth, url: str) -> dict[str, Any]:
    """Where the same link is used outside the library (reported only, never touched): daily videos, lesson videos
    and lesson texts (a transcript's video)."""
    def read(fn):
        try:
            return list(fn() or [])
        except (AuthUnavailable, AttributeError, TypeError):
            return []
    dailies = read(lambda: auth.level_videos("dailies", fresh=True))
    lessons = read(lambda: auth.videos(True))
    texts = read(lambda: auth.texts(True))
    return {"daily_videos": [{"id": v.get("id"), "level": v.get("level"), "title": v.get("title")}
                             for v in dailies if v.get("url") == url],
            "lesson_videos": [{"id": v.get("id"), "lesson": v.get("lesson"), "title": v.get("title")}
                              for v in lessons if v.get("url") == url],
            "lesson_texts": [{"id": t.get("id"), "lesson": t.get("lesson"), "title": t.get("title")}
                             for t in texts if t.get("video") == url]}


def plan_delete_videos(auth, video_ids: object) -> dict:
    ids = _video_ids(video_ids)
    tree, videos, classes = _context(auth)
    everything = library.all_rows(auth)
    by_id = {v["id"]: v for v in videos}
    gone = [i for i in ids if i not in by_id and any(r.get("id") == i and r.get("deleted_at") for r in everything)]
    missing = [i for i in ids if i not in by_id and i not in gone]
    if gone or missing:
        why = ([f"לא קיימים בספרייה: {', '.join(map(str, missing))}"] if missing else []) + \
              ([f"כבר נמחקו: {', '.join(map(str, gone))}"] if gone else [])
        raise LibraryError("; ".join(why) + ". לא נמחק דבר: הכינו את הבקשה מחדש עם מספרים מ-list_library_videos.")
    _need_deleted_at(everything)
    places: dict[str, list[int]] = {}
    for v in videos:
        places.setdefault(tree.section_of(v), []).append(v["id"])
    shown, losing = [], {}
    for i in ids:
        v = by_id[i]
        sid = tree.section_of(v)
        copies = [{"id": o["id"], "section": tree.section_of(o), "section_name": tree.label(tree.section_of(o)),
                   **({"also_deleted_now": True} if o["id"] in ids else {})}
                  for o in videos if o["url"] == v["url"] and o["id"] != i]
        stays = [c for c in copies if not c.get("also_deleted_now")]
        sees = _class_view(tree, classes, sid)
        for c in sees:
            losing.setdefault(c["id"], {**c, "loses": []})["loses"].append(v["title"])
        shown.append({"id": i, "title": v["title"], "url": v["url"], "section": sid, "section_name": tree.label(sid),
                      "position": places[sid].index(i) + 1, "classes_that_stop_seeing_it": sees,
                      "other_copies_in_library": copies,
                      **({"only_copy": True, "copies_note": "זה העותק היחיד של הסרטון בספרייה"} if not stays else {}),
                      "used_outside_library": _outside(auth, v["url"])})
    sections = list(dict.fromkeys(v["section"] for v in shown))
    plan = {"operation": "delete_library_videos", "args": {"video_ids": ids}, "video_ids": ids,
            "before": ", ".join(f"{v['id']} ({v['title']})" for v in shown), "videos": shown,
            "videos_affected": len(ids), "classes_losing_videos": list(losing.values()),
            "tiers_that_see_every_section": _tiers(auth),
            "positions": "שאר הסרטונים בכל מדור מתקדמים למלא את המקום, בלי חורים",
            "soft_delete": "הסרטון מוסתר מהספרייה ומהאפליקציה; השורה נשמרת ואפשר לשחזר אותו (prepare_library_video_restore)",
            "not_touched": "סרטונים יומיים, סרטוני שיעור וטקסטים של שיעור עם אותו קישור נשארים כמו שהם"}
    plan["state"] = {**_fingerprint(tree, videos, sections, sections), "classes": plan["classes_losing_videos"],
                     "copies": sorted((v["id"], o["id"]) for v in shown for o in v["other_copies_in_library"])}
    return plan


def plan_restore_videos(auth, video_ids: object) -> dict:
    ids = _video_ids(video_ids)
    tree, videos, classes = _context(auth)
    everything = {r["id"]: r for r in library.all_rows(auth)}
    live = {v["id"] for v in videos}
    missing = [i for i in ids if i not in everything]
    standing = [i for i in ids if i in live]
    if missing or standing:
        why = ([f"לא קיימים: {', '.join(map(str, missing))}"] if missing else []) + \
              ([f"לא נמחקו (הם בספרייה): {', '.join(map(str, standing))}"] if standing else [])
        raise LibraryError("; ".join(why) + ". לא שוחזר דבר.")
    shown, counts = [], {}
    for i in ids:
        v = everything[i]
        sid = tree.section_of(v)
        if sid not in tree.holders():
            raise LibraryError(f"המדור של סרטון {i} ({v.get('title')}) כבר לא קיים או לא מקבל סרטונים. לא שוחזר דבר.")
        if any(o["url"] == v["url"] and tree.section_of(o) == sid for o in videos) or \
                any(everything[j]["url"] == v["url"] and tree.section_of(everything[j]) == sid for j in ids if j < i):
            raise LibraryError(f"במדור {tree.label(sid)} כבר יש סרטון עם הקישור של סרטון {i}. לא שוחזר דבר.")
        counts[sid] = counts.get(sid, sum(1 for o in videos if tree.section_of(o) == sid)) + 1
        shown.append({"id": i, "title": v["title"], "url": v["url"], "section": sid, "section_name": tree.label(sid),
                      "position": counts[sid], "deleted_at": v.get("deleted_at"),
                      "classes_that_see_it_again": _class_view(tree, classes, sid)})
    sections = list(dict.fromkeys(v["section"] for v in shown))
    plan = {"operation": "restore_library_videos", "args": {"video_ids": ids}, "video_ids": ids,
            "before": ", ".join(f"{v['id']} ({v['title']})" for v in shown), "videos": shown,
            "videos_affected": len(ids), "positions": "כל סרטון משוחזר חוזר לסוף המדור שלו",
            "tiers_that_see_every_section": _tiers(auth)}
    plan["state"] = {**_fingerprint(tree, videos, sections, sections),
                     "restoring": sorted((v["id"], v["section"], v["url"]) for v in shown)}
    return plan


PLANNERS = {"rename_library_section": lambda auth, a: plan_rename(auth, a["section"], a["name"]),
            "move_library_section": lambda auth, a: plan_move_section(auth, a["section"], a["new_parent"]),
            "delete_library_section": lambda auth, a: plan_delete(auth, a["section"]),
            "move_library_video": lambda auth, a: plan_move_video(auth, a["video_id"], a["section"]),
            "delete_library_videos": lambda auth, a: plan_delete_videos(auth, a["video_ids"]),
            "restore_library_videos": lambda auth, a: plan_restore_videos(auth, a["video_ids"])}


def _apply_videos(auth, plan: dict, by: str) -> dict[str, Any]:
    """Marks the plan's videos deleted (or restored), then numbers each touched section's videos again from the first:
    a deleted video leaves no hole, a restored one goes last."""
    from datetime import datetime, timezone
    deleting = plan["operation"] == "delete_library_videos"
    stamp = datetime.now(timezone.utc).isoformat()
    for i in plan["video_ids"]:
        auth.mark_level_video_deleted("library", i, stamp if deleting else None, by if deleting else None)
    tree, remaining = library.tree(), library.rows(auth, fresh=True)
    for sid in dict.fromkeys(v["section"] for v in plan["videos"]):
        there = [v["id"] for v in remaining if tree.section_of(v) == sid and v["id"] not in plan["video_ids"]]
        back = [] if deleting else [v["id"] for v in plan["videos"] if v["section"] == sid]
        if hasattr(auth, "order_level_videos") and (there or back):
            auth.order_level_videos("library", [*there, *back])
    return {"video_ids": plan["video_ids"], "deleted" if deleting else "restored": len(plan["video_ids"]),
            "videos": [{"id": v["id"], "title": v["title"], "section_name": v["section_name"]} for v in plan["videos"]]}


def apply(auth, plan: dict, by: str) -> dict[str, Any]:
    """Writes what a plan describes, if everything it looked at is as it saw it."""
    if plan.get("operation") not in PLANNERS:
        raise LibraryError("הפעולה אינה מוכרת")
    changed = LibraryError("המדורים, הסרטונים או הגישה של הכיתות השתנו מאז ההכנה. הכינו את הפעולה מחדש.")
    try:
        fresh = PLANNERS[plan["operation"]](auth, plan["args"])
    except LibraryUnavailable:
        raise
    except LibraryError as exc:   # what was fine at the preview no longer is: a name taken, a section no longer empty
        raise LibraryError(f"{exc} (המצב השתנה מאז ההכנה)") from exc
    if fresh["state"] != plan["state"]:
        raise changed
    op, sid = plan["operation"], plan.get("section")
    try:
        if op in ("delete_library_videos", "restore_library_videos"):
            return _apply_videos(auth, plan, by)
        if op == "move_library_video":
            library.move(auth, plan["video_id"], plan["section"], last=True)
            return {"video_id": plan["video_id"], "title": plan["title"], "section": plan["section"],
                    "section_name": library.label(plan["section"]), "position": plan["position_in_destination"]}
        library.materialize(auth)   # the built-in sections (and a section for each lesson) become rows before one is changed
        if op == "rename_library_section":
            auth.update_library_section(sid, {"name": plan["new_name"]})
        elif op == "move_library_section":
            auth.update_library_section(sid, {"parent_id": plan["new_parent"],
                                              "ord": len(_siblings(library.tree(), plan["new_parent"] or ""))})
        else:
            _need_deleted_column(auth)
            for c in plan["removed_from_class_assignments"]:   # first the classes, so none keeps pointing at it
                row = next((x for x in auth.classes(True) if x.get("id") == c["id"]), None)
                if row is None or sid not in (row.get("library_sections") or []):
                    continue
                after = teacher_operations._normalized_row(
                    {**row, "library_sections": [s for s in row["library_sections"] if s != sid]})
                auth.save_class(row["id"], after["name"], after["emails"], after["nicknames"], after["lessons"],
                                after["homeworks"], after["dailies"], after["subject"], teachers=after["teachers"],
                                library_sections=after["library_sections"],
                                **({"meetings": after["meetings"]} if after.get("meetings") or row.get("meetings") else {}))
            auth.update_library_section(sid, {"deleted": True})
    except ClassConflict as exc:
        raise LibraryError("כבר יש מדור באותו שם באותו מקום") from exc
    except (AuthUnavailable, KeyError) as exc:
        raise LibraryUnavailable(f"לא ניתן לשמור את השינוי: {exc}") from exc
    library.refresh(auth, fresh=True, strict=True)
    return {"section": sid, "section_name": library.label(sid) if library.has_node(sid) else None,
            "before": plan["before"], "after": plan["after"], "videos_affected": plan["videos_affected"],
            "sub_sections_affected": plan["sub_sections_affected"]}
