"""files put: upload one local file into a staff-only (locked) course folder.

The folder is created locked, in the same request, under an explicit parent
(given none, Canvas files a new folder under "unfiled"), so the file is never
visible to students. An existing folder that is not locked is refused unless
lock_folder=True, which locks it before the upload. A file of the same name
is replaced, not copied; one already identical (size and SHA-256) is left
alone. Afterwards the folder's lock and the file's size are read back.
"""

import hashlib
import mimetypes
import os
import urllib.parse

from .client import CanvasError


class FilesError(Exception):
    pass


def _folder(canvas, course, path):
    """The folder at path, or None."""
    try:
        chain = canvas.get(f"courses/{course}/folders/by_path/{urllib.parse.quote(path)}")
    except CanvasError as e:
        if e.status == 404:
            return None
        raise
    return chain[-1] if chain else None


def _parent(canvas, course, path):
    """The folder that holds path, creating missing ones level by level (not locked)."""
    parent = canvas.get(f"courses/{course}/folders/root")
    parts = path.split("/")[:-1]
    for i, part in enumerate(parts):
        found = _folder(canvas, course, "/".join(parts[:i + 1]))
        parent = found or canvas.post(f"courses/{course}/folders", {"name": part, "parent_folder_id": parent["id"]})
    return parent


def _existing(canvas, folder, name):
    return next((f for f in canvas.get_all(f"folders/{folder['id']}/files") if f.get("display_name") == name), None)


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def plan(canvas, course, local, folder_path, lock_folder=False):
    """[(verb, what, detail)]; verbs: create, lock, upload, replace, same, refuse."""
    if not os.path.isfile(local):
        raise FilesError(f"no such file {local}")
    folder_path = folder_path.strip("/")
    if not folder_path:
        raise FilesError("--folder must name a folder; the top folder is not staff-only")
    name, size = os.path.basename(local), os.path.getsize(local)
    steps, folder = [], _folder(canvas, course, folder_path)
    misfiled = None if folder or folder_path.startswith("unfiled/") else _folder(canvas, course, f"unfiled/{folder_path}")
    if misfiled is not None:            # made by an earlier canvas-tools that gave no parent
        folder = misfiled
        steps.append(("move", "folder", f"unfiled/{folder_path} -> {folder_path}"))
    if folder is None:
        steps.append(("create", "folder", f"{folder_path} (locked: students can't see it)"))
    elif not folder.get("locked"):
        if not lock_folder:
            return [("refuse", "folder", f"{folder_path} is visible to students; "
                                        "--lock-folder locks it first (everything in it is hidden too)")], None
        steps.append(("lock", "folder", f"{folder_path} (students lose access to everything in it)"))
    else:
        steps.append(("same", "folder", f"{folder_path} (locked)"))
    have = _existing(canvas, folder, name) if folder else None
    if have is None:
        steps.append(("upload", "file", f"{name} ({size:,} bytes)"))
    else:
        with open(local, "rb") as f:
            same = have.get("size") == size and _sha(canvas.download(have["url"])) == _sha(f.read())
        if same:
            steps.append(("same", "file", f"{name} ({size:,} bytes, identical)"))
        else:
            steps.append(("replace", "file", f"{name} ({have.get('size', 0):,} -> {size:,} bytes)"))
    return steps, folder


def show(steps, say=print):
    for verb, what, detail in steps:
        say(f"  {verb:<8} {what:<7} {detail}")


def apply(canvas, course, local, folder_path, steps, folder, say=print):
    """Do the steps and read back; returns a list of problems (empty: all good)."""
    folder_path = folder_path.strip("/")
    verbs = {s[0] for s in steps}
    if "refuse" in verbs:
        return ["refused"]
    if "move" in verbs:
        canvas.put(f"folders/{folder['id']}", {"parent_folder_id": _parent(canvas, course, folder_path)["id"]})
    if "create" in verbs:
        folder = canvas.post(f"courses/{course}/folders",
                             {"name": folder_path.rpartition("/")[2],
                              "parent_folder_id": _parent(canvas, course, folder_path)["id"], "locked": True})
        if not folder.get("locked"):        # never upload into a folder students can see
            folder = canvas.put(f"folders/{folder['id']}", {"locked": True})
    elif "lock" in verbs:
        folder = canvas.put(f"folders/{folder['id']}", {"locked": True})
    if not canvas.get(f"folders/{folder['id']}").get("locked"):
        return [f"folder {folder_path} is not locked; nothing was uploaded"]
    name = os.path.basename(local)
    if verbs & {"upload", "replace"}:
        canvas.upload_file(f"courses/{course}/files", local, name,
                           mimetypes.guess_type(name)[0] or "application/octet-stream",
                           {"parent_folder_id": folder["id"], "on_duplicate": "overwrite"})
    problems = []
    if not canvas.get(f"folders/{folder['id']}").get("locked"):
        problems.append(f"folder {folder_path} is not locked")
    copies = [f for f in canvas.get_all(f"folders/{folder['id']}/files") if f.get("display_name") == name]
    size = os.path.getsize(local)
    if len(copies) != 1:
        problems.append(f"{len(copies)} files named {name} in the folder")
    elif copies[0].get("size") != size:
        problems.append(f"{name} is {copies[0].get('size')} bytes in Canvas, {size} here")
    for p in problems:
        say(f"  MISMATCH {p}")
    if not problems:
        say(f"Verified: {folder_path} is locked and holds {name} ({size:,} bytes).")
    return problems
