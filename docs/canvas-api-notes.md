# Canvas LMS REST API: reference notes

Researched 2026-10-25 from the official docs. These notes are for building instructor-side tools against Drexel's Canvas.
Items marked **[uncertain]** were not confirmed in official docs, or the sources disagree.
Items marked **[inferred]** are my reading of the docs, not something they state outright.

## 0. Where the docs live

- **Current docs:** the Instructure Developer Portal, <https://developerdocs.instructure.com/services/canvas>.
  - Every page also exists as Markdown: add `.md` to the URL.
  - <https://developerdocs.instructure.com/llms.txt> is a full index of all pages.
  - Resource pages follow the pattern `https://developerdocs.instructure.com/services/canvas/resources/<name>.md`, for example `.../resources/submissions.md`.
- **Legacy docs:** <https://canvas.instructure.com/doc/api/>.
  - It shows a "Moved!" banner pointing to developerdocs and says it "will automatically redirect after July 1, 2026".
  - As of 2026-10-25 it still returns HTTP 200 and has not redirected.
  - Treat developerdocs as the canonical source.
- **API change log:** <https://community.instructure.com/en/categories/canvas-lms-changelog>.
- **API Policy:** <https://www.instructure.com/policies/api-policy>. Read it before building anything.
- **OpenAPI spec:** there is no hosted file. The docs say it can be generated from the canvas-lms source with `bundle exec rake doc:openapi`, which writes `public/doc/openapi/canvas.openapi.yaml`.

### Drexel instance (confirmed)

- **Canvas (UI and API):** `https://drexel.instructure.com`. Use this for tokens and API calls.
- **`https://canvas.drexel.edu` is NOT Canvas.** It is a Drexel landing page (an IIS site titled "Drexel Canvas") that links to Canvas. `/profile/settings` and `/api/v1/...` there return 404. Checked 2026-10-25: `drexel.instructure.com/api/v1/users/self` without a token returns a Canvas JSON 401 with `x-canvas-meta` headers; the same path on `canvas.drexel.edu` returns an IIS 404 page.
  - Sources: Drexel CCI support <https://support.cci.drexel.edu/canvas/> and the Provost announcement <https://drexel.edu/provost/news-events/announcements/2026/january/drexel-moving-to-canvas>.
  - Use the same host consistently. The OAuth docs warn that a token issued on one Canvas domain can 401 on another (see §1).
- **Migration timeline** (Provost announcement):
  - Fall 2026: nearly all courses are in Canvas.
  - 2026-12-31: Blackboard Learn Original becomes read-only.
  - January 2027: all courses are in Canvas.
  - **August 2027: Drexel moves to a semester calendar.** This matters for the date-shifting and course-copy tools below.
- **Beta/test hosts** are probably `drexel.beta.instructure.com` and `drexel.test.instructure.com` by the standard pattern (§5.6). **[uncertain]** I did not confirm that Drexel provisions them.

### Basics that apply everywhere

Source: <https://developerdocs.instructure.com/services/canvas>

- All API access is over HTTPS to your normal Canvas domain. The base path is `/api/v1/...`. New Quizzes uses `/api/quiz/v1/...`. GraphQL is at `/api/graphql`.
- Responses are JSON.
- IDs are 64-bit integers. Send `Accept: application/json+canvas-string-ids` to get every ID as a string, which is useful in JavaScript.
- POST and PUT bodies are form-encoded by default, for example `a[b]=1&ids[]=1&ids[]=2`. JSON bodies also work with `Content-Type: application/json`. File data cannot be sent in JSON; use multipart.
- Booleans accept true/false, t/f, yes/no, y/n, on/off or 1/0. Prefer literal `true`/`false` in JSON.
- Timestamps are ISO 8601. The docs show UTC (`YYYY-MM-DDTHH:MM:SSZ`), but offsets like `-06:00` are accepted in examples.
- A request sent over HTTP is redirected to HTTPS, but the token has already crossed the wire in clear text. Always use HTTPS.

---

## 1. Authentication

Sources:
- <https://developerdocs.instructure.com/services/canvas/oauth2/file.oauth.md>
- <https://developerdocs.instructure.com/services/canvas/oauth2/file.oauth_endpoints.md>
- <https://developerdocs.instructure.com/services/canvas/oauth2/file.developer_keys.md>
- <https://developerdocs.instructure.com/services/canvas/resources/access_tokens.md>

### Personal access token (PAT): the right choice for a single-user tool

- **To generate one:**
  1. Open Account, then Profile, or go to `/profile`. Newer UIs label this Account, then Settings.
  2. Under **Approved Integrations**, click **+ New Access Token**.
  3. Enter a purpose and an optional expiry.
  4. Copy the token immediately. You cannot view it again.
- **To use it:** send the header `Authorization: Bearer <token>`.
  - `?access_token=` in the query string also works but is discouraged, because it leaks into logs.
- **Expiry:** a PAT never expires unless you set an expiry when you create it.
  - The Token object has `expires_at`, which is null if it never expires.
  - Regenerating an expired token requires a new expiration date.
- **Policy restriction:** you must not ask other users to generate a PAT and paste it into your app. That violates the API Policy. Anything used by multiple users **must** use OAuth2. A PAT is fine for the instructor's own scripts.
- **Institution restrictions:** the institution can restrict or disable user-generated tokens. **Drexel allows them** (confirmed 2026-10-25: an instructor generated one at drexel.instructure.com/profile/settings and it authenticated).
- **Token management API:**
  - `GET /api/v1/users/:user_id/user_generated_tokens` (max `per_page=100`)
  - `GET|PUT|DELETE /api/v1/users/:user_id/tokens/:id`, where `:id` can be the `token_hint`
  - **Observed at Drexel (2026-10-26):** `token_hint` comes back empty; an undocumented `visible_token` holds the token's first 11 characters plus a literal `...`, and is what `auth status` matches on. Entries also carry `last_used_at`.
  - `POST /api/v1/users/:user_id/tokens` with `token[purpose]`, `token[expires_at]` and `token[scopes][]`
  - `PUT` with `token[regenerate]=true` rotates the token value.

### OAuth2 with developer keys: needed for a multi-user app

