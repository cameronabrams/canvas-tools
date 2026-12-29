import json

import pytest

from canvas_tools import cli, content

from fake_canvas import GOOD_TOKEN, FakeCanvas
from fake_content import FakeContentCourse


@pytest.fixture
def site(tmp_path):
    (tmp_path / "pages").mkdir()
    (tmp_path / "pages/start.html").write_text("<h1>Start here</h1><p>Lecture: {{lecture}}</p>")
    (tmp_path / "pages/lec01.html").write_text(
        '<h2>Lecture 1</h2>\n<!-- note --><p><span style="font-weight: bold">Objects.</span></p>')
    (tmp_path / "pages/img").mkdir()
    (tmp_path / "pages/img/shot.png").write_bytes(b"\x89PNG fake")
    (tmp_path / "pages/setup.html").write_text(
        '<p><img src="img/shot.png" alt="Store"> <img src="https://example.com/x.png"></p>')
    (tmp_path / "syllabus.html").write_text("<p>Syllabus</p>")
    (tmp_path / "lec01.pdf").write_bytes(b"%PDF-1.4 fake slides")
    (tmp_path / "hello.py").write_text("print('hello')\n")
    manifest = {
        "courses": [{"id": 42, "vars": {"lecture": "A", "quiz_due": "2027-01-05 14:00"}}],
        "syllabus": "syllabus.html",
        "front_page": "Start here",
        "assignment_groups": [{"name": "Quizzes", "weight": 20}],
        "pages": [{"title": "Start here", "file": "pages/start.html"}],
        "modules": [{"name": "Week 0", "items": [{"page": "Python setup guide", "file": "pages/setup.html"}]},
                    {"name": "Week 1", "items": [
            {"header": "Lecture"},
            {"page": "Lecture 1 notes", "file": "pages/lec01.html"},
            {"file": "lec01.pdf", "title": "Lecture 1 slides (PDF)", "folder": "Lecture 1"},
            {"file": "hello.py", "folder": "Lecture 1/demos"},
            {"url": "https://docs.python.org/3/", "title": "Python docs"},
            {"assignment": "Lecture Quiz 1", "points": 100, "submission": "on_paper",
             "due": "{{quiz_due}}", "group": "Quizzes"},
        ]}],
    }
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest))
    return path


@pytest.fixture
def run(monkeypatch, capsys):
    monkeypatch.setenv("CANVAS_API_TOKEN", GOOD_TOKEN)
    servers = []

    def run(course, *argv):
        fake = FakeCanvas(app=course)
        course.base_url = fake.base_url
        servers.append(fake)
        code = cli.main(["--base-url", fake.base_url, *argv])
        run.requests += fake.requests
        return code, capsys.readouterr()

    run.requests = []
    yield run
    for s in servers:
        s.close()


def test_dry_run_writes_nothing(run, site):
    course = FakeContentCourse()
    code, out = run(course, "content", "push", str(site))
    assert code == 0 and course.writes == []
    for line in ["create   page          Start here", "upload   file          Lecture 1/lec01.pdf  [unpublished]",
                 "create   module        Week 1", "create   assignment    Lecture Quiz 1  [unpublished]"]:
        assert line in out.out


def test_push_creates_everything_unpublished_then_rerun_is_a_no_op(run, site):
    course = FakeContentCourse()
    code, out = run(course, "content", "push", str(site), "--apply")
    assert code == 0, out
    assert "read back: Canvas matches the manifest" in out.out
    assert all(not p["published"] for p in course.pages.values())
    assert all(f["locked"] for f in course.files.values() if f["display_name"] != "shot.png")
    (a,) = course.assignments.values()
    assert not a["published"] and a["submission_types"] == ["on_paper"] and a["points_possible"] == 100
    assert a["due_at"] == "2027-01-05T19:00:00Z"                        # 2 pm EST
    mod = list(course.modules.values())[1]
    assert not mod["published"]
    assert [i["title"] for i in mod["items"]] == [
        "Lecture", "Lecture 1 notes", "Lecture 1 slides (PDF)", "hello.py", "Python docs", "Lecture Quiz 1"]
    assert course.pages["start-here"]["body"].startswith("<h1>Start here</h1><p>Lecture: A</p>")
    assert course.course["syllabus_body"].startswith("<p>Syllabus</p>")
    assert "Objects." in course.pages["lecture-1-notes"]["body"]          # Canvas rewrote it; still "same" below
    assert course.course["default_view"] == "modules"                   # push never sets the home page

    course.writes.clear()
    code, out = run(course, "content", "push", str(site), "--apply")
    assert code == 0 and course.writes == [] and "nothing to do" in out.out


