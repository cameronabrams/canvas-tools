import pytest

from canvas_tools import cli, grades

from fake_canvas import GOOD_TOKEN, FakeCanvas
from fake_course import FakeCourse


@pytest.fixture
def course():
    c = FakeCourse(real_students=3)
    c.groups[1] = {"id": 1, "name": "Exams"}
    c.assignments[7] = {"id": 7, "name": "Exam 1", "points_possible": 100.0,
                        "assignment_group_id": 1, "published": True, "position": 1}
    c.subs[(7, 501)] = {"assignment_id": 7, "score": 60.0}   # S1 already graded
    return c


@pytest.fixture
def run(monkeypatch, capsys):
    monkeypatch.setenv("CANVAS_API_TOKEN", GOOD_TOKEN)
    monkeypatch.setattr(grades.time, "sleep", lambda s: None)
    servers = []

    def run(course, *argv):
        fake = FakeCanvas(app=course)
        course.base_url = fake.base_url
        servers.append(fake)
        code = cli.main(["--base-url", fake.base_url, *argv])
        return code, capsys.readouterr().out

    yield run
    for s in servers:
        s.close()


def write(tmp_path, text):
    p = tmp_path / "grades.csv"
    p.write_text(text)
    return str(p)


# pyaota-style: a Student ID column (zero-padding may differ) and a score column
PYAOTA = """Student ID,Name,score,status
10000,S0,91,ok
0010001,S1,75,ok
10002,S2,EX,ok
99999,Stranger,50,ok
"""


def test_dry_run_matches_by_sis_id_and_writes_nothing(run, course, tmp_path):
    code, out = run(course, "grades", "upload", "42", write(tmp_path, PYAOTA),
                    "--score-column", "score", "--assignment", "7")
    assert code == 0
    assert 'Matching CSV column "Student ID" to Canvas sis_user_id: 3 of 4 rows matched' in out
    assert "new     S0" in out and "excuse  S2" in out
    assert "change  S1" in out and "needs --overwrite" in out
    assert "unmatched: CSV row 5" in out
    assert course.writes == []


def test_apply_refuses_while_rows_are_unmatched(run, course, tmp_path):
    code, _ = run(course, "grades", "upload", "42", write(tmp_path, PYAOTA),
                  "--score-column", "score", "--assignment", "7", "--apply")
    assert code == 1 and course.writes == []


def test_apply_without_overwrite_keeps_existing_grades(run, course, tmp_path):
    csv = write(tmp_path, PYAOTA.replace("99999,Stranger,50,ok\n", ""))
    code, out = run(course, "grades", "upload", "42", csv, "--score-column", "score",
                    "--assignment", "7", "--apply")
    assert code == 0 and "Verified" in out
    assert course.subs[(7, 500)]["score"] == 91.0
    assert course.subs[(7, 501)]["score"] == 60.0          # untouched
    assert course.subs[(7, 502)]["excused"] is True


def test_overwrite_changes_existing_grades(run, course, tmp_path):
    csv = write(tmp_path, PYAOTA.replace("99999,Stranger,50,ok\n", ""))
    run(course, "grades", "upload", "42", csv, "--score-column", "score",
        "--assignment", "7", "--apply", "--overwrite")
    assert course.subs[(7, 501)]["score"] == 75.0


def test_canvas_style_header_names_the_assignment_and_email_matches(run, course, tmp_path):
    csv = write(tmp_path, "Email,Exam 1 (7)\n    Points Possible,100\nS0@X.edu,88\n")
    code, out = run(course, "grades", "upload", "42", csv, "--score-column", "Exam 1 (7)", "--apply")
    assert code == 0 and "to Canvas email: 1 of 1" in out
    assert course.subs[(7, 500)]["score"] == 88.0


def test_unchanged_grades_are_not_resent(run, course, tmp_path):
    csv = write(tmp_path, "Student ID,score\n10001,60\n")
    code, out = run(course, "grades", "upload", "42", csv, "--score-column", "score",
                    "--assignment", "7", "--apply")
    assert "1 same" in out and "Nothing to write" in out
    assert course.writes == []


def test_invalid_and_conflicting_rows_are_reported(run, course, tmp_path):
    csv = write(tmp_path, "Student ID,score\n10000,A+\n10002,5\n10002,6\n")
    code, out = run(course, "grades", "upload", "42", csv, "--score-column", "score", "--assignment", "7")
    assert "'A+' is not a number" in out
    assert "S2 has several rows with different scores" in out


