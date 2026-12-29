"""Course content from a JSON manifest: pages, files, modules, assignments.

`push` makes each course match the manifest. Whatever it creates is
unpublished, and files are uploaded locked (hidden from students), so push
never makes anything visible. Re-running updates in place and leaves
unchanged items alone. `publish` is the separate step that makes the
manifest's content visible and sets the front page, which Canvas requires to
be published.

Both walk the manifest with apply=False (report only) or apply=True (report
and write). After writing, a second walk with apply=False reads everything
back and must find nothing left to do.

Items are matched by name: pages by title, files by folder and file name
(compared by content, so an unchanged file is not uploaded again), modules by
name, module items by type and title, assignments and assignment groups by
name. Nothing that is not in the manifest is changed or deleted.
"""

import hashlib
import json
import mimetypes
import os
import re
import urllib.parse
from datetime import datetime, time
from zoneinfo import ZoneInfo

from .client import CanvasError
from .course import SETTINGS

TZ = ZoneInfo("America/New_York")
SUBMISSION_TYPES = ("on_paper", "none", "external_tool")   # external_tool: linked by hand
ITEM_KEYS = ("page", "assignment", "url", "header", "file")   # "file" last: pages have a file too
PAGE_FILES = "page files"                    # default folder for images in pages
GROUP_RULES = ("drop_lowest", "drop_highest")
COURSE_SETTINGS = SETTINGS                  # the ones course show reads
LOCKED = {"locked": True, "hidden": False}  # unpublished: students cannot open it
LINK_ONLY = {"locked": False, "hidden": True}
_IMG = re.compile(r"""(<img\b[^>]*?\bsrc\s*=\s*)(["'])([^"']+)\2""", re.IGNORECASE)
ITEM_TYPES = {"page": "Page", "file": "File", "assignment": "Assignment", "url": "ExternalUrl",
              "header": "SubHeader"}


SET_POST_POLICY = """
mutation SetPostPolicy($assignmentId: ID!, $postManually: Boolean!) {
  setAssignmentPostPolicy(input: {assignmentId: $assignmentId, postManually: $postManually}) {
    postPolicy { postManually }
    errors { attribute message }
  }
}"""


class ContentError(Exception):
    pass


# ── manifest ──────────────────────────────────────────────────────────────────

_VAR = re.compile(r"\{\{\s*(\w+)\s*\}\}")


def substitute(text, variables, where):
    def replace(m):
        if m[1] not in variables:
            raise ContentError(f"{where}: {{{{{m[1]}}}}} is not defined for this course")
        return str(variables[m[1]])
    return _VAR.sub(replace, text)


def _subst_all(value, variables, where):
    if isinstance(value, str):
        return substitute(value, variables, where)
    if isinstance(value, list):
        return [_subst_all(v, variables, where) for v in value]
    if isinstance(value, dict):
        return {k: _subst_all(v, variables, where) for k, v in value.items()}
    return value


def _item_kind(item, where):
    kinds = [k for k in ITEM_KEYS if k in item]
    if "page" in kinds or "assignment" in kinds:
        kinds = [k for k in kinds if k != "file"]
    if len(kinds) != 1:
        raise ContentError(f"{where}: an item needs exactly one of page, file, assignment, url, header")
    return kinds[0]


