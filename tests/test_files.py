import re
import urllib.parse
from email.parser import BytesParser
from email.policy import default as email_policy

import pytest

from canvas_tools import cli

from fake_canvas import GOOD_TOKEN, FakeCanvas, Raw

FOLDER = "Instructor only - Lecture B kit"


class Files:
    """Course 20240's Files: folders that can be locked, uploads through storage on another host."""

    def __init__(self):
        self.ids = iter(range(100, 10000))
        self.folders = {"": {"id": next(self.ids), "locked": False}}
        self.files, self.blobs, self.pending, self.writes = {}, {}, {}, []
        self.lock_ignored_on_create = False
        self.uploads_into_unlocked = 0

    def _folder_by_id(self, fid):
        return next((p, f) for p, f in self.folders.items() if f["id"] == fid)

    def __call__(self, method, path, query, form):
        if path.startswith("/upload/"):
            return self.storage(form)
        if mm := re.fullmatch(r"/download/(\d+)", path):
            return Raw(200, [("Content-Type", "application/octet-stream")], self.blobs[int(mm[1])])
        f = {k: v[0] for k, v in form.items()}
        if method != "GET":
            self.writes.append((method, path))
        if mm := re.fullmatch(r"courses/20240/folders/by_path/(.*)", path):
            want = urllib.parse.unquote(mm[1]).strip("/")
            if want not in self.folders:
                raise KeyError(path)
            parts = want.split("/")
            return [self.folders["/".join(parts[:i])] for i in range(len(parts) + 1)]
        if path == "courses/20240/folders/root":
            return self.folders[""]
        if path == "courses/20240/folders" and method == "POST":
            if "parent_folder_id" in f:
                parent = self._folder_by_id(int(f["parent_folder_id"]))[0]
            else:                           # as Canvas does: no parent given means "unfiled"
                parent = f.get("parent_folder_path") or "unfiled"
            full = "/".join(filter(None, [parent, f["name"]]))
            self.folders[full] = {"id": next(self.ids), "full_name": full,
                                  "locked": f.get("locked") == "true" and not self.lock_ignored_on_create}
            return self.folders[full]
        if mm := re.fullmatch(r"folders/(\d+)", path):
            _, folder = self._folder_by_id(int(mm[1]))
            if method == "PUT":
                if "locked" in f:
                    folder["locked"] = f["locked"] == "true"
                if "parent_folder_id" in f:
                    old = self._folder_by_id(int(mm[1]))[0]
                    new = "/".join(filter(None, [self._folder_by_id(int(f["parent_folder_id"]))[0],
                                                 old.rsplit("/", 1)[-1]]))
                    self.folders[new] = self.folders.pop(old)
            return folder
        if mm := re.fullmatch(r"folders/(\d+)/files", path):
            return [x for x in self.files.values() if x["folder_id"] == int(mm[1])]
        if mm := re.fullmatch(r"files/(\d+)", path):
            return self.files[int(mm[1])]
        if path == "courses/20240/files" and method == "POST":
            token = str(next(self.ids))
            self.pending[token] = f
            storage = self.base_url.replace("127.0.0.1", "localhost")
            return {"upload_url": f"{storage}/upload/{token}", "upload_params": {"token": token}}
        raise KeyError(path)

    def storage(self, form):
        msg = BytesParser(policy=email_policy).parsebytes(
            b"Content-Type: " + form["_ctype"].encode() + b"\r\n\r\n" + form["_raw"])
        fields, data = {}, None
        for part in msg.iter_parts():
            if part.get_filename():
                data = part.get_payload(decode=True)
            else:
                fields[part.get_param("name", header="content-disposition")] = part.get_content().strip()
        pre = self.pending.pop(fields["token"])
        fid = int(pre["parent_folder_id"])
        if not self._folder_by_id(fid)[1]["locked"]:
            self.uploads_into_unlocked += 1
        for old in [x for x in self.files.values() if x["folder_id"] == fid and x["display_name"] == pre["name"]]:
            if pre.get("on_duplicate") == "overwrite":
                del self.files[old["id"]]
            else:
                pre["name"] = pre["name"] + "-1"
        x = {"id": next(self.ids), "display_name": pre["name"], "folder_id": fid, "size": len(data)}
        x["url"] = f"{self.base_url.replace('127.0.0.1', 'localhost')}/download/{x['id']}"
        self.files[x["id"]], self.blobs[x["id"]] = x, data
        return Raw(201, [("Location", f"{self.base_url}/api/v1/files/{x['id']}")])


