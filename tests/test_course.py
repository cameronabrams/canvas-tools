import json

import pytest

from canvas_tools import cli, course

from fake_canvas import GOOD_TOKEN, FakeCanvas

C = "courses/18861"
ROUTES = {
    C: {"id": 18861, "name": "ENGR 131 Lecture A", "course_code": "ENGR-131-A", "workflow_state": "unpublished",
        "default_view": "wiki", "start_at": "2027-01-04T05:00:00Z", "end_at": "2027-03-20T04:00:00Z",
        "time_zone": "America/New_York", "apply_assignment_group_weights": True, "grading_standard_id": 7,
        "term": {"name": "Winter 2026-27"}, "grading_scheme": [["A", 0.94], ["F", 0.0]], "calendar": {"ics": "https://x/feeds/calendars/course_SECRET.ics"},
        "syllabus_body": "<p>Welcome&nbsp;to <b>ENGR 131</b></p><ul><li>Labs</li><li>Exams</li></ul>"
                         "<script>alert(1)</script><div data-canvas-tools=\"abc\"></div>"},
    f"{C}/settings": {"show_announcements_on_home_page": False, "restrict_student_future_view": True,
                      "hide_final_grades": False, "default_due_time": "23:59:00", "unrelated": 1},
    f"{C}/grading_standards": [{"id": 7, "title": "Drexel letter",
                                "grading_scheme": [{"name": "A", "value": 0.94}, {"name": "F", "value": 0.0}]}],
    f"{C}/tabs": [{"id": "files", "label": "Files", "position": 3, "hidden": True, "visibility": "admins"},
                  {"id": "home", "label": "Home", "position": 1, "visibility": "public"}],
    f"{C}/sections": [{"name": "ENGR-131-A", "total_students": 2}],
    f"{C}/enrollments": [
        {"type": "StudentEnrollment", "role": "StudentEnrollment", "enrollment_state": "creation_pending",
         "user": {"name": "Secret Student"}},
        {"type": "StudentEnrollment", "role": "StudentEnrollment", "enrollment_state": "creation_pending",
         "user": {"name": "Other Student"}},
        {"type": "TeacherEnrollment", "role": "TeacherEnrollment", "enrollment_state": "active",
         "user": {"name": "Cameron F Abrams"}},
        {"type": "StudentViewEnrollment", "role": "StudentEnrollment", "enrollment_state": "active",
         "user": {"name": "Test Student"}},
        {"type": "TaEnrollment", "role": "TaEnrollment", "enrollment_state": "invited", "user": {"name": "A TA"}},
    ],
    f"{C}/modules": [
        {"id": 2, "name": "Week 2", "position": 2, "published": False},   # items left out, as Canvas does
        {"id": 1, "name": "Week 1", "position": 1, "published": True,
         "items": [{"type": "File", "title": "slides.pdf", "published": True, "indent": 1,
                    "url": "https://x/api/v1/courses/18861/files/5?verifier=SIGNED"}]},
    ],
    f"{C}/modules/2/items": [{"type": "Page", "title": "Lab 2", "published": False}],
    f"{C}/pages": [{"title": "Start here", "published": True, "front_page": True},
                   {"title": "lab 1", "published": False, "front_page": False}],
    f"{C}/assignment_groups": [{"id": 20, "name": "Exams", "position": 2, "group_weight": 60},
                               {"id": 10, "name": "Labs", "position": 1, "group_weight": 40}],
    f"{C}/assignments": [
        {"name": "Exam 1", "assignment_group_id": 20, "position": 1, "points_possible": 100,
         "due_at": "2027-02-03T04:59:00Z", "submission_types": ["on_paper"], "published": False},
        {"name": "Lab 1", "assignment_group_id": 10, "position": 1, "points_possible": 10,
         "due_at": None, "submission_types": ["online_upload"], "published": True},
    ],
    f"{C}/folders": [{"full_name": "course files", "files_count": 1, "folders_count": 1},
                     {"full_name": "course files/Week 1", "files_count": 3, "folders_count": 0, "locked": True}],
}


@pytest.fixture
def fake(monkeypatch):
    f = FakeCanvas(dict(ROUTES))
    monkeypatch.setenv("CANVAS_BASE_URL", f.base_url)
    monkeypatch.setenv("CANVAS_API_TOKEN", GOOD_TOKEN)
    yield f
    f.close()


def test_show_is_read_only_and_prints_no_names_or_urls(fake, capsys):
    assert cli.main(["course", "show", "18861"]) == 0
    out = capsys.readouterr().out
    assert set(fake.methods) == {"GET"}
    for secret in ("Secret Student", "Other Student", "verifier", "SECRET", "http", GOOD_TOKEN, "alert"):
        assert secret not in out
    assert "Teacher:                Cameron F Abrams" in out
    assert "StudentEnrollment       2 creation_pending" in out
    assert "Drexel letter: A 94%, F 0%" in out
    assert "front page      Start here" in out
    assert "Mon 2027-01-04 00:00 .. Sat 2027-03-20 00:00" in out
    assert "  1  Home                             everyone" in out
    assert "Files                            hidden" in out
    assert "Test Student            1 active" in out
    assert out.index("Week 1") < out.index("Week 2") and "Lab 2" in out   # sorted; items fetched separately
    assert out.index("Lab 1  [Labs") < out.index("Exam 1  [Exams")         # gradebook order
    assert "due Tue 2027-02-02 23:59" in out
    assert "Files: 4 in 2 folders" in out and "Week 1 (unpublished)" in out
    assert "  Welcome to ENGR 131\n" in out and "  - Labs" in out
    assert "unrelated" not in out


