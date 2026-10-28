"""canvas-tools course show: a read-only look at one course's current state.

GET only. Nothing sensitive is printed: no token, no file or download URLs
(Canvas signs those), and no student names, only counts. Teacher, TA and
designer names are shown.
"""

import json
import re
from datetime import datetime
from html.parser import HTMLParser
from zoneinfo import ZoneInfo

SETTINGS = ("show_announcements_on_home_page", "restrict_student_past_view",
            "restrict_student_future_view", "hide_final_grades", "syllabus_course_summary",
            "default_due_time", "allow_student_discussion_topics", "allow_student_forum_attachments",
            "lock_all_announcements")
STAFF_ROLES = ("TeacherEnrollment", "TaEnrollment", "DesignerEnrollment")
ENROLLMENT_STATES = ["active", "invited", "creation_pending", "inactive", "completed"]
TAB_VISIBILITY = {"public": "everyone", "members": "course members", "admins": "teachers only", "none": "nobody"}


def fetch(canvas, course_id):
    """The course's state as a plain dict, ready for JSON or show()."""
    cid = course_id
    c = canvas.get(f"courses/{cid}", {"include[]": ["syllabus_body", "term", "grading_scheme"]})
    settings = canvas.get(f"courses/{cid}/settings") or {}
    pages = canvas.get_all(f"courses/{cid}/pages")
    groups = canvas.get_all(f"courses/{cid}/assignment_groups")
    group_names = {g["id"]: g["name"] for g in groups}
    modules = canvas.get_all(f"courses/{cid}/modules", {"include[]": ["items"]})
    for m in modules:
        if "items" not in m:   # Canvas leaves items out of a module with too many
            m["items"] = canvas.get_all(f"courses/{cid}/modules/{m['id']}/items")
    enrollments = canvas.get_all(f"courses/{cid}/enrollments", {"state[]": ENROLLMENT_STATES})
    counts, staff = {}, {}
    for e in enrollments:
        # Student View's Test Student has role StudentEnrollment but its own type.
        role = "Test Student" if e.get("type") == "StudentViewEnrollment" else e.get("role") or e.get("type")
        state = e.get("enrollment_state")
        counts.setdefault(role, {})
        counts[role][state] = counts[role].get(state, 0) + 1
        if e.get("type") in STAFF_ROLES:
            staff.setdefault(role, set()).add((e.get("user") or {}).get("name") or f"user {e.get('user_id')}")
    folders = canvas.get_all(f"courses/{cid}/folders")
    return {
        "course": {
            "id": c["id"], "name": c.get("name"), "course_code": c.get("course_code"),
            "workflow_state": c.get("workflow_state"), "default_view": c.get("default_view"),
            "term": (c.get("term") or {}).get("name"),
            "start_at": c.get("start_at"), "end_at": c.get("end_at"), "time_zone": c.get("time_zone"),
            "apply_assignment_group_weights": c.get("apply_assignment_group_weights"),
            "grading_standard": _grading_standard(canvas, c),
            "front_page": next((p["title"] for p in pages if p.get("front_page")), None),
        },
        "settings": {k: settings[k] for k in SETTINGS if k in settings},
        "tabs": [{"position": t.get("position"), "label": t.get("label"), "id": t.get("id"),
                  "hidden": bool(t.get("hidden")), "visibility": t.get("visibility")}
                 for t in sorted(canvas.get_all(f"courses/{cid}/tabs"), key=lambda t: t.get("position") or 0)],
        "sections": [{"name": s.get("name"), "students": s.get("total_students")}
                     for s in canvas.get_all(f"courses/{cid}/sections", {"include[]": ["total_students"]})],
        "enrollments": counts,
        "staff": {role: sorted(names) for role, names in staff.items()},
        "modules": [{"name": m["name"], "position": m.get("position"), "published": m.get("published"),
                     "items": [{"type": i.get("type"), "title": i.get("title"), "published": i.get("published"),
                                "indent": i.get("indent", 0)} for i in m["items"]]}
                    for m in sorted(modules, key=lambda m: m.get("position") or 0)],
        "pages": [{"title": p["title"], "published": p.get("published"), "front_page": bool(p.get("front_page"))}
                  for p in sorted(pages, key=lambda p: p["title"].lower())],
        "assignment_groups": [{"name": g["name"], "position": g.get("position"), "weight": g.get("group_weight")}
                              for g in sorted(groups, key=lambda g: g.get("position") or 0)],
        "assignments": [{"name": a["name"], "group": group_names.get(a.get("assignment_group_id")),
                         "points": a.get("points_possible"), "due_at": a.get("due_at"),
                         "submission_types": a.get("submission_types") or [], "published": a.get("published")}
                        for a in _assignments(canvas, cid, groups)],
        "folders": _folders(folders),
        "syllabus": html_to_text(c.get("syllabus_body") or ""),
    }


def _folders(folders):
    return [{"path": f.get("full_name", "").removeprefix("course files").lstrip("/") or "/",
             "files": f.get("files_count", 0), "folders": f.get("folders_count", 0),
             "locked": bool(f.get("locked")), "hidden": bool(f.get("hidden"))}
            for f in sorted(folders, key=lambda f: f.get("full_name", ""))]


def _assignments(canvas, cid, groups):
    """Assignments in gradebook order: by group, then position within it."""
    order = {g["id"]: i for i, g in enumerate(sorted(groups, key=lambda g: g.get("position") or 0))}
    items = canvas.get_all(f"courses/{cid}/assignments")
    return sorted(items, key=lambda a: (order.get(a.get("assignment_group_id"), len(order)), a.get("position") or 0))