def test_a_grade_canvas_drops_is_reported_as_a_mismatch(run, course, tmp_path):
    course.ignore_grades_for = {500}
    csv = write(tmp_path, "Student ID,score\n10000,91\n")
    code, out = run(course, "grades", "upload", "42", csv, "--score-column", "score",
                    "--assignment", "7", "--apply")
    assert code == 1 and "MISMATCH S0: sent 91, Canvas has -" in out


def test_score_above_points_stops_the_upload(run, course, tmp_path):
    course.assignments[7]["points_possible"] = 6.0
    csv = write(tmp_path, "Student ID,score\n10000,83.3\n10002,5\n")
    code, out = run(course, "grades", "upload", "42", csv, "--score-column", "score", "--assignment", "7",
                    "--apply")
    assert code == 1 and course.writes == []
    assert "refused:   CSV row 2, S0: 83.3 is more than the assignment's 6 points" in out
    assert "row 3" not in out.split("refused:")[-1]


def test_allow_over_lets_extra_credit_through(run, course, tmp_path):
    csv = write(tmp_path, "Student ID,score\n10000,120\n")
    code, out = run(course, "grades", "upload", "42", csv, "--score-column", "score", "--assignment", "7",
                    "--allow-over", "--apply")
    assert code == 0 and course.subs[(7, 500)]["score"] == 120.0


def test_negative_score_is_refused_even_with_allow_over(run, course, tmp_path):
    csv = write(tmp_path, "Student ID,score\n10000,-3\n")
    code, out = run(course, "grades", "upload", "42", csv, "--score-column", "score", "--assignment", "7",
                    "--allow-over", "--apply")
    assert code == 1 and course.writes == [] and "-3 is negative" in out


def test_from_percent_converts_to_points(run, course, tmp_path):
    course.assignments[7]["points_possible"] = 6.0
    csv = write(tmp_path, "Student ID,score\n10000,83.3\n10002,16.7\n")
    code, out = run(course, "grades", "upload", "42", csv, "--score-column", "score", "--assignment", "7",
                    "--from-percent", "--apply")
    assert code == 0, out
    assert "percents, converted to points: percent x 6 / 100" in out
    assert course.subs[(7, 500)]["score"] == 5.0 and course.subs[(7, 502)]["score"] == 1.0


def test_from_percent_refuses_more_than_100(run, course, tmp_path):
    course.assignments[7]["points_possible"] = 6.0
    csv = write(tmp_path, "Student ID,score\n10000,104\n")
    code, out = run(course, "grades", "upload", "42", csv, "--score-column", "score", "--assignment", "7",
                    "--from-percent", "--apply")
    assert code == 1 and course.writes == [] and "104 is more than 100%" in out


def test_from_percent_needs_points_possible(run, course, tmp_path):
    course.assignments[7]["points_possible"] = None
    csv = write(tmp_path, "Student ID,score\n10000,80\n")
    code, out = run(course, "grades", "upload", "42", csv, "--score-column", "score", "--assignment", "7",
                    "--from-percent")
    assert code == 1 and course.writes == []


def test_comment_column(run, course, tmp_path):
    csv = write(tmp_path, "Student ID,score,note\n10001,60,see me\n")
    code, out = run(course, "grades", "upload", "42", csv, "--score-column", "score",
                    "--assignment", "7", "--comment-column", "note", "--apply")
    assert code == 0
    assert course.subs[(7, 501)]["submission_comments"] == [{"comment": "see me"}]
    assert course.subs[(7, 501)]["score"] == 60.0


@pytest.mark.parametrize("cell, expected", [
    ("", ("skip", None)), (" ex ", ("excuse", None)), ("8.5", ("grade", 8.5)), ("85%", ("invalid", "85%")),
])
def test_parse_score(cell, expected):
    assert grades.parse_score(cell) == expected


# ── returning graded answer sheets ────────────────────────────────────────────

SHEETS = "Student ID,score\n10000,91\n0010001,\n10002,80\n"


def sheets(tmp_path, ids=("10000", "0010001", "77777")):
    d = tmp_path / "graded"
    d.mkdir()
    for i in ids:
        (d / f"graded_{i}_A.pdf").write_bytes(b"%PDF-1.4 sheet " + i.encode())
    (d / "notes.txt").write_text("not a sheet")
    return str(d)


def attached(course, uid):
    return [a["display_name"] for c in course.subs.get((7, uid), {}).get("submission_comments", [])
            for a in c.get("attachments", [])]


