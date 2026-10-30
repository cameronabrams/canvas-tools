"""grades rollup: copy same-named assignment scores from source courses into target courses.

Built for lab-section courses feeding lecture courses: each student's score
in a lab course is written to the same-named assignment in whichever target
course they are in. Students are matched by Canvas user ID, which is the
same person in every course on one Canvas. A blank source score is never
written; changing a score the target already holds needs overwrite=True.
Writes and read-back go through grades.apply_plan.
"""

import fnmatch

from .export import STUDENT
from .grades import Plan, _current, _fmt, _same

STATES = ["active", "invited", "creation_pending"]


class RollupError(Exception):
    pass


def _students(canvas, cid):
    """{user id: name} for the course's students (not the Test Student)."""
    return {e["user_id"]: (e.get("user") or {}).get("sortable_name") or (e.get("user") or {}).get("name", "")
            for e in canvas.get_all(f"courses/{cid}/enrollments", {"state[]": STATES, "type[]": [STUDENT]})
            if e.get("type") == STUDENT}


def _scores(canvas, cid, assignments):
    """{(user id, assignment id): score, "EX" or None} for these assignments."""
    if not assignments:
        return {}
    subs = canvas.get_all(f"courses/{cid}/students/submissions",
                          {"student_ids[]": "all", "assignment_ids[]": [a["id"] for a in assignments]})
    return {(s["user_id"], s["assignment_id"]): _current(s) for s in subs}


def build(canvas, sources, targets, patterns):
    """The plans (one per target course and assignment) and the problems found."""
    if set(sources) & set(targets):
        raise RollupError("a course can't be both a source and a target")
    courses, names = {}, set()
    for cid in [*sources, *targets]:
        c = canvas.get(f"courses/{cid}")
        assignments = {a["name"]: a for a in canvas.get_all(f"courses/{cid}/assignments")}
        courses[cid] = {"code": c.get("course_code", ""), "students": _students(canvas, cid),
                        "assignments": assignments}
        if cid in targets:
            names |= {n for n in assignments if any(fnmatch.fnmatchcase(n, p) for p in patterns)}
    unmatched = [p for p in patterns if not any(fnmatch.fnmatchcase(n, p) for n in names)]
    if unmatched:
        raise RollupError(f"no assignment in the target courses matches: {', '.join(unmatched)}")
    names = sorted(names)
    problems, warnings = [], []

    # Who is where.
    home = {}                                     # user id -> target course
    for cid in targets:
        for uid in courses[cid]["students"]:
            home.setdefault(uid, []).append(cid)
    labs = {}
    for cid in sources:
        for uid in courses[cid]["students"]:
            labs.setdefault(uid, []).append(cid)
    name_of = {uid: n for c in courses.values() for uid, n in c["students"].items()}
    for uid, where in sorted(home.items(), key=lambda kv: name_of[kv[0]]):
        if len(where) > 1:
            problems.append(f"in more than one target course ({', '.join(map(str, where))}), skipped: {name_of[uid]}")
        if uid not in labs:
            problems.append(f"in {where[0]} but in no source course: {name_of[uid]}")
    for uid, where in sorted(labs.items(), key=lambda kv: name_of[kv[0]]):
        if uid not in home:
            problems.append(f"in source {', '.join(map(str, where))} but in no target course: {name_of[uid]}")

    # What each source says.
    wanted, clash = {}, set()                     # (uid, name) -> (value, source course)
    for cid in sources:
        have = {n: courses[cid]["assignments"][n] for n in names if n in courses[cid]["assignments"]}
        by_id = {a["id"]: n for n, a in have.items()}
        for (uid, aid), value in _scores(canvas, cid, list(have.values())).items():
            if value is None or uid not in courses[cid]["students"]:
                continue                          # blank: never written
            key = (uid, by_id[aid])
            if key in clash:
                continue
            if key in wanted and not _same(wanted[key][0], value):
                problems.append(f'different scores for "{by_id[aid]}" in {wanted[key][1]} and {cid}, '
                                f"skipped: {name_of[uid]}")
                clash.add(key)
                del wanted[key]
            elif key not in wanted:
                wanted[key] = (value, cid)

    plans = []
    for tid in targets:
        target = courses[tid]
        current = _scores(canvas, tid, [target["assignments"][n] for n in names if n in target["assignments"]])
        for name in names:
            a = target["assignments"].get(name)
            if a is None:
                warnings.append(f'{tid} has no assignment "{name}"')
                continue
            points = {courses[s]["assignments"][name].get("points_possible")
                      for s in sources if name in courses[s]["assignments"]}
            if points - {a.get("points_possible")}:
                warnings.append(f'"{name}" is worth {_fmt(a.get("points_possible"))} pts in {tid} but '
                                f"{', '.join(_fmt(p) for p in sorted(points, key=str))} in a source; skipped")
                continue
            plan = Plan(assignment=a, id_column="", match="canvas_id")
            for uid in sorted(target["students"], key=lambda u: name_of[u]):
                if len(home.get(uid, [])) != 1:
                    continue
                new, src = wanted.get((uid, name), (None, None))
                old = current.get((uid, a["id"]))
                if new is None:
                    if old is not None:
                        plan.missing += 1           # target has a score, sources have none: left alone
                    continue
                if _same(old, new):
                    kind = "same"
                elif new == "EX":
                    kind = "excuse" if old is None else "change"
                else:
                    kind = "new" if old is None else "change"
                plan.actions.append((kind, uid, f"{name_of[uid]} (from {src})", old, new, ""))
            if not a.get("published", True) and plan.writes(True):
                warnings.append(f'"{name}" is unpublished in {tid}; Canvas rejects grades until it is published')
            plans.append((tid, target["code"], plan))
    return plans, problems, warnings


def show(plans, problems, warnings, overwrite, say=print):
    totals = {}
    for tid, code, plan in plans:
        a = plan.assignment
        counts = {}
        for act in plan.actions:
            counts[act[0]] = counts.get(act[0], 0) + 1
            totals[act[0]] = totals.get(act[0], 0) + 1
        moving = [act for act in plan.actions if act[0] != "same"]
        if not moving:
            continue
        say(f'{tid} {code}: {a["name"]} ({_fmt(a.get("points_possible"))} pts)')
        for kind, _, name, old, new, _ in moving:
            mark = "  (needs --overwrite)" if kind == "change" and not overwrite else ""
            say(f"  {kind:<7} {name:<40} {_fmt(old):>6} -> {_fmt(new)}{mark}")
        if plan.missing:
            say(f"  {plan.missing} score(s) here with nothing in the source courses: left alone")
    summary = ", ".join(f"{totals[k]} {k}" for k in ("new", "excuse", "change", "same") if k in totals)
    say(f"Summary: {summary or 'no scores in the source courses yet'}")
    for p in problems:
        say(f"  problem: {p}")
    for w in warnings:
        say(f"  warning: {w}")
