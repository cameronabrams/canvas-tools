"""Bulk grade upload from a CSV: match students, diff against Canvas, apply.

The plan is always computed and shown first; nothing is written without
apply=True, and changing a grade Canvas already holds also needs
overwrite=True. Grades go through the asynchronous update_grades endpoint,
then are read back from Canvas and compared with what was sent.
"""

import csv
import re
import time
from dataclasses import dataclass, field

from .client import CanvasError
from .export import STUDENT, TEST_STUDENT

MATCH_FIELDS = ("canvas_id", "sis_user_id", "login_id", "email")
BATCH = 100


class GradeUploadError(Exception):
    pass


def normalize_id(value):
    """Compare IDs loosely: trim, casefold, and drop leading zeros from numbers."""
    v = str(value or "").strip().casefold()
    if v.isdigit():
        v = v.lstrip("0") or "0"
    return v


def read_csv(path):
    """Header and data rows, skipping the "Points Possible" row of Canvas exports."""
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        header = [h for h in (reader.fieldnames or []) if h]
        rows = [r for r in reader
                if not str(next(iter(r.values()), "")).strip().startswith("Points Possible")]
    return header, rows


def parse_score(cell):
    """('skip'|'excuse'|'grade'|'invalid', value) for one CSV cell."""
    v = str(cell or "").strip()
    if not v:
        return "skip", None
    if v.upper() == "EX":
        return "excuse", None
    try:
        return "grade", float(v)
    except ValueError:
        return "invalid", v


def fetch_roster(canvas, course, include_test_student=False):
    """{canvas user id: {name, canvas_id, sis_user_id, login_id, email}}."""
    wanted = {STUDENT, TEST_STUDENT} if include_test_student else {STUDENT}
    roster = {}
    for e in canvas.get_all(f"{course}/enrollments", {"state[]": ["active", "invited"]}):
        if e.get("type") not in wanted:
            continue
        u = e.get("user", {})
        roster[e["user_id"]] = {
            "name": u.get("sortable_name") or u.get("name", ""),
            "canvas_id": str(e["user_id"]),
            "sis_user_id": u.get("sis_user_id") or "",
            "login_id": u.get("login_id") or "",
            "email": "",
        }
    for u in canvas.get_all(f"{course}/users", {"enrollment_type[]": ["student"], "include[]": ["email"]}):
        if u["id"] in roster:
            roster[u["id"]]["email"] = u.get("email") or ""
    return roster


def choose_match(header, rows, roster, score_column, id_column=None, match=None):
    """Pick the (CSV column, Canvas field) pair that matches the most students."""
    columns = [id_column] if id_column else [h for h in header if h != score_column]
    fields = [match] if match else list(MATCH_FIELDS)
    best = (0, None, None)
    for col in columns:
        values = {normalize_id(r.get(col)) for r in rows} - {""}
        for f in fields:
            known = {normalize_id(s[f]) for s in roster.values()} - {""}
            n = len(values & known)
            if n > best[0]:
                best = (n, col, f)
    if not best[1]:
        raise GradeUploadError(
            "no CSV column matches any student's Canvas ID, SIS ID, login ID or email; "
            "name them with --id-column and --match"
        )
    return best[1], best[2]


def resolve_assignment(canvas, course, assignment, score_column):
    if not assignment:
        m = re.search(r"\((\d+)\)\s*$", score_column)
        if not m:
            raise GradeUploadError(
                f'cannot tell the assignment from column "{score_column}"; pass --assignment '
                "(an ID or exact name), or use a Canvas-style \"Name (id)\" column"
            )
        assignment = m[1]
    if str(assignment).isdigit():
        return canvas.get(f"{course}/assignments/{assignment}")
    found = [a for a in canvas.get_all(f"{course}/assignments", {"search_term": assignment})
             if a["name"] == assignment]
    if len(found) != 1:
        raise GradeUploadError(f'{len(found)} assignments are named exactly "{assignment}"; use its ID')
    return found[0]


@dataclass
class Plan:
    assignment: dict
    id_column: str
    match: str
    actions: list = field(default_factory=list)    # (kind, uid, name, old, new, comment)
    unmatched: list = field(default_factory=list)  # (row number, id value)
    invalid: list = field(default_factory=list)    # (row number, name, cell)
    duplicates: list = field(default_factory=list) # names
    out_of_range: list = field(default_factory=list)  # (row number, name, score, why): blocks apply
    from_percent: bool = False                     # CSV scores were percents, converted to points
    matched: int = 0                               # CSV rows matched to a student
    rows: int = 0                                  # CSV rows with an ID
    missing: int = 0                               # students with no CSV row
    warnings: list = field(default_factory=list)
    rows_by_uid: dict = field(default_factory=dict)  # matched student -> their CSV row
    names: dict = field(default_factory=dict)        # matched student -> name
    comments: dict = field(default_factory=dict)     # matched student -> CSV comment

    def writes(self, overwrite):
        kinds = {"new", "excuse"} | ({"change"} if overwrite else set())
        return [a for a in self.actions if a[0] in kinds]