- A developer key is a client_id and secret pair. On Canvas Cloud, keys are **issued by the institution's admin**. An instructor cannot create one, so Drexel IT would have to.
- **Flow:**
  1. Redirect the user to `GET /login/oauth2/auth?client_id=…&response_type=code&state=…&redirect_uri=…`, optionally with `scope=`.
  2. Canvas redirects back with `?code=…&state=…`, or with `?error=…` if the user declines.
  3. Exchange the code at `POST /login/oauth2/token` with `grant_type=authorization_code`, `client_id`, `client_secret`, `redirect_uri` and `code`. A code works only once.
- **Expiry:** tokens from developer keys issued after Oct 2015 **expire after 1 hour**.
  - Refresh with `POST /login/oauth2/token` and `grant_type=refresh_token`.
  - The response does not include a new refresh token; keep reusing the original one.
- **Logout:** `DELETE /login/oauth2/token`.
- **Scopes:**
  - A scoped key restricts its tokens to listed endpoints in the form `url:GET|/api/v1/courses/:course_id/rubrics`.
  - A call outside the granted scopes returns `401 Unauthorized`.
  - **Gotcha:** with a scoped token, `include[]` and `includes` parameters are **ignored** unless the admin enabled "Allow Include Parameters" on the key.
  - Removing scopes from a key invalidates all existing tokens issued from it.
  - A token can request about 110 scopes at most, because of the 8000-character header limit.
- **Recognizing an expired or deleted token:** the API returns 401 with a `WWW-Authenticate` header. A 401 without that header means a permissions problem.
  - With a single token used across multiple domains, a 401 with `WWW-Authenticate` can also mean the token was issued on a different Canvas domain.
- **LTI Advantage** (NRPS, AGS) uses the client_credentials grant with JWT signing. It is out of scope for instructor scripts.

### Handling secrets in this repo

- Treat a token as **equivalent to a password**. The docs say this explicitly.
- Never commit a token. Load it from an environment variable (for example `CANVAS_API_TOKEN`, with `CANVAS_BASE_URL=https://drexel.instructure.com`) or from a config file outside the repo (for example `~/.config/canvas-tools/config.toml` with mode 600).
- Add `.env` to `.gitignore`.
- Never put a token in a URL. Use the header.
- Give tokens a purpose and an expiry so you can audit and revoke them later.

---

## 2. Pagination

Source: <https://developerdocs.instructure.com/services/canvas/basics/file.pagination.md>

- List endpoints return **10 items by default**.
- `?per_page=N` raises the page size, up to an **unspecified maximum**. Some endpoints document 100, for example tokens. **[inferred]** Do not assume a single page holds everything.
- **Always follow the `Link` response header.** Possible `rel` values are `current`, `next`, `prev`, `first` and `last`.
  - **Stop when there is no `rel="next"`.**
  - A link appears only when relevant. `rel="last"` may be omitted when the total is expensive to compute, so never rely on it for a count.
- **Link URLs are opaque.** They are absolute URLs with every needed parameter, which may include bookmark-style page tokens.
  - Use them exactly as given. Do not construct `page=N` yourself or parse the tokens.
  - Exception: an `access_token` query parameter is *not* carried into the links. Header auth avoids this problem.
- Parse the `Link` header name **case-insensitively**, because its capitalization is not guaranteed.
- **Compound documents**, for example from the Grade Change Log, paginate only the `meta.primaryCollection`. Secondary collections are neither complete nor ordered. Source: <https://developerdocs.instructure.com/services/canvas/basics/file.compound_documents.md>
- **GraphQL** uses Relay cursor pagination (`first`/`after`, `pageInfo{endCursor hasNextPage}`) instead of Link headers.

---

## 3. Throttling and rate limits

Source: <https://developerdocs.instructure.com/services/canvas/basics/file.throttling.md>

- Canvas throttles with a **leaky bucket**.
  - Each request has a cost, roughly its processing time, which is deducted from a quota.
  - The quota refills over time, faster than real time by default.
  - Each access token has its own quota.
- **Response headers:**
  - `X-Request-Cost`: a float, the cost of this request.
  - `X-Rate-Limit-Remaining`: the quota left. It is present only when throttling applies.
- **When throttled:**
  - The current docs, both new and legacy pages as fetched on 2026-10-25, say "`429 Forbidden (Rate Limit Exceeded)`".
  - **[uncertain] Older Canvas versions and client libraries returned `403 Forbidden` with body `Rate Limit Exceeded`.**
  - The current canvasapi raises `RateLimitExceeded` on 429 and plain `Forbidden` on 403.
  - **Handle both:** treat a 429, or a 403 whose body contains "Rate Limit Exceeded", as throttled.
- **Parallel requests:** each one pays an extra **pre-flight penalty**, refunded when it completes. The docs say a client making **no more than one simultaneous request is unlikely to be throttled**.
- **Recommended approach:**
  - Make requests sequentially, or with low concurrency of about 2 to 3.
  - Watch `X-Rate-Limit-Remaining`. Slow down when it drops, for example below about 100 to 200. **[uncertain]** That threshold is a common heuristic, not an official figure.
  - On a throttle, retry with exponential backoff and jitter.
  - The docs give no `Retry-After` and no backoff formula. They only say "retry the request at a later time".
- **Data Access Platform (DAP)** has its own separate rate limits, per minute per endpoint. See §4.13.

---

## 4. Core endpoints

All paths are relative to `https://<host>`. `:course_id` and similar placeholders accept SIS-prefixed IDs (§5.1).

### 4.1 Courses, users, enrollments, sections

Sources:
- <https://developerdocs.instructure.com/services/canvas/resources/courses.md>
- <https://developerdocs.instructure.com/services/canvas/resources/enrollments.md>
- <https://developerdocs.instructure.com/services/canvas/resources/sections.md>

