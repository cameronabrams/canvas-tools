"""Command-line entry point: canvas-tools <command> ..."""

import argparse
import getpass
import json
import os
import socket
import sys
import webbrowser
from datetime import datetime, timezone

from . import credentials
from .client import AuthError, Canvas, CanvasError, looks_like_canvas
from .export import default_out_dir, fetch_gradebook, write_export
from .sandbox import SandboxError, clean, seed
from . import announce, content, course, files, grades, offer, rollup, sheets, staff, timetable

TOKEN_STEPS = """\
To create a token:
  1. Open {url}
  2. Under "Approved Integrations", click "+ New Access Token".
  3. Purpose: something you will recognize later, e.g. "canvas-tools on {host}".
     Expires: set a date (end of term is sensible); you can make a new one then.
  4. Click "Generate Token" and copy it. Canvas shows it only once.
"""


def _canvas(args):
    base_url = credentials.resolve_base_url(args.base_url)
    token, _ = credentials.resolve_token(base_url)
    return Canvas(base_url, token)


def _token_prefix(t):
    """The leading characters of a token that Canvas reveals in its token list.

    Canvas (drexel.instructure.com, 2026-10) returns an empty token_hint and an
    undocumented visible_token: the token's first 11 characters plus a literal
    "...". The documented token_hint is kept as a fallback.
    """
    visible = (t.get("visible_token") or "").rstrip(".").rstrip("\u2026")
    return visible or t.get("token_hint") or ""


def _token_info(canvas, token, user_id):
    """Best effort: this token's entry in the user's token list, or None."""
    try:
        tokens = canvas.get_all(f"users/{user_id}/user_generated_tokens")
    except CanvasError:
        return None
    matches = [t for t in tokens if _token_prefix(t) and token.startswith(_token_prefix(t))]
    return matches[0] if len(matches) == 1 else None


def _expiry_note(expires_at, now=None):
    if not expires_at:
        return "never (consider setting an expiry)"
    when = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
    days = (when - (now or datetime.now(timezone.utc))).days
    if days < 0:
        return f"{expires_at} (EXPIRED)"
    if days < 14:
        return f"{expires_at} (in {days} days: make a new token and run auth login)"
    return f"{expires_at} (in {days} days)"


# ── auth ──────────────────────────────────────────────────────────────────────

def cmd_auth_login(args):
    if args.base_url:
        base_url = credentials.normalize_base_url(args.base_url)
    elif args.token_stdin:
        base_url = credentials.resolve_base_url()
    else:
        default = credentials.resolve_base_url()
        entered = input(f"Canvas URL [{default}]: ").strip()
        base_url = credentials.normalize_base_url(entered) if entered else default

    if not looks_like_canvas(base_url):
        print(f"{base_url} does not answer like a Canvas server (no Canvas API at\n"
              f"{base_url}/api/v1). Use the address your browser shows once you are\n"
              f"inside Canvas, e.g. https://<school>.instructure.com, and pass it with\n"
              f"--base-url. Nothing saved.", file=sys.stderr)
        return 1

    if args.token_stdin:
        token = sys.stdin.readline().strip()
    else:
        settings_url = f"{base_url}/profile/settings"
        host = socket.gethostname()
        print(TOKEN_STEPS.format(url=settings_url, host=host))
        if not args.no_browser:
            try:
                webbrowser.open(settings_url)
            except Exception:
                pass
        token = getpass.getpass("Paste the token (input is hidden): ").strip()
    if not token:
        print("No token entered; nothing saved.", file=sys.stderr)
        return 1

    canvas = Canvas(base_url, token)
    try:
        me = canvas.whoami()
    except CanvasError as e:
        print(f"Canvas did not accept the token; nothing saved.\n  {e}", file=sys.stderr)
        return 1
    where = credentials.save_token(base_url, token, use_keyring=not args.no_keyring)
    print(f"Logged in to {base_url} as {me.get('name')} (user {me.get('id')}).")
    print(f"Token {credentials.mask(token)} saved to {where}.")
    return 0