def _same(old, new):
    if isinstance(old, (int, float)) and isinstance(new, (int, float)):
        return float(old) == float(new)
    return old == new


def _current(sub):
    if sub is None:
        return None
    if sub.get("excused"):
        return "EX"
    return sub.get("score")


def build_plan(canvas, course_id, csv_path, score_column, assignment=None, id_column=None,
               match=None, comment_column=None, include_test_student=False, file_column=None,
               from_percent=False, allow_over=False):
    """allow_over: scores above points_possible (extra credit) are allowed, not refused.
    from_percent: the CSV holds percents; each becomes percent * points_possible / 100."""
    course = f"courses/{course_id}"
    header, rows = read_csv(csv_path)
    for col in filter(None, [score_column, id_column, comment_column, file_column]):
        if col not in header:
            raise GradeUploadError(f'no column "{col}" in {csv_path}; columns are: {", ".join(header)}')
    if not score_column and not assignment:
        raise GradeUploadError("without --score-column, name the assignment with --assignment")
    a = resolve_assignment(canvas, course, assignment, score_column)
    roster = fetch_roster(canvas, course, include_test_student)
    id_column, match = choose_match(header, rows, roster, score_column, id_column, match)
    plan = Plan(assignment=a, id_column=id_column, match=match, from_percent=from_percent)
    points = a.get("points_possible")
    if from_percent and not points:
        raise GradeUploadError(f'--from-percent needs points possible, and "{a["name"]}" has '
                               f"{_fmt(points)}; set them in Canvas first")

    lookup = {}
    for uid, s in roster.items():
        if s[match]:
            lookup.setdefault(normalize_id(s[match]), []).append(uid)
    current = {s["user_id"]: s for s in canvas.get_all(f"{course}/assignments/{a['id']}/submissions")}

    wanted = {}  # uid -> (kind, value, comment, row number)
    seen = {}
    for n, row in enumerate(rows, start=2):
        key = normalize_id(row.get(id_column))
        if not key:
            continue
        plan.rows += 1
        uids = lookup.get(key, [])
        if len(uids) != 1:
            plan.unmatched.append((n, row.get(id_column)))
            continue
        uid = uids[0]
        plan.matched += 1
        kind, value = parse_score(row.get(score_column)) if score_column else ("skip", None)
        comment = (row.get(comment_column) or "").strip() if comment_column else ""
        plan.rows_by_uid.setdefault(uid, row)
        plan.names[uid] = roster[uid]["name"]
        if comment:
            plan.comments.setdefault(uid, comment)
        if kind == "invalid":
            plan.invalid.append((n, roster[uid]["name"], value))
            continue
        if kind == "grade":
            name = roster[uid]["name"]
            if from_percent:
                if value > 100 and not allow_over:
                    plan.out_of_range.append((n, name, value, "is more than 100%"))
                value = round(value * points / 100, 2)
            if value < 0:
                plan.out_of_range.append((n, name, value, "is negative"))
            elif points is not None and value > points and not allow_over and not from_percent:
                plan.out_of_range.append((n, name, value, f"is more than the assignment's {points:g} points"
                                          " (a percent? see --from-percent; extra credit: --allow-over)"))
        if uid in seen and seen[uid] != (kind, value):
            plan.duplicates.append(roster[uid]["name"])
            wanted.pop(uid, None)
            continue
        seen[uid] = (kind, value)
        if kind != "skip" or comment:
            wanted[uid] = (kind, value, comment)

    for uid, (kind, value, comment) in sorted(wanted.items(), key=lambda kv: roster[kv[0]]["name"]):
        name = roster[uid]["name"]
        old = _current(current.get(uid))
        new = "EX" if kind == "excuse" else value
        if kind == "skip":
            plan.actions.append(("comment", uid, name, old, old, comment))
            continue
        if _same(old, new):
            plan.actions.append(("comment" if comment else "same", uid, name, old, new, comment))
            continue
        if kind == "excuse":
            label = "excuse" if old is None else "change"
        else:
            label = "new" if old is None else "change"
        plan.actions.append((label, uid, name, old, new, comment))

    plan.missing = len(set(roster) - set(seen))
    if not a.get("published", True):
        plan.warnings.append("the assignment is unpublished; Canvas rejects grades for it until it is published")
    if a.get("post_manually"):
        plan.warnings.append("this assignment posts grades manually: students will not see them until you post")
    return plan