| Purpose | Endpoint | Key params / notes |
|---|---|---|
| My courses | `GET /api/v1/courses` | `enrollment_type=teacher`, `enrollment_state=active`, `state[]=available\|unpublished\|completed`, `include[]=term,sections,total_students,teachers,syllabus_body,needs_grading_count,total_scores,concluded,…` |
| A user's courses | `GET /api/v1/users/:user_id/courses` | |
| One course | `GET /api/v1/courses/:id` | `include[]` |
| Update a course | `PUT /api/v1/courses/:id` | course settings, syllabus, dates |
| Course settings | `GET\|PUT /api/v1/courses/:course_id/settings` | |
| Roster | `GET /api/v1/courses/:course_id/users` | `enrollment_type[]=student`, `enrollment_state[]`, `section_ids[]`, `search_term`, `sort`, `user_ids[]`, `include[]=enrollments,email,avatar_url,test_student,…` |
| Students only | `GET /api/v1/courses/:course_id/students` | |
| Enrollments | `GET /api/v1/courses/:course_id/enrollments` | `type[]`, `state[]`. Includes `grades` (current/final score). Also `GET /api/v1/sections/:section_id/enrollments` and `GET /api/v1/users/:user_id/enrollments` |
| Enroll | `POST /api/v1/courses/:course_id/enrollments` | needs permission; usually admin/SIS-driven |
| Sections | `GET /api/v1/courses/:course_id/sections` | `include[]=students,total_students` |
| Section | `GET /api/v1/sections/:id`, `PUT`, `DELETE`; `POST /api/v1/courses/:course_id/sections` | crosslist with `POST /api/v1/sections/:id/crosslist/:new_course_id` (usually admin-only) |
| Effective due dates | `GET /api/v1/courses/:course_id/effective_due_dates` | per-student resolved due dates |
| My permissions | `GET /api/v1/courses/:course_id/permissions` | check before writing |
| Course copy | `POST /api/v1/courses/:course_id/content_migrations` | see §4.12 |

### 4.2 Assignments and assignment groups

Sources:
- <https://developerdocs.instructure.com/services/canvas/resources/assignments.md>
- <https://developerdocs.instructure.com/services/canvas/resources/assignment_groups.md>

**Assignment groups:**
- `GET|POST /api/v1/courses/:course_id/assignment_groups`
- `GET|PUT|DELETE /api/v1/courses/:course_id/assignment_groups/:assignment_group_id`
- Weights are set with `group_weight`. Drop rules are set with `rules`. Use `include[]=assignments` to embed the group's assignments.

**Assignments:**
- `GET /api/v1/courses/:course_id/assignments`
  - Params: `include[]=submission,all_dates,overrides,assignment_visibility,…`, `search_term`, `bucket=past|overdue|undated|ungraded|unsubmitted|upcoming|future`, `assignment_ids[]`, `order_by=position|name|due_at`, `new_quizzes=true`.
  - `override_assignment_dates` defaults to true, which means dates are personalized to the caller. Set it to false to get the base dates.
- `GET /api/v1/courses/:course_id/assignment_groups/:assignment_group_id/assignments`
- `GET|PUT|DELETE /api/v1/courses/:course_id/assignments/:id`
- `POST /api/v1/courses/:course_id/assignments`. Parameters are nested under `assignment[...]`:
  - `name` (required)
  - `description` (HTML)
  - `points_possible`
  - `grading_type`: `points`, `percent`, `letter_grade`, `gpa_scale`, `pass_fail` or `not_graded`
  - `submission_types[]`: `online_upload`, `online_text_entry`, `online_url`, `on_paper`, `none`, `external_tool`, …
  - `allowed_extensions[]`
  - `due_at`, `unlock_at`, `lock_at` (ISO 8601). Order must be unlock ≤ due ≤ lock.
  - `assignment_group_id`
  - `published`
  - `allowed_attempts` (-1 means unlimited)
  - `omit_from_final_grade`, `hide_in_gradebook`
  - `peer_reviews`, `group_category_id`
  - `anonymous_grading`, `moderated_grading`
  - `assignment_overrides[]`
  - `notify_of_update`
  - `quiz_lti=true` creates the assignment as a New Quiz.
- `POST /api/v1/courses/:course_id/assignments/:assignment_id/duplicate`

**Due-date overrides** (differentiated dates):
- Per assignment:
  - `GET|POST /api/v1/courses/:course_id/assignments/:assignment_id/overrides`
  - `GET|PUT|DELETE /api/v1/courses/:course_id/assignments/:assignment_id/overrides/:id`
  - Supply exactly one target: `assignment_override[student_ids][]` (which also needs `assignment_override[title]`), `[group_id]` or `[course_section_id]`. Then add `[due_at]`, `[unlock_at]`, `[lock_at]`.
  - If several targets are sent, only the most specific is used, in the order student, then group, then section.
  - A student or section can be targeted by only one override per assignment.
- Batch, across assignments: `GET|POST|PUT /api/v1/courses/:course_id/assignments/overrides`.
- Module-level overrides: `GET|PUT /api/v1/courses/:course_id/modules/:context_module_id/assignment_overrides`.

**Bulk date update**, best for date shifting: `PUT /api/v1/courses/:course_id/assignments/bulk_update`.
- The body is a JSON array: `[{"id": <assignment_id>, "all_dates": [{"base": true, "due_at": "..."}, {"id": <override_id>, "due_at": "..."}]}]`.
- Get the current structure from `GET /assignments?include[]=all_dates`.
- It **cannot create or delete overrides**. Overrides you don't mention are left alone.
- Dates you omit for a given override are defaulted. Send an explicit `null` to clear a date.
- It is all-or-nothing: every assignment is validated first, and any error saves nothing.
- It runs asynchronously and returns a **Progress** object (§5.4).

### 4.3 Submissions and grading

Sources:
- <https://developerdocs.instructure.com/services/canvas/resources/submissions.md>
- <https://developerdocs.instructure.com/services/canvas/resources/submission_comments.md>

**Reading submissions:**
- One assignment: `GET /api/v1/courses/:course_id/assignments/:assignment_id/submissions`
  - `include[]=submission_history,submission_comments,rubric_assessment,user,assignment,visibility,group,read_status,…`
  - `grouped`
- Many students and assignments: `GET /api/v1/courses/:course_id/students/submissions`. There is also a `/sections/:section_id/...` variant.
  - `student_ids[]=all` returns everyone. If you omit `student_ids[]`, you get only the caller's own submissions.
  - Other params: `assignment_ids[]`, `grouped=true`, `submitted_since`, `graded_since`, `workflow_state=submitted|unsubmitted|graded|pending_review`, `enrollment_state=active|concluded`, `grading_period_id`, `order=id|graded_at`.
  - `include[]` can add `total_scores`, which requires `grouped`.
  - This is the best endpoint for a gradebook export.
- One submission: `GET /api/v1/courses/:course_id/assignments/:assignment_id/submissions/:user_id`. Use `.../anonymous_submissions/:anonymous_id` for anonymous grading.
- Gradeable students: `GET /api/v1/courses/:course_id/assignments/:assignment_id/gradeable_students`.
- Summary counts: `GET /api/v1/courses/:course_id/assignments/:assignment_id/submission_summary`.

