"""An in-memory course 42 with pages, files, modules and assignments."""

import itertools
from datetime import datetime, timezone
import re
import urllib.parse
from email.parser import BytesParser
from email.policy import default as email_policy

from fake_canvas import Error, Raw


def sanitize(html):
    """What Canvas does to HTML on save, as far as the tests care."""
    html = re.sub(r"<!--.*?-->", "", html, flags=re.S)
    return re.sub(r"font-weight:\s*bold;?\s*", "", html)


def _bool(v):
    return v in ("true", "1", True)


class FakeContentCourse:
    """Enough of Canvas's content API for content push/publish.

    Like Canvas: pages are found by url slug; the front page must be
    published; file uploads go to a separate storage path (/upload/) and are
    confirmed with a GET; overwriting a file gives it a new id; downloads
    redirect from the Canvas host to storage (/download/).
    """

    def __init__(self):
        self.base_url = None            # set once the server is running
        self.ids = itertools.count(100)
        self.course = {"id": 42, "course_code": "SBX", "syllabus_body": None, "default_view": "modules",
                       "apply_assignment_group_weights": False}
        self.pages, self.groups, self.assignments, self.modules = {}, {}, {}, {}
        self.settings = {"hide_final_grades": False, "default_due_time": "23:59:59"}
        self.folders = {"": next(self.ids)}  # path -> id
        self.files, self.blobs, self.pending = {}, {}, {}
        self.writes = []

    def __call__(self, method, path, query, form):
        if path.startswith(("/upload/", "/download/")):
            return self.storage(method, path, form)
        if path == "/api/graphql":
            return self.graphql(form["_json"])
        f = {k: v if k.endswith("[]") else v[0] for k, v in form.items()}
        if method != "GET":
            self.writes.append((method, path))
        if mm := re.fullmatch(r"/courses/42/files/(\d+)/download", path):
            return Raw(302, [("Location", f"{self.storage_url}/download/{mm[1]}")])
        if mm := re.fullmatch(r"folders/(\d+)/files", path):
            return [self._file(x) for x in self.files.values() if x["folder_id"] == int(mm[1])]
        if mm := re.fullmatch(r"files/(\d+)", path):
            x = self.files[int(mm[1])]
            if method == "DELETE":
                return self.files.pop(x["id"])
            if method == "PUT":
                for k in ("locked", "hidden"):
                    if k in f:
                        x[k] = _bool(f[k])
            return self._file(x)
        if not path.startswith("courses/42"):
            raise KeyError(path)
        rest = path[len("courses/42"):].strip("/")
        m = lambda pattern: re.fullmatch(pattern, rest)

        if rest == "":
            if method == "PUT":
                for k in ("syllabus_body", "default_view"):
                    if f"course[{k}]" in f:
                        self.course[k] = sanitize(f[f"course[{k}]"])
                if "course[apply_assignment_group_weights]" in f:
                    self.course["apply_assignment_group_weights"] = _bool(f["course[apply_assignment_group_weights]"])
            return self.course
        if rest == "settings":
            if method == "PUT":
                for k, v in f.items():
                    self.settings[k] = {"true": True, "false": False}.get(v, v)
            return self.settings
        if rest == "pages":
            if method == "POST":
                url = re.sub(r"[^a-z0-9]+", "-", f["wiki_page[title]"].lower()).strip("-")
                self.pages[url] = {"url": url, "title": f["wiki_page[title]"], "body": sanitize(f["wiki_page[body]"]),
                                   "published": _bool(f.get("wiki_page[published]", "true")),
                                   "front_page": False}
                return self.pages[url]
            return [{k: v for k, v in p.items() if k != "body"} for p in self.pages.values()]
        if mm := m(r"pages/([\w-]+)"):
            p = self.pages[mm[1]]
            if method == "DELETE":
                if p["front_page"]:
                    raise Error(400, "The front page cannot be deleted")
                return self.pages.pop(mm[1])
            if method == "PUT":
                if "wiki_page[body]" in f:
                    p["body"] = sanitize(f["wiki_page[body]"])
                if "wiki_page[published]" in f:
                    if p["front_page"] and not _bool(f["wiki_page[published]"]):
                        raise Error(400, "The front page cannot be unpublished")
                    p["published"] = _bool(f["wiki_page[published]"])
                if f.get("wiki_page[front_page]") == "false":
                    p["front_page"] = False
                if _bool(f.get("wiki_page[front_page]")):
                    if not p["published"]:
                        raise Error(400, "The front page cannot be unpublished")
                    for other in self.pages.values():
                        other["front_page"] = False
                    p["front_page"] = True
            return p
        if rest == "assignment_groups":
            if method == "POST":
                g = {"id": next(self.ids), "name": f["name"], "group_weight": float(f.get("group_weight") or 0),
                     "rules": {}}
                self._set_rules(g, form)
                self.groups[g["id"]] = g
                return g
            return list(self.groups.values())
        if mm := m(r"assignment_groups/(\d+)"):
            g = self.groups[int(mm[1])]
            if method == "DELETE":
                for a in [a for a in self.assignments.values() if a.get("assignment_group_id") == g["id"]]:
                    del self.assignments[a["id"]]      # Canvas deletes a group's assignments with it
                return self.groups.pop(g["id"])
            if "group_weight" in f:
                g["group_weight"] = float(f["group_weight"])
            drops = sum(int(v[0]) for k, v in form.items() if k in ("rules[drop_lowest]", "rules[drop_highest]"))
            if drops > sum(a.get("assignment_group_id") == g["id"] for a in self.assignments.values()):
                raise Error(400, "Drop rules cannot be higher than the number of assignments")
            self._set_rules(g, form)
            return g
        if rest == "assignments":
            if method == "POST":
                a = {"id": next(self.ids), "published": True, "post_manually": False}
                self._set_assignment(a, f)
                self.assignments[a["id"]] = a
                return a
            return list(self.assignments.values())
        if mm := m(r"assignments/(\d+)"):
            a = self.assignments[int(mm[1])]
            if method == "DELETE":
                return self.assignments.pop(a["id"])
            if method == "PUT":
                self._set_assignment(a, f)
            return a
        if rest == "modules":
            if method == "POST":
                mod = {"id": next(self.ids), "name": f["module[name]"], "published": False, "unlock_at": None,
                       "items": []}
                self.modules[mod["id"]] = mod
                self._set_unlock(mod, f)
                return self._module(mod)
            return [self._module(x) for x in self.modules.values()]
        if mm := m(r"modules/(\d+)"):
            mod = self.modules[int(mm[1])]
            if method == "DELETE":
                return self._module(self.modules.pop(mod["id"]))
            if "module[published]" in f:
                mod["published"] = _bool(f["module[published]"])
            self._set_unlock(mod, f)
            return self._module(mod)
        if mm := m(r"modules/(\d+)/items"):
            mod = self.modules[int(mm[1])]
            if method == "POST":
                it = {"id": next(self.ids), "type": f["module_item[type]"], "title": f["module_item[title]"],
                      "published": False}
                for k in ("content_id", "page_url", "external_url"):
                    if f"module_item[{k}]" in f:
                        it[k] = int(f[f"module_item[{k}]"]) if k == "content_id" else f[f"module_item[{k}]"]
                pos = int(f.get("module_item[position]", len(mod["items"]) + 1))
                mod["items"].insert(pos - 1, it)
                return self._items(mod)[mod["items"].index(it)]
            return self._items(mod)
        if mm := m(r"modules/(\d+)/items/(\d+)"):
            mod = self.modules[int(mm[1])]
            it = next(i for i in mod["items"] if i["id"] == int(mm[2]))
            if method == "DELETE":
                mod["items"].remove(it)
                return it
            if "module_item[position]" in f:
                mod["items"].remove(it)
                mod["items"].insert(int(f["module_item[position]"]) - 1, it)
            for k in ("published", "external_url"):
                if f"module_item[{k}]" in f:
                    it[k] = _bool(f[f"module_item[{k}]"]) if k == "published" else f[f"module_item[{k}]"]
            return self._items(mod)[mod["items"].index(it)]
        if rest.startswith("folders/by_path"):
            want = urllib.parse.unquote(rest.removeprefix("folders/by_path")).strip("/")
            if want not in self.folders:
                raise KeyError(rest)
            parts = want.split("/") if want else []
            return [{"id": self.folders["/".join(parts[:i])]} for i in range(len(parts) + 1)]
        if rest == "files":
            token = str(next(self.ids))
            self.pending[token] = f
            return {"upload_url": f"{self.storage_url}/upload/{token}", "upload_params": {"token": token}}
        raise KeyError(path)

    @property
    def storage_url(self):
        """The same server under another host name, as file storage is on another host."""
        return self.base_url.replace("127.0.0.1", "localhost")

    def storage(self, method, path, form):
        if mm := re.fullmatch(r"/download/(\d+)", path):
            return Raw(200, [("Content-Type", "application/octet-stream")], self.blobs[int(mm[1])])
        msg = BytesParser(policy=email_policy).parsebytes(
            b"Content-Type: " + form["_ctype"].encode() + b"\r\n\r\n" + form["_raw"])
        fields, data = {}, None
        for part in msg.iter_parts():
            if part.get_filename():
                data = part.get_payload(decode=True)
            else:
                fields[part.get_param("name", header="content-disposition")] = part.get_content().strip()
        pre = self.pending.pop(fields["token"])
        folder = (pre.get("parent_folder_path") or "").strip("/")
        if folder not in self.folders:
            self.folders[folder] = next(self.ids)
        fid = self.folders[folder]
        for old in [x for x in self.files.values() if x["folder_id"] == fid and x["display_name"] == pre["name"]]:
            del self.files[old["id"]]      # on_duplicate=overwrite: a new file replaces it
        x = {"id": next(self.ids), "display_name": pre["name"], "folder_id": fid, "size": len(data),
             "content-type": pre["content_type"], "locked": False, "hidden": False}
        self.files[x["id"]], self.blobs[x["id"]] = x, data
        return Raw(201, [("Location", f"{self.base_url}/api/v1/files/{x['id']}")])

    def _set_rules(self, g, form):
        """Like Canvas: any rules[...] in a request replace the group's whole rule set."""
        if not any(k.startswith("rules[") for k in form):
            return
        g["rules"] = {k[6:-1]: int(v[0]) for k, v in form.items() if k.startswith("rules[") and not k.endswith("[]")}
        if "rules[never_drop][]" in form:
            g["rules"]["never_drop"] = [int(x) for x in form["rules[never_drop][]"]]

    def graphql(self, body):
        """Only setAssignmentPostPolicy, which takes a legacy or relay assignment ID."""
        self.writes.append(("POST", "/api/graphql"))
        assert "setAssignmentPostPolicy" in body["query"], body["query"]
        v = body["variables"]
        a = self.assignments.get(int(v["assignmentId"]))
        if a is None:
            return {"data": {"setAssignmentPostPolicy": None},
                    "errors": [{"message": "not found"}]}
        a["post_manually"] = bool(v["postManually"])
        return {"data": {"setAssignmentPostPolicy": {"postPolicy": {"postManually": a["post_manually"]},
                                                     "errors": None}}}

    def _set_assignment(self, a, f):
        for k, conv in (("name", str), ("points_possible", float), ("due_at", str),
                        ("assignment_group_id", int), ("description", str)):
            if f"assignment[{k}]" in f:
                a[k] = conv(f[f"assignment[{k}]"])
        if f.get("assignment[due_at]") == "":     # an empty due_at clears it
            a["due_at"] = None
        elif "assignment[due_at]" in f:   # Canvas hands times back in UTC
            from datetime import datetime, timezone
            a["due_at"] = datetime.fromisoformat(a["due_at"]).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        if "assignment[submission_types][]" in f:
            a["submission_types"] = f["assignment[submission_types][]"]
        if "assignment[published]" in f:
            a["published"] = _bool(f["assignment[published]"])

    def _file(self, x):
        return dict(x, url=f"{self.base_url}/courses/42/files/{x['id']}/download?verifier=abc")

    def _set_unlock(self, mod, f):
        if f.get("module[unlock_at]") == "":      # an empty unlock_at clears it
            mod["unlock_at"] = None
        elif "module[unlock_at]" in f:            # Canvas hands times back in UTC
            mod["unlock_at"] = datetime.fromisoformat(f["module[unlock_at]"]).astimezone(
                timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def _module(self, mod):
        return {k: v for k, v in mod.items() if k != "items"}

    def _items(self, mod):
        out = []
        for pos, it in enumerate(mod["items"], 1):
            it = dict(it, position=pos)
            if it["type"] == "Page":
                it["published"] = next(p["published"] for p in self.pages.values() if p["url"] == it["page_url"])
            elif it["type"] == "File":
                it["published"] = not self.files[it["content_id"]]["locked"] if it["content_id"] in self.files else False
            elif it["type"] == "Assignment":
                it["published"] = self.assignments[it["content_id"]]["published"]
            out.append(it)
        return out
