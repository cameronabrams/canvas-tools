import csv

from canvas_tools import cli

from fake_canvas import GOOD_TOKEN, FakeCanvas


def course_routes():
    c = "courses/42"
    student = lambda uid, name, sis: {"id": uid, "name": name, "sortable_name": name, "sis_user_id": sis, "login_id": f"{sis}@x.edu"}
    return {
        c: {"id": 42, "name": "Thermo", "course_code": "CHE 206"},
        f"{c}/sections": [{"id": 1, "name": "001"}, {"id": 2, "name": "002"}],
        f"{c}/assignment_groups": [{"id": 9, "name": "Homework", "position": 1},
                                   {"id": 8, "name": "Exams", "position": 2}],
        f"{c}/assignments": [
            {"id": 102, "name": "Exam", "position": 1, "assignment_group_id": 8, "points_possible": 100},
            {"id": 101, "name": "HW 2", "position": 2, "assignment_group_id": 9, "points_possible": 10},
            {"id": 100, "name": "HW 1", "position": 1, "assignment_group_id": 9, "points_possible": 10},
        ],
        f"{c}/enrollments": [
            {"user_id": 1, "type": "TeacherEnrollment", "course_section_id": 1, "user": student(1, "Prof", "t1")},
            {"user_id": 99, "type": "StudentViewEnrollment", "course_section_id": 1,
             "user": {"id": 99, "name": "Test Student", "sortable_name": "Student, Test"}, "grades": {}},
            {"user_id": 5, "type": "StudentEnrollment", "course_section_id": 1, "user": student(5, "Bo, Ann", "s5"),
             "grades": {"current_score": 85.0, "final_score": 80.0, "current_grade": "B", "final_grade": "B-"}},
            {"user_id": 6, "type": "StudentEnrollment", "course_section_id": 1, "user": student(6, "Al, Cy", "s6"), "grades": {}},
            {"user_id": 6, "type": "StudentEnrollment", "course_section_id": 2, "user": student(6, "Al, Cy", "s6"), "grades": {}},
        ],
        f"{c}/students/submissions": submissions,
        f"{c}/custom_gradebook_columns": [{"id": 3, "title": "Notes"}],
        f"{c}/custom_gradebook_columns/3/data": [{"user_id": 5, "content": "lab A"}],
    }


SUBMISSIONS = [
    {"user_id": 5, "submissions": [{"assignment_id": 100, "score": 9}, {"assignment_id": 101, "score": None}]},
    {"user_id": 6, "submissions": [{"assignment_id": 100, "score": 7, "excused": False},
                                   {"assignment_id": 101, "excused": True}]},
    {"user_id": 99, "submissions": [{"assignment_id": 100, "score": 4}]},
]


def submissions(query):
    # Worst case for the test student: "all" leaves them out, explicit IDs do not.
    ids = query.get("student_ids[]", [])
    if ids == ["all"]:
        return [g for g in SUBMISSIONS if g["user_id"] != 99]
    return [g for g in SUBMISSIONS if str(g["user_id"]) in ids]


def test_export_gradebook_writes_canvas_shaped_csv(tmp_path, monkeypatch):
    fake = FakeCanvas(course_routes())
    try:
        monkeypatch.setenv("CANVAS_API_TOKEN", GOOD_TOKEN)
        out = tmp_path / "out"
        assert cli.main(["--base-url", fake.base_url, "export", "gradebook", "42", "-o", str(out)]) == 0
    finally:
        fake.close()
    rows = list(csv.reader(open(out / "gradebook.csv")))
    assert rows[0] == ["Student", "ID", "SIS User ID", "SIS Login ID", "Section", "Notes",
                       "HW 1 (100)", "HW 2 (101)", "Exam (102)",
                       "Current Score", "Final Score", "Current Grade", "Final Grade"]
    assert rows[1][6:9] == ["10", "10", "100"]
    assert rows[2] == ["Al, Cy", "6", "s6", "s6@x.edu", "001, 002", "", "7", "EX", "", "", "", "", ""]
    assert rows[3] == ["Bo, Ann", "5", "s5", "s5@x.edu", "001", "lab A", "9", "", "", "85.0", "80.0", "B", "B-"]
    assert (out / "snapshot.json").exists()
    # Every request carried the token in the header, never the URL.
    assert all("access_token" not in q for _, q, _ in fake.requests)


def export(tmp_path, monkeypatch, *extra):
    fake = FakeCanvas(course_routes())
    try:
        monkeypatch.setenv("CANVAS_API_TOKEN", GOOD_TOKEN)
        out = tmp_path / "out"
        assert cli.main(["--base-url", fake.base_url, "export", "gradebook", "42", "-o", str(out), *extra]) == 0
    finally:
        fake.close()
    return list(csv.reader(open(out / "gradebook.csv")))


def test_teachers_and_test_student_left_out_by_default(tmp_path, monkeypatch):
    names = [r[0] for r in export(tmp_path, monkeypatch)[2:]]
    assert names == ["Al, Cy", "Bo, Ann"]


def test_include_test_student_fetches_their_submissions(tmp_path, monkeypatch):
    rows = export(tmp_path, monkeypatch, "--include-test-student")
    test = [r for r in rows if r[0] == "Student, Test"]
    assert len(test) == 1 and test[0][6] == "4"