**Grading one student:** `PUT /api/v1/courses/:course_id/assignments/:assignment_id/submissions/:user_id`. A `/sections/:section_id/...` variant exists.
- `submission[posted_grade]` accepts several formats:
  - points, for example `"13.5"` (above points_possible allowed, which gives extra credit)
  - percentage, for example `"40%"`
  - a letter grade from the assignment's scheme, which maps to the **top** of that letter's range
  - `pass`/`complete` (100%) or `fail`/`incomplete` (0)
  - pass_fail assignments accept only 0 or full points.
- `prefer_points_over_scheme=true` makes an ambiguous value be read as points.
- `submission[excuse]=true` excuses the student.
- `submission[late_policy_status]` is `late`, `missing`, `extended` or `none`. Use `submission[seconds_late_override]` to set lateness.
- **Comments:** `comment[text_comment]`, `comment[group_comment]`, `comment[attempt]`, `comment[file_ids][]`, `comment[media_comment_id]`/`[media_comment_type]`.
  - Attach files by first uploading them via `POST .../submissions/:user_id/comments/files`, then passing their IDs.
- **Rubric assessment:** `rubric_assessment[<criterion_id>][points]`, `[rating_id]`, `[comments]`.
- Editing or deleting a comment: `PUT|DELETE /api/v1/courses/:course_id/assignments/:assignment_id/submissions/:user_id/comments/:id`.

**Bulk grading** (asynchronous, returns a Progress object):
- Endpoints:
  - `POST /api/v1/courses/:course_id/assignments/:assignment_id/submissions/update_grades`
  - `POST /api/v1/courses/:course_id/submissions/update_grades`, which grades multiple assignments
  - section variants of both
- Params: `grade_data[<student_id>][posted_grade]`, `[excuse]`, `[rubric_assessment]`, `[text_comment]`, `[group_comment]`, `[file_ids][]`.
- For the course-level endpoint, nest by assignment: `grade_data[<assignment_id>][<student_id>][...]`.
- Example: `-F 'grade_data[3][posted_grade]=88' -F 'grade_data[4][posted_grade]=95'`
- **Gotcha:** the call returns as soon as the job is queued. Poll the Progress object and check for `failed`. The docs do not say whether a bad row fails the whole job. **[uncertain]**

**Posting and hiding grades:** the visibility of grades to students is governed by the assignment's post policy. **[uncertain]** I did not find REST endpoints for posting. Post policies are managed via GraphQL mutations (`postAssignmentGrades`, `hideAssignmentGrades`) and were not verified in these docs. Check the GraphiQL explorer.

**Verified on drexel.instructure.com (2026-12):** `setAssignmentPostPolicy(input: {assignmentId, postManually})` accepts the legacy numeric assignment ID and a teacher's personal token. The REST assignment object's `post_manually` field reflects the change right away. canvas-tools uses this for the manifest's `post_manually`. Posting grades themselves (`postAssignmentGrades`) is still unverified.

### 4.4 Gradebook: custom columns, history, audit log

Sources:
- <https://developerdocs.instructure.com/services/canvas/resources/custom_gradebook_columns.md>
- <https://developerdocs.instructure.com/services/canvas/resources/gradebook_history.md>
- <https://developerdocs.instructure.com/services/canvas/resources/grade_change_log.md>

**Custom gradebook columns** are free-text columns, for example notes or a lab section.
- `GET|POST /api/v1/courses/:course_id/custom_gradebook_columns`. Pass `include_hidden=true` to list hidden ones.
- `PUT|DELETE /api/v1/courses/:course_id/custom_gradebook_columns/:id`
- `POST /api/v1/courses/:course_id/custom_gradebook_columns/reorder`
- Column data:
  - read: `GET /api/v1/courses/:course_id/custom_gradebook_columns/:id/data`
  - write one cell: `PUT .../data/:user_id` with `column_data[content]`
  - **bulk write:** `PUT /api/v1/courses/:course_id/custom_gradebook_column_data` with JSON `{"column_data":[{"column_id":…, "user_id":…, "content":"…"}]}`. This is asynchronous and returns a Progress object.
  - Sending empty content deletes the cell.

**Gradebook history** records who graded what and when:
- `GET /api/v1/courses/:course_id/gradebook_history/days`
- `GET /api/v1/courses/:course_id/gradebook_history/:date`, which lists graders and assignments for that day
- `GET /api/v1/courses/:course_id/gradebook_history/:date/graders/:grader_id/assignments/:assignment_id/submissions`
- `GET /api/v1/courses/:course_id/gradebook_history/feed`
  - Params: `assignment_id`, `user_id`, `ascending`.
  - It returns a flat list of SubmissionVersion objects. The feed includes `grade` but not `previous_grade` or `new_grade`.

**Grade change log** (audit), which returns compound documents:
- `GET /api/v1/audit/grade_change/courses/:course_id`
- `GET /api/v1/audit/grade_change/assignments/:assignment_id`
- `GET /api/v1/audit/grade_change/students/:student_id`
- `GET /api/v1/audit/grade_change/graders/:grader_id`
- `GET /api/v1/audit/grade_change`, with filters
- Params: `start_time`, `end_time`.
- **[uncertain]** These may need admin or "view grade changes" permission, which a plain teacher token may lack. Test on beta first.

**There is no single REST "export gradebook CSV" endpoint.** Build the export from these pieces:
- `students/submissions?student_ids[]=all&grouped=true`
- `assignments`
- `enrollments`, whose `grades` field gives current and final scores
- custom columns

### 4.5 Quizzes: Classic vs New

**Classic Quizzes**
- Sources:
  - <https://developerdocs.instructure.com/services/canvas/resources/quizzes.md>
  - <https://developerdocs.instructure.com/services/canvas/resources/quiz_questions.md>
  - <https://developerdocs.instructure.com/services/canvas/resources/quiz_question_groups.md>
  - <https://developerdocs.instructure.com/services/canvas/resources/quiz_submissions.md>
- Quizzes:
  - `GET|POST /api/v1/courses/:course_id/quizzes`
  - `GET|PUT|DELETE /api/v1/courses/:course_id/quizzes/:id`
  - `POST .../quizzes/:id/reorder`
- Questions: `GET|POST /api/v1/courses/:course_id/quizzes/:quiz_id/questions` and `GET|PUT|DELETE .../questions/:id`. Full CRUD is available for all classic question types.
- Question groups: `GET|POST /api/v1/courses/:course_id/quizzes/:quiz_id/groups`.
  - A group can draw from a question bank via `quiz_groups[][assessment_question_bank_id]`.
  - **[inferred]** There is no REST API listed for creating or editing question banks themselves. Bank management is UI-only, or done through QTI import via content migrations.