def cmd_auth_status(args):
    base_url = credentials.resolve_base_url(args.base_url)
    token, source = credentials.resolve_token(base_url)
    print(f"Canvas:  {base_url}")
    print(f"Token:   {credentials.mask(token)}  (from {source})")
    canvas = Canvas(base_url, token)
    me = canvas.whoami()
    print(f"User:    {me.get('name')} (user {me.get('id')})")
    info = _token_info(canvas, token, me["id"])
    if info:
        print(f"Purpose: {info.get('purpose') or '-'}")
        print(f"Expires: {_expiry_note(info.get('expires_at'))}")
        if info.get("last_used_at"):
            print(f"Used:    {info['last_used_at']}")
    else:
        print("Expires: unknown (could not match this token in your token list)")
    return 0


def cmd_auth_logout(args):
    base_url = credentials.resolve_base_url(args.base_url)
    removed = credentials.delete_token(base_url)
    if removed:
        print(f"Removed the stored token for {base_url} from: {', '.join(removed)}.")
    else:
        print(f"No stored token for {base_url}.")
    print("This only forgets it locally. To revoke it, delete it in Canvas under\n"
          f"Approved Integrations: {base_url}/profile/settings")
    return 0


# ── courses / export ──────────────────────────────────────────────────────────

def cmd_courses(args):
    canvas = _canvas(args)
    params = {"include[]": ["term"], "state[]": ["available", "unpublished", "completed"]}
    if not args.all:
        params["enrollment_type"] = "teacher"
    for c in canvas.get_all("courses", params):
        if "name" not in c:  # access-restricted courses come back as bare ids
            continue
        term = (c.get("term") or {}).get("name", "")
        print(f"{c['id']:>8}  {c.get('course_code', ''):<20}  {term:<20}  {c['name']}")
    return 0


def cmd_course_show(args):
    state = course.fetch(_canvas(args), args.course)
    if args.json:
        print(json.dumps(state, indent=2))
    else:
        course.show(state)
    return 0


def cmd_course_state(args):
    publish = args.course_command == "publish"
    canvas = _canvas(args)
    steps = offer.plan(canvas, args.course, publish=publish)
    offer.show(steps)
    if not args.apply:
        print(f"Dry run: nothing was changed. Re-run with --apply to {args.course_command} the courses above.")
        return 1 if any(s[2] == "refuse" for s in steps) else 0
    failed = offer.apply(canvas, steps)
    return 1 if failed or any(s[2] == "refuse" for s in steps) else 0


def cmd_files_put(args):
    canvas = _canvas(args)
    steps, folder = files.plan(canvas, args.course, args.path, args.folder, lock_folder=args.lock_folder)
    print(f"Course {args.course}:")
    files.show(steps)
    if any(s[0] == "refuse" for s in steps):
        return 1
    if not args.apply:
        print("Dry run: nothing was changed. Re-run with --apply to do the above.")
        return 0
    return 1 if files.apply(canvas, args.course, args.path, args.folder, steps, folder) else 0


def cmd_announce(args):
    canvas = _canvas(args)
    if args.delay and args.via == "inbox":
        raise announce.AnnounceError("--delay works only for announcements; Inbox messages go out at once")
    body = announce.read_body(args.body, args.body_file, args.via)
    delay = announce.parse_delay(args.delay)
    steps = announce.plan(canvas, args.course, args.subject, via=args.via, again=args.again)
    announce.show(steps, args.subject, body, delay)
    refused = any(s[2] == "refuse" for s in steps)
    if not args.apply:
        print("Dry run: nothing was sent. Re-run with --apply to send to the courses marked send.")
        return 1 if refused else 0
    failed = announce.send(canvas, steps, args.subject, body, via=args.via, delay=delay)
    return 1 if failed or refused else 0


def cmd_course_people(args):
    for role, name, login, state in staff.people(_canvas(args), args.course, args.role):
        print(f"  {role:<9} {name:<32} {login:<12} {state}")
    return 0