def test_token_never_goes_to_file_storage(run, site):
    course = FakeContentCourse()
    run(course, "content", "push", str(site), "--apply")
    run(course, "content", "push", str(site))                            # compares files: downloads them
    storage = [(p, auth) for p, _, auth in run.requests if p.startswith(("/upload/", "/download/"))]
    assert {p.split("/")[1] for p, _ in storage} == {"upload", "download"}
    assert all(auth is None for _, auth in storage)


def test_changed_page_and_file_update_in_place(run, site):
    course = FakeContentCourse()
    run(course, "content", "push", str(site), "--apply")
    (site.parent / "pages/lec01.html").write_text("<h2>Lecture 1</h2><p>Objects, revised.</p>")
    (site.parent / "lec01.pdf").write_bytes(b"%PDF-1.4 new slides!")      # same size, new content
    code, out = run(course, "content", "push", str(site), "--apply")
    assert code == 0, out
    assert "update   page          Lecture 1 notes" in out.out
    assert "replace  file          Lecture 1/lec01.pdf" in out.out
    assert "relink" in out.out                                           # the module item follows the new file
    assert len(course.pages) == 3 and len(course.files) == 3
    (pdf,) = [f for f in course.files.values() if f["display_name"] == "lec01.pdf"]
    assert pdf["locked"]                                                 # still hidden after replacing
    mod = list(course.modules.values())[1]
    assert [i["content_id"] for i in mod["items"] if i["type"] == "File"][0] == pdf["id"]


def test_whitespace_only_html_change_is_same(run, site):
    course = FakeContentCourse()
    run(course, "content", "push", str(site), "--apply")
    (site.parent / "pages/lec01.html").write_text(
        '<h2>Lecture 1</h2>   <!-- note --><p><span style="font-weight: bold">Objects.</span></p>\n\n')
    course.writes.clear()
    run(course, "content", "push", str(site), "--apply")
    assert course.writes == []


def test_items_not_in_the_manifest_are_left_alone(run, site):
    course = FakeContentCourse()
    run(course, "content", "push", str(site), "--apply")
    mod = list(course.modules.values())[1]
    mod["items"].insert(0, {"id": 999, "type": "SubHeader", "title": "Mine", "published": True})
    code, out = run(course, "content", "push", str(site), "--apply")
    assert code == 0, out
    assert "extra    item          Mine (SubHeader, left alone)" in out.out
    assert [i["title"] for i in mod["items"]][-1] == "Mine"              # moved after the manifest's items
    assert any(i["id"] == 999 for i in mod["items"])


def test_publish_makes_it_visible_and_sets_the_front_page(run, site):
    course = FakeContentCourse()
    run(course, "content", "push", str(site), "--apply")
    code, out = run(course, "content", "publish", str(site))
    assert code == 0 and "publish  page          Start here" in out.out
    assert not course.pages["start-here"]["published"]                   # dry run
    code, out = run(course, "content", "publish", str(site), "--apply")
    assert code == 0, out
    assert all(p["published"] for p in course.pages.values())
    assert not any(f["locked"] for f in course.files.values())
    assert all(a["published"] for a in course.assignments.values())
    for mod in course.modules.values():
        assert mod["published"] and all(i["published"] for i in course._items(mod))
    assert course.pages["start-here"]["front_page"] and course.course["default_view"] == "wiki"


def test_publish_one_module_leaves_the_rest(run, site):
    course = FakeContentCourse()
    run(course, "content", "push", str(site), "--apply")
    code, out = run(course, "content", "publish", str(site), "--module", "Week 1", "--apply")
    assert not course.pages["python-setup-guide"]["published"]
    assert code == 0, out
    assert not course.pages["start-here"]["published"]
    assert course.pages["lecture-1-notes"]["published"]
    assert course.course["default_view"] == "modules"


def test_undefined_var_stops_before_any_write(run, site):
    m = json.loads(site.read_text())
    m["courses"].append({"id": 43, "vars": {"lecture": "B"}})            # no quiz_due
    site.write_text(json.dumps(m))
    course = FakeContentCourse()
    code, out = run(course, "content", "push", str(site), "--apply")
    assert code == 1 and "{{quiz_due}} is not defined" in out.err
    assert course.writes == []