@pytest.fixture
def run(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("CANVAS_API_TOKEN", GOOD_TOKEN)
    servers = []
    kit = tmp_path / "kit.zip"
    kit.write_bytes(b"PK kit v1")

    def run(app, *argv):
        fake = FakeCanvas(app=app)
        app.base_url = fake.base_url
        servers.append(fake)
        code = cli.main(["--base-url", fake.base_url, "files", "put", str(kit), "--course", "20240",
                         "--folder", FOLDER, *argv])
        return code, capsys.readouterr().out

    run.kit = kit
    yield run
    for s in servers:
        s.close()


def test_dry_run_then_create_locked_folder_and_upload(run):
    app = Files()
    code, out = run(app)
    assert code == 0 and app.writes == []
    assert f"create   folder  {FOLDER} (locked: students can't see it)" in out
    assert "upload   file    kit.zip (9 bytes)" in out
    code, out = run(app, "--apply")
    assert code == 0, out
    assert app.folders[FOLDER]["locked"] and app.uploads_into_unlocked == 0
    assert f"Verified: {FOLDER} is locked and holds kit.zip (9 bytes)." in out


def test_rerun_leaves_an_identical_file_and_replaces_a_changed_one(run):
    app = Files()
    run(app, "--apply")
    app.writes.clear()
    code, out = run(app, "--apply")
    assert code == 0 and "same     file    kit.zip (9 bytes, identical)" in out and app.writes == []
    run.kit.write_bytes(b"PK kit v2, rebuilt")
    code, out = run(app, "--apply")
    assert code == 0, out
    assert "replace  file    kit.zip (9 -> 18 bytes)" in out
    (only,) = app.files.values()
    assert only["display_name"] == "kit.zip" and only["size"] == 18


def test_a_folder_students_can_see_is_refused_unless_locked_first(run):
    app = Files()
    app.folders[FOLDER] = {"id": 5, "locked": False}
    code, out = run(app, "--apply")
    assert code == 1 and app.writes == [] and "is visible to students; --lock-folder" in out
    code, out = run(app, "--lock-folder", "--apply")
    assert code == 0, out
    assert app.folders[FOLDER]["locked"] and app.uploads_into_unlocked == 0


def test_lock_is_set_even_if_canvas_ignores_it_on_create(run):
    app = Files()
    app.lock_ignored_on_create = True
    code, out = run(app, "--apply")
    assert code == 0, out
    assert app.folders[FOLDER]["locked"] and app.uploads_into_unlocked == 0


def test_rerun_after_apply_finds_the_folder(run):
    app = Files()
    run(app, "--apply")
    assert FOLDER in app.folders                                       # at the top, not under unfiled
    app.writes.clear()
    code, out = run(app)
    assert f"same     folder  {FOLDER} (locked)" in out and "same     file    kit.zip" in out


def test_nested_folder_is_created_under_its_parent(run, capsys):
    app = Files()
    app.folders["Staff"] = {"id": 7, "locked": False}
    fake_argv = ["--folder", "Staff/Kit"]
    code, out = run(app, *fake_argv, "--apply")
    assert code == 0, out
    assert app.folders["Staff/Kit"]["locked"] and not app.folders["Staff"]["locked"]


def test_a_folder_misfiled_under_unfiled_is_moved_back(run):
    app = Files()
    app.folders["unfiled"] = {"id": 8, "locked": False}
    app.folders[f"unfiled/{FOLDER}"] = {"id": 9, "locked": True}
    code, out = run(app)
    assert f"move     folder  unfiled/{FOLDER} -> {FOLDER}" in out and app.writes == []
    code, out = run(app, "--apply")
    assert code == 0, out
    assert app.folders[FOLDER]["id"] == 9 and f"unfiled/{FOLDER}" not in app.folders
