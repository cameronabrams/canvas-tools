import re

import pytest

from canvas_tools import cli, grades

from fake_canvas import GOOD_TOKEN, FakeCanvas

NAMES = {1: "Ada", 2: "Bo", 3: "Cy", 4: "Di", 5: "Ed", 6: "Fay", 99: "Test Student"}


class Courses:
    """Several courses on one Canvas: same user IDs in every course, like Canvas."""

    def __init__(self, spec):
        # spec: {course id: {"students": [uid...], "assignments": {name: points}, "scores": {(name, uid): v}}}
        self.c, self.ids, self.writes, self.progress = {}, iter(range(100, 10000)), [], {}
        for cid, s in spec.items():
            assignments = {}
            for name, points in s["assignments"].items():
                aid = next(self.ids)
                assignments[aid] = {"id": aid, "name": name, "points_possible": points, "published": True}
            by_name = {a["name"]: aid for aid, a in assignments.items()}
            subs = {}
            for (name, uid), v in s.get("scores", {}).items():
                subs[(by_name[name], uid)] = {"score": None, "excused": True} if v == "EX" else {"score": v}
            enroll = [{"user_id": u, "type": "StudentEnrollment", "user": {"name": NAMES[u]}} for u in s["students"]]
            enroll.append({"user_id": 99, "type": "StudentViewEnrollment", "user": {"name": "Test Student"}})
            self.c[cid] = {"assignments": assignments, "subs": subs, "enroll": enroll}

    def score(self, cid, name, uid):
        aid = next(a for a, x in self.c[cid]["assignments"].items() if x["name"] == name)
        s = self.c[cid]["subs"].get((aid, uid))
        return None if s is None else "EX" if s.get("excused") else s["score"]

    def __call__(self, method, path, query, form):
        if mm := re.fullmatch(r"progress/(\d+)", path):
            return {"id": int(mm[1]), "workflow_state": "completed"}
        mm = re.fullmatch(r"courses/(\d+)(?:/(.*))?", path)
        cid, rest = int(mm[1]), mm[2] or ""
        c = self.c[cid]
        if method == "POST":
            self.writes.append(path)
            aid = int(re.fullmatch(r"assignments/(\d+)/submissions/update_grades", rest)[1])
            for k, v in form.items():
                g = re.fullmatch(r"grade_data\[(\d+)\]\[(\w+)\]", k)
                if g[2] == "posted_grade":
                    c["subs"][(aid, int(g[1]))] = {"score": float(v[0])}
                elif g[2] == "excuse":
                    c["subs"][(aid, int(g[1]))] = {"score": None, "excused": True}
            pid = len(self.progress) + 1
            self.progress[pid] = 1
            return {"id": pid, "workflow_state": "queued"}
        if rest == "":
            return {"id": cid, "course_code": f"C{cid}"}
        if rest == "enrollments":
            types = query.get("type[]")
            return [e for e in c["enroll"] if not types or e["type"] in types]
        if rest == "assignments":
            return list(c["assignments"].values())
        if rest == "students/submissions":
            want = {int(a) for a in query.get("assignment_ids[]", [])}
            return [dict(s, user_id=u, assignment_id=a) for (a, u), s in c["subs"].items() if a in want]
        if mm := re.fullmatch(r"assignments/(\d+)/submissions", rest):
            return [dict(s, user_id=u, assignment_id=a) for (a, u), s in c["subs"].items() if a == int(mm[1])]
        raise KeyError(path)


LAB1, LAB2, LEC_A, LEC_B = 18838, 18840, 18861, 20240
QUIZ, CHECK = "Lab Quiz 1", "Lab 1 check-off"


@pytest.fixture
def run(monkeypatch, capsys):
    monkeypatch.setenv("CANVAS_API_TOKEN", GOOD_TOKEN)
    monkeypatch.setattr(grades.time, "sleep", lambda s: None)
    servers = []

    def run(courses, *argv):
        fake = FakeCanvas(app=courses)
        servers.append(fake)
        code = cli.main(["--base-url", fake.base_url, "grades", "rollup",
                         "--source", str(LAB1), "--source", str(LAB2),
                         "--target", str(LEC_A), "--target", str(LEC_B), *argv])
        return code, capsys.readouterr().out

    yield run
    for s in servers:
        s.close()