def test_file_paths_take_each_courses_vars(run, site):
    d = site.parent
    (d / "syllabus-A.html").write_text("<p>Syllabus for lecture A</p>")
    (d / "pages/img-A").mkdir()
    (d / "pages/img-A/map.png").write_bytes(b"\x89PNG fake")
    (d / "pages/room-A.html").write_text('<p>Room for {{lecture}} <img src="img-{{lecture}}/map.png"></p>')
    m = json.loads(site.read_text())
    m["syllabus"] = {"file": "syllabus-{{lecture}}.html", "keep_existing": True}
    m["pages"].append({"title": "Room", "file": "pages/room-{{lecture}}.html"})
    site.write_text(json.dumps(m))
    course = FakeContentCourse()
    code, out = run(course, "content", "push", str(site), "--apply")
    assert code == 0, out
    assert course.course["syllabus_body"].startswith("<p>Syllabus for lecture A</p>")
    assert "Room for A" in course.pages["room"]["body"]
    assert any(f["display_name"] == "map.png" for f in course.files.values())
    m["courses"].append({"id": 43, "vars": {"lecture": "B", "quiz_due": "2027-01-05 14:00"}})
    site.write_text(json.dumps(m))
    with pytest.raises(content.ContentError, match="no such file pages/room-B.html for course 43"):
        content.load_manifest(site)
    (d / "pages/room-B.html").write_text('<p><img src="img-{{lecture}}/map.png"></p>')
    with pytest.raises(content.ContentError, match="no such file syllabus-B.html for course 43"):
        content.load_manifest(site)
    (d / "syllabus-B.html").write_text("<p>B</p>")
    with pytest.raises(content.ContentError, match="no such file pages/img-B/map.png"):
        content.load_manifest(site)
    m["courses"][1]["vars"] = {"quiz_due": "2027-01-05 14:00"}           # no lecture
    site.write_text(json.dumps(m))
    with pytest.raises(content.ContentError, match=r"course 43: \{\{lecture\}\} is not defined"):
        content.load_manifest(site)


def test_manifest_errors(tmp_path):
    p = tmp_path / "m.json"
    p.write_text(json.dumps({"courses": [42], "modules": [{"name": "W", "items": [{"file": "nope.pdf"}]}]}))
    with pytest.raises(content.ContentError, match="no such file nope.pdf"):
        content.load_manifest(p)
    p.write_text(json.dumps({"courses": [42], "front_page": "X"}))
    with pytest.raises(content.ContentError, match="front_page"):
        content.load_manifest(p)
    with pytest.raises(content.ContentError, match="due date"):
        content.parse_due("Jan 5")


def test_course_not_in_manifest_is_refused(run, site):
    code, out = run(FakeContentCourse(), "content", "push", str(site), "--course", "18861")
    assert code == 1 and "not in the manifest" in out.err


def test_due_date_without_time_is_end_of_day():
    assert content.parse_due("2027-03-12").isoformat() == "2027-03-12T23:59:00-05:00"


def test_page_images_are_uploaded_and_linked(run, site):
    course = FakeContentCourse()
    code, out = run(course, "content", "push", str(site))
    assert "upload   file          page files/shot.png  [link only]" in out.out
    code, out = run(course, "content", "push", str(site), "--apply")
    assert code == 0, out
    (img,) = [f for f in course.files.values() if f["display_name"] == "shot.png"]
    assert img["hidden"] and not img["locked"]                          # shown in the page, not listed in Files
    body = course.pages["python-setup-guide"]["body"]
    assert f'<img src="/courses/42/files/{img["id"]}/preview" alt="Store">' in body
    assert 'data-canvas-tools="' in body
    assert 'src="https://example.com/x.png"' in body                     # remote images untouched
    course.writes.clear()
    run(course, "content", "push", str(site), "--apply")
    assert course.writes == []


def test_missing_page_image_is_a_manifest_error(site):
    (site.parent / "pages/img/shot.png").unlink()
    with pytest.raises(content.ContentError, match="no such file pages/img/shot.png"):
        content.load_manifest(site)


def test_clean_deletes_what_the_manifest_made_and_keeps_the_rest(run, site):
    course = FakeContentCourse()
    run(course, "content", "push", str(site), "--apply")
    run(course, "content", "publish", str(site), "--apply")              # front page set: must be unset first
    week0 = list(course.modules.values())[0]
    week0["items"].append({"id": 999, "type": "SubHeader", "title": "Mine", "published": True})
    mine = {"id": 998, "name": "Mine", "published": True, "assignment_group_id":
            next(g["id"] for g in course.groups.values() if g["name"] == "Quizzes")}
    course.assignments[998] = mine
    course.writes.clear()
    code, out = run(course, "content", "clean", str(site))
    assert code == 0 and course.writes == []
    assert "delete   page          Start here" in out.out
    code, out = run(course, "content", "clean", str(site), "--apply")
    assert code == 0, out
    assert "all of it is gone" in out.out
    assert course.pages == {} and course.files == {}
    assert [m["name"] for m in course.modules.values()] == ["Week 0"]   # kept: holds my item
    assert [i["title"] for i in week0["items"]] == ["Mine"]
    assert list(course.assignments) == [998]                            # kept, and so is its group
    assert [g["name"] for g in course.groups.values()] == ["Quizzes"]
    assert course.course["default_view"] == "modules"


