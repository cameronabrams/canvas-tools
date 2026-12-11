"""Return files (graded answer sheets) to students as submission-comment attachments.

Used by `grades upload --files`/`--file-column`. Each matched student's file
is uploaded to their submission for the assignment and attached in a new
comment, as an instructor does in SpeedGrader. A student whose submission
already has a comment attachment with the same file name is skipped unless
reattach=True, so an interrupted run can simply be run again. The posting
policy is never touched: with manual posting, students see the file when the
grades are posted.
"""

import glob
import mimetypes
import os
from dataclasses import dataclass, field

from .client import AuthError, CanvasError
from .grades import normalize_id

DEFAULT_PATTERN = "graded_{id}_*.pdf"
GIVE_UP_AFTER = 5          # consecutive failures before the run stops


class SheetError(Exception):
    pass


@dataclass
class FilePlan:
    source: str                                    # what the files were looked up by, for the report
    steps: list = field(default_factory=list)      # (kind, uid, name, path or None, comment, detail)
    strays: list = field(default_factory=list)     # files no matched student claims
    warnings: list = field(default_factory=list)

    def sends(self):
        return [s for s in self.steps if s[0] == "attach"]

    def blocking(self):
        return [s for s in self.steps if s[0] in ("several", "missing file")]


def _attached(canvas, course, aid):
    """{user id: set of file names already attached to that student's comments}."""
    out = {}
    for s in canvas.get_all(f"courses/{course}/assignments/{aid}/submissions",
                            {"include[]": ["submission_comments"]}):
        names = out.setdefault(s["user_id"], set())
        for c in s.get("submission_comments") or []:
            for a in c.get("attachments") or []:
                names |= {a.get("display_name"), a.get("filename")} - {None}
    return out


def _by_pattern(files_dir, pattern, raw_id):
    """The files in files_dir matching the pattern for one student's ID."""
    found = set()
    for value in dict.fromkeys([raw_id, normalize_id(raw_id)]):   # "0010001" and "10001"
        found |= set(glob.glob(os.path.join(files_dir, pattern.replace("{id}", glob.escape(value)))))
    return sorted(found)


def build(canvas, course, plan, files_dir=None, pattern=DEFAULT_PATTERN, file_column=None,
          csv_dir=".", reattach=False):
    """Which file goes to whom. `plan` is the grades.Plan for the same CSV and assignment."""
    if bool(files_dir) == bool(file_column):
        raise SheetError("give either --files DIR or --file-column, not both")
    if files_dir:
        if "{id}" not in pattern:
            raise SheetError("--file-pattern needs {id}, where each student's ID goes")
        if not os.path.isdir(files_dir):
            raise SheetError(f"no such directory {files_dir}")
        fp = FilePlan(source=f"{pattern} in {files_dir}")
    else:
        fp = FilePlan(source=f'column "{file_column}"')
    a = plan.assignment
    have = _attached(canvas, course, a["id"])
    claimed = set()
    for uid, row in sorted(plan.rows_by_uid.items(), key=lambda kv: plan.names[kv[0]]):
        name, comment = plan.names[uid], plan.comments.get(uid, "")
        if files_dir:
            paths = _by_pattern(files_dir, pattern, (row.get(plan.id_column) or "").strip())
        else:
            cell = (row.get(file_column) or "").strip()
            paths = [os.path.join(csv_dir, cell)] if cell else []
            if paths and not os.path.isfile(paths[0]):
                fp.steps.append(("missing file", uid, name, paths[0], comment, "no such file"))
                continue
        claimed |= set(paths)
        if not paths:
            fp.steps.append(("no file", uid, name, None, comment, ""))
        elif len(paths) > 1:
            fp.steps.append(("several", uid, name, None, comment, ", ".join(os.path.basename(p) for p in paths)))
        elif os.path.basename(paths[0]) in have.get(uid, set()) and not reattach:
            fp.steps.append(("have", uid, name, paths[0], comment, "already attached"))
        else:
            fp.steps.append(("attach", uid, name, paths[0], comment, ""))
    if files_dir:
        every = glob.glob(os.path.join(files_dir, pattern.replace("{id}", "*")))
        fp.strays = sorted(os.path.basename(p) for p in set(every) - claimed)
    if fp.sends():
        if a.get("post_manually") is False:
            fp.warnings.append("this assignment posts grades automatically: each student sees their file "
                               "as soon as it is attached")
        elif a.get("post_manually") is None:
            fp.warnings.append("Canvas did not say whether this assignment posts grades manually")
    return fp


def take_comments(plan, fp):
    """A student who gets a file gets their CSV comment with it, not as a separate comment."""
    with_file = {s[1] for s in fp.steps if s[0] in ("attach", "have")}
    kept = []
    for act in plan.actions:
        kind, uid, name, old, new, comment = act
        if uid in with_file and comment:
            if kind == "comment":
                continue
            act = (kind, uid, name, old, new, "")
        kept.append(act)
    plan.actions = kept


def show(fp, say=print):
    say(f"Files ({fp.source}):")
    for kind, _, name, path, comment, detail in fp.steps:
        what = os.path.basename(path) if path else ""
        note = f'  + comment "{comment}"' if comment and kind == "attach" else ""
        extra = f"  ({detail})" if detail else ""
        say(f"  {kind:<12} {name:<30} {what}{note}{extra}")
    counts = {}
    for s in fp.steps:
        counts[s[0]] = counts.get(s[0], 0) + 1
    say("Summary: " + (", ".join(f"{n} {k}" for k, n in counts.items()) or "no students"))
    for f in fp.strays:
        say(f"  stray file: {f} matches no student in the CSV")
    for w in fp.warnings:
        say(f"  warning:   {w}")


def _content_type(path):
    return mimetypes.guess_type(path)[0] or "application/octet-stream"


def apply(canvas, course, aid, fp, say=print):
    """Upload and attach each file, then read back. Returns the names that did not end attached."""
    sends = fp.sends()
    if not sends:
        say("No files to attach.")
        return []
    failed, in_a_row = [], 0
    for i, (_, uid, name, path, comment, _) in enumerate(sends, 1):
        base = f"courses/{course}/assignments/{aid}/submissions/{uid}"
        try:
            f = canvas.upload_file(f"{base}/comments/files", path, os.path.basename(path), _content_type(path))
            data = {"comment[file_ids][]": [f["id"]]}
            if comment:
                data["comment[text_comment]"] = comment
            canvas.put(base, data)
            in_a_row = 0
        except AuthError:
            raise
        except (CanvasError, OSError) as e:
            say(f"  FAILED  {name}: {e}")
            failed.append(name)
            in_a_row += 1
            if in_a_row >= GIVE_UP_AFTER:
                say(f"Stopping after {in_a_row} failures in a row; fix the cause and run again "
                    "(files already attached are skipped).")
                break
        if i % 25 == 0 or i == len(sends):
            say(f"  attached {i - len(failed)} of {len(sends)}")
    have = _attached(canvas, course, aid)
    missing = [name for _, uid, name, path, _, _ in sends
               if name not in failed and os.path.basename(path) not in have.get(uid, set())]
    for name in missing:
        say(f"  MISMATCH {name}: the file is not on the submission after sending")
    if not missing and not failed:
        say(f"Verified: all {len(sends)} file(s) are attached.")
    return failed + missing
