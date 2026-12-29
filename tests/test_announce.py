import re

import pytest

from canvas_tools import announce, cli

from fake_canvas import GOOD_TOKEN, FakeCanvas


class School:
    """Courses with students, announcements and an Inbox that sends in the background."""

    def __init__(self):
        self.courses = {
            18861: {"id": 18861, "course_code": "ENGR-131-A", "workflow_state": "available", "total_students": 3},
            20240: {"id": 20240, "course_code": "ENGR-131-B", "workflow_state": "available", "total_students": 2},
            3306: {"id": 3306, "course_code": "SANDBOX", "workflow_state": "unpublished", "total_students": 1},
        }
        self.topics, self.sent, self.writes = {}, [], []
        self.ids = iter(range(500, 10000))
        self.drop_inbox = False

    def __call__(self, method, path, query, form):
        f = {k: v if k.endswith("[]") else v[0] for k, v in form.items()}
        if method != "GET":
            self.writes.append((method, path, f))
        if mm := re.fullmatch(r"courses/(\d+)", path):
            return self.courses[int(mm[1])]
        if mm := re.fullmatch(r"courses/(\d+)/discussion_topics", path):
            cid = int(mm[1])
            if method == "POST":
                t = {"id": next(self.ids), "course": cid, "title": f["title"], "message": f["message"],
                     "published": True, "posted_at": None if "delayed_post_at" in f else "2027-01-05T15:00:00Z",
                     "delayed_post_at": None}
                if "delayed_post_at" in f:
                    from datetime import datetime, timezone
                    t["delayed_post_at"] = datetime.fromisoformat(f["delayed_post_at"]).astimezone(
                        timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                self.topics[t["id"]] = t
                return t
            term = query.get("search_term", [""])[0].lower()
            return [t for t in self.topics.values() if t["course"] == cid and term in t["title"].lower()]
        if mm := re.fullmatch(r"courses/(\d+)/discussion_topics/(\d+)", path):
            return self.topics[int(mm[2])]
        if path == "conversations":
            if method == "POST":
                (rcpt,) = f["recipients[]"]
                cid = int(re.fullmatch(r"course_(\d+)_students", rcpt)[1])
                assert f["context_code"] == f"course_{cid}" and f["bulk_message"] == "true"
                if not self.drop_inbox:
                    for i in range(self.courses[cid]["total_students"]):
                        self.sent.append({"id": next(self.ids), "course": cid, "subject": f["subject"]})
                return []                                   # mode=async: Canvas answers with nothing
            assert query["scope"] == ["sent"]
            cid = int(query["filter[]"][0].removeprefix("course_"))
            return [c for c in self.sent if c["course"] == cid]
        raise KeyError(path)


@pytest.fixture
def run(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("CANVAS_API_TOKEN", GOOD_TOKEN)
    monkeypatch.setattr(announce, "READ_BACK_WAIT", 10)
    monkeypatch.setattr(announce.time, "sleep", lambda s: None)
    servers = []

    def run(school, *argv):
        fake = FakeCanvas(app=school)
        servers.append(fake)
        code = cli.main(["--base-url", fake.base_url, "announce", *argv])
        return code, capsys.readouterr()

    yield run
    for s in servers:
        s.close()


ARGS = ["--course", "18861", "--course", "20240", "--subject", "Welcome", "--body", "Hi all.\n\nSee you Tuesday."]


def test_dry_run_sends_nothing(run):
    s = School()
    code, out = run(s, *ARGS)
    assert code == 0 and s.writes == []
    assert "send     announcement to 3 student(s)" in out.out and "Dry run: nothing was sent" in out.out
    assert "| <p>Hi all.</p><p>See you Tuesday.</p>" in out.out


def test_announcement_is_posted_read_back_and_not_sent_twice(run):
    s = School()
    code, out = run(s, *ARGS, "--apply")
    assert code == 0, out
    assert sorted(t["course"] for t in s.topics.values()) == [18861, 20240]
    (post,) = [w for w in s.writes if w[1] == "courses/18861/discussion_topics"]
    assert post[2]["is_announcement"] == "true" and post[2]["published"] == "true"
    assert out.out.count("ok       announcement posted") == 2

    s.writes.clear()
    code, out = run(s, *ARGS, "--apply")                 # a rerun must not send again
    assert code == 1 and s.writes == [] and out.out.count("already has an announcement") == 2
    code, out = run(s, *ARGS, "--again", "--apply")
    assert code == 0 and len(s.topics) == 4


def test_unpublished_course_is_refused_and_the_rest_still_go(run):
    s = School()
    code, out = run(s, "--course", "3306", "--course", "18861", "--subject", "x", "--body", "y", "--apply")
    assert code == 1 and "is unpublished: students would not get it" in out.out
    assert [t["course"] for t in s.topics.values()] == [18861]


def test_delayed_announcement(run):
    s = School()
    code, out = run(s, *ARGS[:2], "--subject", "Later", "--body", "b", "--delay", "2099-01-12 18:00", "--apply")
    assert code == 0, out
    (t,) = s.topics.values()
    assert t["delayed_post_at"] == "2099-01-12T23:00:00Z"
    assert "Posts:   Mon 2099-01-12 18:00 EST" in out.out and "scheduled for Mon 2099-01-12 18:00 EST" in out.out


def test_bad_delays_are_refused_before_anything(run):
    for argv in (["--delay", "2001-01-01 10:00"], ["--delay", "2099-01-12"], ["--delay", "2099-01-12 18:00",
                                                                               "--via", "inbox"]):
        s = School()
        code, out = run(s, *ARGS, *argv, "--apply")
        assert code == 1 and s.writes == [] and "error:" in out.err


def test_inbox_sends_each_student_a_private_copy_and_counts_them(run):
    s = School()
    code, out = run(s, *ARGS, "--via", "inbox", "--apply")
    assert code == 0, out
    posts = [w for w in s.writes if w[1] == "conversations"]
    assert len(posts) == 2 and all(p[2]["group_conversation"] == "false" for p in posts)
    assert posts[0][2]["body"] == "Hi all.\n\nSee you Tuesday."
    assert "ok       3 message(s) in Sent" in out.out
    s.writes.clear()
    code, out = run(s, *ARGS, "--via", "inbox", "--apply")
    assert code == 1 and s.writes == [] and "already has 3 sent message(s)" in out.out
    s.drop_inbox = True                                  # --again: the earlier copies must not count
    code, out = run(s, *ARGS[:2], "--subject", "Welcome", "--body", "b", "--via", "inbox", "--again", "--apply")
    assert code == 1 and "0 of 3 message(s) in Sent" in out.out


def test_inbox_messages_missing_from_sent_are_reported(run):
    s = School()
    s.drop_inbox = True
    code, out = run(s, *ARGS[:2], "--subject", "Hi", "--body", "b", "--via", "inbox", "--apply")
    assert code == 1 and "MISMATCH 0 of 3 message(s) in Sent" in out.out


def test_inbox_refuses_html(run, tmp_path):
    (tmp_path / "m.html").write_text("<p>x</p>")
    s = School()
    code, out = run(s, *ARGS[:2], "--subject", "Hi", "--body-file", str(tmp_path / "m.html"), "--via", "inbox")
    assert code == 1 and "plain text" in out.err and s.writes == []


def test_html_file_is_used_as_is_for_an_announcement(run, tmp_path):
    (tmp_path / "m.html").write_text("<h2>Week 1</h2><p>Go</p>")
    s = School()
    code, out = run(s, *ARGS[:2], "--subject", "W1", "--body-file", str(tmp_path / "m.html"), "--apply")
    assert code == 0 and next(iter(s.topics.values()))["message"] == "<h2>Week 1</h2><p>Go</p>"
