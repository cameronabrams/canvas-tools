"""announce: tell every student in some courses the same thing.

Two routes:

- announcement (default): a course announcement, posted on the course's
  Announcements page and emailed to each student according to their
  notification settings. It can be scheduled with a delay.
- inbox: a Canvas Inbox message, sent as a separate private conversation to
  each student (replies come back to the sender only), and emailed the same way.

Sending can't be undone, so nothing goes out without --apply, and a course is
refused when it is unpublished (students would not get it), has no students,
or already has an announcement or sent message with the same subject (a rerun
must not send twice; --again overrides that). Afterwards each send is read back.
"""

import html
import time
from datetime import datetime

from .client import CanvasError
from .content import TZ, parse_due, show_when

ROUTES = ("announcement", "inbox")
READ_BACK_WAIT = 90         # seconds to wait for an inbox batch to show up in Sent


class AnnounceError(Exception):
    pass


def read_body(text=None, path=None, via="announcement"):
    """The message body: HTML for an announcement, plain text for the inbox."""
    if (text is None) == (path is None):
        raise AnnounceError("give the message as --body TEXT or --body-file FILE")
    is_html = bool(path) and path.lower().endswith((".html", ".htm"))
    if path:
        try:
            with open(path, encoding="utf-8") as f:
                text = f.read()
        except OSError as e:
            raise AnnounceError(f"can't read {path}: {e.strerror}") from None
    if not text.strip():
        raise AnnounceError("the message is empty")
    if via == "inbox":
        if is_html:
            raise AnnounceError("Inbox messages are plain text; give a .txt or .md file, or use an announcement")
        return text.strip()
    if is_html:
        return text
    paras = [p.strip() for p in text.strip().split("\n\n") if p.strip()]
    return "".join(f"<p>{html.escape(p).replace(chr(10), '<br>')}</p>" for p in paras)


def parse_delay(text, now=None):
    if not text:
        return None
    when = parse_due(text)
    if len(text.strip()) == 10:
        raise AnnounceError(f"--delay {text!r}: give a time too, YYYY-MM-DD HH:MM (Eastern)")
    if when <= (now or datetime.now(TZ)):
        raise AnnounceError(f"--delay {show_when(when)} is not in the future")
    return when


def _sent(canvas, cid, subject):
    """Sent inbox conversations in the course with this subject."""
    convs = canvas.get_all("conversations", {"scope": "sent", "filter[]": [f"course_{cid}"]})
    return [c for c in convs if (c.get("subject") or "").strip() == subject.strip()]


def _announced(canvas, cid, subject):
    """Announcements in the course (scheduled ones too) with this title."""
    topics = canvas.get_all(f"courses/{cid}/discussion_topics",
                            {"only_announcements": "true", "search_term": subject})
    return [t for t in topics if (t.get("title") or "").strip() == subject.strip()]


def plan(canvas, ids, subject, via="announcement", again=False):
    """[(course id, code, verb, detail, students)]; verb is send or refuse."""
    if via not in ROUTES:
        raise AnnounceError(f"--via must be one of {', '.join(ROUTES)}")
    if not subject.strip():
        raise AnnounceError("the subject is empty")
    out = []
    for cid in dict.fromkeys(ids):
        try:
            c = canvas.get(f"courses/{cid}", {"include[]": ["total_students"]})
        except CanvasError as e:
            out.append((cid, "", "refuse", f"can't read the course: {e}", 0))
            continue
        code, n = c.get("course_code", ""), c.get("total_students") or 0
        if c.get("workflow_state") != "available":
            out.append((cid, code, "refuse", f"is {c.get('workflow_state')}: students would not get it", n))
            continue
        if not n:
            out.append((cid, code, "refuse", "has no students", n))
            continue
        before = _announced(canvas, cid, subject) if via == "announcement" else _sent(canvas, cid, subject)
        if before and not again:
            what = "an announcement" if via == "announcement" else f"{len(before)} sent message(s)"
            out.append((cid, code, "refuse", f"already has {what} with this subject (--again to send anyway)", n))
            continue
        note = " (again)" if before else ""
        out.append((cid, code, "send", f"{via} to {n} student(s){note}", n))
    return out


def show(steps, subject, body, delay=None, say=print):
    say(f"Subject: {subject}")
    if delay:
        say(f"Posts:   {show_when(delay)}")
    lines = body.splitlines()
    say("Body:")
    for line in lines[:12]:
        say(f"  | {line}")
    if len(lines) > 12:
        say(f"  | ... ({len(lines) - 12} more line(s))")
    for cid, code, verb, detail, _ in steps:
        say(f"  {cid:>6}  {code:<20} {verb:<8} {detail}")


def send(canvas, steps, subject, body, via="announcement", delay=None, say=print,
         wait=None, sleep=None):
    """Send to each course and read back; returns the course IDs that did not end as intended."""
    wait = READ_BACK_WAIT if wait is None else wait
    sleep = sleep or time.sleep
    failed = []
    for cid, code, verb, _, n in steps:
        if verb != "send":
            continue
        base = len(_sent(canvas, cid, subject)) if via == "inbox" else 0
        try:
            if via == "announcement":
                data = {"title": subject, "message": body, "is_announcement": "true", "published": "true"}
                if delay:
                    data["delayed_post_at"] = delay.isoformat()
                topic = canvas.post(f"courses/{cid}/discussion_topics", data)
            else:
                canvas.post("conversations", {
                    "recipients[]": [f"course_{cid}_students"], "subject": subject, "body": body,
                    "context_code": f"course_{cid}", "group_conversation": "false", "bulk_message": "true",
                    "force_new": "true", "mode": "async"})
        except (CanvasError, OSError) as e:
            say(f"  {cid:>6}  FAILED   {e}  (check the course before sending again)")
            failed.append(cid)
            continue
        if via == "announcement":
            ok, state = _check_announcement(canvas, cid, topic, subject, delay)
        else:
            ok, state = _check_inbox(canvas, cid, subject, n, base, wait, sleep)
        say(f"  {cid:>6}  {'ok' if ok else 'MISMATCH':<8} {state}")
        if not ok:
            failed.append(cid)
    return failed


def _check_announcement(canvas, cid, topic, subject, delay):
    t = canvas.get(f"courses/{cid}/discussion_topics/{topic['id']}")
    if (t.get("title") or "").strip() != subject.strip():
        return False, f"title reads back as {t.get('title')!r}"
    if delay:
        have = t.get("delayed_post_at")
        have = datetime.fromisoformat(have.replace("Z", "+00:00")) if have else None
        if have != delay:
            return False, f"scheduled for {show_when(have) if have else 'no time'}, not {show_when(delay)}"
        return True, f"announcement scheduled for {show_when(delay)}"
    if not t.get("posted_at") and t.get("published") is False:
        return False, "announcement is not posted"
    return True, "announcement posted"


def _check_inbox(canvas, cid, subject, n, base, wait, sleep):
    """Canvas sends a bulk message in the background; wait until every student's copy is in Sent.
    `base` is how many with this subject were there before (with --again)."""
    found, waited = 0, 0
    while True:
        found = len(_sent(canvas, cid, subject)) - base
        if found >= n or waited >= wait:
            break
        sleep(5)
        waited += 5
    if found >= n:
        return True, f"{found} message(s) in Sent"
    return False, (f"{found} of {n} message(s) in Sent after {waited}s; Canvas may still be sending. "
                   "Look in Inbox > Sent before sending again")