def cmd_staff(args):
    canvas = _canvas(args)
    removing = args.staff_command == "remove"
    steps = staff.plan(canvas, staff.read_rows(args.csv), removing=removing)
    staff.show(steps)
    if not args.apply:
        how = ("conclude (keeps the record)" if not args.delete else "delete") if removing else "enroll, as active"
        print(f"Dry run: nothing was changed. Re-run with --apply to {how}.")
        return 0
    failed = staff.apply(canvas, steps, task="delete" if getattr(args, "delete", False) else "conclude")
    errors = [s for s in steps if s[1] == "error"]
    return 1 if failed or errors else 0


def cmd_export_gradebook(args):
    canvas = _canvas(args)
    print(f"Fetching gradebook for course {args.course} from {canvas.base_url}...", file=sys.stderr)
    snapshot = fetch_gradebook(canvas, args.course, include_test_student=args.include_test_student)
    out = write_export(snapshot, args.out or default_out_dir(snapshot))
    n_students = len({e["user_id"] for e in snapshot["enrollments"]})
    print(f"Wrote {out}/gradebook.csv and {out}/snapshot.json "
          f"({n_students} students, {len(snapshot['assignments'])} assignments).")
    print("These files contain student records: keep them out of git and shared folders.",
          file=sys.stderr)
    return 0


def cmd_sandbox(args):
    canvas = _canvas(args)
    {"seed": seed, "clean": clean}[args.sandbox_command](canvas, args.course, apply=args.apply)
    return 0


def cmd_grades_upload(args):
    files = bool(args.files or args.file_column)
    if not (args.score_column or files):
        raise grades.GradeUploadError("give --score-column, --files or --file-column (or a mix)")
    canvas = _canvas(args)
    plan = grades.build_plan(
        canvas, args.course, args.csv, args.score_column, assignment=args.assignment,
        id_column=args.id_column, match=args.match, comment_column=args.comment_column,
        include_test_student=args.include_test_student, file_column=args.file_column,
        from_percent=args.from_percent, allow_over=args.allow_over,
    )
    fp = None
    if files:
        fp = sheets.build(canvas, args.course, plan, files_dir=args.files, pattern=args.file_pattern,
                          file_column=args.file_column, csv_dir=os.path.dirname(os.path.abspath(args.csv)),
                          reattach=args.reattach)
        sheets.take_comments(plan, fp)
    grades.show_plan(plan, args.overwrite)
    if fp:
        sheets.show(fp)
    if not args.apply:
        print("Dry run: nothing was changed. Re-run with --apply to send the above"
              + ("" if args.overwrite else " (changes to existing grades also need --overwrite)") + ".")
        return 0
    if plan.unmatched or plan.invalid or plan.duplicates or plan.out_of_range or (fp and fp.blocking()):
        print("Not applying: fix the unmatched, invalid, refused or conflicting rows, or the file problems, "
              "above first.",
              file=sys.stderr)
        return 1
    scores_or_comments = args.score_column or any(a[0] == "comment" for a in plan.actions)
    bad = grades.apply_plan(canvas, args.course, plan, overwrite=args.overwrite) if scores_or_comments else []
    if fp:
        bad = bad + sheets.apply(canvas, args.course, plan.assignment["id"], fp)
    return 1 if bad else 0


def cmd_grades_rollup(args):
    canvas = _canvas(args)
    plans, problems, warnings = rollup.build(canvas, args.source, args.target, args.assignment)
    rollup.show(plans, problems, warnings, args.overwrite)
    if not args.apply:
        print("Dry run: nothing was changed. Re-run with --apply to copy the scores above"
              + ("" if args.overwrite else " (changes to existing scores also need --overwrite)") + ".")
        return 0
    bad = []
    for tid, code, plan in plans:
        if plan.writes(args.overwrite):
            print(f'{tid} {code}: {plan.assignment["name"]}')
            bad += grades.apply_plan(canvas, tid, plan, overwrite=args.overwrite)
    return 1 if bad else 0


