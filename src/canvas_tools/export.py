"""Read-only gradebook export: a raw JSON snapshot plus a gradebook CSV.

Canvas has no gradebook-export endpoint, so the snapshot is assembled from
assignments, enrollments (which carry the course grades), submissions and
custom gradebook columns. Nothing here writes to Canvas.
"""

import csv
import json
from datetime import datetime, timezone
from pathlib import Path


STUDENT = "StudentEnrollment"
# Canvas's Student View "Test Student". The REST docs do not list this type, so
# enrollments are fetched unfiltered and sorted here rather than asked for by type.
TEST_STUDENT = "StudentViewEnrollment"

SUBMISSION_PARAMS = {"grouped": True, "include[]": ["submission_comments", "rubric_assessment"]}


def fetch_gradebook(canvas, course_id, include_test_student=False):
    """Everything a gradebook backup needs, as plain JSON-able data."""
    course = f"courses/{course_id}"
    wanted = {STUDENT, TEST_STUDENT} if include_test_student else {STUDENT}
    snapshot = {
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "base_url": canvas.base_url,
        "course": canvas.get(course, {"include[]": ["term", "total_students"]}),
        "sections": canvas.get_all(f"{course}/sections"),
        "assignment_groups": canvas.get_all(f"{course}/assignment_groups"),
        "assignments": canvas.get_all(f"{course}/assignments", {"include[]": ["all_dates"]}),
        "enrollments": [
            e for e in canvas.get_all(
                f"{course}/enrollments", {"state[]": ["active", "completed", "inactive", "invited"]}
            )
            if e.get("type") in wanted
        ],
        "submissions": canvas.get_all(
            f"{course}/students/submissions", dict(SUBMISSION_PARAMS, **{"student_ids[]": ["all"]})
        ),
        "custom_columns": [],
    }
    # "all" may leave out the test student; ask for anyone missing by ID.
    have = {g["user_id"] for g in snapshot["submissions"]}
    missing = sorted({e["user_id"] for e in snapshot["enrollments"]} - have)
    if missing:
        snapshot["submissions"] += canvas.get_all(
            f"{course}/students/submissions",
            dict(SUBMISSION_PARAMS, **{"student_ids[]": [str(m) for m in missing]}),
        )
    for column in canvas.get_all(f"{course}/custom_gradebook_columns"):
        column["data"] = canvas.get_all(f"{course}/custom_gradebook_columns/{column['id']}/data")
        snapshot["custom_columns"].append(column)
    return snapshot


def _cell(submission):
    if submission is None:
        return ""
    if submission.get("excused"):
        return "EX"
    score = submission.get("score")
    return "" if score is None else score


def gradebook_rows(snapshot):
    """Rows for a CSV in the shape of Canvas's own gradebook export.

    Row 1 is the header, row 2 is points possible, then one row per student.
    Assignment columns are headed "Name (id)" as Canvas does it.
    """
    # Canvas orders the gradebook by assignment group, then position within the group.
    group_pos = {g["id"]: g.get("position") or 0 for g in snapshot["assignment_groups"]}
    assignments = sorted(snapshot["assignments"], key=lambda a: (
        group_pos.get(a.get("assignment_group_id"), 0), a.get("position") or 0, a["id"]))
    sections = {s["id"]: s["name"] for s in snapshot["sections"]}
    columns = [c for c in snapshot["custom_columns"] if not c.get("hidden")]
    column_data = {
        c["id"]: {d["user_id"]: d.get("content", "") for d in c["data"]} for c in columns
    }
    by_user = {}
    for group in snapshot["submissions"]:
        by_user[group["user_id"]] = {s["assignment_id"]: s for s in group.get("submissions", [])}

    # One row per student even if enrolled in several sections.
    students = {}
    for e in snapshot["enrollments"]:
        uid = e["user_id"]
        row = students.setdefault(uid, {"enrollment": e, "sections": []})
        name = sections.get(e.get("course_section_id"))
        if name and name not in row["sections"]:
            row["sections"].append(name)

    header = ["Student", "ID", "SIS User ID", "SIS Login ID", "Section"]
    header += [c["title"] for c in columns]
    header += [f"{a['name']} ({a['id']})" for a in assignments]
    header += ["Current Score", "Final Score", "Current Grade", "Final Grade"]

    points = ["Points Possible", "", "", "", ""] + [""] * len(columns)
    points += [a.get("points_possible") if a.get("points_possible") is not None else "" for a in assignments]
    points += [""] * 4

    rows = [header, points]
    for uid, info in sorted(
        students.items(), key=lambda kv: kv[1]["enrollment"].get("user", {}).get("sortable_name", "")
    ):
        e = info["enrollment"]
        user = e.get("user", {})
        grades = e.get("grades", {})
        subs = by_user.get(uid, {})
        row = [
            user.get("sortable_name") or user.get("name", ""),
            uid,
            user.get("sis_user_id") or "",
            user.get("login_id") or "",
            ", ".join(info["sections"]),
        ]
        row += [column_data[c["id"]].get(uid, "") for c in columns]
        row += [_cell(subs.get(a["id"])) for a in assignments]
        row += [
            grades.get("current_score", ""),
            grades.get("final_score", ""),
            grades.get("current_grade") or "",
            grades.get("final_grade") or "",
        ]
        rows.append(row)
    return rows


def write_export(snapshot, out_dir):
    """Write snapshot.json and gradebook.csv under out_dir; return the directory."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "snapshot.json").write_text(json.dumps(snapshot, indent=2))
    with open(out / "gradebook.csv", "w", newline="") as f:
        csv.writer(f).writerows(gradebook_rows(snapshot))
    return out


def default_out_dir(snapshot):
    course = snapshot["course"]
    code = (course.get("course_code") or str(course["id"])).replace("/", "-").replace(" ", "_")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return Path(f"gradebook-{code}-{stamp}")