def test_clean_keeps_assignments_with_submissions(run, site):
    course = FakeContentCourse()
    run(course, "content", "push", str(site), "--apply")
    (a,) = course.assignments.values()
    a["has_submitted_submissions"] = True
    code, out = run(course, "content", "clean", str(site), "--apply")
    assert code == 0, out
    assert "keep     assignment    Lecture Quiz 1 (has submissions or grades)" in out.out
    assert list(course.assignments.values()) == [a]
    assert "keep     group         Quizzes (holds 1 other assignment(s))" in out.out


def test_clean_works_after_local_files_are_gone(run, site):
    course = FakeContentCourse()
    run(course, "content", "push", str(site), "--apply")
    (site.parent / "lec01.pdf").unlink()
    with pytest.raises(content.ContentError):
        content.load_manifest(site)                                     # push still insists
    code, out = run(course, "content", "clean", str(site), "--apply")
    assert code == 0, out
    assert course.files == {} and course.pages == {}


def test_push_never_unlinks_an_external_tool(run, site):
    course = FakeContentCourse()
    run(course, "content", "push", str(site), "--apply")
    (a,) = course.assignments.values()
    a["submission_types"] = ["external_tool"]            # linked to Gradescope by hand
    code, out = run(course, "content", "push", str(site), "--apply")
    assert code == 0, out
    assert 'keep     assignment    Lecture Quiz 1 (linked to an external tool; manifest says "on_paper")' in out.out
    assert a["submission_types"] == ["external_tool"]


def test_external_tool_assignment_is_created_for_linking_by_hand(run, site):
    m = json.loads(site.read_text())
    m["modules"][1]["items"][-1]["submission"] = "external_tool"
    site.write_text(json.dumps(m))
    course = FakeContentCourse()
    code, out = run(course, "content", "push", str(site), "--apply")
    assert code == 0, out
    assert "Lecture Quiz 1  [unpublished; then link it to its tool by hand]" in out.out
    (a,) = course.assignments.values()
    assert a["submission_types"] == ["none"]
    code, out = run(course, "content", "push", str(site))
    assert "keep     assignment    Lecture Quiz 1 (not linked to its tool yet: link it by hand)" in out.out
    a["submission_types"] = ["external_tool"]
    code, out = run(course, "content", "push", str(site))
    assert "link it by hand" not in out.out and "same     assignment    Lecture Quiz 1" in out.out


def test_syllabus_can_keep_what_is_already_there(run, site):
    m = json.loads(site.read_text())
    m["syllabus"] = {"file": "syllabus.html", "keep_existing": True}
    site.write_text(json.dumps(m))
    course = FakeContentCourse()
    drexel = '<h3>Academic Policies</h3><ul><li><a href="https://drexel.edu/x">Integrity</a></li></ul>'
    course.course["syllabus_body"] = drexel
    code, out = run(course, "content", "push", str(site), "--apply")
    assert code == 0, out
    assert "syllabus.html (above the existing content, which is kept)" in out.out
    body = course.course["syllabus_body"]
    assert body.startswith("<p>Syllabus</p>") and body.endswith(drexel)
    (site.parent / "syllabus.html").write_text("<p>Syllabus v2</p>")
    code, out = run(course, "content", "push", str(site), "--apply")
    assert code == 0, out
    body = course.course["syllabus_body"]
    assert "v2" in body and body.count("Syllabus") == 1 and body.endswith(drexel)   # replaced, not stacked
    code, out = run(course, "content", "push", str(site))
    assert "same     syllabus" in out.out