def setup(**extra):
    lab = {QUIZ: 100, CHECK: 2}
    lec = {QUIZ: 100, CHECK: 2, "Midterm exam": 100}
    spec = {
        LAB1: {"students": [1, 2, 5], "assignments": lab, "scores": {(QUIZ, 1): 80, (CHECK, 1): 2, (QUIZ, 99): 50}},
        LAB2: {"students": [3, 4], "assignments": lab, "scores": {(QUIZ, 3): "EX", (QUIZ, 4): 90}},
        LEC_A: {"students": [1, 2, 3], "assignments": lec, "scores": {(QUIZ, 2): 70}},
        LEC_B: {"students": [4, 6], "assignments": lec, "scores": {(QUIZ, 4): 85}},
    }
    for cid, changes in extra.items():
        spec[int(cid[1:])].update(changes)
    return Courses(spec)


def test_dry_run_shows_everything_and_writes_nothing(run):
    courses = setup()
    code, out = run(courses, "--assignment", "Lab Quiz *", "--assignment", "Lab 1 check-off")
    assert code == 0 and courses.writes == []
    assert "new     Ada (from 18838)" in out and "-> 80" in out
    assert "excuse  Cy (from 18840)" in out
    assert "change  Di (from 18840)" in out and "85 -> 90  (needs --overwrite)" in out
    assert "Bo" not in out.split("problem")[0]                  # blank in the lab: never written
    assert "1 score(s) here with nothing in the source courses: left alone" in out
    assert "in source 18838 but in no target course: Ed" in out
    assert "in 20240 but in no source course: Fay" in out
    assert "Test Student" not in out and "Midterm" not in out


def test_apply_writes_new_scores_and_changes_only_with_overwrite(run):
    courses = setup()
    code, out = run(courses, "--assignment", "Lab Quiz *", "--assignment", CHECK, "--apply")
    assert code == 0, out
    assert courses.score(LEC_A, QUIZ, 1) == 80 and courses.score(LEC_A, CHECK, 1) == 2
    assert courses.score(LEC_A, QUIZ, 3) == "EX"
    assert courses.score(LEC_A, QUIZ, 2) == 70                  # untouched: nothing in the lab
    assert courses.score(LEC_B, QUIZ, 4) == 85                  # change held back
    assert "Verified" in out
    code, out = run(courses, "--assignment", "Lab Quiz *", "--apply", "--overwrite")
    assert code == 0, out
    assert courses.score(LEC_B, QUIZ, 4) == 90


def test_student_in_two_labs_with_different_scores_is_skipped(run):
    courses = setup(c18840={"students": [1, 3, 4], "assignments": {QUIZ: 100, CHECK: 2},
                            "scores": {(QUIZ, 1): 60, (QUIZ, 4): 90}})
    code, out = run(courses, "--assignment", QUIZ, "--apply")
    assert 'different scores for "Lab Quiz 1" in 18838 and 18840, skipped: Ada' in out
    assert courses.score(LEC_A, QUIZ, 1) is None


def test_points_mismatch_skips_that_assignment(run):
    courses = setup(c20240={"students": [4, 6], "assignments": {QUIZ: 100, CHECK: 3}})
    code, out = run(courses, "--assignment", CHECK)
    assert '"Lab 1 check-off" is worth 3 pts in 20240 but 2 in a source; skipped' in out


def test_unknown_assignment_pattern_is_an_error(run):
    code, out = run(setup(), "--assignment", "Lab Quizz *")
    assert code == 1


def test_student_in_both_targets_is_skipped(run):
    courses = setup(c20240={"students": [1, 4, 6], "assignments": {QUIZ: 100, CHECK: 2}, "scores": {}})
    code, out = run(courses, "--assignment", QUIZ, "--apply")
    assert "in more than one target course (18861, 20240), skipped: Ada" in out
    assert courses.score(LEC_A, QUIZ, 1) is None and courses.score(LEC_B, QUIZ, 1) is None
