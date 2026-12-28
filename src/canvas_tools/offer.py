"""course publish / unpublish: change whole courses' workflow_state.

Publishing (event=offer) makes a course visible to its students; its
creation_pending enrollments become active. Unpublishing (event=claim) hides
it again, which Canvas allows only while no student has submitted or been
graded, so courses with submissions are refused before anything is sent.
Every change is read back.
"""

from .client import CanvasError

LIVE = "available"
HIDDEN = ("unpublished", "created", "claimed")


def _course(canvas, cid):
    return canvas.get(f"courses/{cid}", {"include[]": ["total_students"]})


def _has_submissions(canvas, cid):
    """True if any student has submitted or been graded (one row is enough)."""
    for state in ("submitted", "pending_review", "graded"):
        page = canvas.get(f"courses/{cid}/students/submissions",
                          {"student_ids[]": "all", "workflow_state": state, "per_page": 1})
        if page:
            return True
    return False


def plan(canvas, ids, publish=True):
    """[(course id, code, verb, detail)]; verb is publish, unpublish, same or refuse."""
    out = []
    for cid in dict.fromkeys(ids):
        try:
            c = _course(canvas, cid)
        except CanvasError as e:
            out.append((cid, "", "refuse", f"can't read the course: {e}"))
            continue
        code, state, n = c.get("course_code", ""), c.get("workflow_state"), c.get("total_students")
        who = f"{n} student(s)" if n is not None else "its students"
        if publish:
            if state == LIVE:
                out.append((cid, code, "same", "published"))
            elif state in HIDDEN:
                out.append((cid, code, "publish", f"{state} -> published ({who} will see it)"))
            else:
                out.append((cid, code, "refuse", f"is {state}; only an unpublished course can be published"))
        else:
            if state in HIDDEN:
                out.append((cid, code, "same", "unpublished"))
            elif state != LIVE:
                out.append((cid, code, "refuse", f"is {state}; only a published course can be unpublished"))
            elif _has_submissions(canvas, cid):
                out.append((cid, code, "refuse", "students have submitted or been graded; Canvas won't unpublish it"))
            else:
                out.append((cid, code, "unpublish", f"published -> unpublished ({who} lose access)"))
    return out


def show(steps, say=print):
    for cid, code, verb, detail in steps:
        say(f"  {cid:>6}  {code:<20} {verb:<10} {detail}")
    counts = {}
    for s in steps:
        counts[s[2]] = counts.get(s[2], 0) + 1
    say("Summary: " + ", ".join(f"{n} {v}" for v, n in counts.items()))


def apply(canvas, steps, say=print):
    """Send the changes and read every one back; returns the course IDs that did not end as intended."""
    failed = []
    for cid, code, verb, _ in steps:
        if verb not in ("publish", "unpublish"):
            continue
        try:
            canvas.put(f"courses/{cid}", {"course[event]": "offer" if verb == "publish" else "claim"})
        except CanvasError as e:
            say(f"  {cid:>6}  FAILED     {e}")
            failed.append(cid)
            continue
        state = _course(canvas, cid).get("workflow_state")
        ok = (state == LIVE) if verb == "publish" else (state in HIDDEN)
        say(f"  {cid:>6}  {'ok' if ok else 'MISMATCH':<10} {state}")
        if not ok:
            failed.append(cid)
    return failed