def test_group_drop_rules_and_weighting(run, site):
    m = json.loads(site.read_text())
    m["group_weights"] = True
    m["assignment_groups"] = [{"name": "Quizzes", "weight": 20, "drop_lowest": 2}]
    quiz = m["modules"][1]["items"][-1]
    m["modules"][1]["items"] += [dict(quiz, assignment=f"Lecture Quiz {n}") for n in (2, 3)]
    site.write_text(json.dumps(m))
    course = FakeContentCourse()
    code, out = run(course, "content", "push", str(site))                       # dry run counts the 3 to come
    assert "update   rules         Quizzes (drop_lowest 0 -> 2)" in out.out
    code, out = run(course, "content", "push", str(site), "--apply")
    assert code == 0, out
    (g,) = course.groups.values()
    assert g["rules"] == {"drop_lowest": 2} and course.course["apply_assignment_group_weights"] is True
    assert "note: the course's group weights add up to 20%, not 100%" in out.out
    g["rules"]["never_drop"] = [7]                       # set by hand in Canvas
    m["assignment_groups"][0]["drop_lowest"] = 1
    site.write_text(json.dumps(m))
    code, out = run(course, "content", "push", str(site), "--apply")
    assert code == 0, out
    assert "update   rules         Quizzes (drop_lowest 2 -> 1)" in out.out
    assert g["rules"] == {"drop_lowest": 1, "never_drop": [7]}
    code, out = run(course, "content", "push", str(site))
    assert "same     rules         Quizzes" in out.out and "same     course        weight final grade by group: on" in out.out


def test_bad_drop_rule_is_a_manifest_error(site):
    m = json.loads(site.read_text())
    m["assignment_groups"][0]["drop_lowest"] = "two"
    site.write_text(json.dumps(m))
    with pytest.raises(content.ContentError, match="drop_lowest must be a whole number"):
        content.load_manifest(str(site))


def test_drop_rule_bigger_than_the_group_is_held_back(run, site):
    m = json.loads(site.read_text())
    m["assignment_groups"] = [{"name": "Quizzes", "drop_lowest": 2}]   # the group has 1 assignment
    site.write_text(json.dumps(m))
    course = FakeContentCourse()
    code, out = run(course, "content", "push", str(site), "--apply")
    assert code == 0, out                     # held back, and the rest of the push still happened
    assert "keep     rules         Quizzes (drop_lowest 0 -> 2 held back: the group has 1 assignment(s)" in out.out
    (g,) = course.groups.values()
    assert g["rules"] == {} and len(course.assignments) == 1


def _gradebook_only(site, **extra):
    """The site's quiz moved out of Week 1 into top-level assignments."""
    m = json.loads(site.read_text())
    quiz = m["modules"][1]["items"].pop()
    m["assignments"] = [dict(quiz, **extra)]
    site.write_text(json.dumps(m))


def test_moving_an_assignment_to_top_level_keeps_it(run, site):
    course = FakeContentCourse()
    run(course, "content", "push", str(site), "--apply")
    (a,) = course.assignments.values()
    assert a["due_at"]
    _gradebook_only(site, due=None)
    code, out = run(course, "content", "push", str(site))
    assert 'remove     Assignment  Lecture Quiz 1 from module "Week 1" (assignment kept)' in out.out
    assert "update   assignment    Lecture Quiz 1 (due_at)" in out.out
    assert "left alone" not in out.out
    code, out = run(course, "content", "push", str(site), "--apply")
    assert code == 0, out                                      # and the read-back found nothing left
    assert list(course.assignments.values()) == [a] and a["due_at"] is None
    week1 = next(mod for mod in course.modules.values() if mod["name"] == "Week 1")
    assert "Assignment" not in [i["type"] for i in week1["items"]]
    code, out = run(course, "content", "push", str(site))
    assert "remove" not in out.out and "same     assignment    Lecture Quiz 1" in out.out


def test_no_due_key_leaves_a_due_date_alone(run, site):
    course = FakeContentCourse()
    run(course, "content", "push", str(site), "--apply")
    (a,) = course.assignments.values()
    due = a["due_at"]
    m = json.loads(site.read_text())
    del m["modules"][1]["items"][-1]["due"]
    site.write_text(json.dumps(m))
    code, out = run(course, "content", "push", str(site), "--apply")
    assert code == 0, out
    assert a["due_at"] == due


def test_top_level_assignments_publish_and_clean(run, site):
    _gradebook_only(site)
    course = FakeContentCourse()
    code, out = run(course, "content", "push", str(site), "--apply")
    assert code == 0, out
    (a,) = course.assignments.values()
    assert not a["published"] and not any(i["type"] == "Assignment" for mod in course.modules.values()
                                          for i in mod["items"])
    run(course, "content", "publish", str(site), "--apply")
    assert a["published"]
    code, out = run(course, "content", "clean", str(site), "--apply")
    assert code == 0, out
    assert not course.assignments