- Quiz submissions:
  - `GET .../quizzes/:quiz_id/submissions`
  - `GET .../submissions/:id`
  - `GET .../submission`, which returns the caller's own
  - `POST` starts a submission and `POST .../:id/complete` finishes it. Both are student-side.
- **Manual scoring:** `PUT /api/v1/courses/:course_id/quizzes/:quiz_id/submissions/:id`.
  - Body: `quiz_submissions[][attempt]` (required; the attempt must be completed), `quiz_submissions[][fudge_points]`, and `quiz_submissions[][questions][<question_id>][score|comment]`.
- Also available: Quiz Reports, Quiz Statistics, Quiz Extensions (`course_quiz_extensions`, `quiz_extensions`), and Quiz Submission Events. All are listed in llms.txt.

**New Quizzes** (an LTI-based engine; IDs are the *assignment* ID)
- Sources:
  - <https://developerdocs.instructure.com/services/canvas/resources/new_quizzes.md>
  - <https://developerdocs.instructure.com/services/canvas/resources/new_quiz_items.md>
  - <https://developerdocs.instructure.com/services/canvas/resources/new_quizzes_reports.md>
  - service docs at <https://developerdocs.instructure.com/services/new-quizzes.md>
- Base path: **`/api/quiz/v1/`**, not `/api/v1/`.
- Quizzes: `GET|POST /api/quiz/v1/courses/:course_id/quizzes` and `GET|PATCH|DELETE /api/quiz/v1/courses/:course_id/quizzes/:assignment_id`.
- Items:
  - `GET|POST /api/quiz/v1/courses/:course_id/quizzes/:assignment_id/items`
  - `GET|PATCH|DELETE .../items/:item_id`
  - `GET .../items/media_upload_url`
- **What the API can and cannot do with items:**
  - **Can:** create, update and delete QuestionItems.
  - **Cannot:** create Stimulus, BankItem or BankEntry items. They are GET-only and must be made in the UI.
  - **Item banks cannot be managed via the API.**
- Reports: `POST /api/quiz/v1/courses/:course_id/quizzes/:assignment_id/reports` with `quiz_report[report_type]=student_analysis|item_analysis`. It is asynchronous.
- Accommodations: there is a New Quizzes Accommodations resource.
- **[inferred]** There is no New Quizzes submissions or answers REST API in the Canvas docs. Scores flow back to the normal Canvas assignment, so read and override **scores** via the Submissions API (§4.3). Per-question responses come only from the reports.
- **[uncertain]** The New Quizzes API is newer and has historically had gaps. Expect missing features compared with the UI.
- New Quizzes **is not available in Canvas test environments** (community KB, §5.6).
- Drexel is migrating fresh from Blackboard in 2026, so it likely defaults to New Quizzes. **[uncertain]**

### 4.6 Files and folders

Sources:
- <https://developerdocs.instructure.com/services/canvas/resources/files.md>
- <https://developerdocs.instructure.com/services/canvas/basics/file.file_uploads.md>

**Listing and managing:**
- `GET /api/v1/courses/:course_id/files`, with `search_term`, `content_types[]`, `sort` and `include[]`
- `GET /api/v1/folders/:id/files`
- `GET|PUT|DELETE /api/v1/files/:id`
- `GET /api/v1/courses/:course_id/files/quota`
- Folders:
  - `GET /api/v1/courses/:course_id/folders`
  - `GET /api/v1/courses/:course_id/folders/by_path/*full_path`, which resolves a path to its chain of folders
  - `POST /api/v1/courses/:course_id/folders`
  - `POST /api/v1/folders/:folder_id/folders`
  - `PUT|DELETE /api/v1/folders/:id`
  - copy: `POST /api/v1/folders/:dest_folder_id/copy_file` and `/copy_folder`
- Usage rights: `PUT /api/v1/courses/:course_id/usage_rights`. Some institutions require it before files can be published. **[uncertain]** I don't know whether Drexel does.
- Downloads use the `url` field of the file object, which is a signed, expiring URL. **[inferred]**

**Uploading is a three-step workflow.** It is the same for course files, user files, submissions and comment attachments.
1. **Tell Canvas about the file.** `POST /api/v1/courses/:course_id/files`, or `/folders/:folder_id/files`, `/users/self/files`, `.../submissions/self/files`, `.../submissions/:user_id/comments/files`.
   - Params: `name`, `size` (recommended, to catch quota errors early), `content_type`, and either `parent_folder_id` or `parent_folder_path` but not both. A path is created automatically if missing.
   - `on_duplicate=overwrite|rename` defaults to **overwrite**.
   - The response is `{upload_url, upload_params}`, valid for 30 minutes. The file now exists in a "pending" state.
2. **Upload the bytes.** POST `multipart/form-data` to `upload_url` with **all `upload_params`, copied exactly and unmodified** (the request is signed), plus the `file` field **last**.
   - **Do not send the Canvas token** in this request. The URL may be S3 or another host.
3. **Confirm.** If the response is a 3xx, make an authenticated GET or POST to the `Location`. The docs' prose says GET but the curl example uses POST. Until you do, the file may not become available.
   - If the response is 201, GET the `Location` to fetch the file JSON.

**Uploading from a public URL:** pass `url=` in step 1.
- If the response contains `upload_url`, POST the `upload_params` to it without a `file` field.
- Then poll the returned `progress` object. On success, `results.id` is the new file's ID.

The endpoint you upload to sets the file's permissions. For example, only files uploaded through the comment-files endpoint can be attached to submission comments.

### 4.7 Modules

Source: <https://developerdocs.instructure.com/services/canvas/resources/modules.md>

- Modules:
  - `GET|POST /api/v1/courses/:course_id/modules`, with `include[]=items,content_details`, `search_term` and `student_id`
  - `GET|PUT|DELETE /api/v1/courses/:course_id/modules/:id`
  - Fields include `module[name]`, `module[unlock_at]`, `module[position]`, `module[require_sequential_progress]`, `module[prerequisite_module_ids][]` and `module[published]`.
- Items:
  - `GET|POST /api/v1/courses/:course_id/modules/:module_id/items`
  - `GET|PUT|DELETE .../items/:id`
  - `module_item[type]` is one of `File`, `Page`, `Discussion`, `Assignment`, `Quiz`, `SubHeader`, `ExternalUrl`, `ExternalTool`.
  - `module_item[content_id]` is required except for ExternalUrl, Page and SubHeader. Pages use `page_url`; external items use `external_url`.