def _fmt(v):
    if v is None:
        return "-"
    return f"{v:g}" if isinstance(v, float) else str(v)


def show_plan(plan, overwrite, say=print):
    a = plan.assignment
    say(f'Assignment {a["id"]}: {a["name"]} ({_fmt(a.get("points_possible"))} pts)')
    if plan.from_percent:
        say(f'Scores in the CSV are percents, converted to points: percent x {_fmt(a.get("points_possible"))} / 100')
    say(f'Matching CSV column "{plan.id_column}" to Canvas {plan.match}: '
        f"{plan.matched} of {plan.rows} rows matched")
    counts = {}
    for act in plan.actions:
        counts[act[0]] = counts.get(act[0], 0) + 1
    for kind in ("new", "excuse", "change", "comment"):
        for k, _, name, old, new, comment in plan.actions:
            if k != kind:
                continue
            blocked = kind == "change" and not overwrite
            note = f'  + comment "{comment}"' if comment else ""
            mark = "  (needs --overwrite)" if blocked else ""
            say(f"  {kind:<7} {name:<30} {_fmt(old):>6} -> {_fmt(new)}{note}{mark}")
    summary = ", ".join(f"{counts[k]} {k}" for k in ("new", "excuse", "change", "comment", "same") if k in counts)
    say(f"Summary: {summary or 'nothing to do'}")
    for n, value in plan.unmatched:
        say(f"  unmatched: CSV row {n}, {plan.id_column} = {value!r}")
    for n, name, cell in plan.invalid:
        say(f"  invalid:   CSV row {n}, {name}: {cell!r} is not a number of points or EX")
    for n, name, value, why in plan.out_of_range:
        say(f"  refused:   CSV row {n}, {name}: {value:g} {why}")
    for name in plan.duplicates:
        say(f"  conflict:  {name} has several rows with different scores; skipped")
    if plan.missing:
        say(f"  {plan.missing} enrolled student(s) have no row or no ID in the CSV; their grades are untouched")
    for w in plan.warnings:
        say(f"  warning:   {w}")


def _grade_data(actions):
    data = {}
    for kind, uid, _, _, new, comment in actions:
        if new == "EX":
            data[f"grade_data[{uid}][excuse]"] = True
        elif kind != "comment":
            data[f"grade_data[{uid}][posted_grade]"] = _fmt(new)
        if comment:
            data[f"grade_data[{uid}][text_comment]"] = comment
    return data


def wait_for(canvas, progress, timeout=600, sleep=time.sleep):
    waited, delay = 0.0, 1.0
    while progress.get("workflow_state") in ("queued", "running"):
        if waited >= timeout:
            raise GradeUploadError(f"Canvas job {progress.get('id')} still running after {timeout:.0f}s; "
                                   f"check {progress.get('url')}")
        sleep(delay)
        waited += delay
        delay = min(delay * 1.5, 10)
        progress = canvas.get(f"progress/{progress['id']}")
    if progress.get("workflow_state") != "completed":
        raise GradeUploadError(f"Canvas job {progress.get('id')} {progress.get('workflow_state')}: "
                               f"{progress.get('message')}")
    return progress


def apply_plan(canvas, course_id, plan, overwrite=False, say=print, sleep=time.sleep):
    """Send the writes, wait for Canvas, and read back. Returns the mismatches."""
    course = f"courses/{course_id}"
    aid = plan.assignment["id"]
    writes = plan.writes(overwrite) + [a for a in plan.actions if a[0] == "comment"]
    if not writes:
        say("Nothing to write.")
        return []
    for i in range(0, len(writes), BATCH):
        batch = writes[i:i + BATCH]
        progress = canvas.post(f"{course}/assignments/{aid}/submissions/update_grades", _grade_data(batch))
        wait_for(canvas, progress, sleep=sleep)
        say(f"  sent {i + len(batch)} of {len(writes)}")

    current = {s["user_id"]: s for s in canvas.get_all(f"{course}/assignments/{aid}/submissions")}
    mismatches = []
    for kind, uid, name, _, new, _ in writes:
        if kind == "comment":
            continue
        got = _current(current.get(uid))
        if not _same(got, new):
            mismatches.append((name, new, got))
    if mismatches:
        for name, new, got in mismatches:
            say(f"  MISMATCH {name}: sent {_fmt(new)}, Canvas has {_fmt(got)}")
    else:
        say(f"Verified: Canvas now holds all {sum(1 for w in writes if w[0] != 'comment')} grade(s) sent.")
    return mismatches