def load_manifest(path, need_files=True):
    """Read and check a manifest; every referenced file must exist before anything is sent.

    need_files=False (for clean, which goes by names) skips that check.
    """
    try:
        with open(path, encoding="utf-8") as f:
            m = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        raise ContentError(f"{path}: {e}") from None
    base = os.path.dirname(os.path.abspath(path))
    m["_dir"] = base

    courses = []
    for c in m.get("courses") or []:
        c = {"id": c} if isinstance(c, (int, str)) else c
        if not str(c.get("id", "")).isdigit():
            raise ContentError(f"{path}: every course needs a numeric id")
        courses.append({"id": int(c["id"]), "vars": c.get("vars") or {}})
    if not courses:
        raise ContentError(f"{path}: no courses listed")
    m["courses"] = courses

    def resolved(rel, where):
        """{course id: the path with that course's {{vars}} filled in}."""
        return {c["id"]: substitute(rel, c["vars"], f"{where}, course {c['id']}") for c in courses}

    def need(rel, where):
        for cid, real in resolved(rel, where).items():
            if need_files and not os.path.isfile(os.path.join(base, real)):
                for_course = f" for course {cid}" if real != rel else ""
                raise ContentError(f"{where}: no such file {real}{for_course} (paths are relative to the manifest)")

    def check_assignment(item, where):
        if item.get("submission", "none") not in SUBMISSION_TYPES:
            raise ContentError(f"{where}: submission must be one of {', '.join(SUBMISSION_TYPES)}")
        if not isinstance(item.get("post_manually", False), bool):
            raise ContentError(f"{where}: post_manually must be true or false")
        if item.get("description_file"):
            need(item["description_file"], where)

    titles, in_modules = {}, set()
    for p in m.get("pages") or []:
        if "title" not in p:
            raise ContentError(f"{path}: every page needs a title")
        if not isinstance(p.get("publish", True), bool):
            raise ContentError(f'{path}: page "{p["title"]}": publish must be true or false')
        if "file" not in p:
            if p.get("publish") is not False:
                raise ContentError(f'{path}: page "{p["title"]}" needs a file (only a page with '
                                   '"publish": false can go without one, to unpublish a page that isn\'t ours)')
            continue
        need(p["file"], f'page "{p["title"]}"')
        titles[p["title"]] = p["file"]
    settings = m.get("settings") or {}
    if not isinstance(settings, dict) or set(settings) - set(COURSE_SETTINGS):
        raise ContentError(f"{path}: settings can hold {', '.join(COURSE_SETTINGS)}")
    staff = {p["title"] for p in m.get("pages") or [] if p.get("publish") is False}
    syl = m.get("syllabus")
    if isinstance(syl, dict):
        if not syl.get("file"):
            raise ContentError(f"{path}: syllabus needs a file")
        m["syllabus"], m["syllabus_keep_existing"] = syl["file"], bool(syl.get("keep_existing"))
    if m.get("syllabus"):
        need(m["syllabus"], "syllabus")
    if not isinstance(m.get("group_weights", False), bool):
        raise ContentError(f"{path}: group_weights must be true or false")
    for g in m.get("assignment_groups") or []:
        for k in GROUP_RULES:
            if k in g and not (isinstance(g[k], int) and not isinstance(g[k], bool) and g[k] >= 0):
                raise ContentError(f'{path}: group "{g.get("name")}": {k} must be a whole number')
    names = set()
    for mod in m.get("modules") or []:
        if not mod.get("name"):
            raise ContentError(f"{path}: every module needs a name")
        if mod["name"] in names:
            raise ContentError(f'{path}: module "{mod["name"]}" is listed twice')
        names.add(mod["name"])
        for i, item in enumerate(mod.get("items") or [], 1):
            where = f'module "{mod["name"]}", item {i}'
            kind = _item_kind(item, where)
            if kind == "page":
                if "file" not in item:
                    raise ContentError(f"{where}: a page item needs a file")
                if item["page"] in staff or item.get("publish") is False:
                    raise ContentError(f'{where}: page "{item["page"]}" is staff-only ("publish": false), '
                                       "and publishing a module publishes its pages; keep it out of modules")
                need(item["file"], where)
                if titles.setdefault(item["page"], item["file"]) != item["file"]:
                    raise ContentError(f'{where}: page "{item["page"]}" is given two different files')
            elif kind == "file":
                need(item["file"], where)
            elif kind == "assignment":
                check_assignment(item, where)
            elif kind == "url" and not item.get("title"):
                raise ContentError(f"{where}: a url item needs a title")
            if kind == "assignment":
                in_modules.add(item["assignment"])
    for i, a in enumerate(m.get("assignments") or [], 1):
        where = f"assignments, item {i}"
        if not isinstance(a, dict) or not a.get("assignment"):
            raise ContentError(f'{where}: needs "assignment" (its name)')
        check_assignment(a, where)
        if a["assignment"] in in_modules:
            raise ContentError(f'{where}: "{a["assignment"]}" is also a module item; list it in one place')
    for c in courses:                             # each course's pages, with its {{vars}} filled in
        images = {}
        for rel in sorted({substitute(r, c["vars"], f"course {c['id']}") for r in titles.values()}):
            if not os.path.isfile(os.path.join(base, rel)):
                continue
            with open(os.path.join(base, rel), encoding="utf-8") as f:
                for mm in _IMG.finditer(f.read()):
                    img = _local_image(rel, substitute(mm[3], c["vars"], f"image in {rel}, course {c['id']}"))
                    if img is None:
                        continue
                    if need_files and not os.path.isfile(os.path.join(base, img)):
                        raise ContentError(f"image in {rel}: no such file {img} (paths are relative to the manifest)")
                    if images.setdefault(os.path.basename(img), img) != img:
                        raise ContentError(f"{path}: two page images are named {os.path.basename(img)} "
                                           f"({images[os.path.basename(img)]}, {img}); they share one folder")
    if m.get("front_page") and m["front_page"] not in titles:
        raise ContentError(f'{path}: front_page "{m["front_page"]}" is not one of the pages')
    if m.get("front_page") in staff:
        raise ContentError(f'{path}: front_page "{m["front_page"]}" is staff-only; the front page must be published')
    return m


def course_spec(manifest, course):
    """The manifest for one course: {{vars}} filled in, items normalized."""
    v = course["vars"]
    spec = {k: _subst_all(manifest.get(k), v, f"course {course['id']}")
            for k in ("syllabus", "syllabus_keep_existing", "group_weights", "settings", "front_page",
                      "assignment_groups",
                      "assignments", "pages", "modules", "page_files_folder")}
    spec["id"], spec["vars"], spec["_dir"] = course["id"], v, manifest["_dir"]
    for mod in spec["modules"] or []:
        if "unlock_at" in mod:            # null clears it; no "unlock_at" leaves Canvas alone
            mod["_unlock"] = mod["unlock_at"] and parse_when(
                mod["unlock_at"], f'course {course["id"]}, module "{mod["name"]}": unlock_at')
        for item in mod.get("items") or []:
            kind = _item_kind(item, mod["name"])
            item["_type"] = ITEM_TYPES[kind]
            if kind == "file":
                item["_name"] = os.path.basename(item["file"])
                item.setdefault("title", item["_name"])
                item["folder"] = (item.get("folder") or "").strip("/")
            else:
                item["title"] = item.get("title") or item[kind]
    for a in spec["assignments"] or []:
        a["_type"], a["title"] = "Assignment", a["assignment"]
    return spec


def parse_due(text):
    """'YYYY-MM-DD HH:MM' (America/New_York), or 'YYYY-MM-DD' meaning 23:59."""
    if not text:
        return None
    try:
        if len(text.strip()) == 10:
            d = datetime.combine(datetime.strptime(text.strip(), "%Y-%m-%d").date(), time(23, 59))
        else:
            d = datetime.strptime(text.strip(), "%Y-%m-%d %H:%M")
    except ValueError:
        raise ContentError(f"due date {text!r}: use YYYY-MM-DD HH:MM or YYYY-MM-DD") from None
    return d.replace(tzinfo=TZ)