def test_json_has_the_same_facts(fake, capsys):
    assert cli.main(["course", "show", "18861", "--json"]) == 0
    state = json.loads(capsys.readouterr().out)
    assert state["course"]["grading_standard"] == {"id": 7, "name": "Drexel letter", "scale": [["A", 0.94], ["F", 0.0]]}
    assert state["enrollments"]["StudentEnrollment"] == {"creation_pending": 2}
    assert state["staff"] == {"TeacherEnrollment": ["Cameron F Abrams"], "TaEnrollment": ["A TA"]}
    assert [m["name"] for m in state["modules"]] == ["Week 1", "Week 2"]
    assert state["modules"][0]["items"][0] == {"type": "File", "title": "slides.pdf", "published": True, "indent": 1}
    assert state["folders"][0]["path"] == "/"
    text = json.dumps(state)
    assert "Secret Student" not in text and "verifier" not in text and "ics" not in text


def test_no_grading_scheme(fake, capsys):
    fake.routes[C] = dict(ROUTES[C], grading_standard_id=None, syllabus_body=None)
    assert cli.main(["course", "show", "18861"]) == 0
    out = capsys.readouterr().out
    assert "grading scheme  none (scores only)" in out and "(empty)" in out


def test_html_to_text():
    assert course.html_to_text("<h2>Week 1</h2><p>a<br>b</p><table><tr><td>x</td><td>y</td></tr></table>") \
        == "Week 1\n\na\nb\n\nx y"


def test_account_level_scheme_still_shows_its_scale(fake, capsys):
    fake.routes[C] = dict(ROUTES[C], grading_standard_id=410)
    assert cli.main(["course", "show", "18861"]) == 0
    assert "an account-level scheme: A 94%, F 0%" in capsys.readouterr().out


class Courses:
    """A few courses whose workflow_state PUT course[event] changes, as Canvas does."""

    def __init__(self, states, submitted=()):
        self.c = {cid: {"id": cid, "course_code": f"C{cid}", "workflow_state": s, "total_students": 30}
                  for cid, s in states.items()}
        self.submitted, self.writes, self.ignore = set(submitted), [], set()

    def __call__(self, method, path, query, form):
        import re
        mm = re.fullmatch(r"courses/(\d+)(/students/submissions)?", path)
        c = self.c[int(mm[1])]
        if mm[2]:
            return [{"id": 1}] if c["id"] in self.submitted and query["workflow_state"] == ["graded"] else []
        if method == "PUT":
            self.writes.append((c["id"], form["course[event]"][0]))
            if c["id"] not in self.ignore:
                c["workflow_state"] = {"offer": "available", "claim": "claimed"}[form["course[event]"][0]]
        return c


@pytest.fixture
def run(monkeypatch, capsys):
    monkeypatch.setenv("CANVAS_API_TOKEN", GOOD_TOKEN)
    servers = []

    def run(app, *argv):
        f = FakeCanvas(app=app)
        servers.append(f)
        code = cli.main(["--base-url", f.base_url, "course", *argv])
        return code, capsys.readouterr().out

    yield run
    for s in servers:
        s.close()


def test_publish_dry_run_then_apply_and_read_back(run):
    app = Courses({18861: "unpublished", 20240: "available", 18838: "completed"})
    code, out = run(app, "publish", "18861", "20240", "18838")
    assert code == 1 and app.writes == []                        # the concluded course is refused
    assert "18861  C18861               publish    unpublished -> published (30 student(s) will see it)" in out
    assert "20240  C20240               same       published" in out
    assert "18838  C18838               refuse     is completed" in out
    code, out = run(app, "publish", "18861", "20240", "--apply")
    assert code == 0, out
    assert app.writes == [(18861, "offer")] and "18861  ok         available" in out


def test_a_publish_canvas_ignores_is_a_mismatch(run):
    app = Courses({18861: "unpublished"})
    app.ignore = {18861}
    code, out = run(app, "publish", "18861", "--apply")
    assert code == 1 and "MISMATCH" in out


def test_unpublish_refuses_a_course_with_submissions(run):
    app = Courses({18861: "available", 20240: "available"}, submitted={20240})
    code, out = run(app, "unpublish", "18861", "20240", "--apply")
    assert code == 1
    assert app.writes == [(18861, "claim")]
    assert "students have submitted or been graded" in out
    assert app.c[18861]["workflow_state"] == "claimed" and app.c[20240]["workflow_state"] == "available"