def cmd_calendar_timetable(args):
    canvas = _canvas(args)
    with open(args.schedule, encoding="utf-8") as f:
        meetings = timetable.parse_schedule(f.read())
    for m in meetings:
        if args.location:
            m.location = m.location or args.location
    courses = canvas.get_all("courses", {"enrollment_type": "teacher",
                                         "state[]": ["available", "unpublished", "completed"]})
    timetable.match_courses(meetings, courses)
    first, last = timetable.parse_date(args.first), timetable.parse_date(args.last)
    skip = {timetable.parse_date(d) for d in args.skip}
    plan = timetable.plan_timetables(meetings, first, last, skip)
    print(f"Class meetings {first} .. {last}, America/New_York:")
    timetable.show_plan(plan, courses, skip)
    if not args.apply:
        print("Dry run: nothing was changed. Re-run with --apply to set these timetables.\n"
              "Each course's previous timetable events are replaced, not added to.")
        return 0
    timetable.apply_plan(canvas, plan)
    return 0


def cmd_content(args):
    canvas = _canvas(args)
    step = args.content_command
    manifest = content.load_manifest(args.manifest, need_files=step != "clean")
    left = content.run(canvas, manifest, step, apply=args.apply, courses=args.course,
                       modules=getattr(args, "module", None))
    if not args.apply:
        print("Dry run: nothing was changed. Re-run with --apply to make the changes above."
              + ("\nPush never publishes: new content is unpublished and files are hidden." if step == "push" else ""))
        return 0
    return 1 if left else 0


