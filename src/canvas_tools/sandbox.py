"""Seed a sandbox course with test data, and remove it again.

Everything created is named with MARKER, so `clean` removes exactly what
`seed` made. Both refuse to touch a course that has real students: this is
for sandboxes, where the only student is Student View's Test Student.
"""

MARKER = "[sandbox]"
GROUP_NAME = "canvas-tools sandbox"

ASSIGNMENTS = [
    # name, points, what happens to the Test Student
    ("Homework 1", 10, "submit online text, then grade 8"),
    ("Homework 2", 10, "grade 9.5 with a comment, nothing submitted"),
    ("Homework 3", 10, "excuse"),
    ("Exam 1", 100, "leave ungraded"),
]


class SandboxError(Exception):
    pass


def _check_no_real_students(canvas, course):
    enrollments = canvas.get_all(f"{course}/enrollments", {"state[]": ["active", "invited", "inactive", "completed"]})
    real = [e for e in enrollments if e.get("type") == "StudentEnrollment"]
    if real:
        raise SandboxError(
            f"this course has {len(real)} real student enrollment(s); sandbox commands "
            "only run on courses whose only student is the Test Student"
        )


def _find_group(canvas, course):
    for g in canvas.get_all(f"{course}/assignment_groups", {"include[]": ["assignments"]}):
        if g["name"] == GROUP_NAME:
            return g
    return None


def seed(canvas, course_id, apply=False, say=print):
    course = f"courses/{course_id}"
    info = canvas.get(course)
    _check_no_real_students(canvas, course)
    if _find_group(canvas, course):
        raise SandboxError(f'"{GROUP_NAME}" already exists here; run sandbox clean first')

    say(f"Course {info['id']}: {info.get('name')}")
    say(f'  create assignment group "{GROUP_NAME}"')
    for name, points, _ in ASSIGNMENTS:
        say(f'  create published assignment "{MARKER} {name}" ({points} pts, online text entry)')
    say(f'  create gradebook column "{MARKER} Notes"')
    say("  get the Test Student (Canvas creates one if the course has none)")
    for name, _, action in ASSIGNMENTS:
        say(f"  Test Student, {name}: {action}")
    say("  Test Student, Notes column: \"seeded by canvas-tools\"")
    if not apply:
        say("Dry run: nothing was changed. Re-run with --apply to do this.")
        return None

    group = canvas.post(f"{course}/assignment_groups", {"name": GROUP_NAME})
    created = {}
    for name, points, _ in ASSIGNMENTS:
        a = canvas.post(f"{course}/assignments", {
            "assignment[name]": f"{MARKER} {name}",
            "assignment[points_possible]": points,
            "assignment[submission_types][]": ["online_text_entry"],
            "assignment[assignment_group_id]": group["id"],
            "assignment[published]": True,
        })
        created[name] = a
        say(f"  created assignment {a['id']}: {a['name']}")
    column = canvas.post(f"{course}/custom_gradebook_columns", {"column[title]": f"{MARKER} Notes"})
    say(f"  created column {column['id']}: {column['title']}")

    student = canvas.get(f"{course}/student_view_student")
    sid = student["id"]
    say(f"  Test Student is user {sid}")

    def grade(name, data):
        return canvas.put(f"{course}/assignments/{created[name]['id']}/submissions/{sid}", data)

    canvas.post(f"{course}/assignments/{created['Homework 1']['id']}/submissions", {
        "submission[submission_type]": "online_text_entry",
        "submission[body]": "<p>Seeded submission from canvas-tools.</p>",
        "submission[user_id]": sid,
    })
    grade("Homework 1", {"submission[posted_grade]": "8"})
    grade("Homework 2", {"submission[posted_grade]": "9.5",
                         "comment[text_comment]": "Seeded comment from canvas-tools."})
    grade("Homework 3", {"submission[excuse]": True})
    canvas.put(f"{course}/custom_gradebook_columns/{column['id']}/data/{sid}",
               {"column_data[content]": "seeded by canvas-tools"})
    say("  submitted and graded for the Test Student")
    say("Done. Export with: canvas-tools export gradebook "
        f"{course_id} --include-test-student")
    return {"group": group, "assignments": created, "column": column, "student": student}


def clean(canvas, course_id, apply=False, say=print):
    course = f"courses/{course_id}"
    info = canvas.get(course)
    _check_no_real_students(canvas, course)
    group = _find_group(canvas, course)
    assignments = [a for a in canvas.get_all(f"{course}/assignments") if a["name"].startswith(MARKER)]
    columns = [c for c in canvas.get_all(f"{course}/custom_gradebook_columns")
               if c["title"].startswith(MARKER)]

    # Deleting a group deletes whatever is in it; keep it if anything else moved in.
    doomed = {a["id"] for a in assignments}
    others = [a for a in (group or {}).get("assignments", []) if a["id"] not in doomed]

    say(f"Course {info['id']}: {info.get('name')}")
    if not (group or assignments or columns):
        say("  nothing from sandbox seed found")
        return
    for a in assignments:
        say(f"  delete assignment {a['id']}: {a['name']} (and its grades)")
    for c in columns:
        say(f"  delete gradebook column {c['id']}: {c['title']}")
    if group and others:
        say(f'  keep assignment group "{GROUP_NAME}": it also holds {len(others)} other assignment(s)')
        group = None
    elif group:
        say(f'  delete assignment group {group["id"]}: "{GROUP_NAME}"')
    if not apply:
        say("Dry run: nothing was changed. Re-run with --apply to do this.")
        return

    for a in assignments:
        canvas.delete(f"{course}/assignments/{a['id']}")
    for c in columns:
        canvas.delete(f"{course}/custom_gradebook_columns/{c['id']}")
    if group:
        canvas.delete(f"{course}/assignment_groups/{group['id']}")
    say("Done.")