def _grading_standard(canvas, c):
    """The scheme in effect, or None when the course has none.

    include[]=grading_scheme gives the scale even for an account-level scheme,
    which a teacher can't read by id (drexel.instructure.com, 2026-10: 403/404).
    Only course-level schemes have a name we can look up.
    """
    standard_id = c.get("grading_standard_id")
    if standard_id is None:
        return None
    scale = [[name, value] for name, value in c.get("grading_scheme") or []]
    for s in canvas.get_all(f"courses/{c['id']}/grading_standards"):
        if s.get("id") == standard_id:
            return {"id": standard_id, "name": s.get("title"), "scale": scale}
    return {"id": standard_id, "name": "Canvas default" if standard_id == 0 else "an account-level scheme",
            "scale": scale}


class _Text(HTMLParser):
    BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "table", "ul", "ol", "hr"}

    def __init__(self):
        super().__init__()
        self.out, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        elif tag == "li":
            self.out.append("\n- ")
        elif tag in ("td", "th"):
            self.out.append(" ")
        elif tag in self.BLOCK:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip = max(0, self.skip - 1)
        elif tag in self.BLOCK:
            self.out.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.out.append(re.sub(r"\s+", " ", data))


def html_to_text(html):
    p = _Text()
    p.feed(html)
    p.close()
    lines = [line.strip() for line in "".join(p.out).replace("\xa0", " ").splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _when(iso, zone):
    if not iso:
        return "-"
    t = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    if zone:
        t = t.astimezone(zone)
    return t.strftime("%a %Y-%m-%d %H:%M")


def _yes(v):
    return "yes" if v else "no"


def show(state, say=print):
    c = state["course"]
    try:
        zone = ZoneInfo(c["time_zone"]) if c.get("time_zone") else None
    except (KeyError, ValueError):
        zone = None
    say(f"Course {c['id']}: {c['name']}  ({c.get('course_code')})")
    gs = c["grading_standard"]
    scale = ", ".join(f"{n} {v * 100:g}%" for n, v in gs["scale"]) if gs and gs.get("scale") else ""
    for label, value in [
        ("state", c["workflow_state"]), ("term", c.get("term") or "-"), ("home view", c["default_view"]),
        ("dates", f"{_when(c['start_at'], zone)} .. {_when(c['end_at'], zone)}"),
        ("time zone", c.get("time_zone") or "-"),
        ("grading scheme", (gs["name"] + (f": {scale}" if scale else "")) if gs else "none (scores only)"),
        ("group weights", _yes(c["apply_assignment_group_weights"])),
        ("front page", c["front_page"] or "-"),
    ]:
        say(f"  {label:<16}{value}")

    say("\nSettings")
    for k, v in state["settings"].items():
        say(f"  {k:<34}{json.dumps(v)}")

    say("\nNavigation")
    for t in state["tabs"]:
        seen = "hidden" if t["hidden"] else TAB_VISIBILITY.get(t.get("visibility"), t.get("visibility") or "")
        say(f"  {t['position'] or '':>3}  {t['label']:<32} {seen}")

    say("\nSections")
    for s in state["sections"]:
        say(f"  {s['name']:<40}{s['students'] if s['students'] is not None else '?'} students")
    say("\nEnrollments")
    for role, by_state in sorted(state["enrollments"].items()):
        say(f"  {role:<24}" + ", ".join(f"{n} {st}" for st, n in sorted(by_state.items())))
    for role, names in sorted(state["staff"].items()):
        say(f"  {role.removesuffix('Enrollment') + ':':<24}{', '.join(names)}")

    say(f"\nModules ({len(state['modules'])})")
    for m in state["modules"]:
        say(f"  {_pub(m['published'])}  {m['name']}")
        for i in m["items"]:
            say(f"      {_pub(i['published'])}  {i['type']:<14}{'  ' * (i['indent'] or 0)}{i['title']}")

    say(f"\nPages ({len(state['pages'])})")
    for p in state["pages"]:
        say(f"  {_pub(p['published'])}  {p['title']}" + ("  (front page)" if p["front_page"] else ""))

    say(f"\nAssignment groups ({len(state['assignment_groups'])})")
    for g in state["assignment_groups"]:
        say(f"  {g['weight'] or 0:>6g}%  {g['name']}")

    say(f"\nAssignments ({len(state['assignments'])})")
    for a in state["assignments"]:
        pts = "-" if a["points"] is None else f"{a['points']:g}"
        say(f"  {_pub(a['published'])}  {pts:>5} pts  due {_when(a['due_at'], zone):<20}  "
            f"{a['name']}  [{a['group'] or '?'}; {', '.join(a['submission_types']) or 'none'}]")

    n_files = sum(f["files"] for f in state["folders"])
    say(f"\nFiles: {n_files} in {len(state['folders'])} folders")
    for f in state["folders"]:
        flag = " (unpublished)" if f["locked"] else " (hidden)" if f["hidden"] else ""
        say(f"  {f['files']:>4} files  {f['path']}{flag}")

    say("\nSyllabus (as text)")
    if state["syllabus"]:
        for line in state["syllabus"].splitlines():
            say(f"  {line}".rstrip())
    else:
        say("  (empty)")


def _pub(published):
    return "published  " if published else "unpublished"
