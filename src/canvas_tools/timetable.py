"""Class meeting times as Canvas calendar events, via the course timetable.

The schedule comes from the registrar's section listing (pasted text) or a
CSV. Meeting dates are generated between --first and --last, minus --skip
dates, and sent to Canvas's timetable_events endpoint, which replaces the
course's previous timetable events rather than adding to them: re-running
with corrected input updates the calendar, it does not duplicate it.
"""

import csv
import io
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

DAY_CODES = {"M": 0, "T": 1, "W": 2, "R": 3, "F": 4, "S": 5, "U": 6}
DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


class ScheduleError(Exception):
    pass


@dataclass
class Meeting:
    subject: str
    number: str
    kind: str        # Lecture, Lab, ...
    section: str
    crn: str
    days: list       # weekday numbers, Monday = 0
    start: str       # "01:00 pm"
    end: str
    location: str = ""
    instructors: str = ""
    course_id: int = None

    @property
    def label(self):
        return f"{self.subject} {self.number} {self.kind} {self.section}".strip()


_REGISTRAR = re.compile(
    r"(?P<subject>[A-Z]{2,5})\s+(?P<number>\d{2,4}[A-Z]?)\s+(?P<kind>[A-Za-z][\w/ -]*?)\s+"
    r"(?P<mode>[A-Za-z][\w-]*)\s+(?P<section>[0-9A-Z]{1,4})\s+(?P<crn>\d{5})\s+[^\n]*\n"
    r"\s*(?P<days>[MTWRFSU]+)\s+(?P<start>\d{1,2}:\d{2}\s*[ap]m)\s*-\s*(?P<end>\d{1,2}:\d{2}\s*[ap]m)"
    r"[^\n]*(?:\n(?P<instructors>[^\n]*))?",
    re.IGNORECASE,
)


def _days(code):
    try:
        return [DAY_CODES[c] for c in code.upper()]
    except KeyError:
        raise ScheduleError(f"unknown day code in {code!r}; use M T W R F S U") from None


def parse_registrar(text):
    """Meetings from Drexel's term master schedule / registration listing."""
    meetings = [
        Meeting(m["subject"], m["number"], m["kind"].strip(), m["section"], m["crn"],
                _days(m["days"]), m["start"], m["end"], instructors=(m["instructors"] or "").strip())
        for m in _REGISTRAR.finditer(text)
    ]
    if not meetings:
        raise ScheduleError("no sections found; expected registrar lines like "
                            '"ENGR 131 Lab Face-To-Face 060 21194 ..." followed by "W 01:00 pm - 02:50 pm"')
    return meetings


def parse_csv(text):
    """Meetings from a CSV: course_id,title,days,start,end[,location]."""
    meetings = []
    for row in csv.DictReader(io.StringIO(text)):
        m = Meeting("", "", row["title"].strip(), "", "", _days(row["days"].strip()),
                    row["start"].strip(), row["end"].strip(), location=(row.get("location") or "").strip(),
                    course_id=int(row["course_id"]))
        meetings.append(m)
    return meetings


def parse_schedule(text):
    first = text.lstrip().splitlines()[0] if text.strip() else ""
    if first.replace(" ", "").lower().startswith("course_id,"):
        return parse_csv(text)
    return parse_registrar(text)


def match_courses(meetings, courses):
    """Fill in course_id from course codes like "ENGR-131-060 - WI 26-27"."""
    for m in meetings:
        if m.course_id:
            continue
        prefix = f"{m.subject}-{m.number}-{m.section}".upper()
        found = [c for c in courses
                 if re.match(re.escape(prefix) + r"\b", (c.get("course_code") or "").upper())]
        if len(found) != 1:
            raise ScheduleError(f"{len(found)} of your courses have a code starting {prefix}; "
                                "use a CSV with explicit course_id values")
        m.course_id = found[0]["id"]
    return meetings


def _clock(text):
    return datetime.strptime(re.sub(r"\s+", " ", text.strip()).lower(), "%I:%M %p").time()


def meeting_events(m, first, last, skip=(), tz="America/New_York"):
    """Every dated occurrence of a meeting between first and last inclusive."""
    zone = ZoneInfo(tz)
    start, end = _clock(m.start), _clock(m.end)
    if end <= start:
        raise ScheduleError(f"{m.label}: ends ({m.end}) before it starts ({m.start})")
    events = []
    day = first
    while day <= last:
        if day.weekday() in m.days and day not in skip:
            s = datetime.combine(day, start, zone)
            e = datetime.combine(day, end, zone)
            events.append({
                "start_at": s.isoformat(),
                "end_at": e.isoformat(),
                "title": m.label if m.subject else m.kind,
                "location_name": m.location,
                "code": f"canvas-tools-{s:%Y%m%d-%H%M}",
            })
        day += timedelta(days=1)
    return events


def plan_timetables(meetings, first, last, skip=()):
    """{course_id: (meetings, events)}"""
    if last < first:
        raise ScheduleError(f"--last {last} is before --first {first}")
    plan = {}
    for m in meetings:
        ms, evs = plan.setdefault(m.course_id, ([], []))
        ms.append(m)
        evs.extend(meeting_events(m, first, last, skip))
    for _, evs in plan.values():
        evs.sort(key=lambda e: e["start_at"])
    return plan


def _event_form(events):
    data = []
    for e in events:
        for key in ("start_at", "end_at", "title", "location_name", "code"):
            if e.get(key):
                data.append((f"events[][{key}]", e[key]))
    return data


def show_plan(plan, courses, skip, say=print):
    names = {c["id"]: c.get("course_code") or c.get("name") for c in courses}
    for cid, (ms, evs) in sorted(plan.items(), key=lambda kv: names.get(kv[0], "")):
        when = "; ".join(f"{'/'.join(DAY_NAMES[d] for d in m.days)} {m.start}-{m.end}"
                         + (f" @ {m.location}" if m.location else "") for m in ms)
        span = f"{evs[0]['start_at'][:10]} .. {evs[-1]['start_at'][:10]}" if evs else "no dates in range"
        say(f"  {cid:>6}  {names.get(cid, '?'):<28} {when:<34} {len(evs):>2} events  {span}")
    if skip:
        say(f"  skipping: {', '.join(d.isoformat() for d in sorted(skip))}")


def apply_plan(canvas, plan, say=print):
    for cid, (_, evs) in plan.items():
        # Sent as a list of pairs: the repeated events[][...] keys must keep their order.
        canvas.request("POST", f"courses/{cid}/calendar_events/timetable_events", data=_event_form(evs))
        say(f"  {cid}: set {len(evs)} timetable events")


def parse_date(text):
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise ScheduleError(f"{text!r} is not a date like 2027-01-04") from None
