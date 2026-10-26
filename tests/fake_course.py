"""An in-memory course 42 that keeps state across requests."""

import itertools
import re


class FakeCourse:
    """Course 42 held in memory: enough of Canvas for seed, export, clean and grade upload.

    Real students are users 500, 501, ... with SIS IDs 0010000, 0010001, ...
    and emails s0@x.edu, s1@x.edu, ...
    """

    def __init__(self, real_students=0):
        self.ids = itertools.count(1000)
        self.groups, self.assignments, self.columns = {}, {}, {}
        self.column_data = {}   # column id -> {user id: content}
        self.subs = {}          # (assignment id, user id) -> submission
        self.test_student = None
        self.writes = []
        self.enrollments = [
            {"user_id": 1, "type": "TeacherEnrollment", "course_section_id": 1, "user": {"id": 1, "name": "Prof"}},
        ] + [
            {"user_id": 500 + i, "type": "StudentEnrollment", "course_section_id": 1,
             "user": {"id": 500 + i, "name": f"S{i}", "sortable_name": f"S{i}",
                      "sis_user_id": f"{10000 + i:07d}", "login_id": f"s{i}"}, "grades": {}}
            for i in range(real_students)
        ]
        self.progress = {}
        self.ignore_grades_for = set()  # user ids whose grades a bulk job silently drops

    def __call__(self, method, path, query, form):
        f = {k: v if k.endswith("[]") else v[0] for k, v in form.items()}
        if method != "GET":
            self.writes.append((method, path))
        if mm := re.fullmatch(r"progress/(\d+)", path):
            return dict(self.progress[int(mm[1])], workflow_state="completed", completion=100)
        c = "courses/42"
        if not path.startswith(c):
            raise KeyError(path)
        rest = path[len(c):].strip("/")
        m = lambda pattern: re.fullmatch(pattern, rest)

        if method == "GET":
            if rest == "":
                return {"id": 42, "name": "Sandbox", "course_code": "SBX"}
            if rest == "enrollments":
                return self.enrollments
            if rest == "sections":
                return [{"id": 1, "name": "Sandbox"}]
            if rest == "assignment_groups":
                return [dict(g, assignments=[a for a in self.assignments.values()
                                             if a["assignment_group_id"] == g["id"]])
                        for g in self.groups.values()]
            if rest == "assignments":
                return list(self.assignments.values())
            if mm := m(r"assignments/(\d+)"):
                return self.assignments[int(mm[1])]
            if mm := m(r"assignments/(\d+)/submissions"):
                return [dict(s, user_id=uid) for (aid, uid), s in self.subs.items() if aid == int(mm[1])]
            if rest == "users":
                return [{"id": e["user_id"], "email": f"s{e['user_id'] - 500}@x.edu"}
                        for e in self.enrollments if e["type"] == "StudentEnrollment"]
            if rest == "custom_gradebook_columns":
                return list(self.columns.values())
            if mm := m(r"custom_gradebook_columns/(\d+)/data"):
                return [{"user_id": u, "content": v} for u, v in self.column_data[int(mm[1])].items()]
            if rest == "student_view_student":
                if self.test_student is None:
                    self.test_student = 99
                    self.enrollments.append({
                        "user_id": 99, "type": "StudentViewEnrollment", "course_section_id": 1,
                        "user": {"id": 99, "name": "Test Student", "sortable_name": "Student, Test"},
                        "grades": {}})
                return {"id": 99, "name": "Test Student"}
            if rest == "students/submissions":
                by_user = {}
                for (aid, uid), s in self.subs.items():
                    by_user.setdefault(uid, []).append(s)
                return [{"user_id": u, "submissions": s} for u, s in by_user.items()]
        if method == "POST":
            if rest == "assignment_groups":
                g = {"id": next(self.ids), "name": f["name"]}
                self.groups[g["id"]] = g
                return g
            if rest == "assignments":
                a = {"id": next(self.ids), "name": f["assignment[name]"],
                     "points_possible": float(f["assignment[points_possible]"]),
                     "assignment_group_id": int(f["assignment[assignment_group_id]"]),
                     "published": f["assignment[published]"] == "true", "position": len(self.assignments)}
                self.assignments[a["id"]] = a
                return a
            if rest == "custom_gradebook_columns":
                col = {"id": next(self.ids), "title": f["column[title]"]}
                self.columns[col["id"]] = col
                self.column_data[col["id"]] = {}
                return col
            if mm := m(r"assignments/(\d+)/submissions/update_grades"):
                aid = int(mm[1])
                for k, v in f.items():
                    g = re.fullmatch(r"grade_data\[(\d+)\]\[(\w+)\]", k)
                    uid = int(g[1])
                    if uid in self.ignore_grades_for:
                        continue
                    s = self.subs.setdefault((aid, uid), {"assignment_id": aid, "score": None})
                    if g[2] == "posted_grade":
                        s["score"], s["excused"] = float(v), False
                    elif g[2] == "excuse" and v == "true":
                        s["score"], s["excused"] = None, True
                    elif g[2] == "text_comment":
                        s.setdefault("submission_comments", []).append({"comment": v})
                pid = len(self.progress) + 1
                self.progress[pid] = {"id": pid, "workflow_state": "queued", "url": f"progress/{pid}"}
                return self.progress[pid]
            if mm := m(r"assignments/(\d+)/submissions"):
                key = (int(mm[1]), int(f["submission[user_id]"]))
                self.subs[key] = {"assignment_id": key[0], "workflow_state": "submitted", "score": None}
                return self.subs[key]
        if method == "PUT":
            if mm := m(r"assignments/(\d+)/submissions/(\d+)"):
                key = (int(mm[1]), int(mm[2]))
                s = self.subs.setdefault(key, {"assignment_id": key[0], "score": None})
                if "submission[posted_grade]" in f:
                    s["score"] = float(f["submission[posted_grade]"])
                if f.get("submission[excuse]") == "true":
                    s["excused"] = True
                if "comment[text_comment]" in f:
                    s.setdefault("submission_comments", []).append({"comment": f["comment[text_comment]"]})
                return s
            if mm := m(r"custom_gradebook_columns/(\d+)/data/(\d+)"):
                self.column_data[int(mm[1])][int(mm[2])] = f["column_data[content]"]
                return {"content": f["column_data[content]"]}
        if method == "DELETE":
            if mm := m(r"assignments/(\d+)"):
                aid = int(mm[1])
                self.subs = {k: v for k, v in self.subs.items() if k[0] != aid}
                return self.assignments.pop(aid)
            if mm := m(r"custom_gradebook_columns/(\d+)"):
                return self.columns.pop(int(mm[1]))
            if mm := m(r"assignment_groups/(\d+)"):
                gid = int(mm[1])
                self.assignments = {k: a for k, a in self.assignments.items() if a["assignment_group_id"] != gid}
                return self.groups.pop(gid)
        raise KeyError(path)
