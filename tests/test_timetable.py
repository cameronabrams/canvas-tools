from datetime import date

import pytest

from canvas_tools import cli, timetable

from fake_canvas import GOOD_TOKEN, FakeCanvas

REGISTRAR = """ENGR\t131\tLab\tFace-To-Face\t060\t21194\tIntroductory Programming for Engineers\t
W\t01:00 pm - 02:50 pm
Cameron F Abrams, Gail L Rosen
ENGR\t131\tLecture\tFace-To-Face\tA\t21205\tIntroductory Programming for Engineers\t
T\t02:00 pm - 03:50 pm
Cameron F Abrams, Gail L Rosen
ENGR\t131\tLab\tFace-To-Face\t066\t21200\tIntroductory Programming for Engineers\t
F\t09:00 am - 10:50 am
Gail L Rosen, Cameron F Abrams
"""

COURSES = [
    {"id": 18838, "course_code": "ENGR-131-060 - WI 26-27"},
    {"id": 18861, "course_code": "ENGR-131-A - WI 26-27"},
    {"id": 18849, "course_code": "ENGR-131-066 - WI 26-27"},
    {"id": 3306, "course_code": "Cameron Abrams Sandbox"},
]


def test_parse_registrar_listing():
    ms = timetable.parse_schedule(REGISTRAR)
    assert [(m.kind, m.section, m.crn, m.days, m.start, m.end) for m in ms] == [
        ("Lab", "060", "21194", [2], "01:00 pm", "02:50 pm"),
        ("Lecture", "A", "21205", [1], "02:00 pm", "03:50 pm"),
        ("Lab", "066", "21200", [4], "09:00 am", "10:50 am"),
    ]
    assert ms[2].instructors == "Gail L Rosen, Cameron F Abrams"


def test_match_courses_by_code():
    ms = timetable.match_courses(timetable.parse_schedule(REGISTRAR), COURSES)
    assert [m.course_id for m in ms] == [18838, 18861, 18849]


def test_unmatched_section_is_an_error():
    with pytest.raises(timetable.ScheduleError, match="ENGR-131-060"):
        timetable.match_courses(timetable.parse_schedule(REGISTRAR), COURSES[1:])


def test_events_follow_daylight_saving_and_skip_dates():
    m = timetable.parse_schedule(REGISTRAR)[2]          # Fridays 9:00
    evs = timetable.meeting_events(m, date(2027, 3, 1), date(2027, 3, 31), skip={date(2027, 3, 19)})
    assert [e["start_at"] for e in evs] == [
        "2027-03-05T09:00:00-05:00",                    # EST
        "2027-03-12T09:00:00-05:00",
        "2027-03-26T09:00:00-04:00",                    # EDT after Mar 14; Mar 19 skipped
    ]
    assert evs[0]["end_at"] == "2027-03-05T10:50:00-05:00"
    assert evs[0]["title"] == "ENGR 131 Lab 066"


def test_csv_schedule_with_location():
    ms = timetable.parse_schedule("course_id,title,days,start,end,location\n42,Recitation,TR,10:00 am,10:50 am,CAT 61\n")
    evs = timetable.meeting_events(ms[0], date(2027, 1, 4), date(2027, 1, 10))
    assert [(e["start_at"][:10], e["title"], e["location_name"]) for e in evs] == [
        ("2027-01-05", "Recitation", "CAT 61"), ("2027-01-07", "Recitation", "CAT 61")]


def test_bad_inputs():
    with pytest.raises(timetable.ScheduleError):
        timetable.parse_schedule("nothing to see here")
    with pytest.raises(timetable.ScheduleError):
        timetable.parse_date("Jan 4")
    with pytest.raises(timetable.ScheduleError, match="before"):
        timetable.plan_timetables([], date(2027, 3, 1), date(2027, 1, 1))


def test_cli_dry_run_then_apply(tmp_path, monkeypatch, capsys):
    posted = []

    def app(method, path, query, form):
        if method == "GET" and path == "courses":
            return COURSES
        if method == "POST" and path.endswith("/calendar_events/timetable_events"):
            posted.append((path, form))
            return []
        raise KeyError(path)

    sched = tmp_path / "s.txt"
    sched.write_text(REGISTRAR)
    monkeypatch.setenv("CANVAS_API_TOKEN", GOOD_TOKEN)
    fake = FakeCanvas(app=app)
    try:
        args = ["--base-url", fake.base_url, "calendar", "timetable", str(sched),
                "--first", "2027-01-04", "--last", "2027-01-17", "--location", "TBA"]
        assert cli.main(args) == 0
        assert posted == []
        assert "18838  ENGR-131-060" in capsys.readouterr().out
        assert cli.main(args + ["--apply"]) == 0
    finally:
        fake.close()
    by_course = {p.split("/")[1]: f for p, f in posted}
    assert set(by_course) == {"18838", "18861", "18849"}
    lab = by_course["18838"]
    assert lab["events[][start_at]"] == ["2027-01-06T13:00:00-05:00", "2027-01-13T13:00:00-05:00"]
    assert lab["events[][location_name]"] == ["TBA", "TBA"]
    assert len(set(lab["events[][code]"])) == 2