def parse_when(text, where):
    """A moment: ISO 8601 with an offset, or 'YYYY-MM-DD HH:MM' meaning America/New_York."""
    try:
        d = datetime.fromisoformat(str(text).strip())
    except ValueError:
        d = None
    if d is None or len(str(text).strip()) == 10:
        raise ContentError(f"{where}: {text!r} is not a time: use YYYY-MM-DD HH:MM (Eastern) "
                           "or ISO 8601 with an offset, such as 2027-01-12T18:00:00-05:00")
    return d if d.tzinfo else d.replace(tzinfo=TZ)


def show_when(d):
    """A moment as Eastern time, e.g. 'Tue 2027-01-12 18:00 EST'."""
    return d.astimezone(TZ).strftime("%a %Y-%m-%d %H:%M %Z")


def _canvas_time(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00")) if text else None


def _norm_html(html):
    return re.sub(r"\s+", " ", html or "").strip()


_STAMP = re.compile(r'<div data-canvas-tools="([0-9a-f]{16})"></div>')


def _stamp(html):
    """The HTML plus an empty marker holding a hash of it.

    Canvas rewrites HTML as it saves it (comments dropped, some styles and
    spaces changed), so what it hands back never equals what was sent. It
    keeps data- attributes, so the marker says which source a body came from.
    """
    digest = hashlib.sha256(_norm_html(html).encode()).hexdigest()[:16]
    return f'{html}\n<div data-canvas-tools="{digest}"></div>'


def _html_same(current, sent):
    """Whether Canvas's copy came from the stamped HTML `sent`."""
    have, want = _STAMP.search(current or ""), _STAMP.search(sent)
    if have:
        return have[1] == want[1]
    return _norm_html(current) == _norm_html(_STAMP.sub("", sent))


def _html(spec, rel):
    with open(os.path.join(spec["_dir"], rel), encoding="utf-8") as f:
        return substitute(f.read(), spec["vars"], rel)


def _content_type(name):
    if name.endswith(".py"):
        return "text/x-python"
    return mimetypes.guess_type(name)[0] or "application/octet-stream"


# ── walking a course ──────────────────────────────────────────────────────────

class Walk:
    """One pass over one course. `act` reports each step and, with apply, does it."""

    def __init__(self, canvas, spec, apply, say):
        self.c, self.spec, self.apply, self.say = canvas, spec, apply, say
        self.course = f"courses/{spec['id']}"
        self.pending = []           # steps that would change something
        self._folders = {}          # folder path -> {file name: file}
        self._pushed = {}           # local path -> file, once handled in this pass
        self._unlinked = set()      # module item ids push takes out (assignment kept)

    def act(self, verb, kind, title, state="", do=None):
        note = f"  [{state}]" if state else ""
        self.say(f"  {verb + ' ':<9}{kind:<14}{title}{note}")
        if verb in ("same", "extra", "keep"):
            return None
        self.pending.append((verb, kind, title))
        if self.apply and do:
            return do()
        return None

    # pages ---------------------------------------------------------------------

    def page_specs(self):
        seen = {}
        for p in self.spec["pages"] or []:
            if "file" in p:             # a page without one isn't ours: see foreign_pages
                seen.setdefault(p["title"], p["file"])
        for mod in self.spec["modules"] or []:
            for item in mod.get("items") or []:
                if item["_type"] == "Page":
                    seen.setdefault(item["page"], item["file"])
        return seen

    def foreign_pages(self):
        """Pages the manifest only unpublishes (no file): their content is left alone."""
        return [p["title"] for p in self.spec["pages"] or [] if "file" not in p]

    def existing_pages(self):
        pages = {}
        for p in self.c.get_all(f"{self.course}/pages"):
            pages.setdefault(p["title"], p)
        return pages

    def push_pages(self):
        existing = self.existing_pages()
        self.pages = {}
        for title, rel in self.page_specs().items():
            body = _stamp(self.page_body(rel))
            page = existing.get(title)
            if page is None:
                self.pages[title] = self.act("create", "page", title, "unpublished", lambda: self.c.post(
                    f"{self.course}/pages",
                    {"wiki_page[title]": title, "wiki_page[body]": body, "wiki_page[published]": False}))
                continue
            state = _pub(page.get("published"))
            current = self.c.get(f"{self.course}/pages/{page['url']}").get("body")
            if _html_same(current, body):
                self.act("same", "page", title, state)
                self.pages[title] = page
            else:
                self.pages[title] = self.act("update", "page", title, state, lambda: self.c.put(
                    f"{self.course}/pages/{page['url']}", {"wiki_page[body]": body})) or page

    def push_syllabus(self):
        if not self.spec["syllabus"]:
            return
        name = self.spec["syllabus"]
        body = _stamp(_html(self.spec, name))
        current = self.c.get(self.course, {"include[]": ["syllabus_body"]}).get("syllabus_body") or ""
        if self.spec["syllabus_keep_existing"]:
            # Ours goes on top and ends at its stamp; what follows (Drexel's
            # policy links, say) is someone else's and is sent back unchanged.
            mark = _STAMP.search(current)
            ours, rest = (current[:mark.end()], current[mark.end():]) if mark else ("", current)
            name += " (above the existing content, which is kept)" if rest.strip() else ""
            if mark and _html_same(ours, body):
                return self.act("same", "syllabus", name)
            body += rest
        elif _html_same(current, body):
            return self.act("same", "syllabus", name)
        self.act("update", "syllabus", name, do=lambda: self.c.put(self.course, {"course[syllabus_body]": body}))

    # files ---------------------------------------------------------------------

    def folder_files(self, folder):
        if folder not in self._folders:
            try:
                chain = self.c.get(f"{self.course}/folders/by_path/{urllib.parse.quote(folder)}".rstrip("/"))
            except CanvasError as e:
                if e.status != 404:
                    raise
                chain = []
            files = self.c.get_all(f"folders/{chain[-1]['id']}/files") if chain else []
            self._folders[folder] = {f["display_name"]: f for f in files}
        return self._folders[folder]

    def push_file(self, item, new_state=LOCKED):
        """Upload a file unless Canvas has it already, byte for byte.

        A new file gets new_state; a replaced one keeps the state it had.
        """
        if item["file"] in self._pushed:
            return self._pushed[item["file"]]
        local = os.path.join(self.spec["_dir"], item["file"])
        name, folder = item["_name"], item["folder"]
        label = f"{folder}/{name}" if folder else name
        existing = self.folder_files(folder).get(name)

        def upload(state):
            f = self.c.upload_file(f"{self.course}/files", local, name, _content_type(name),
                                   {"parent_folder_path": folder or None, "on_duplicate": "overwrite"})
            differs = {k: v for k, v in state.items() if bool(f.get(k)) != v}
            if differs:
                f = self.c.put(f"files/{f['id']}", differs)
            self._folders.setdefault(folder, {})[name] = f
            return f

        if existing is None:
            f = self.act("upload", "file", label, _file_state(new_state), lambda: upload(new_state))
        else:
            with open(local, "rb") as fh:
                data = fh.read()
            if existing.get("size") == len(data) and \
                    hashlib.sha256(self.c.download(existing["url"])).digest() == hashlib.sha256(data).digest():
                self.act("same", "file", label, _file_state(existing))
                f = existing
            else:
                keep = {k: bool(existing.get(k)) for k in LOCKED}
                f = self.act("replace", "file", label, _file_state(existing), lambda: upload(keep)) or existing
        self._pushed[item["file"]] = f
        return f

    def page_body(self, rel):
        """A page's HTML, with each local <img src> uploaded and pointed at the Canvas file.

        Page images are uploaded hidden but not locked: not listed in Files,
        yet shown wherever the page is, once the page itself is published.
        """
        folder = (self.spec.get("page_files_folder") or PAGE_FILES).strip("/")

        def swap(m):
            path = _local_image(rel, m[3])
            if path is None:
                return m[0]
            f = self.push_file({"file": path, "_name": os.path.basename(path), "folder": folder}, LINK_ONLY)
            if not f:                       # dry run: not uploaded yet
                return m[0]
            return f"{m[1]}{m[2]}/courses/{self.spec['id']}/files/{f['id']}/preview{m[2]}"

        return _IMG.sub(swap, _html(self.spec, rel))

    # assignments ---------------------------------------------------------------

    def push_groups(self):
        self.groups = {g["name"]: g for g in self.c.get_all(f"{self.course}/assignment_groups")}
        for g in self.spec["assignment_groups"] or []:
            name, weight = g["name"], g.get("weight")
            cur = self.groups.get(name)
            if cur is None:
                data = {"name": name, "group_weight": weight}
                self.groups[name] = self.act("create", "group", name,
                                             do=lambda data=data: self.c.post(f"{self.course}/assignment_groups", data))
            elif weight is not None and float(cur.get("group_weight") or 0) != float(weight):
                self.act("update", "group", f"{name} (weight {cur.get('group_weight')} -> {weight})",
                         do=lambda cur=cur: self.c.put(f"{self.course}/assignment_groups/{cur['id']}",
                                                       {"group_weight": weight}))
            else:
                self.act("same", "group", name)
        self.push_weighting()

    def push_group_rules(self, existing):
        """Drop rules, set once the assignments are in: Canvas refuses a rule
        that drops more than the group holds (HTTP 400), so one is held back
        until the group is big enough."""
        mine = {item["assignment"]: item.get("group") for item in self.assignment_items()}
        for g in self.spec["assignment_groups"] or []:
            rules = {k: g[k] for k in GROUP_RULES if k in g}
            if not rules:
                continue
            name, cur = g["name"], self.groups.get(g["name"])
            gid = (cur or {}).get("id")
            members = {n for n, a in existing.items() if gid is not None and a.get("assignment_group_id") == gid
                       and mine.get(n, name) == name}
            members |= {n for n, group in mine.items() if group == name}
            have = (cur or {}).get("rules") or {}
            moved = {k: v for k, v in rules.items() if int(have.get(k) or 0) != v}
            if not moved:
                self.act("same", "rules", name)
                continue
            change = ", ".join(f"{k} {have.get(k) or 0} -> {v}" for k, v in moved.items())
            if sum(rules.values()) >= len(members):
                self.act("keep", "rules", f"{name} ({change} held back: the group has "
                                          f"{len(members)} assignment(s); re-run once it has more)")
                continue
            # Canvas replaces the whole rule set, so send back the ones we don't manage.
            data = _rules_data(dict(have, **rules))
            self.act("update", "rules", f"{name} ({change})",
                     do=lambda cur=cur, data=data: self.c.put(f"{self.course}/assignment_groups/{cur['id']}", data))

    def push_weighting(self):
        want = self.spec["group_weights"]
        if want is None:
            return
        have = bool(self.c.get(self.course).get("apply_assignment_group_weights"))
        label = f"weight final grade by group: {'on' if want else 'off'}"
        if have == want:
            self.act("same", "course", label)
        else:
            self.act("update", "course", label, do=lambda: self.c.put(
                self.course, {"course[apply_assignment_group_weights]": want}))
        if want:
            weights = {n: float(g.get("group_weight") or 0) for n, g in self.groups.items() if g}
            weights.update({g["name"]: float(g["weight"]) for g in self.spec["assignment_groups"] or []
                            if g.get("weight") is not None})
            total = sum(weights.values())
            if abs(total - 100) > 1e-6:
                self.say(f"  note: the course's group weights add up to {total:g}%, not 100%")

    def push_assignment(self, item, existing):
        a = self._push_assignment(item, existing)
        if "post_manually" in item:
            self.push_post_policy(item["assignment"], item["post_manually"], existing.get(item["assignment"]), a)
        return a

    def push_post_policy(self, name, manual, cur, a):
        """Grades post manually (released with "Post grades") or automatically. Absent: left alone."""
        label = {True: "manual", False: "automatic", None: "unknown"}
        have = cur.get("post_manually") if cur is not None else None
        if cur is not None and have == manual:
            return self.act("same", "post policy", f"{name}: {label[manual]}")
        was = label[have] if cur is not None else "course default"

        def do():
            out = self.c.graphql(SET_POST_POLICY, {"assignmentId": str(a["id"]), "postManually": manual})
            result = out.get("setAssignmentPostPolicy") or {}
            if result.get("errors"):
                raise ContentError(f'assignment "{name}": post policy: '
                                   + "; ".join(e.get("message", "") for e in result["errors"]))
        self.act("set", "post policy", f"{name}: {was} -> {label[manual]}", do=do)

    def _push_assignment(self, item, existing):
        name = item["assignment"]
        sub = item.get("submission", "none")
        cur = existing.get(name)
        linked = cur is not None and "external_tool" in (cur.get("submission_types") or [])
        want = {}
        # An external tool link (Gradescope, say) is made by hand in the tool's
        # picker; the API can't make one, and resetting the type would break it.
        if sub == "external_tool" or linked:
            if sub != "external_tool":
                self.act("keep", "assignment", f'{name} (linked to an external tool; manifest says "{sub}")')
            elif cur is not None and not linked:
                self.act("keep", "assignment", f"{name} (not linked to its tool yet: link it by hand)")
        else:
            want["assignment[submission_types][]"] = [sub]
        if "points" in item:
            want["assignment[points_possible]"] = item["points"]
        if "due" in item and item["due"] is None:      # "due": null clears it; no "due" leaves it
            want["assignment[due_at]"] = ""
        elif item.get("due"):
            want["assignment[due_at]"] = parse_due(item["due"]).isoformat()
        if item.get("group"):
            group = self.groups.get(item["group"])
            if group is None:
                if not self.apply:      # the group is created by this run
                    group = {"id": None}
                else:
                    raise ContentError(f'assignment "{name}": no assignment group "{item["group"]}"')
            want["assignment[assignment_group_id]"] = group["id"]
        if item.get("description_file"):
            want["assignment[description]"] = _stamp(_html(self.spec, item["description_file"]))
        elif item.get("description"):
            want["assignment[description]"] = _stamp(item["description"])

        if cur is None:
            data = dict(want, **{"assignment[name]": name, "assignment[published]": False})
            if sub == "external_tool":
                data["assignment[submission_types][]"] = ["none"]
            return self.act("create", "assignment", name,
                            "unpublished" + ("; then link it to its tool by hand" if sub == "external_tool" else ""),
                            lambda: self.c.post(f"{self.course}/assignments", data))
        changed = {k: v for k, v in want.items() if not _assignment_same(k, cur, v)}
        state = _pub(cur.get("published"))
        if not changed:
            self.act("same", "assignment", name, state)
            return cur
        fields = ", ".join(k.removeprefix("assignment[").split("]")[0] for k in changed)
        return self.act("update", "assignment", f"{name} ({fields})", state, lambda: self.c.put(
            f"{self.course}/assignments/{cur['id']}", changed)) or cur

    # modules -------------------------------------------------------------------

    def push_module(self, mod, modules, content):
        name = mod["name"]
        cur = modules.get(name)
        want = mod.get("_unlock")
        if cur is None:
            def create():
                data = {"module[name]": name}
                if want:
                    data["module[unlock_at]"] = want.isoformat()
                m = self.c.post(f"{self.course}/modules", data)
                if m.get("published"):
                    m = self.c.put(f"{self.course}/modules/{m['id']}", {"module[published]": False})
                return m
            cur = self.act("create", "module", name, "unpublished" + _lock_note(want), create)
            items = []
        else:
            have = _canvas_time(cur.get("unlock_at"))
            state = _pub(cur.get("published"))
            if "_unlock" in mod and have != want:
                old, new = (show_when(t) if t else "none" for t in (have, want))
                self.act("update", "module", f"{name} (unlock_at: {old} -> {new})", state,
                         lambda: self.c.put(f"{self.course}/modules/{cur['id']}",
                                            {"module[unlock_at]": want.isoformat() if want else ""}))
            else:
                self.act("same", "module", name, state + _lock_note(have))
            items = [i for i in self.c.get_all(f"{self.course}/modules/{cur['id']}/items")
                     if i["id"] not in self._unlinked]
        for pos, item in enumerate(mod.get("items") or [], 1):
            items = self.push_item(cur, item, pos, items, content)
        wanted = {(i["_type"], i["title"]) for i in mod.get("items") or []}
        for it in items:
            if (it["type"], it["title"]) not in wanted:
                self.act("extra", "item", f'{it["title"]} ({it["type"]}, left alone)')

    def push_item(self, module, item, pos, items, content):
        typ, title = item["_type"], item["title"]
        target = content.get((typ, title))
        kind = f"  {typ}"
        cur = next((i for i in items if i["type"] == typ and i["title"] == title), None)
        mid = module["id"] if module else None
        base = f"{self.course}/modules/{mid}/items"

        def create():
            data = {"module_item[type]": typ, "module_item[title]": title, "module_item[position]": pos}
            if typ == "Page":
                data["module_item[page_url]"] = target["url"]
            elif typ in ("File", "Assignment"):
                data["module_item[content_id]"] = target["id"]
            elif typ == "ExternalUrl":
                data["module_item[external_url]"] = item["url"]
                data["module_item[new_tab]"] = bool(item.get("new_tab", True))
            it = self.c.post(base, data)
            if typ in ("ExternalUrl", "SubHeader") and it.get("published"):
                it = self.c.put(f"{base}/{it['id']}", {"module_item[published]": False})
            return it

        def refreshed(_=None):
            return self.c.get_all(base) if self.apply and mid else items

        if cur is None:
            return refreshed(self.act("create", kind, title, "unpublished", create))
        if target is not None and _points_elsewhere(cur, typ, target):
            def recreate():
                self.c.delete(f"{base}/{cur['id']}")
                return create()
            return refreshed(self.act("relink", kind, f"{title} (content was replaced)", do=recreate))
        if typ == "ExternalUrl" and cur.get("external_url") != item["url"]:
            return refreshed(self.act("update", kind, f"{title} (url)", do=lambda: self.c.put(
                f"{base}/{cur['id']}", {"module_item[external_url]": item["url"]})))
        if cur.get("position") != pos:
            return refreshed(self.act("move", kind, f"{title} ({cur.get('position')} -> {pos})",
                                      do=lambda: self.c.put(f"{base}/{cur['id']}",
                                                            {"module_item[position]": pos})))
        self.act("same", kind, title, _pub(cur.get("published")))
        return items

    # the whole course ----------------------------------------------------------

    def push_settings(self):
        want = self.spec["settings"] or {}
        if not want:
            return
        have = self.c.get(f"{self.course}/settings") or {}
        for k, v in want.items():
            if have.get(k) == v:
                self.act("same", "setting", f"{k}: {json.dumps(v)}")
            else:
                self.act("update", "setting", f"{k}: {json.dumps(have.get(k))} -> {json.dumps(v)}",
                         do=lambda k=k, v=v: self.c.put(f"{self.course}/settings", {k: v}))

    def push(self):
        self.push_settings()
        self.push_groups()
        self.push_pages()
        self.push_syllabus()
        content = {("Page", t): p for t, p in self.pages.items() if p}
        existing = {a["name"]: a for a in self.c.get_all(f"{self.course}/assignments")}
        for mod in self.spec["modules"] or []:
            for item in mod.get("items") or []:
                if item["_type"] == "File":
                    f = self.push_file(item)
                    if f:
                        content[("File", item["title"])] = f
                elif item["_type"] == "Assignment":
                    a = self.push_assignment(item, existing)
                    if a:
                        existing[item["assignment"]] = a
                        content[("Assignment", item["title"])] = a
        for item in self.spec["assignments"] or []:
            a = self.push_assignment(item, existing)
            if a:
                existing[item["assignment"]] = a
        self.push_group_rules(existing)
        modules = {m["name"]: m for m in self.c.get_all(f"{self.course}/modules")}
        self.unlink_gradebook_only(modules, existing)
        for mod in self.spec["modules"] or []:
            self.push_module(mod, modules, content)

    def assignment_items(self):
        """Every assignment in the manifest: module items, then top-level ones."""
        for mod in self.spec["modules"] or []:
            yield from (i for i in mod.get("items") or [] if i["_type"] == "Assignment")
        yield from self.spec["assignments"] or []

    def unlink_gradebook_only(self, modules, existing):
        """Take top-level assignments out of any module. Only the module item
        goes; the assignment and its grades stay."""
        ids = {existing[a["assignment"]]["id"] for a in self.spec["assignments"] or [] if a["assignment"] in existing}
        if not ids:
            return
        for m in sorted(modules.values(), key=lambda m: m.get("position") or 0):
            base = f"{self.course}/modules/{m['id']}/items"
            for it in self.c.get_all(base):
                if it["type"] == "Assignment" and it.get("content_id") in ids:
                    self._unlinked.add(it["id"])
                    self.act("remove", "  Assignment", f'{it["title"]} from module "{m["name"]}" (assignment kept)',
                             do=lambda it=it, base=base: self.c.delete(f"{base}/{it['id']}"))

    def publish(self, only_modules=None):
        """Make the manifest's content visible; with only_modules, just those modules."""
        mods = [m for m in self.spec["modules"] or [] if not only_modules or m["name"] in only_modules]
        missing = set(only_modules or ()) - {m["name"] for m in mods}
        if missing:
            raise ContentError(f"not in the manifest: module {', '.join(sorted(missing))}")
        pages = self.existing_pages()
        titles = [t for mod in mods for t in (i["page"] for i in mod.get("items") or [] if i["_type"] == "Page")]
        if not only_modules:
            titles = list(self.page_specs())
        assignments = {a["name"]: a for a in self.c.get_all(f"{self.course}/assignments")}
        modules = {m["name"]: m for m in self.c.get_all(f"{self.course}/modules")}

        def gone(kind, title):
            raise ContentError(f'course {self.spec["id"]}: {kind} "{title}" is not in Canvas; run content push first')

        # Before any write: a module whose lock in Canvas is not the manifest's
        # would open early (or late), so publish waits for push to set it.
        for mod in mods:
            m = modules.get(mod["name"]) or gone("module", mod["name"])
            if "_unlock" in mod and _canvas_time(m.get("unlock_at")) != mod["_unlock"]:
                raise ContentError(f'course {self.spec["id"]}: module "{mod["name"]}" unlock_at in Canvas is not '
                                   "the manifest's; run content push first")
        staff = {p["title"] for p in self.spec["pages"] or [] if p.get("publish") is False}
        for title in dict.fromkeys(titles):
            p = pages.get(title) or gone("page", title)
            if title in staff:      # TAs and teachers can read an unpublished page; students can't
                if p.get("published"):
                    self.act("unpublish", "page", f"{title} (staff only)", do=lambda p=p: self.c.put(
                        f"{self.course}/pages/{p['url']}", {"wiki_page[published]": False}))
                else:
                    self.act("same", "page", f"{title} (staff only)", "unpublished")
                continue
            self._publish("page", title, p.get("published"), lambda p=p: self.c.put(
                f"{self.course}/pages/{p['url']}", {"wiki_page[published]": True}))
        for mod in mods:
            for item in mod.get("items") or []:
                if item["_type"] == "File":
                    f = self.folder_files(item["folder"]).get(item["_name"]) or gone("file", item["file"])
                    self._publish("file", item["title"], not f.get("locked"), lambda f=f: self.c.put(
                        f"files/{f['id']}", {"locked": False}))
                elif item["_type"] == "Assignment":
                    a = assignments.get(item["assignment"]) or gone("assignment", item["assignment"])
                    self._publish("assignment", item["assignment"], a.get("published"), lambda a=a: self.c.put(
                        f"{self.course}/assignments/{a['id']}", {"assignment[published]": True}))
            m = modules.get(mod["name"])
            lock = _lock_note(_canvas_time(m.get("unlock_at")))
            self._publish("module", mod["name"] + (f" ({lock[2:]})" if lock else ""), m.get("published"),
                          lambda m=m: self.c.put(f"{self.course}/modules/{m['id']}", {"module[published]": True}))
            base = f"{self.course}/modules/{m['id']}/items"
            wanted = {(i["_type"], i["title"]) for i in mod.get("items") or []}
            for it in self.c.get_all(base):
                if it["type"] in ("ExternalUrl", "SubHeader") and (it["type"], it["title"]) in wanted:
                    self._publish(f"  {it['type']}", it["title"], it.get("published"), lambda it=it: self.c.put(
                        f"{base}/{it['id']}", {"module_item[published]": True}))
        for item in self.spec["assignments"] or [] if not only_modules else []:
            a = assignments.get(item["assignment"]) or gone("assignment", item["assignment"])
            self._publish("assignment", item["assignment"], a.get("published"), lambda a=a: self.c.put(
                f"{self.course}/assignments/{a['id']}", {"assignment[published]": True}))
        front = self.spec["front_page"]
        if front and not only_modules:
            p = pages.get(front) or gone("page", front)
            if p.get("front_page"):
                self.act("same", "front page", front)
            else:
                self.act("set", "front page", front, do=lambda: self.c.put(
                    f"{self.course}/pages/{p['url']}", {"wiki_page[front_page]": True}))
            view = self.c.get(self.course).get("default_view")
            if view == "wiki":
                self.act("same", "home view", "front page")
            else:
                self.act("set", "home view", f"front page (was {view})", do=lambda: self.c.put(
                    self.course, {"course[default_view]": "wiki"}))
        # Last: Canvas refuses to unpublish the front page, so ours must replace it first.
        for title in self.foreign_pages() if not only_modules else []:
            p = pages.get(title)
            if p is None:
                self.act("same", "page", f"{title} (not in this course)")
            elif p.get("front_page") and (not front or front == title):
                self.act("keep", "page", f"{title} (the front page: set front_page in the manifest to replace it)")
            elif p.get("published"):
                self.act("unpublish", "page", f"{title} (content left alone)", do=lambda p=p: self.c.put(
                    f"{self.course}/pages/{p['url']}", {"wiki_page[published]": False}))
            else:
                self.act("same", "page", f"{title} (content left alone)", "unpublished")

    def clean(self):
        """Delete what the manifest names. Modules and assignment groups that
        still hold other things are kept, and so are assignments with
        submissions or grades. The syllabus and folders are left alone."""
        course = self.course
        modules = {m["name"]: m for m in self.c.get_all(f"{course}/modules")}
        for mod in self.spec["modules"] or []:
            m = modules.get(mod["name"])
            if m is None:
                continue
            base = f"{course}/modules/{m['id']}/items"
            wanted = {(i["_type"], i["title"]) for i in mod.get("items") or []}
            items = self.c.get_all(base)
            others = [it for it in items if (it["type"], it["title"]) not in wanted]
            if not others:
                self.act("delete", "module", mod["name"], _pub(m.get("published")),
                         lambda m=m: self.c.delete(f"{course}/modules/{m['id']}"))
                continue
            self.act("keep", "module", f'{mod["name"]} (holds {len(others)} item(s) not in the manifest)')
            for it in items:
                if it not in others:
                    self.act("delete", f"  {it['type']}", it["title"], do=lambda it=it: self.c.delete(f"{base}/{it['id']}"))

        assignments = self.c.get_all(f"{course}/assignments")
        by_name = {a["name"]: a for a in assignments}
        deleted = set()
        for item in self.assignment_items():
            a = by_name.get(item["assignment"])
            if a is None or a["id"] in deleted:
                continue
            if a.get("has_submitted_submissions") or a.get("graded_submissions_exist"):
                self.act("keep", "assignment", f'{a["name"]} (has submissions or grades)')
                continue
            deleted.add(a["id"])
            self.act("delete", "assignment", a["name"], _pub(a.get("published")),
                     lambda a=a: self.c.delete(f"{course}/assignments/{a['id']}"))
        groups = {g["name"]: g for g in self.c.get_all(f"{course}/assignment_groups")}
        for spec_group in self.spec["assignment_groups"] or []:
            g = groups.get(spec_group["name"])
            if g is None:
                continue
            left = [a for a in assignments if a.get("assignment_group_id") == g["id"] and a["id"] not in deleted]
            if left:
                self.act("keep", "group", f'{g["name"]} (holds {len(left)} other assignment(s))')
            else:
                self.act("delete", "group", g["name"], do=lambda g=g: self.c.delete(f"{course}/assignment_groups/{g['id']}"))

        pages = self.existing_pages()
        for title, rel in self.page_specs().items():
            p = pages.get(title)
            if p is None:
                continue
            if p.get("front_page"):
                if self.c.get(course).get("default_view") == "wiki":
                    self.act("set", "home view", "modules (the front page is going)", do=lambda: self.c.put(
                        course, {"course[default_view]": "modules"}))
                self.act("unset", "front page", title, do=lambda p=p: self.c.put(
                    f"{course}/pages/{p['url']}", {"wiki_page[front_page]": False}))
            self.act("delete", "page", title, _pub(p.get("published")),
                     lambda p=p: self.c.delete(f"{course}/pages/{p['url']}"))

        files = [(i["folder"], i["_name"]) for mod in self.spec["modules"] or []
                 for i in mod.get("items") or [] if i["_type"] == "File"]
        folder = (self.spec.get("page_files_folder") or PAGE_FILES).strip("/")
        for rel in set(self.page_specs().values()):
            if not os.path.isfile(os.path.join(self.spec["_dir"], rel)):
                self.say(f"  note: {rel} is gone, so images it used are not looked for")
                continue
            for m in _IMG.finditer(_html(self.spec, rel)):
                img = _local_image(rel, m[3])
                if img:
                    files.append((folder, os.path.basename(img)))
        for folder, name in dict.fromkeys(files):
            f = self.folder_files(folder).get(name)
            if f:
                self.act("delete", "file", f"{folder}/{name}" if folder else name, _file_state(f),
                         lambda f=f: self.c.delete(f"files/{f['id']}"))
        if self.spec["syllabus"]:
            self.act("keep", "syllabus", "(left as it is)")

    def _publish(self, kind, title, published, do):
        if published:
            self.act("same", kind, title, "published")
        else:
            self.act("publish", kind, title, do=do)


def _lock_note(when):
    """'; locked until ...' for a lock still in the future, else ''."""
    if when and when > datetime.now(TZ):
        return f"; locked until {show_when(when)}"
    return ""


def _file_state(f):
    if f.get("locked"):
        return "unpublished"
    return "link only" if f.get("hidden") else "visible"


def _local_image(page_rel, src):
    """The manifest-relative path of a page image, or None for a URL or absolute path."""
    if re.match(r"([a-z][a-z0-9+.-]*:|/|#)", src, re.IGNORECASE):
        return None
    return os.path.normpath(os.path.join(os.path.dirname(page_rel), urllib.parse.unquote(src)))


def _pub(published):
    return "published" if published else "unpublished"


def _points_elsewhere(item, typ, target):
    if typ == "Page":
        return item.get("page_url") != target.get("url")
    if typ in ("File", "Assignment"):
        return item.get("content_id") != target.get("id")
    return False


def _rules_data(rules):
    data = {f"rules[{k}]": v for k, v in rules.items() if k != "never_drop"}
    if rules.get("never_drop"):
        data["rules[never_drop][]"] = list(rules["never_drop"])
    return data


def _assignment_same(key, cur, value):
    field = key.removeprefix("assignment[").split("]")[0]
    have = cur.get(field)
    if field == "submission_types":
        return list(have or []) == list(value)
    if field == "points_possible":
        return have is not None and float(have) == float(value)
    if field == "due_at":
        return not have if value == "" else _canvas_time(have) == datetime.fromisoformat(value)
    if field == "description":
        return _html_same(have, value)
    return have == value


# ── running it ────────────────────────────────────────────────────────────────

def run(canvas, manifest, step, apply=False, courses=None, modules=None, say=print):
    """push, publish or clean each course; returns the steps still pending after apply."""
    chosen = manifest["courses"]
    if courses:
        known = {c["id"] for c in chosen}
        unknown = sorted(set(courses) - known)
        if unknown:
            raise ContentError(f"course {', '.join(map(str, unknown))} is not in the manifest")
        chosen = [c for c in chosen if c["id"] in set(courses)]
    specs = [course_spec(manifest, c) for c in chosen]   # every {{var}} resolves before any write

    def walk(spec, apply, out):
        w = Walk(canvas, spec, apply, out)
        if step == "push":
            w.push()
        elif step == "publish":
            w.publish(modules)
        else:
            w.clean()
        return w

    leftover = []
    for spec in specs:
        name = canvas.get(f"courses/{spec['id']}").get("course_code", "")
        say(f"Course {spec['id']} {name}:")
        w = walk(spec, apply, say)
        if apply and w.pending:
            lines = []
            check = walk(spec, False, lines.append)
            if check.pending:
                say(f"  read back: {len(check.pending)} step(s) still differ:")
                for verb, kind, title in check.pending:
                    say(f"    {verb} {kind.strip()} {title}")
                leftover += [(spec["id"], *p) for p in check.pending]
            else:
                say(f"  read back: Canvas matches the manifest ({len(lines)} items checked)"
                    if step != "clean" else "  read back: all of it is gone")
        elif not w.pending:
            say("  nothing to do")
    return leftover
