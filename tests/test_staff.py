import re

import pytest

from canvas_tools import cli

from fake_canvas import GOOD_TOKEN, Error, FakeCanvas

USERS = {"ab123": (7, "Ann Bell"), "cd456": (8, "Cal Dunn"), "ef789": (9, "Eve Fox")}
VISIBLE = {"ab123", "cd456"}        # ef789 shares no course with the token's owner yet


class Site:
    def __init__(self):
        self.enrollments = {18838: [{"id": 1, "user_id": 7, "type": "TaEnrollment", "enrollment_state": "active",
                                     "user": {"name": "Ann Bell", "sortable_name": "Bell, Ann", "login_id": "ab123"}},
                                    {"id": 2, "user_id": 50, "type": "StudentEnrollment", "enrollment_state": "active",
                                     "user": {"name": "A Student", "login_id": "st1"}}],
                            18840: []}
        self.ids, self.writes = iter(range(100, 999)), []

    def __call__(self, method, path, query, form):
        if mm := re.fullmatch(r"users/sis_login_id:(\w+)/profile", path):
            login = mm[1]
            if login not in USERS or login not in VISIBLE:
                raise KeyError(path)
            uid, name = USERS[login]
            return {"id": uid, "name": name, "login_id": login}
        mm = re.fullmatch(r"courses/(\d+)/enrollments(?:/(\d+))?", path)
        cid = int(mm[1])
        if method == "GET":
            types = query.get("type[]")
            return [e for e in self.enrollments[cid] if not types or e["type"] in types]
        self.writes.append((method, path, {k: v[0] for k, v in form.items()}, query))
        if method == "POST":
            ref = form["enrollment[user_id]"][0]
            login = ref.removeprefix("sis_login_id:") if ref.startswith("sis_login_id:") else None
            uid = USERS[login][0] if login in USERS else int(ref) if ref.isdigit() else None
            if uid is None:
                raise Error(404, "The specified resource does not exist.")
            login = login or next(k for k, v in USERS.items() if v[0] == uid)
            VISIBLE.add(login)
            e = {"id": next(self.ids), "user_id": uid, "type": form["enrollment[type]"][0],
                 "enrollment_state": "creation_pending",      # the course is unpublished
                 "user": {"name": USERS[login][1], "login_id": login}}
            self.enrollments[cid].append(e)
            return e
        if method == "DELETE":
            e = next(e for e in self.enrollments[cid] if e["id"] == int(mm[2]))
            e["enrollment_state"] = "completed" if query["task"] == ["conclude"] else "deleted"
            return e


@pytest.fixture
def run(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("CANVAS_API_TOKEN", GOOD_TOKEN)
    VISIBLE.clear()
    VISIBLE.update({"ab123", "cd456"})
    servers = []

    def run(site, rows, *argv):
        csv = tmp_path / "tas.csv"
        csv.write_text("course_id,login,role\n" + "".join(f"{r}\n" for r in rows))
        fake = FakeCanvas(app=site)
        servers.append(fake)
        code = cli.main(["--base-url", fake.base_url, "staff", *argv[:1], str(csv), *argv[1:]])
        return code, capsys.readouterr().out

    yield run
    for s in servers:
        s.close()


ROWS = ["18838,ab123,ta", "18838,cd456,ta", "18840,ef789,TA", "18840,,ta", "18840,zz000,ta", "18840,cd456,student"]


def test_dry_run_reports_each_row_and_writes_nothing(run):
    site = Site()
    code, out = run(site, ROWS, "add")
    assert code == 0 and site.writes == []
    assert "18838  same       Ann Bell (ab123): already ta (active)" in out
    assert "18838  enroll     Cal Dunn (cd456) as ta" in out
    assert "18840  unverified ef789: not found, or not visible to your token" in out
    assert "error      no login  [CSV line 5]" in out
    assert "role must be one of ta, teacher, designer, observer  [CSV line 7]" in out
    assert GOOD_TOKEN not in out


def test_apply_enrolls_active_by_login_and_reads_back(run):
    site = Site()
    code, out = run(site, ROWS, "add", "--apply")
    assert code == 1                                  # the bad rows are errors; the rest still went in
    posts = [w for w in site.writes if w[0] == "POST"]
    assert [(p[1], p[2]["enrollment[user_id]"]) for p in posts] == [
        ("courses/18838/enrollments", "8"),
        ("courses/18840/enrollments", "sis_login_id:ef789"),
        ("courses/18840/enrollments", "sis_login_id:zz000"),
    ]
    assert all(p[2]["enrollment[enrollment_state]"] == "active" and p[2]["enrollment[type]"] == "TaEnrollment"
               for p in posts)
    assert "18838  ok         cd456: creation_pending" in out
    assert "18840  ok         ef789: creation_pending" in out
    assert "FAILED     zz000" in out


def test_remove_concludes_by_default(run):
    site = Site()
    code, out = run(site, ["18838,ab123,ta", "18840,cd456,ta"], "remove")
    assert "18838  remove     Ann Bell (ab123), ta (active)" in out and "not enrolled as ta" in out
    assert site.writes == []
    code, out = run(site, ["18838,ab123,ta"], "remove", "--apply")
    assert code == 0, out
    assert site.writes[0][3] == {"task": ["conclude"]} and site.enrollments[18838][0]["enrollment_state"] == "completed"
    assert "18838  ok         ab123: removed" in out


def test_people_lists_staff_not_students(monkeypatch, capsys):
    monkeypatch.setenv("CANVAS_API_TOKEN", GOOD_TOKEN)
    fake = FakeCanvas(app=Site())
    try:
        assert cli.main(["--base-url", fake.base_url, "course", "people", "18838", "--role", "ta"]) == 0
    finally:
        fake.close()
    out = capsys.readouterr().out
    assert "ta        Bell, Ann" in out and "ab123" in out and "Student" not in out


def test_csv_without_the_columns_is_refused(tmp_path):
    from canvas_tools import staff
    p = tmp_path / "x.csv"
    p.write_text("course,user\n18838,ab123\n")
    with pytest.raises(staff.StaffError, match="course_id,login,role"):
        staff.read_rows(str(p))
