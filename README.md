# canvas-tools

> Tools built on the Canvas LMS (Instructure) REST API

[![PyPI version](https://img.shields.io/pypi/v/drexel-canvas-tools.svg?cacheSeconds=3600)](https://pypi.org/project/drexel-canvas-tools/)
[![Tests](https://github.com/cameronabrams/canvas-tools/actions/workflows/tests.yaml/badge.svg)](https://github.com/cameronabrams/canvas-tools/actions/workflows/tests.yaml)
[![Documentation status](https://readthedocs.org/projects/canvas-tools/badge/?version=latest)](https://canvas-tools.readthedocs.io/en/latest/)

canvas-tools is a command-line tool for instructors who run courses on Canvas.
It was built for courses at Drexel University, and its default Canvas URL is
Drexel's, but it works with any Canvas instance. Every command that changes
Canvas shows what it would do and changes nothing until you add `--apply`;
afterwards it reads the result back and reports anything that did not take.

- `canvas-tools auth` gets, checks and forgets your Canvas API token
- `canvas-tools courses` lists your courses and their IDs
- `canvas-tools course show|people` looks at a course's settings, content and staff
- `canvas-tools course publish|unpublish` publishes or unpublishes whole courses
- `canvas-tools staff add|remove` enrolls or removes TAs and other staff from a CSV
- `canvas-tools export gradebook` snapshots a course gradebook to CSV + JSON (read-only)
- `canvas-tools grades upload` posts one assignment's scores from a CSV column, after showing exactly what will change, and can return graded answer-sheet files with them
- `canvas-tools grades rollup` copies same-named assignment scores from several courses into one
- `canvas-tools calendar timetable` puts class meeting times on each course's Canvas calendar
- `canvas-tools content push|publish|clean` builds pages, files, modules and assignments in many courses from one manifest
- `canvas-tools files put` uploads one file into a staff-only (locked) course folder
- `canvas-tools announce` sends every student a course announcement or a private Inbox message
- `canvas-tools sandbox` fills a sandbox course with test data for trying the tools, and removes it

No third-party dependencies; Python 3.10+. Full documentation:
<https://canvas-tools.readthedocs.io/>.

<!-- guide-start -->

## Install

```bash
pip install drexel-canvas-tools               # the command is canvas-tools
pip install 'drexel-canvas-tools[keyring]'    # also store the token in the OS keyring
```

## Your API token

```bash
canvas-tools auth login     # opens Canvas's settings page and walks you through making a token
canvas-tools auth status    # who the token belongs to, where it is stored, when it expires
canvas-tools auth logout    # forget it locally (revoke it in Canvas too, if you are done with it)
```

`auth login` asks for your Canvas URL (default `https://drexel.instructure.com`;
`canvas.drexel.edu` is Drexel's landing page, not Canvas, and has no API),
reads the token at a hidden prompt, checks it against Canvas, and only then
stores it:

- in the OS keyring, if the `keyring` extra is installed and has a working backend;
- otherwise in `~/.config/canvas-tools/credentials.json`, created mode `600` in a
  `700` directory. canvas-tools refuses to read it if it becomes readable by others.

`CANVAS_API_TOKEN` and `CANVAS_BASE_URL` in the environment override what is
stored, for scripts. Tokens are kept per Canvas URL, so a beta or test instance
(`--base-url https://<school>.beta.instructure.com`) can have its own.

Treat the token as a password: it can do anything you can do in Canvas. Give it
an expiry when you create it, never paste it into a chat or commit it, and
delete it in Canvas (Account → Settings → Approved Integrations) when done.

## Exporting a gradebook

```bash
canvas-tools courses                          # find the course ID
canvas-tools export gradebook 123456          # -> gradebook-<code>-<timestamp>/
```

The output folder holds `gradebook.csv`, in the column layout of Canvas's own
gradebook export (scores, `EX` for excused, current/final scores and custom
columns), and `snapshot.json` with the raw assignments, enrollments,
submissions, comments and rubric assessments. Both contain student records:
keep them out of git (`.gitignore` excludes `gradebook-*/`) and shared folders.

Unpublished courses export the same as published ones.

## Uploading grades from a CSV

```bash
# preview: what would change, matched how, and which rows did not match
canvas-tools grades upload 123456 grades.csv --score-column score --assignment "Exam 1"
# send them
canvas-tools grades upload 123456 grades.csv --score-column score --assignment "Exam 1" --apply
```

- **The assignment** comes from `--assignment` (ID or exact name), or from a
  Canvas-style `Exam 1 (98765)` score column header, which is what
  `pyaota grade --column-id` writes into.
- **Students are matched** by whichever CSV column and Canvas field (Canvas
  ID, SIS ID, login ID or email) agree on the most rows; the preview says which
  and how many rows matched. `--id-column` and `--match` pin them. Leading zeros
  and letter case are ignored.
- **Cells**: a number of points, `EX` to excuse, or blank to leave alone.
- **Score limits**: a score above the assignment's points possible stops
  the upload before anything is written, and the plan lists those rows as
  `refused`. That catches a CSV of percents sent to, say, a 6-point quiz.
  `--allow-over` lets such scores through, for extra credit. A negative score
  is always refused.
- **Percents**: `--from-percent` reads the score column as percents and
  sends percent × points possible / 100, rounded to 0.01. For example, 83.3
  on a 6-point quiz becomes 5. A percent above 100 is refused unless
  `--allow-over` is given.
  `--comment-column` adds a comment per student.
- **Safety**: without `--apply` nothing is sent. Grades that differ from ones
  Canvas already holds are only changed with `--overwrite`. `--apply` refuses
  while any row is unmatched, invalid or conflicting. After sending, it waits
  for Canvas's background job and reads every grade back; a mismatch is
  reported and the command exits non-zero.

### Returning graded answer sheets

```bash
# each student's graded_<ID>_*.pdf goes to their submission, in a comment, alongside the score
canvas-tools grades upload 123456 grades.csv --score-column score --assignment "Exam 1" --files graded/
canvas-tools grades upload 123456 grades.csv --score-column score --assignment "Exam 1" --files graded/ --apply
```

- **Which file**: `--files DIR` with `--file-pattern` (default
  `graded_{id}_*.pdf`, where `{id}` is the student's value in the ID column,
  with or without leading zeros), or `--file-column`, a CSV column of paths
  relative to the CSV. `--score-column` is optional: files alone need only
  `--assignment`.
- **The preview** lists each student as `attach`, `have` (already attached),
  `no file`, `several` (more than one file matches) or `missing file`, then
  files that match no student in the CSV. `several` and `missing file` stop
  `--apply`.
- **Reruns are safe**: a student whose submission already has a comment
  attachment with that file name is skipped, so a run cut short (network, rate
  limit) can simply be run again. `--reattach` sends them anyway.
- **Comments**: a student who gets a file gets their `--comment-column` text in
  the same comment as the file.
- **Posting**: the tool never posts grades or changes the posting policy. With
  manual posting, students see score and sheet together when you post. If the
  assignment posts automatically, the preview warns that each sheet is visible
  as soon as it is attached.
- **Pacing**: requests run one at a time and slow down as Canvas's
  rate-limit quota (`X-Rate-Limit-Remaining`) runs low; a throttled request is
  retried with backoff. A failed student is reported and the rest continue; five
  failures in a row stop the run. After sending, every attachment is read back.

## TAs and other staff

```bash
canvas-tools course people 18838 --role ta     # read only; students are never listed
canvas-tools staff add tas.csv                 # what would be enrolled
canvas-tools staff add tas.csv --apply         # enroll, then read back
canvas-tools staff remove tas.csv --apply      # conclude those enrollments (--delete to delete)
```

The CSV has `course_id,login,role`, one row per enrollment; the role is `ta`,
`teacher`, `designer` or `observer` (students are out of scope). Users are
found by login ID. A teacher's token can only look up people who already
share a course with it. Anyone else shows as "unverified" in the dry run,
and `--apply` asks Canvas to enroll them by login anyway. Canvas then
either enrolls them or answers "not found". Enrollments are requested as
active (no invitation) without a notification. In an unpublished course
Canvas holds them as `creation_pending` until it is published; the
read-back shows the state each one ended in. A bad row (no login, unknown
role, login not found) is reported and the other rows still go ahead.

## Copying scores between courses

```bash
canvas-tools grades rollup --source 18838 --source 18840 --target 18861 --target 20240 \
    --assignment "Lab Quiz *" --assignment "Lab * check-off"      # what would be copied
# ... --apply                  copy new scores and excusals
# ... --apply --overwrite      also change scores the targets already hold
```

Each student's score in a source course (a lab section, say) is copied to
the assignment with the same name in whichever target course they are in.
Students are matched by Canvas user ID, which is the same person in every
course. `--assignment` takes names or patterns, matched against the target
courses' assignments; there is no "copy everything" default, so a column
something else fills (Gradescope, say) is never touched by accident.

- A blank score in the source is never written, and a target score with
  nothing in the sources is left alone. `EX` (excused) is copied.
- A score the target already holds is changed only with `--overwrite`; the
  dry run shows each one as old -> new.
- Skipped and reported: a student in more than one target course, the same
  assignment scored differently in two source courses, and an assignment
  worth different points in source and target. Also reported: students in a
  source but no target, and in a target but no source.
- Writes go through the same bulk-grade job and read-back as `grades upload`.

## Class meeting times on the Canvas calendar

```bash
canvas-tools calendar timetable schedule.txt --first 2027-01-04 --last 2027-03-13 --skip 2027-02-15
canvas-tools calendar timetable schedule.txt --first 2027-01-04 --last 2027-03-13 --skip 2027-02-15 --apply
```

`schedule.txt` is the section listing copied from the registrar (subject,
number, type, mode, section, CRN, title; then days and times; then
instructors). Each section is matched to the course whose code starts
`SUBJ-NUM-SECTION`, e.g. `ENGR-131-060`. A CSV with
`course_id,title,days,start,end,location` works too; days use `M T W R F S U`.
Times are America/New_York, including across the daylight-saving change.
`--location` fills in a room for meetings that have none.

The events go to Canvas as the course's *timetable*: running it again with
corrected dates or rooms replaces the previous timetable events instead of
adding a second set.

## Looking at a course

```bash
canvas-tools course show 18861           # read only
canvas-tools course show 18861 --json    # the same, as JSON: diff it before and after a push
```

This shows the course's state, home view, dates, grading scheme and
group-weighting, and its settings that students notice: announcements on the
home page, past/future restrictions, final grades, the default due time. It
lists navigation tabs with who sees each one, sections, and enrollment
counts by role and state. Teachers, TAs and designers are listed by name;
students are only counted. Then come the modules and their items, pages,
assignment groups and weights, assignments, file counts per folder, and the
syllabus as plain text. It sends GET requests only and prints no URLs, so no
signed file links.

## Publishing whole courses

```bash
canvas-tools course publish 18861 20240             # preview: state now, and how many students will see it
canvas-tools course publish 18861 20240 --apply     # publish (Canvas: "offer"), then read each state back
canvas-tools course unpublish 18861 --apply         # hide it again (Canvas: "claim")
```

Publishing makes a course visible to its students; their pending enrollments
become active. A course already published is left alone, and a concluded one
is refused. Canvas lets a course be unpublished only while no student has
submitted or been graded, so `unpublish` refuses such a course before sending
anything. After `--apply`, every course's state is read back, and any that
did not change make the command exit non-zero.

## One staff-only file

```bash
canvas-tools files put kit.zip --course 20240 --folder "Instructor only - Lecture B kit"           # preview
canvas-tools files put kit.zip --course 20240 --folder "Instructor only - Lecture B kit" --apply
```

Uploads one file, outside any manifest, into a folder students can't see. A
missing folder is created locked in the same request; the upload goes ahead
only once the folder reads back as locked. An existing folder students can
see is refused; `--lock-folder` locks it first (which hides everything in
it). A file of the same name is replaced, not copied, and an identical one
(same size and SHA-256) is left alone, so it is safe to run after every
rebuild. Afterwards the folder's lock, a single copy and the size are checked.

## Messages to every student

```bash
canvas-tools announce --course 18861 --course 20240 --subject "Welcome" --body-file welcome.html   # preview
canvas-tools announce --course 18861 --course 20240 --subject "Welcome" --body-file welcome.html --apply
canvas-tools announce --course 18861 --subject "Quiz 1 moved" --body "..." --via inbox --apply
canvas-tools announce --course 18861 --subject "Week 2" --body-file w2.html --delay "2027-01-12 18:00" --apply
```

There are two routes. The default is a course announcement: it is posted on
the course's Announcements page and emailed to each student according to
their notification settings, and `--delay` schedules it (Eastern time).
`--via inbox` sends a Canvas Inbox message instead, as a separate private
conversation with each student, so replies come back to you alone. It is
emailed the same way, and it goes out at once.

The body is `--body TEXT` or `--body-file FILE`. A `.html` file is used as it
is for an announcement. Anything else is plain text, with blank lines between
paragraphs. Inbox messages are plain text only.

Sending can't be undone, so nothing goes out without `--apply`. These
courses are refused:

- an unpublished course, because students would not get the message;
- a course with no students;
- a course that already has an announcement, or sent Inbox messages, with
  the same subject. This keeps a rerun from sending twice; `--again` sends
  anyway.

Afterwards each send is checked. An announcement's title and schedule are
read back. For an Inbox message, Canvas sends it in the background, so the
tool waits up to 90 seconds for one copy per student to appear in Sent.

## Course content from a manifest

```bash
canvas-tools content push manifest.json                 # what would be created or changed
canvas-tools content push manifest.json --apply         # do it: everything stays unpublished
canvas-tools content publish manifest.json --apply      # make it visible, set the front page
canvas-tools content publish manifest.json --module "Week 1: ..." --apply
canvas-tools content clean manifest.json --apply        # delete what the manifest names
```

The manifest is JSON. File paths are relative to it; `{{name}}` is filled in
from each course's `vars`, in strings, in file paths and in page HTML (an
undefined name is an error before anything is sent). A path such as
`"syllabus-{{lecture}}.html"` gives each course its own file, and every course's
file must exist before anything is sent.

```json
{
  "courses": [{"id": 18861, "vars": {"quiz_due": "2027-01-05 15:50"}}, 20240],
  "syllabus": {"file": "syllabus.html", "keep_existing": true},
  "front_page": "Start here",
  "group_weights": true,
  "assignment_groups": [{"name": "Lecture quizzes", "weight": 20, "drop_lowest": 2}],
  "pages": [{"title": "Start here", "file": "pages/start.html"}],
  "assignments": [{"assignment": "Midterm exam", "points": 100, "submission": "on_paper",
                   "group": "Exams", "due": null, "post_manually": true}],
  "modules": [
    {"name": "Week 1", "items": [
      {"header": "Lecture 1"},
      {"page": "Lecture 1 notes", "file": "pages/lec01.html"},
      {"file": "slides/lec01.pdf", "title": "Lecture 1 slides (PDF)", "folder": "Lecture 1"},
      {"url": "https://docs.python.org/3/", "title": "Python docs"},
      {"assignment": "Lecture Quiz 1", "points": 100, "submission": "on_paper",
       "due": "{{quiz_due}}", "group": "Lecture quizzes", "description_file": "quiz1.html"}
    ]}
  ]
}
```

- **Matching**: pages by title, files by folder and name, modules by name,
  module items by type and title, assignments and groups by name. A re-run
  updates what changed and leaves the rest; files are compared byte for byte.
  Nothing outside the manifest is changed or deleted, and new module items go
  before any items of your own.
- **Visibility**: `push` never publishes. Pages, assignments, modules and
  module items are created unpublished and files are uploaded locked.
  Updating something keeps whatever state it already has. `publish` publishes
  only what the manifest names; the front page and the course home view are
  set there, because Canvas requires the front page to be published. Note that
  Canvas publishes everything in a module when the module is published,
  including items you added to it yourself.
- **HTML**: Canvas rewrites HTML as it saves it. It drops comments and some
  inline styles (`font-weight` among them: use `<b>` or `<strong>`). Each page,
  syllabus and description therefore carries an empty
  `<div data-canvas-tools="...">` that holds a hash of its source, and re-runs
  compare that hash.
- **Images in pages**: a local `<img src="...">` is uploaded to the
  `page files` folder (or `page_files_folder`) as hidden, not locked. That
  means it is not listed in Files but shows in the page once the page is
  published.
- **Due dates**: `YYYY-MM-DD HH:MM` in America/New_York, or `YYYY-MM-DD` for 23:59.
  `"due": null` clears a due date; leaving `due` out leaves Canvas's date alone.
- **Module unlock dates**: `"unlock_at"` on a module, either as
  `YYYY-MM-DD HH:MM` in America/New_York or as ISO 8601 with an offset
  (`2027-01-12T18:00:00-05:00`). `push` sets it, and the dry run shows it in
  Eastern time (`locked until Tue 2027-01-12 18:00 EST`). `"unlock_at": null`
  clears it, and leaving it out leaves Canvas's date alone. `publish`
  publishes a locked module as usual, and its items stay locked until that
  date. Before writing anything, `publish` checks that each module's lock in
  Canvas is the manifest's; if one differs, it stops and asks you to run
  `push` first, so a module never opens early. Students still see a locked
  module and its item titles, grayed out. Assignments in it stay in the
  gradebook and can be graded.
- **Post policy**: `"post_manually": true` on an assignment holds its grades
  (and comments, such as returned answer sheets) until someone clicks "Post
  grades"; `false` posts them as they are entered. The dry run shows
  `post policy  Quiz 1: automatic -> manual`. Leaving it out leaves the policy
  alone. It is set through Canvas's GraphQL `setAssignmentPostPolicy`.
- **Staff-only pages**: a top-level page with `"publish": false` is pushed as
  usual, but `publish` never publishes it and unpublishes it if it was
  published, say by hand. Teachers and TAs can read an unpublished page;
  students can't. Such a page can't sit in a module, because publishing a
  module publishes its pages, and it can't be the front page.
- **Pages that aren't ours**: a top-level page with `"publish": false` and no
  `file`, e.g. `{"title": "DU Instructional Template Home Page", "publish": false}`,
  is never created, changed or deleted: `publish` only unpublishes it, and
  notes a course that doesn't have it.
- **Course settings**: `"settings": {"hide_final_grades": true}` is applied by
  push. It accepts the settings `course show` lists; clean leaves them alone.
- **Gradebook-only assignments**: top-level `assignments` take the same fields
  as an assignment module item (`description` works too, as inline HTML) but
  sit in no module, so students see them only under Grades. Moving an
  assignment from a module to `assignments` makes push remove its module
  item, from any module, and keep the assignment and its grades. An
  assignment goes in one place or the other, not both.
- **Empty modules**: push never deletes a module. To remove one, run `clean`
  with a manifest that names just that module, e.g.
  `{"courses": [18861], "modules": [{"name": "Week 6"}]}`; it is deleted only
  if it is empty.
- **Syllabus**: `"syllabus": "file.html"` replaces the whole syllabus. With
  `{"file": "file.html", "keep_existing": true}` your HTML goes above what is
  already there (Drexel's policy links, say), which is left untouched. A
  re-push replaces only your part, which ends at its stamp.
- **Grading**: `group_weights` turns "weight final grade based on assignment
  groups" on or off; leave it out to leave the setting alone. Groups take
  `weight`, `drop_lowest` and `drop_highest`. Push keeps any "never drop"
  assignments set in Canvas. Canvas refuses a rule that drops as many
  assignments as the group holds, so push sets rules after the assignments
  and holds one back (with a note) until the group is big enough. With weighting on, push notes when the course's
  group weights don't add up to 100%.
- **Submission**: `none` (the default), `on_paper`, or `external_tool` for an
  assignment you link to a tool such as Gradescope by hand. Push creates an
  `external_tool` assignment with no submission type and leaves the linking
  to you; the link is made in the tool's picker, which the API can't do.
  Push never changes the submission type of an assignment already linked to
  a tool, whatever the manifest says, so a re-run can't break the link.
- **Clean** deletes the manifest's pages, files (and page images), module
  items, assignments and assignment groups. It keeps a module or group that
  still holds things not in the manifest, and any assignment with submissions
  or grades. If the front page is going, the home view is set back to Modules.
  The syllabus and folders are left as they are. It goes by names only, so it
  still works after the local files are gone. It does need the manifest as it
  was when pushed: an item you have since removed from the manifest is kept.
- After `--apply` each course is read back; anything that still differs is
  listed and the exit code is 1.

## Test data for a sandbox course

```bash
canvas-tools sandbox seed 123456              # show what it would create
canvas-tools sandbox seed 123456 --apply      # create it
canvas-tools export gradebook 123456 --include-test-student
canvas-tools sandbox clean 123456 --apply     # remove it again
```

`seed` creates an assignment group, three homework assignments and an exam
(published, named `[sandbox] ...`) and a `[sandbox] Notes` gradebook column,
then submits, grades, comments on and excuses work for Student View's Test
Student. `clean` deletes only what `seed` made. Both show their plan without
`--apply`, and both refuse to run on a course with real students.

Anything that writes to a course changes a live Canvas instance. Every
command that writes shows its plan first and does nothing without `--apply`;
new uses are best tried in a sandbox course first.

## Documentation

The full documentation is at <https://canvas-tools.readthedocs.io/>.
Notes on the Canvas API (authentication, pagination, rate limits and the
endpoints these tools use) are in [docs/canvas-api-notes.md](https://github.com/cameronabrams/canvas-tools/blob/main/docs/canvas-api-notes.md).

## Development

```bash
git clone https://github.com/cameronabrams/canvas-tools.git
cd canvas-tools
pip install -e '.[test]'
pytest
```

Changes are recorded in [CHANGELOG.md](https://github.com/cameronabrams/canvas-tools/blob/main/CHANGELOG.md). A release is cut with
`./scripts/release.sh <version>`: it rotates the changelog, sets the version,
tags and pushes. The pushed tag runs the release workflow, which tests,
builds, publishes to PyPI as `drexel-canvas-tools`, makes a GitHub Release
and rebuilds the documentation.
