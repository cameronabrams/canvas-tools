import csv
import itertools
import re

import pytest

from canvas_tools import cli

from fake_canvas import GOOD_TOKEN, FakeCanvas


class FakeCourse:
    """Course 42 held in memory: enough of Canvas for seed, export and clean."""

    def __init__(self, real_students=0):
        self.ids = itertools.count(1000)
        self.groups, self.assignments, self.columns = {}, {}, {}
        self.column_data = {}   # column id -> {user id: content}
        self.subs = {}          # (assignment id, user id) -> submission
        self.test_student = None
        self.writes = []
        self.enrollments = [
            {"user_id": 1, "type": "TeacherEnrollment", "course_section_id": 1, "user": {"id": 1, "name": "Prof"}},
        ] + [
            {"user_id": 500 + i, "type": "StudentEnrollment", "course_section_id": 1,
             "user": {"id": 500 + i, "name": f"S{i}", "sortable_name": f"S{i}"}, "grades": {}}
            for i in range(real_students)
        ]

    def __call__(self, method, path, query, form):
        f = {k: v if k.endswith("[]") else v[0] for k, v in form.items()}
        if method != "GET":
            self.writes.append((method, path))
        c = "courses/42"
        if not path.startswith(c):
            raise KeyError(path)
        rest = path[len(c):].strip("/")
        m = lambda pattern: re.fullmatch(pattern, rest)

        if method == "GET":
            if rest == "":
                return {"id": 42, "name": "Sandbox", "course_code": "SBX"}
            if rest == "enrollments":
                return self.enrollments
            if rest == "sections":
                return [{"id": 1, "name": "Sandbox"}]
            if rest == "assignment_groups":
                return [dict(g, assignments=[a for a in self.assignments.values()
                                             if a["assignment_group_id"] == g["id"]])
                        for g in self.groups.values()]
            if rest == "assignments":
                return list(self.assignments.values())
            if rest == "custom_gradebook_columns":
                return list(self.columns.values())
            if mm := m(r"custom_gradebook_columns/(\d+)/data"):
                return [{"user_id": u, "content": v} for u, v in self.column_data[int(mm[1])].items()]
            if rest == "student_view_student":
                if self.test_student is None:
                    self.test_student = 99
                    self.enrollments.append({
                        "user_id": 99, "type": "StudentViewEnrollment", "course_section_id": 1,
                        "user": {"id": 99, "name": "Test Student", "sortable_name": "Student, Test"},
                        "grades": {}})
                return {"id": 99, "name": "Test Student"}
            if rest == "students/submissions":
                by_user = {}
                for (aid, uid), s in self.subs.items():
                    by_user.setdefault(uid, []).append(s)
                return [{"user_id": u, "submissions": s} for u, s in by_user.items()]
        if method == "POST":
            if rest == "assignment_groups":
                g = {"id": next(self.ids), "name": f["name"]}
                self.groups[g["id"]] = g
                return g
            if rest == "assignments":
                a = {"id": next(self.ids), "name": f["assignment[name]"],
                     "points_possible": float(f["assignment[points_possible]"]),
                     "assignment_group_id": int(f["assignment[assignment_group_id]"]),
                     "published": f["assignment[published]"] == "true", "position": len(self.assignments)}
                self.assignments[a["id"]] = a
                return a
            if rest == "custom_gradebook_columns":
                col = {"id": next(self.ids), "title": f["column[title]"]}
                self.columns[col["id"]] = col
                self.column_data[col["id"]] = {}
                return col
            if mm := m(r"assignments/(\d+)/submissions"):
                key = (int(mm[1]), int(f["submission[user_id]"]))
                self.subs[key] = {"assignment_id": key[0], "workflow_state": "submitted", "score": None}
                return self.subs[key]
        if method == "PUT":
            if mm := m(r"assignments/(\d+)/submissions/(\d+)"):
                key = (int(mm[1]), int(mm[2]))
                s = self.subs.setdefault(key, {"assignment_id": key[0], "score": None})
                if "submission[posted_grade]" in f:
                    s["score"] = float(f["submission[posted_grade]"])
                if f.get("submission[excuse]") == "true":
                    s["excused"] = True
                if "comment[text_comment]" in f:
                    s.setdefault("submission_comments", []).append({"comment": f["comment[text_comment]"]})
                return s
            if mm := m(r"custom_gradebook_columns/(\d+)/data/(\d+)"):
                self.column_data[int(mm[1])][int(mm[2])] = f["column_data[content]"]
                return {"content": f["column_data[content]"]}
        if method == "DELETE":
            if mm := m(r"assignments/(\d+)"):
                aid = int(mm[1])
                self.subs = {k: v for k, v in self.subs.items() if k[0] != aid}
                return self.assignments.pop(aid)
            if mm := m(r"custom_gradebook_columns/(\d+)"):
                return self.columns.pop(int(mm[1]))
            if mm := m(r"assignment_groups/(\d+)"):
                gid = int(mm[1])
                self.assignments = {k: a for k, a in self.assignments.items() if a["assignment_group_id"] != gid}
                return self.groups.pop(gid)
        raise KeyError(path)


@pytest.fixture
def run(monkeypatch):
    monkeypatch.setenv("CANVAS_API_TOKEN", GOOD_TOKEN)
    servers = []

    def run(course, *argv):
        fake = FakeCanvas(app=course)
        servers.append(fake)
        return cli.main(["--base-url", fake.base_url, *argv])

    yield run
    for s in servers:
        s.close()


def test_dry_run_changes_nothing(run):
    course = FakeCourse()
    assert run(course, "sandbox", "seed", "42") == 0
    assert course.writes == [] and course.test_student is None


def test_seed_then_export_then_clean(run, tmp_path):
    course = FakeCourse()
    assert run(course, "sandbox", "seed", "42", "--apply") == 0
    assert len(course.assignments) == 4 and len(course.columns) == 1

    out = tmp_path / "out"
    assert run(course, "export", "gradebook", "42", "--include-test-student", "-o", str(out)) == 0
    rows = list(csv.reader(open(out / "gradebook.csv")))
    header, test = rows[0], rows[2]
    assert test[0] == "Student, Test"
    cell = lambda title: test[next(i for i, h in enumerate(header) if h.startswith(title))]
    assert cell("[sandbox] Notes") == "seeded by canvas-tools"
    assert cell("[sandbox] Homework 1") == "8.0"
    assert cell("[sandbox] Homework 2") == "9.5"
    assert cell("[sandbox] Homework 3") == "EX"
    assert cell("[sandbox] Exam 1") == ""

    assert run(course, "sandbox", "clean", "42", "--apply") == 0
    assert not (course.assignments or course.columns or course.groups)


def test_refuses_a_course_with_real_students(run):
    course = FakeCourse(real_students=1)
    assert run(course, "sandbox", "seed", "42", "--apply") == 1
    assert run(course, "sandbox", "clean", "42", "--apply") == 1
    assert course.writes == []


def test_refuses_to_seed_twice(run):
    course = FakeCourse()
    run(course, "sandbox", "seed", "42", "--apply")
    n = len(course.writes)
    assert run(course, "sandbox", "seed", "42", "--apply") == 1
    assert len(course.writes) == n


def test_clean_keeps_a_group_holding_other_work(run):
    course = FakeCourse()
    run(course, "sandbox", "seed", "42", "--apply")
    gid = next(iter(course.groups))
    course.assignments[1] = {"id": 1, "name": "My real assignment", "assignment_group_id": gid}
    assert run(course, "sandbox", "clean", "42", "--apply") == 0
    assert list(course.assignments) == [1] and gid in course.groups