def test_assignment_in_a_module_and_at_top_level_is_an_error(site):
    m = json.loads(site.read_text())
    m["assignments"] = [{"assignment": "Lecture Quiz 1"}]
    site.write_text(json.dumps(m))
    with pytest.raises(content.ContentError, match="also a module item"):
        content.load_manifest(str(site))


def test_clean_removes_an_empty_module_named_alone(run, site, tmp_path):
    course = FakeContentCourse()
    run(course, "content", "push", str(site), "--apply")
    week0 = next(mod for mod in course.modules.values() if mod["name"] == "Week 0")
    week0["items"].clear()                               # its only item went elsewhere
    mini = tmp_path / "empty.json"
    mini.write_text(json.dumps({"courses": [42], "modules": [{"name": "Week 0"}, {"name": "Week 1"}]}))
    code, out = run(course, "content", "clean", str(mini), "--apply")
    assert "delete   module        Week 0" in out.out
    assert "keep     module        Week 1 (holds" in out.out
    assert [mod["name"] for mod in course.modules.values()] == ["Week 1"]


def _with_staff_page(site):
    (site.parent / "pages/guide.html").write_text("<p>Answers</p>")
    m = json.loads(site.read_text())
    m["pages"].append({"title": "Lab 1 TA guide", "file": "pages/guide.html", "publish": False})
    site.write_text(json.dumps(m))
    return m


def test_publish_leaves_a_staff_page_unpublished_and_unpublishes_a_leak(run, site):
    _with_staff_page(site)
    course = FakeContentCourse()
    run(course, "content", "push", str(site), "--apply")
    code, out = run(course, "content", "publish", str(site), "--apply")
    assert code == 0, out
    assert "same     page          Lab 1 TA guide (staff only)  [unpublished]" in out.out
    assert not course.pages["lab-1-ta-guide"]["published"] and course.pages["start-here"]["published"]
    course.pages["lab-1-ta-guide"]["published"] = True          # published by hand
    code, out = run(course, "content", "publish", str(site), "--apply")
    assert code == 0, out
    assert "unpublish page          Lab 1 TA guide (staff only)" in out.out
    assert not course.pages["lab-1-ta-guide"]["published"]


def test_staff_page_in_a_module_or_as_front_page_is_an_error(site):
    m = _with_staff_page(site)
    m["modules"][0]["items"].append({"page": "Lab 1 TA guide", "file": "pages/guide.html"})
    site.write_text(json.dumps(m))
    with pytest.raises(content.ContentError, match="keep it out of modules"):
        content.load_manifest(str(site))
    m["modules"][0]["items"].pop()
    m["front_page"] = "Lab 1 TA guide"
    site.write_text(json.dumps(m))
    with pytest.raises(content.ContentError, match="front page must be published"):
        content.load_manifest(str(site))


def test_module_with_only_a_header_and_a_tool_assignment(run, site):
    m = json.loads(site.read_text())
    m["modules"].append({"name": "Week 6: Midterm exam", "items": [
        {"header": "Midterm week"},
        {"assignment": "Lab 6", "points": 40, "submission": "external_tool", "group": "Quizzes"}]})
    site.write_text(json.dumps(m))
    course = FakeContentCourse()
    code, out = run(course, "content", "push", str(site), "--apply")
    assert code == 0, out
    code, out = run(course, "content", "publish", str(site), "--apply")
    assert code == 0, out
    week6 = next(mod for mod in course.modules.values() if mod["name"] == "Week 6: Midterm exam")
    assert week6["published"] and [i["type"] for i in week6["items"]] == ["SubHeader", "Assignment"]
    code, out = run(course, "content", "push", str(site))
    assert code == 0 and "nothing to do" in out.out
    assert "Lab 6 (not linked to its tool yet: link it by hand)" in out.out


def test_a_page_without_a_file_is_only_unpublished(run, site):
    m = json.loads(site.read_text())
    m["pages"].append({"title": "DU Instructional Template Home Page", "publish": False})
    site.write_text(json.dumps(m))
    course = FakeContentCourse()
    course.pages["du-instructional-template-home-page"] = {
        "url": "du-instructional-template-home-page", "title": "DU Instructional Template Home Page",
        "body": "<p>Drexel template</p>", "published": True, "front_page": False}
    code, out = run(course, "content", "push", str(site), "--apply")
    assert code == 0, out
    assert "Template" not in out.out                                      # push leaves it alone
    code, out = run(course, "content", "publish", str(site), "--apply")
    assert code == 0, out
    assert "unpublish page          DU Instructional Template Home Page (content left alone)" in out.out
    tpl = course.pages["du-instructional-template-home-page"]
    assert not tpl["published"] and tpl["body"] == "<p>Drexel template</p>"
    code, out = run(course, "content", "clean", str(site), "--apply")
    assert code == 0, out
    assert "du-instructional-template-home-page" in course.pages          # not ours: never deleted