def test_files_dry_run_reports_each_student_and_writes_nothing(run, course, tmp_path):
    course.assignments[7]["post_manually"] = False
    code, out = run(course, "grades", "upload", "42", write(tmp_path, SHEETS), "--score-column", "score",
                    "--assignment", "7", "--files", sheets(tmp_path))
    assert code == 0 and course.writes == []
    assert "Files (graded_{id}_*.pdf in" in out
    assert "attach       S0" in out and "graded_10000_A.pdf" in out
    assert "attach       S1" in out and "graded_0010001_A.pdf" in out     # a file with no score
    assert "no file      S2" in out
    assert "stray file: graded_77777_A.pdf matches no student in the CSV" in out
    assert "notes.txt" not in out
    assert "posts grades automatically: each student sees their file" in out


def test_files_are_attached_with_scores_and_a_rerun_skips_them(run, course, tmp_path):
    course.assignments[7]["post_manually"] = True
    csv, d = write(tmp_path, SHEETS), sheets(tmp_path, ids=("10000", "0010001"))
    code, out = run(course, "grades", "upload", "42", csv, "--score-column", "score", "--assignment", "7",
                    "--files", d, "--apply")
    assert code == 0, out
    assert "Verified: all 2 file(s) are attached." in out
    assert attached(course, 500) == ["graded_10000_A.pdf"] and attached(course, 501) == ["graded_0010001_A.pdf"]
    assert course.subs[(7, 500)]["score"] == 91.0 and course.subs[(7, 501)]["score"] == 60.0
    assert "posts grades automatically" not in out
    assert not any(m for m, p in course.writes if "post_policy" in p or "post" in p.split("/")[-1])
    course.writes.clear()
    code, out = run(course, "grades", "upload", "42", csv, "--score-column", "score", "--assignment", "7",
                    "--files", d, "--apply")
    assert code == 0, out
    assert "have         S0" in out and "already attached" in out and "No files to attach." in out
    assert course.writes == []
    run(course, "grades", "upload", "42", csv, "--assignment", "7", "--files", d, "--reattach", "--apply")
    assert attached(course, 500) == ["graded_10000_A.pdf", "graded_10000_A.pdf"]


def test_files_without_scores_and_comment_goes_with_the_file(run, course, tmp_path):
    csv = write(tmp_path, "Student ID,sheet,note\n10000,graded/graded_10000_A.pdf,see me\n10001,,well done\n")
    sheets(tmp_path, ids=("10000",))
    code, out = run(course, "grades", "upload", "42", csv, "--assignment", "7", "--file-column", "sheet",
                    "--comment-column", "note", "--apply")
    assert code == 0, out
    (c,) = course.subs[(7, 500)]["submission_comments"]
    assert c["comment"] == "see me" and [a["display_name"] for a in c["attachments"]] == ["graded_10000_A.pdf"]
    assert course.subs[(7, 501)]["submission_comments"] == [{"comment": "well done"}]   # no file: text only
    assert course.subs[(7, 501)]["score"] == 60.0


def test_file_problems_block_apply(run, course, tmp_path):
    d = sheets(tmp_path, ids=("10000",))
    (tmp_path / "graded/graded_10000_B.pdf").write_bytes(b"%PDF other version")
    code, out = run(course, "grades", "upload", "42", write(tmp_path, SHEETS), "--assignment", "7",
                    "--files", d, "--apply")
    assert code == 1 and "several      S0" in out and "graded_10000_B.pdf" in out
    assert course.writes == []
    csv = write(tmp_path, "Student ID,sheet\n10000,graded/nope.pdf\n")
    code, out = run(course, "grades", "upload", "42", csv, "--assignment", "7", "--file-column", "sheet", "--apply")
    assert code == 1 and "missing file" in out and course.writes == []


def test_a_failed_upload_is_reported_and_the_rest_still_go(run, course, tmp_path):
    course.storage_fails = 1
    course.drop_files_for = {501}
    d = sheets(tmp_path, ids=("10000", "0010001", "10002"))
    code, out = run(course, "grades", "upload", "42", write(tmp_path, SHEETS), "--assignment", "7",
                    "--files", d, "--apply")
    assert code == 1
    assert "FAILED  S0" in out and "MISMATCH S1: the file is not on the submission" in out
    assert attached(course, 502) == ["graded_10002_A.pdf"]
    course.drop_files_for = set()
    code, out = run(course, "grades", "upload", "42", write(tmp_path, SHEETS), "--assignment", "7",
                    "--files", d, "--apply")
    assert code == 0, out
    assert "have         S2" in out and attached(course, 500) == ["graded_10000_A.pdf"]


def test_files_need_an_assignment_without_a_score_column(run, course, tmp_path):
    code, _ = run(course, "grades", "upload", "42", write(tmp_path, SHEETS), "--files", sheets(tmp_path))
    assert code == 1