- `module[unlock_at]`: canvas-tools sends ISO 8601 with an offset, and Canvas returns UTC (`...Z`). Clearing sends an empty string, which is not yet verified on Drexel's Canvas. A module lock applies to students only: teachers can still grade assignments in a locked module. Students see the module grayed out with its unlock date.
- Other: `PUT .../modules/:id/relock`; `GET /api/v1/courses/:course_id/module_item_sequence`.

### 4.8 Pages (wiki)

Source: <https://developerdocs.instructure.com/services/canvas/resources/pages.md>

- `GET|POST /api/v1/courses/:course_id/pages`
- `GET|PUT|DELETE /api/v1/courses/:course_id/pages/:url_or_id`
  - Fields: `wiki_page[title]`, `[body]` (HTML), `[published]`, `[front_page]`, `[editing_roles]`.
  - **Gotcha:** changing the title changes the page's URL slug.
- Front page: `GET|PUT /api/v1/courses/:course_id/front_page`.
- Revisions:
  - `GET .../pages/:url_or_id/revisions`
  - `GET .../revisions/latest`
  - `GET .../revisions/:revision_id`
  - `POST .../revisions/:revision_id` reverts to that revision.
- Duplicate: `POST .../pages/:url_or_id/duplicate`.

### 4.9 Announcements and discussions

Sources:
- <https://developerdocs.instructure.com/services/canvas/resources/discussion_topics.md>
- <https://developerdocs.instructure.com/services/canvas/resources/announcements.md>

- Topics:
  - `GET|POST /api/v1/courses/:course_id/discussion_topics`
  - `GET|PUT|DELETE .../discussion_topics/:topic_id`
  - Fields: `title`, `message` (HTML), `discussion_type`, `published`, `delayed_post_at` (schedules publication), `lock_at`, `assignment` (for graded discussions), and **`is_announcement=true`**, which creates an announcement.
  - The list supports `only_announcements=true`.
- Entries:
  - `GET .../discussion_topics/:topic_id/entries`
  - `POST .../entries`
  - `POST .../entries/:entry_id/replies`
  - `GET .../discussion_topics/:topic_id/view` returns the full threaded tree, which is best for exports.
- Announcements across courses: `GET /api/v1/announcements`.
  - `context_codes[]=course_123` is required.
  - `start_date` and `end_date` **default to the last 14 days**, then 28 days from start. Pass dates explicitly.
  - Other params: `active_only`, `latest_only`.

### 4.10 Rubrics

Source: <https://developerdocs.instructure.com/services/canvas/resources/rubrics.md>

- Rubrics:
  - `GET|POST /api/v1/courses/:course_id/rubrics`
  - `GET|PUT|DELETE /api/v1/courses/:course_id/rubrics/:id`
  - `GET .../rubrics/:id/used_locations`
- CSV import:
  - `GET /api/v1/rubrics/upload_template` gives the template.
  - `POST /api/v1/courses/:course_id/rubrics/upload` imports, then `GET .../rubrics/upload/:id` checks status.
- Attach a rubric to an assignment: `POST /api/v1/courses/:course_id/rubric_associations`, plus `PUT|DELETE .../rubric_associations/:id`.
- Assessments: `POST /api/v1/courses/:course_id/rubric_associations/:rubric_association_id/rubric_assessments`, plus `PUT|DELETE .../:id`.
- Simpler route: grade with `rubric_assessment[...]` on the submission PUT (§4.3).
- Read assessments with `include[]=rubric_assessment` on the submission endpoints.

### 4.11 Outcomes (relevant if the program does accreditation reporting)

Source: <https://developerdocs.instructure.com/services/canvas/resources/outcome_results.md>. The Outcomes, Outcome Groups and Outcome Imports pages are listed in llms.txt.

- `GET /api/v1/courses/:course_id/outcome_results`
- `GET /api/v1/courses/:course_id/outcome_rollups`, which gives per-student mastery
- `GET /api/v1/courses/:course_id/outcomes/:outcome_id/contributing_scores`
- Outcomes CSV format: <https://developerdocs.instructure.com/services/canvas/outcomes/file.outcomes_csv.md>

### 4.12 Course copy and content migrations (for term rollover and date shifting)

Source: <https://developerdocs.instructure.com/services/canvas/resources/content_migrations.md>

- `POST /api/v1/courses/:course_id/content_migrations`
  - Use `migration_type=course_copy_importer` with `settings[source_course_id]`.
  - Other `migration_type` values handle Common Cartridge and **QTI** imports. Call `GET .../content_migrations/migrators` to see what's available.
- **Date shifting during a copy:**
  - `date_shift_options[shift_dates]=true` with `[old_start_date]`, `[old_end_date]`, `[new_start_date]`, `[new_end_date]`.
  - `[day_substitutions][X]=Y`, where 0 is Sunday, for example to move Tuesday classes to Wednesday.
  - Or use `[remove_dates]=true` instead.
- **Selective import:** `selective_import=true`. The migration stops in `waiting_for_select`; then call `GET .../content_migrations/:id/selective_data` and `PUT .../:id` with your selections.
- File-based migrations, such as QTI zips, use the upload workflow (§4.6) with the arguments nested under `pre_attachment`.
- Status: `GET .../content_migrations/:id` and `.../migration_issues`. The migration also exposes a `progress_url`. **[inferred]**
- `GET .../content_migrations/:id/asset_id_mapping` maps old IDs to new ones, which is useful after a copy.

### 4.13 Analytics, Canvas Data / DAP, GraphQL (brief)