def _template_is_front_page(site, course):
    m = json.loads(site.read_text())
    m["pages"].append({"title": "DU Instructional Template Home Page", "publish": False})
    site.write_text(json.dumps(m))
    course.pages["du-instructional-template-home-page"] = {
        "url": "du-instructional-template-home-page", "title": "DU Instructional Template Home Page",
        "body": "<p>Drexel template</p>", "published": True, "front_page": True}
    course.course["default_view"] = "wiki"


def test_a_foreign_front_page_is_unpublished_after_ours_replaces_it(run, site):
    course = FakeContentCourse()
    _template_is_front_page(site, course)
    run(course, "content", "push", str(site), "--apply")
    code, out = run(course, "content", "publish", str(site), "--apply")
    assert code == 0, out.out + out.err
    lines = out.out.splitlines()
    front = next(i for i, l in enumerate(lines) if "front page" in l and "Start here" in l)
    tpl = next(i for i, l in enumerate(lines) if "unpublish" in l and "Template" in l)
    assert front < tpl                                                     # replaced first, then unpublished
    assert course.pages["start-here"]["front_page"]
    assert not course.pages["du-instructional-template-home-page"]["published"]


def test_a_foreign_front_page_with_nothing_to_replace_it_is_kept(run, site):
    course = FakeContentCourse()
    _template_is_front_page(site, course)
    m = json.loads(site.read_text())
    del m["front_page"]
    site.write_text(json.dumps(m))
    run(course, "content", "push", str(site), "--apply")
    code, out = run(course, "content", "publish", str(site), "--apply")
    assert code == 0, out.out + out.err
    assert "DU Instructional Template Home Page (the front page: set front_page in the manifest to replace it)" \
        in out.out
    assert course.pages["du-instructional-template-home-page"]["published"]


def test_unpublish_only_page_missing_from_a_course_is_fine(run, site):
    m = json.loads(site.read_text())
    m["pages"].append({"title": "DU Instructional Template Home Page", "publish": False})
    site.write_text(json.dumps(m))
    course = FakeContentCourse()
    run(course, "content", "push", str(site), "--apply")
    code, out = run(course, "content", "publish", str(site), "--apply")
    assert code == 0, out
    assert "same     page          DU Instructional Template Home Page (not in this course)" in out.out


def test_page_without_a_file_must_be_unpublish_only(site):
    m = json.loads(site.read_text())
    m["pages"].append({"title": "Orphan"})
    site.write_text(json.dumps(m))
    with pytest.raises(content.ContentError, match="needs a file"):
        content.load_manifest(str(site))


def test_course_settings(run, site):
    m = json.loads(site.read_text())
    m["settings"] = {"hide_final_grades": True}
    site.write_text(json.dumps(m))
    course = FakeContentCourse()
    code, out = run(course, "content", "push", str(site))
    assert "update   setting       hide_final_grades: false -> true" in out.out
    assert course.settings["hide_final_grades"] is False
    code, out = run(course, "content", "push", str(site), "--apply")
    assert code == 0, out
    assert course.settings["hide_final_grades"] is True
    code, out = run(course, "content", "push", str(site))
    assert "same     setting       hide_final_grades: true" in out.out
    m["settings"] = {"hide_final_grade": True}
    site.write_text(json.dumps(m))
    with pytest.raises(content.ContentError, match="settings can hold"):
        content.load_manifest(str(site))


def _post_manually(site, value):
    m = json.loads(site.read_text())
    m["modules"][1]["items"][-1]["post_manually"] = value          # Lecture Quiz 1
    site.write_text(json.dumps(m))


def test_post_policy_is_set_only_when_the_manifest_says(run, site):
    course = FakeContentCourse()
    code, out = run(course, "content", "push", str(site), "--apply")
    assert code == 0 and "post policy" not in out.out                   # absent: left alone
    (a,) = course.assignments.values()
    assert a["post_manually"] is False
    _post_manually(site, True)
    course.writes.clear()
    code, out = run(course, "content", "push", str(site))
    assert "set      post policy   Lecture Quiz 1: automatic -> manual" in out.out
    assert course.writes == []
    code, out = run(course, "content", "push", str(site), "--apply")
    assert code == 0, out
    assert a["post_manually"] is True and course.writes == [("POST", "/api/graphql")]
    code, out = run(course, "content", "push", str(site))
    assert "same     post policy   Lecture Quiz 1: manual" in out.out
    _post_manually(site, False)
    run(course, "content", "push", str(site), "--apply")
    assert a["post_manually"] is False