def build_parser():
    p = argparse.ArgumentParser(prog="canvas-tools", description=__doc__)
    p.add_argument("--base-url", help="Canvas URL (default: $CANVAS_BASE_URL, then the one saved at login)")
    sub = p.add_subparsers(dest="command", required=True)

    auth = sub.add_parser("auth", help="obtain, check or forget the API token")
    auth_sub = auth.add_subparsers(dest="auth_command", required=True)
    login = auth_sub.add_parser("login", help="create and store a token")
    login.add_argument("--token-stdin", action="store_true", help="read the token from stdin")
    login.add_argument("--no-keyring", action="store_true", help="store in the credentials file even if a keyring is available")
    login.add_argument("--no-browser", action="store_true", help="do not open the Canvas settings page")
    login.set_defaults(func=cmd_auth_login)
    auth_sub.add_parser("status", help="show the token in use and who it belongs to").set_defaults(func=cmd_auth_status)
    auth_sub.add_parser("logout", help="forget the stored token").set_defaults(func=cmd_auth_logout)

    courses = sub.add_parser("courses", help="list your courses and their IDs")
    courses.add_argument("--all", action="store_true", help="include courses you are not teaching")
    courses.set_defaults(func=cmd_courses)

    cs = sub.add_parser("course", help="look at a course; publish or unpublish courses")
    cs_sub = cs.add_subparsers(dest="course_command", required=True)
    show = cs_sub.add_parser("show", help="settings, navigation, people counts, modules, pages, "
                                          "assignments, files and syllabus text")
    show.add_argument("course", help="course ID")
    show.add_argument("--json", action="store_true", help="print JSON, e.g. to diff before and after a push")
    show.set_defaults(func=cmd_course_show)
    ppl = cs_sub.add_parser("people", help="the course's TAs, teachers, designers and observers (no students)")
    ppl.add_argument("course", help="course ID")
    ppl.add_argument("--role", action="append", choices=list(staff.ROLES), help="only this role (repeatable)")
    ppl.set_defaults(func=cmd_course_people)
    for name, text in (("publish", "make courses visible to their students (Canvas: offer)"),
                       ("unpublish", "hide courses from their students again; refused once anyone has "
                                     "submitted or been graded")):
        state = cs_sub.add_parser(name, help=text + " (writes)")
        state.add_argument("course", nargs="+", type=int, help="course ID(s)")
        state.add_argument("--apply", action="store_true", help="make the change (default: show the plan only)")
        state.set_defaults(func=cmd_course_state)

    fl = sub.add_parser("files", help="course files outside any manifest (writes)")
    fl_sub = fl.add_subparsers(dest="files_command", required=True)
    put = fl_sub.add_parser("put", help="upload one file into a locked (staff-only) course folder, "
                                        "replacing a file of the same name")
    put.add_argument("path", help="local file")
    put.add_argument("--course", required=True, type=int, help="course ID")
    put.add_argument("--folder", required=True, help='folder path in the course\'s Files, e.g. "Instructor only"; '
                                                     "created locked if missing")
    put.add_argument("--lock-folder", action="store_true",
                     help="lock an existing folder that students can see, before uploading")
    put.add_argument("--apply", action="store_true", help="make the change (default: show the plan only)")
    put.set_defaults(func=cmd_files_put)

    an = sub.add_parser("announce", help="send every student in some courses an announcement or "
                                         "Inbox message (sends)")
    an.add_argument("--course", required=True, type=int, action="append", help="course ID (repeatable)")
    an.add_argument("--subject", required=True, help="the announcement title or message subject")
    body = an.add_mutually_exclusive_group(required=True)
    body.add_argument("--body", help="the message text")
    body.add_argument("--body-file", help="a file holding the message: .html is used as is for an "
                                          "announcement; other files are plain text, blank lines between paragraphs")
    an.add_argument("--via", choices=announce.ROUTES, default="announcement",
                    help="announcement (default; on the course page and emailed) or inbox (a private "
                         "Inbox message to each student, emailed; replies come to you)")
    an.add_argument("--delay", help='post the announcement later: "YYYY-MM-DD HH:MM" (Eastern)')
    an.add_argument("--again", action="store_true",
                    help="send even if the course already has one with this subject")
    an.add_argument("--apply", action="store_true", help="send it (default: show what would be sent)")
    an.set_defaults(func=cmd_announce)

    st = sub.add_parser("staff", help="enroll or remove TAs and other non-student roles from a CSV (writes)")
    st_sub = st.add_subparsers(dest="staff_command", required=True)
    for name, text in [("add", "enroll each row's user, found by login ID, in its course and role"),
                       ("remove", "conclude (or with --delete, delete) each row's enrollment")]:
        x = st_sub.add_parser(name, help=text)
        x.add_argument("csv", help="CSV with columns course_id,login,role (role: ta, teacher, designer, observer)")
        if name == "remove":
            x.add_argument("--delete", action="store_true", help="delete the enrollment instead of concluding it")
        x.add_argument("--apply", action="store_true", help="make the changes (default: show them only)")
        x.set_defaults(func=cmd_staff, delete=False)

    export = sub.add_parser("export", help="read-only exports")
    export_sub = export.add_subparsers(dest="export_command", required=True)
    gb = export_sub.add_parser("gradebook", help="snapshot a course gradebook to CSV + JSON")
    gb.add_argument("course", help="course ID, or sis_course_id:<id>")
    gb.add_argument("-o", "--out", help="output directory (default: gradebook-<code>-<timestamp>)")
    gb.add_argument("--include-test-student", action="store_true",
                    help="include Student View's Test Student (useful in a sandbox course)")
    gb.set_defaults(func=cmd_export_gradebook)

    gr = sub.add_parser("grades", help="grade uploads (writes)")
    gr_sub = gr.add_subparsers(dest="grades_command", required=True)
    up = gr_sub.add_parser("upload", help="post one assignment's scores from a CSV column")
    up.add_argument("course", help="course ID")
    up.add_argument("csv", help="CSV with a student ID column and a score column")
    up.add_argument("--score-column",
                    help='CSV column with the scores; a Canvas-style "Name (id)" header also names the assignment')
    up.add_argument("--assignment", help="assignment ID or exact name (default: the ID in the score column header)")
    up.add_argument("--id-column", help="CSV column identifying students (default: the one that matches best)")
    up.add_argument("--match", choices=grades.MATCH_FIELDS,
                    help="Canvas field the ID column holds (default: the one that matches best)")
    up.add_argument("--comment-column", help="CSV column with a comment to add for each student")
    up.add_argument("--files", metavar="DIR",
                    help="attach each student's file from DIR to their submission, in a comment")
    up.add_argument("--file-pattern", default=sheets.DEFAULT_PATTERN,
                    help="file name in DIR, with {id} for the student's ID-column value (default: %(default)s)")
    up.add_argument("--file-column", help="instead of --files: CSV column with each student's file path "
                                          "(relative to the CSV)")
    up.add_argument("--reattach", action="store_true",
                    help="attach files again even when the submission already has one by that name")
    up.add_argument("--include-test-student", action="store_true", help="also grade Student View's Test Student")
    up.add_argument("--overwrite", action="store_true", help="also change grades Canvas already holds")
    up.add_argument("--from-percent", action="store_true",
                    help="the score column holds percents: each becomes percent x points possible / 100, "
                         "rounded to 0.01")
    up.add_argument("--allow-over", action="store_true",
                    help="allow scores above points possible (extra credit); without it such rows stop the upload")
    up.add_argument("--apply", action="store_true", help="send the grades (default: show the plan only)")
    up.set_defaults(func=cmd_grades_upload)
    ru = gr_sub.add_parser("rollup", help="copy same-named assignment scores from source courses "
                                          "(e.g. lab sections) into target courses (e.g. lectures)")
    ru.add_argument("--source", type=int, action="append", required=True, metavar="ID",
                    help="course to copy scores from (repeatable)")
    ru.add_argument("--target", type=int, action="append", required=True, metavar="ID",
                    help="course to copy scores into (repeatable); each student is found in one of them")
    ru.add_argument("--assignment", action="append", required=True, metavar="NAME",
                    help='assignment name, or a pattern such as "Lab Quiz *" (repeatable)')
    ru.add_argument("--overwrite", action="store_true", help="also change scores a target already holds")
    ru.add_argument("--apply", action="store_true", help="write the scores (default: show them only)")
    ru.set_defaults(func=cmd_grades_rollup)

    cal = sub.add_parser("calendar", help="class meeting times as calendar events (writes)")
    cal_sub = cal.add_subparsers(dest="calendar_command", required=True)
    tt = cal_sub.add_parser("timetable", help="set each course's class meetings from a schedule")
    tt.add_argument("schedule", help="registrar section listing (pasted text) or CSV "
                                     "with course_id,title,days,start,end[,location]")
    tt.add_argument("--first", required=True, help="first day classes can meet, e.g. 2027-01-04")
    tt.add_argument("--last", required=True, help="last day classes can meet, e.g. 2027-03-13")
    tt.add_argument("--skip", nargs="*", default=[], metavar="DATE", help="dates with no class (holidays)")
    tt.add_argument("--location", help="location for meetings that have none in the schedule")
    tt.add_argument("--apply", action="store_true", help="write the events (default: show them only)")
    tt.set_defaults(func=cmd_calendar_timetable)

    ct = sub.add_parser("content", help="pages, files, modules and assignments from a manifest (writes)")
    ct_sub = ct.add_subparsers(dest="content_command", required=True)
    for name, text in [("push", "create or update the manifest's content, all unpublished"),
                       ("publish", "make the manifest's content visible and set the front page"),
                       ("clean", "delete what the manifest names (keeps graded work and others' items)")]:
        c = ct_sub.add_parser(name, help=text)
        c.add_argument("manifest", help="JSON manifest (see README)")
        c.add_argument("--course", type=int, action="append", metavar="ID",
                       help="only this course from the manifest (repeatable)")
        if name == "publish":
            c.add_argument("--module", action="append", metavar="NAME",
                           help="only this module and its items (repeatable); skips the front page")
        c.add_argument("--apply", action="store_true", help="make the changes (default: show them only)")
        c.set_defaults(func=cmd_content)

    sandbox = sub.add_parser("sandbox", help="put test data into a sandbox course, or take it out (writes)")
    sandbox_sub = sandbox.add_subparsers(dest="sandbox_command", required=True)
    for name, text in [("seed", "create [sandbox] assignments and grade them for the Test Student"),
                       ("clean", "delete everything sandbox seed created")]:
        s = sandbox_sub.add_parser(name, help=text)
        s.add_argument("course", help="course ID of a sandbox course (no real students)")
        s.add_argument("--apply", action="store_true", help="make the changes (default: show them only)")
        s.set_defaults(func=cmd_sandbox)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (credentials.CredentialError, AuthError, CanvasError, SandboxError, grades.GradeUploadError,
            timetable.ScheduleError, content.ContentError, rollup.RollupError,
            staff.StaffError, sheets.SheetError, files.FilesError,
            announce.AnnounceError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