- **Course analytics** (source: <https://developerdocs.instructure.com/services/canvas/resources/analytics.md>):
  - `GET /api/v1/courses/:course_id/analytics/activity`
  - `.../analytics/assignments`
  - `.../analytics/student_summaries`
  - `.../analytics/users/:student_id/activity|assignments|communication`
  - **[uncertain]** These require the Analytics feature to be enabled for the institution. Instructure has been moving to "New Analytics" and Intelligent Insights, and these legacy endpoints may return limited data.
- **Data Access Platform (DAP)**, the successor to Canvas Data 1 and 2 (source: <https://developerdocs.instructure.com/services/dap.md>):
  - It provides institution-wide bulk table snapshots and incremental queries.
  - Data refreshes every 4 hours; the `new_quizzes` namespace refreshes every 8 hours.
  - Logs are kept for 30 days.
  - Rate limits are per minute per endpoint; for example, creating a job is limited to 5 per minute.
  - Credentials are **admin-issued**, so this is typically not available to an individual instructor.
  - There is a Python client, `instructure-dap-client` (v2.3.1, 2026-09-28), and a DAP CLI.
  - Limits page: <https://developerdocs.instructure.com/services/dap/limits-policies.md>.
- **GraphQL** is covered in §5.5.

---

## 5. Cross-cutting features

### 5.1 SIS IDs and ID prefixes

Source: <https://developerdocs.instructure.com/services/canvas/basics/file.object_ids.md>

- Anywhere an ID goes, you can use `<sis_field>:<value>`, for example `/api/v1/courses/sis_course_id:A1234/assignments`.
- Supported prefixes:
  - `sis_account_id`, `sis_course_id`, `sis_group_id`, `sis_group_category_id`, `sis_section_id`, `sis_term_id`
  - `sis_user_id`, `sis_login_id`
  - `sis_integration_id` (users and courses)
  - LTI: `lti_context_id`, `lti_1_1_id`, `lti_1_3_id`
- Special values:
  - users: `self`
  - accounts: `self`, `default`, `site_admin`
  - terms: `default`, `current`
- **Encode the value as UTF-8 and percent-escape it**, for example `CS/101.11é` becomes `CS%2F101%2E11%C3%A9`. Watch out for slashes.
- SIS IDs are unique only within a root account.
- The Drexel SIS ID formats are unknown. **[uncertain]** Inspect `sis_course_id` and `sis_user_id` on your own course and roster with `include[]` before relying on them.

### 5.2 `include[]` parameters

- Many endpoints take `include[]=x&include[]=y` to embed related data, which saves round trips.
- Each endpoint documents its own allowed values (examples in §4).
- Unknown values are generally ignored. **[inferred]**
- **With a scoped OAuth token, `include[]` is ignored** unless the developer key has "Allow Include Parameters" enabled (developer keys doc). A PAT is unscoped by default, so this doesn't apply.

### 5.3 Masquerading (`as_user_id`)

Source: <https://developerdocs.instructure.com/services/canvas/basics/file.masquerading.md>

- Add `as_user_id=<id>` or `as_user_id=sis_user_id:<x>` to any request to act as another user.
- It requires the **"Become other users"** account permission, which instructors normally lack. **Not applicable to instructor tools.**
- Both the real user and the target user are logged.
- For "what does a student see", use Student View instead, via the test student: `GET /api/v1/courses/:course_id/student_view_student`. **[inferred]**

### 5.4 Asynchronous jobs and Progress objects

Source: <https://developerdocs.instructure.com/services/canvas/resources/progress.md>

- These endpoints return a Progress object instead of a finished result:
  - bulk `update_grades`
  - assignment `bulk_update`
  - bulk custom-column data
  - URL file uploads
  - content migrations and New Quizzes reports (they use the same pattern)
- Poll `GET /api/v1/progress/:id`. The response's `url` field holds the same link.
- Fields: `workflow_state` (`queued`, `running`, `completed` or `failed`), `completion` (0–100), `message`, `results`, `tag`.
- Cancel with `POST /api/v1/progress/:id/cancel`.
- Poll with backoff, for example every 1s, 2s, 4s and so on, capped at about 30s. Treat `failed` as an error and surface `message`.

### 5.5 GraphQL

Sources:
- <https://developerdocs.instructure.com/services/canvas/basics/file.graphql.md>
- <https://developerdocs.instructure.com/services/canvas/resources/graph_ql.md>

- Send `POST /api/graphql` with `query`, `variables` and optionally `operationName`. Use the same Bearer token.
- Permissions mirror the REST API.
- **GraphiQL explorer:** `https://<host>/graphiql`, which also works on beta and test hosts. Use it to discover the schema, including queries and mutations.
- IDs: `id` is a Relay global ID (base64). `_id` is the REST numeric ID.
  - `course(id:)` accepts either kind.
  - `legacyNode(type: Course, _id: "1")` looks up by REST ID.
- Pagination follows the Relay connection spec (`first`, `after`, `pageInfo{endCursor hasNextPage}`). Some connections support `totalCount`.
- The REST API remains supported. GraphQL does **not** cover everything REST does; fields are added as needed.
- Good for fetching nested data in one call, for example a course with its assignments and their submissions.
- **Scope gotcha:** granting the GraphQL scope to a scoped token allows *any* query or mutation the user is permitted to make.

### 5.6 Beta and test environments, for safe experimentation

Sources: Instructure Community KB "What is the Canvas test environment?" (DOC-14785) and "What is the Canvas beta environment?" (DOC-14786) at <https://community.canvaslms.com/docs/DOC-14786-what-is-the-canvas-beta-environment>. That is the legacy community URL; the KB has moved to community.instructure.com, and I did not fetch the new URL. Secondary: <https://services.stthomas.edu/TDClient/1898/ClientPortal/KB/Article/142659/Canvas-How-to-use-Beta-and-Test-Environments>.

- **Test environment:** `<school>.test.instructure.com`.
  - It is a copy of production, refreshed with production data on about the **third Saturday of each month**, matching the release.
  - Changes made there are overwritten at each refresh.
  - **Not all tools are available, notably New Quizzes.**
  - It may not be provisioned at every institution.
- **Beta environment:** `<school>.beta.instructure.com`.
  - It previews upcoming features and is refreshed from production **weekly, on Saturdays**.
  - Some LTI tools may hit production data.
- **Tokens are environment-specific** **[inferred]**, because each environment has its own database copied at refresh. A PAT created in production is copied into beta and test at the next refresh. Generate a separate token in beta or test if you need one there immediately.
- **[uncertain]** I did not confirm whether Drexel has beta and test enabled. Try `https://drexel.beta.instructure.com` and `https://drexel.test.instructure.com` in a browser, or ask Drexel IT.
- **Recommendation:** develop every write-path tool against beta or test first, and add a `--dry-run` default.

---

## 6. Client libraries

| Library | Language | Status (checked 2026-10-25) | Notes |
|---|---|---|---|
| **canvasapi** (UCF Open), <https://github.com/ucfopen/canvasapi>, docs <https://canvasapi.readthedocs.io> | Python | v3.6.0 (2026-04-16), MIT, about 680 GitHub stars, actively maintained | Most mature option. Object wrappers include `Canvas(base_url, token)` and `course.get_assignments()`. A lazy `PaginatedList` follows Link headers automatically. Kwargs map to params, for example `include=["term"]`. Supports uploads (3-step), `submissions_bulk_update`, gradebook history, New Quizzes (`course.get_new_quizzes()`, `create_new_quiz`) and `canvas.graphql(query, variables)`. **Gotchas:** `base_url` must *not* include `/api/v1`, which raises a warning. It does **not** auto-retry on 429; it raises `RateLimitExceeded`, so add your own backoff. |
| instructure-dap-client / DAP CLI | Python | v2.3.1 (2026-09-28), official | Only for DAP bulk data, which needs admin credentials. |
| pandarus (Instructure), <https://github.com/instructure/pandarus> | Ruby | Low activity, about 34 stars | Generated from the API docs. |
| canvas-api (whitmer) | Ruby | Stale (last push 2017) | Avoid. |
| Plain HTTP (`httpx`/`requests`) | any | n/a | Easy given Link-header pagination. Needed anyway for endpoints a wrapper lacks. |

Recommendation for this repo: use **canvasapi** for most work, and drop to raw `requester` or `httpx` calls for gaps. Add a thin wrapper that handles backoff on 429 and 403 rate limits, Progress polling, and dry-run logging.

---

## 7. Candidate tools

All write tools should default to **dry-run**, print a diff of intended changes, and be tested on beta or test first.

| Tool | What it does | Endpoints | Writes? |
|---|---|---|---|
| **Gradebook export/backup** | Snapshot every grade, comment, custom column and final score to CSV/JSON, on a schedule | `GET /courses/:id/assignments` (+`include[]=all_dates`), `GET /courses/:id/students/submissions?student_ids[]=all&grouped=true&include[]=submission_comments,rubric_assessment`, `GET /courses/:id/enrollments?type[]=StudentEnrollment` (`grades`), `GET custom_gradebook_columns` + `/data` | No |
| **Bulk grade upload from CSV** | Map CSV rows (SIS ID or email) to students and post grades, comments and excuses | `GET /courses/:id/users?enrollment_type[]=student&include[]=email`, `POST /courses/:id/assignments/:aid/submissions/update_grades` → poll `GET /progress/:id`; or per-student `PUT .../submissions/:user_id` | **Yes** |
| **Rubric grading from spreadsheet** | Post per-criterion scores and comments | `GET /courses/:id/assignments/:aid` (rubric criteria IDs), `PUT .../submissions/:user_id` with `rubric_assessment[...]`, or `update_grades` with `grade_data[sid][rubric_assessment]` | **Yes** |
| **Assignment creation from YAML template** | Declarative assignments, groups, weights and modules kept in git | `POST/PUT assignment_groups`, `POST/PUT /courses/:id/assignments`, `POST .../overrides`, `POST /courses/:id/modules` + `/items` | **Yes** |
| **Due-date shifter** (quarter→semester for Aug 2027, or term to term) | Shift every date by an offset or a weekday mapping | Either a course copy with `date_shift_options` (`POST content_migrations`), or for an existing course: `GET assignments?include[]=all_dates` → `PUT /courses/:id/assignments/bulk_update` (+ quizzes, modules `unlock_at`, discussions, pages) | **Yes** |
| **Extensions and accommodations manager** | Per-student due-date overrides and extra quiz time from a list | `POST/PUT .../assignments/:aid/overrides`, Classic `POST /courses/:id/quiz_extensions`, New Quizzes accommodations | **Yes** |
| **File sync** | Mirror a local folder to course Files, one way and idempotent (match by name and size or hash) | `GET /courses/:id/folders/by_path/...`, `POST /courses/:id/folders`, `GET /folders/:id/files`, 3-step upload (`POST /folders/:id/files` → upload_url → confirm), `on_duplicate=overwrite` | **Yes** |
| **Course content backup/export** | Dump pages, assignments, modules, discussions and announcements to Markdown/JSON | `GET pages` + `/pages/:url`, `GET modules?include[]=items`, `GET discussion_topics/:id/view`, `GET files` | No |
| **Quiz import** | Build quizzes from YAML/Markdown question files | Classic: `POST /courses/:id/quizzes` + `/questions`. New: `POST /api/quiz/v1/courses/:id/quizzes` + `/items` (QuestionItems only). Or a QTI zip via `POST content_migrations` (`migration_type` QTI) + upload | **Yes** |
| **Announcement scheduler** | Post announcements from Markdown with `delayed_post_at` | `POST /courses/:id/discussion_topics` with `is_announcement=true` | **Yes** |
| **Missing/late work report** | List who hasn't submitted what, for nudges | `GET students/submissions?workflow_state=unsubmitted` or `assignments?bucket=overdue`, plus `late_policy_status`/`missing` fields | No (or **yes** if it sends messages via Conversations) |
| **Grade audit / change report** | Who changed which grade and when | `GET /courses/:id/gradebook_history/feed`, `GET /audit/grade_change/courses/:id` (permission **[uncertain]**) | No |
| **Roster and section sync** | Export roster with sections and SIS IDs; build groups | `GET /courses/:id/users?include[]=enrollments,email`, `GET /courses/:id/sections?include[]=students` | No |
| **Custom-column notes sync** | Push notes, attendance or lab-group labels into the gradebook | `POST custom_gradebook_columns`, `PUT /courses/:id/custom_gradebook_column_data` → Progress | **Yes** |

---

## 8. Quick gotcha checklist

- Follow `Link` `rel="next"` until it is absent. Treat the URLs as opaque. The default page size is 10.
- Send one request at a time. Back off on 429, and on a 403 whose body says "Rate Limit Exceeded".
- Poll the Progress object for every bulk or asynchronous endpoint. An HTTP 200 only means the job was queued.
- File uploads take three steps: copy `upload_params` unchanged, put `file` last, send no token to the upload host, and confirm the `Location`.
- New Quizzes lives under `/api/quiz/v1`, is keyed by the assignment ID, can't create banks or stimuli through the API, and isn't available in test environments.
- `assignments` returns dates personalized to the caller unless you pass `override_assignment_dates=false`. Use `include[]=all_dates` to see every override.
- Letter-grade `posted_grade` maps to the **top** of the letter's range. Use points or percentages for precision.
- Percent-encode SIS IDs.
- `base_url` for canvasapi has no `/api/v1`.
- Keep tokens in environment variables or config outside the repo. Never put them in URLs or commits.
