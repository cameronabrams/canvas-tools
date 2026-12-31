# Changelog

All notable changes to canvas-tools will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.2.0] - 2026-12-31

### Changed

- `grades upload` refuses, before writing anything, a score above the assignment's points possible or below zero, and lists those rows. Before, it only warned. `--allow-over` permits scores above points possible, for extra credit.
- README links are absolute, so they work on the PyPI page.

### Added

- `grades upload --from-percent`: the score column holds percents, sent as percent × points possible / 100, rounded to 0.01.

## [0.1.2] - 2026-12-29

### Fixed

- PyPI metadata lists Python 3.10 to 3.13 (the versions CI tests), so the Python-versions badge shows them instead of just "3".

## [0.1.1] - 2026-12-29

### Fixed

- The release workflow grants its jobs `contents: write` and `id-token: write` itself. The repo's default token is read-only, so the v0.1.0 release run failed at startup and published nothing; 0.1.1 is the first release on PyPI.

## [0.1.0] - 2026-12-29

### Added

- Packaging for release: the PyPI name is `drexel-canvas-tools` (`canvas-tools` is taken there), while the command stays `canvas-tools` and the import stays `canvas_tools`. MIT license.
- Documentation on Read the Docs (Sphinx, furo): a user guide drawn from the README, the Canvas API notes, a module reference and this changelog.
- GitHub workflows: `tests.yaml` runs the suite on Python 3.10–3.13 on every push to main. `release.yaml` runs on a `v*` tag; it tests, builds, publishes to PyPI, makes a GitHub Release and rebuilds the docs.
- Repository skeleton: README, CHANGELOG, `pyproject.toml`, `scripts/release.sh`.
- `canvas-tools auth login|status|logout`: create a Canvas API token with guided steps, verify it against Canvas before storing it, and keep it in the OS keyring (optional `keyring` extra) or an owner-only `~/.config/canvas-tools/credentials.json`. `CANVAS_API_TOKEN`/`CANVAS_BASE_URL` override for scripts; tokens are stored per Canvas URL.
- `canvas-tools courses`: list your courses and their IDs.
- `canvas-tools export gradebook <course>`: read-only snapshot of a course gradebook to a Canvas-layout `gradebook.csv` plus a raw `snapshot.json` (assignments, enrollments and course grades, submissions with comments and rubric assessments, custom columns).
- The default Canvas URL is `https://drexel.instructure.com`. `canvas.drexel.edu` is Drexel's landing page, not Canvas: its `/profile/settings` and `/api/v1` return 404. `auth login` now checks that a URL serves the Canvas API before sending you to its settings page.
- `export gradebook --include-test-student` includes Student View's Test Student, for trying the export in a sandbox course. Teachers, TAs and observers are never included.
- `canvas-tools sandbox seed|clean <course>`: create `[sandbox]` assignments, a gradebook column and Test Student submissions, grades, a comment and an excusal in a sandbox course, and delete them again. Dry run unless `--apply`; refuses courses with real students.
- Gradebook CSV columns follow Canvas's order: by assignment group, then position within the group.
- `auth status` finds the token's entry by its `visible_token` prefix (Canvas returns an empty `token_hint`), and shows its expiry, days left, a warning inside 14 days, and when it was last used.
- `canvas-tools grades upload <course> <csv> --score-column COL`: post one assignment's scores (or `EX`) from a CSV, with optional per-student comments. Matches students automatically by Canvas ID, SIS ID, login ID or email (reported, and overridable); previews new grades, changes, excusals and unmatched rows; changes existing grades only with `--overwrite`; sends nothing without `--apply`; then waits for Canvas's job and verifies every grade by reading it back.
- `canvas-tools calendar timetable <schedule> --first --last [--skip ...]`: turn a registrar section listing (or a CSV) into dated class meetings, matched to courses by code, and set them as each course's Canvas timetable events. Dry run unless `--apply`.
- `canvas-tools content push <manifest>`: create or update pages, the syllabus, files, assignment groups, assignments and modules in many courses from one JSON manifest, with per-course `{{vars}}`. Everything created is unpublished and files are uploaded locked; images referenced by a page are uploaded (hidden, link-only) and its `src` rewritten. Matches existing content by name and compares files byte for byte, so re-runs update in place; reads everything back after `--apply`. Dry run unless `--apply`.
- `content push` stamps pages, the syllabus and assignment descriptions with a hash of their source (`<div data-canvas-tools=...>`), because Canvas rewrites HTML on save (drops comments, strips `font-weight` from inline styles), so comparing bodies would always find a change.
- `canvas-tools content publish <manifest> [--module NAME]`: the separate step that publishes the manifest's pages, files, assignments and modules, and sets the front page and course home view.
- Manifest pages with `"publish": false` and no `file` are only unpublished, never written or deleted (for template pages a course came with). Top-level `"settings"` (e.g. `hide_final_grades`) are applied by push.
- `canvas-tools staff add|remove CSV` (course_id,login,role): enroll or conclude/delete TAs, teachers, designers and observers by login ID; dry run unless `--apply`, then read back. `canvas-tools course people ID [--role ROLE]` lists a course's non-student enrollments.
- `canvas-tools grades rollup --source ID... --target ID... --assignment NAME...`: copy same-named assignment scores from source courses (lab sections) into whichever target course (lecture) each student is in. Blanks are never written; existing scores change only with `--overwrite`; conflicts are reported and skipped; read back after `--apply`.
- Staff-only pages: `"publish": false` on a top-level page keeps `content publish` from publishing it, and unpublishes it if it is published.
- Manifest top-level `assignments` (gradebook-only, in no module): push takes them out of any module without deleting them; publish and clean include them. `"due": null` clears a due date. Assignments take inline `description`.
- `content push`: `"syllabus": {"file", "keep_existing": true}` puts the manifest's syllabus above the existing content and leaves that content alone; groups take `drop_lowest`/`drop_highest` (other rules kept); top-level `group_weights` sets the course's weighting switch and warns if weights don't total 100%.
- `content push` never changes the submission type of an assignment linked to an external tool (e.g. Gradescope), and accepts `"submission": "external_tool"` for assignments to be linked by hand.
- `canvas-tools course show <course> [--json]`: a read-only view of one course: settings, grading scheme (including account-level ones), navigation tabs, sections, enrollment counts (staff named, students only counted), modules and items, pages, assignment groups, assignments, folder file counts, and the syllabus as text. No URLs are printed.
- `canvas-tools content clean <manifest>`: delete what a manifest created, keeping modules and groups that hold other things, assignments with submissions or grades, the syllabus and folders; resets the home view if the front page goes. Needs no local files.
- Client file upload and download. The token is sent only to the Canvas host, never to the file storage service the upload and download URLs point at.
- A standard-library Canvas client with Link-header pagination and backoff on throttling (429, or 403 "Rate Limit Exceeded").
- `content`: manifest file paths (syllabus, pages, module files, description files, page images) take `{{vars}}`, so each course can have its own file; every course's resolved path is checked before anything is sent.
- `grades upload --files DIR [--file-pattern]` / `--file-column`: attach each student's file (a graded answer sheet) to their submission in a comment, with or without a score. Dry run by default; skips files already attached (`--reattach` to send again); reports students with no file, several files or a missing file, and files matching no student; warns when the assignment posts grades automatically; never changes the posting policy; reads every attachment back.
- The client slows down as `X-Rate-Limit-Remaining` drops below 200, before Canvas starts refusing requests.
- `canvas-tools announce --course ID ... --subject S --body TEXT|--body-file F [--via announcement|inbox] [--delay "YYYY-MM-DD HH:MM"] [--again] [--apply]`: a course announcement (default; can be scheduled) or a private Inbox message to each student. It refuses unpublished courses, courses with no students, and a subject already used in that course, unless `--again` is given. Every send is read back: an announcement's title and schedule, or one Inbox copy per student in Sent.
- `content` manifests: `"unlock_at"` on a module (Eastern `YYYY-MM-DD HH:MM` or ISO 8601 with an offset; `null` clears it, absent leaves it). `push` sets it and the read-back checks it. `publish` shows "locked until ..." in Eastern time and refuses, before any write, a module whose lock in Canvas differs from the manifest's.
- `content` manifests: `"post_manually": true|false` on an assignment sets its post policy (GraphQL `setAssignmentPostPolicy`); absent leaves it alone. The client gains `graphql()`, which raises on any GraphQL error.
- `course publish|unpublish ID [ID ...] [--apply]`: change whole courses' state (Canvas events `offer`/`claim`). Dry run shows each course's state and student count; unpublishing is refused once a student has submitted or been graded; each change is read back.
- `files put PATH --course ID --folder PATH [--lock-folder] [--apply]`: upload one file into a locked course folder, created locked if missing; refuses a folder students can see unless `--lock-folder`; replaces a same-named file, skips an identical one; reads back lock, single copy and size.

### Fixed

- `content publish`: a page the manifest only unpublishes (such as Drexel's template home page) is unpublished after the manifest's front page replaces it; Canvas refuses to unpublish the front page (HTTP 400). If nothing replaces it, it is kept and the run says so.
- `files put`: a new folder is created under an explicit parent. Given none, Canvas put it under `unfiled`, so a rerun didn't find it. A folder already misfiled there is moved to where `--folder` says (dry run: `move folder unfiled/X -> X`).
