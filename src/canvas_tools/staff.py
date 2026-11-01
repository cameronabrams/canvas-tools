"""canvas-tools staff: enroll or remove TAs, teachers, designers and observers from a CSV.

The CSV has course_id,login,role, one row per enrollment. Students are out
of scope. Users are found by login ID. A teacher's token can look up only
users it can already see (people who share a course with it); for anyone
else the dry run says the user is unverified, and --apply asks Canvas to
enroll by login anyway. After --apply every course is read back.
"""

import csv

from .client import CanvasError

ROLES = {"ta": "TaEnrollment", "teacher": "TeacherEnrollment", "designer": "DesignerEnrollment",
         "observer": "ObserverEnrollment"}
LIVE = ["active", "invited", "creation_pending"]


class StaffError(Exception):
    pass


def read_rows(path):
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        missing = {"course_id", "login", "role"} - set(reader.fieldnames or [])
        if missing:
            raise StaffError(f"{path}: missing column(s) {', '.join(sorted(missing))}; "
                             "the CSV needs course_id,login,role")
        rows = []
        for n, r in enumerate(reader, start=2):
            course, login, role = (r.get(k, "").strip() for k in ("course_id", "login", "role"))
            if not (course or login or role):
                continue
            rows.append({"line": n, "course": course, "login": login, "role": role.lower()})
    return rows


def lookup(canvas, login, cache):
    """(user id, name) or None. Canvas answers 404 both for no such login
    and for a user this token may not see."""
    if login not in cache:
        try:
            p = canvas.get(f"users/sis_login_id:{login}/profile")
            cache[login] = (p["id"], p.get("name", ""))
        except CanvasError as e:
            if e.status not in (401, 403, 404):
                raise
            cache[login] = None
    return cache[login]


def _existing(canvas, course, cache):
    if course not in cache:
        cache[course] = canvas.get_all(f"courses/{course}/enrollments",
                                       {"state[]": LIVE + ["inactive", "completed"], "type[]": list(ROLES.values())})
    return cache[course]


def plan(canvas, rows, removing=False):
    """One entry per row: (row, verb, detail, user id or None, current enrollment or None)."""
    users, courses, out = {}, {}, []
    for r in rows:
        bad = (not r["course"].isdigit() and "course_id must be a number") or \
              (r["role"] not in ROLES and f"role must be one of {', '.join(ROLES)}") or \
              (not r["login"] and "no login")
        if bad:
            out.append((r, "error", bad, None, None))
            continue
        found = lookup(canvas, r["login"], users)
        uid, name = found or (None, "")
        mine = [e for e in _existing(canvas, r["course"], courses)
                if uid is not None and e["user_id"] == uid and e["type"] == ROLES[r["role"]]]
        live = next((e for e in mine if e.get("enrollment_state") in LIVE), None)
        who = f"{name} ({r['login']})" if found else r["login"]
        if removing:
            if live:
                out.append((r, "remove", f"{who}, {r['role']} ({live['enrollment_state']})", uid, live))
            elif found:
                out.append((r, "same", f"{who}: not enrolled as {r['role']}", uid, None))
            else:
                out.append((r, "error", f"{r['login']}: not found", None, None))
        elif live:
            out.append((r, "same", f"{who}: already {r['role']} ({live['enrollment_state']})", uid, live))
        elif found:
            note = f" (was {mine[0]['enrollment_state']})" if mine else ""
            out.append((r, "enroll", f"{who} as {r['role']}{note}", uid, None))
        else:
            out.append((r, "unverified", f"{r['login']}: not found, or not visible to your token "
                                         "(--apply will try to enroll by login)", None, None))
    return out


def show(steps, say=print):
    for r, verb, detail, _, _ in steps:
        say(f"  {r['course'] or '?':>6}  {verb:<10} {detail}" + (f"  [CSV line {r['line']}]" if verb == "error" else ""))
    counts = {}
    for s in steps:
        counts[s[1]] = counts.get(s[1], 0) + 1
    say("Summary: " + (", ".join(f"{n} {v}" for v, n in counts.items()) or "nothing in the CSV"))


def apply(canvas, steps, task="conclude", say=print):
    """Make the changes, read back; returns the rows that did not end as intended."""
    failed = []
    for r, verb, detail, uid, cur in steps:
        course = r["course"]
        try:
            if verb in ("enroll", "unverified"):
                canvas.post(f"courses/{course}/enrollments", {
                    "enrollment[user_id]": uid if uid is not None else f"sis_login_id:{r['login']}",
                    "enrollment[type]": ROLES[r["role"]],
                    "enrollment[enrollment_state]": "active",
                    "enrollment[notify]": False,
                })
            elif verb == "remove":
                canvas.delete(f"courses/{course}/enrollments/{cur['id']}", {"task": task})
        except CanvasError as e:
            say(f"  {course:>6}  FAILED     {detail}: {e}")
            failed.append(r)
    # Read back.
    users, courses = {}, {}
    for r, verb, detail, uid, _ in steps:
        if verb not in ("enroll", "unverified", "remove") or r in failed:
            continue
        uid = uid if uid is not None else (lookup(canvas, r["login"], users) or (None,))[0]
        now = [e for e in _existing(canvas, r["course"], courses)
               if e["user_id"] == uid and e["type"] == ROLES[r["role"]] and e.get("enrollment_state") in LIVE]
        if verb == "remove":
            ok, state = not now, "removed"
        else:
            ok, state = bool(now), (now[0]["enrollment_state"] if now else "not enrolled")
        say(f"  {r['course']:>6}  {'ok' if ok else 'MISMATCH':<10} {r['login']}: {state}")
        if not ok:
            failed.append(r)
    return failed


def people(canvas, course, roles):
    """[(role, name, login, state)] for the course's non-student enrollments."""
    types = [ROLES[r] for r in roles] if roles else list(ROLES.values())
    back = {v: k for k, v in ROLES.items()}
    rows = [(back[e["type"]], (e.get("user") or {}).get("sortable_name") or (e.get("user") or {}).get("name", ""),
             (e.get("user") or {}).get("login_id") or "", e.get("enrollment_state"))
            for e in canvas.get_all(f"courses/{course}/enrollments", {"state[]": LIVE + ["inactive"], "type[]": types})
            if e["type"] in back]
    return sorted(rows)