def test_post_policy_on_a_new_assignment(run, site):
    _post_manually(site, True)
    course = FakeContentCourse()
    code, out = run(course, "content", "push", str(site))
    assert "Lecture Quiz 1: course default -> manual" in out.out
    code, out = run(course, "content", "push", str(site), "--apply")
    assert code == 0, out
    (a,) = course.assignments.values()
    assert a["post_manually"] is True


def test_post_manually_must_be_a_boolean(site):
    _post_manually(site, "yes")
    with pytest.raises(content.ContentError, match="post_manually must be true or false"):
        content.load_manifest(site)


def _locked(site, when):
    m = json.loads(site.read_text())
    m["modules"][1]["unlock_at"] = when
    site.write_text(json.dumps(m))


def test_module_unlock_at_is_set_shown_in_eastern_and_read_back(run, site):
    _locked(site, "2099-01-12T18:00:00-05:00")
    course = FakeContentCourse()
    code, out = run(course, "content", "push", str(site))
    assert "create   module        Week 1  [unpublished; locked until Mon 2099-01-12 18:00 EST]" in out.out
    code, out = run(course, "content", "push", str(site), "--apply")
    assert code == 0 and "read back: Canvas matches the manifest" in out.out
    week0, week1 = course.modules.values()
    assert week1["unlock_at"] == "2099-01-12T23:00:00Z" and week0["unlock_at"] is None

    _locked(site, "2099-01-19 18:00")                                  # Eastern, without an offset
    code, out = run(course, "content", "push", str(site), "--apply")
    assert ("update   module        Week 1 (unlock_at: Mon 2099-01-12 18:00 EST -> Mon 2099-01-19 18:00 EST)"
            in out.out)
    assert code == 0 and week1["unlock_at"] == "2099-01-19T23:00:00Z"


def test_module_unlock_at_absent_leaves_it_and_null_clears_it(run, site):
    _locked(site, "2099-01-12T18:00:00-05:00")
    course = FakeContentCourse()
    run(course, "content", "push", str(site), "--apply")
    week1 = list(course.modules.values())[1]
    m = json.loads(site.read_text())
    del m["modules"][1]["unlock_at"]
    site.write_text(json.dumps(m))
    course.writes.clear()
    code, out = run(course, "content", "push", str(site), "--apply")
    assert code == 0 and course.writes == [] and week1["unlock_at"] == "2099-01-12T23:00:00Z"
    assert "same     module        Week 1  [unpublished; locked until Mon 2099-01-12 18:00 EST]" in out.out
    _locked(site, None)
    code, out = run(course, "content", "push", str(site), "--apply")
    assert code == 0 and week1["unlock_at"] is None and "unlock_at: Mon 2099-01-12 18:00 EST -> none" in out.out


def test_publish_a_locked_module_says_until_when(run, site):
    _locked(site, "2099-01-12T18:00:00-05:00")
    course = FakeContentCourse()
    run(course, "content", "push", str(site), "--apply")
    code, out = run(course, "content", "publish", str(site), "--apply")
    assert code == 0, out
    assert "publish  module        Week 1 (locked until Mon 2099-01-12 18:00 EST)" in out.out
    week1 = list(course.modules.values())[1]
    assert week1["published"] and week1["unlock_at"] == "2099-01-12T23:00:00Z"


def test_publish_refuses_when_canvas_lock_differs_from_the_manifest(run, site):
    course = FakeContentCourse()
    run(course, "content", "push", str(site), "--apply")                 # no lock yet
    _locked(site, "2099-01-12T18:00:00-05:00")
    course.writes.clear()
    code, out = run(course, "content", "publish", str(site), "--apply")
    assert code != 0 and course.writes == []
    assert 'module "Week 1" unlock_at in Canvas is not the manifest\'s; run content push first' in out.err + out.out


def test_bad_unlock_at_stops_before_any_write(run, site):
    for bad in ("2099-01-12", "next tuesday"):
        _locked(site, bad)
        course = FakeContentCourse()
        code, out = run(course, "content", "push", str(site), "--apply")
        assert code != 0 and course.writes == [] and "unlock_at" in out.err + out.out
