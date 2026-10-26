import csv

import pytest

from canvas_tools import cli

from fake_canvas import GOOD_TOKEN, FakeCanvas
from fake_course import FakeCourse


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
