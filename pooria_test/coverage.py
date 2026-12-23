"""Statement, function and `if`-branch coverage from source instrumentation."""

import json
import os
import threading
from dataclasses import dataclass

from .discovery import is_test_file, walk
from .shadow import relative
from .syntax import SourceError, parse, read_source


@dataclass
class Point:
    kind: str  # "statement", "function" or "branch"
    offset: int
    line: int
    name: str = ""
    implicit: bool = False


def default_sources(root):
    found = [d for d in ("src", "lib") if os.path.isdir(os.path.join(root, d))]
    return found or ["."]


class Collector:
    def __init__(self, root, sources=None):
        self.root = os.path.realpath(root)
        self.sources = [os.path.realpath(os.path.join(self.root, s))
                        for s in sources or default_sources(root)]
        for s in self.sources:
            if not os.path.exists(s):
                raise ValueError(f"coverage source does not exist: {s}")
        self.ids, self.points, self.hits = {}, [], []
        self.unreadable = []
        self.lock = threading.Lock()

    def wants(self, path):
        path = os.path.realpath(path)
        parts = os.path.relpath(path, self.root).split(os.sep)
        if is_test_file(path, bench=True) or ".pooria" in parts:
            return False
        if path in self.sources:
            return True
        if any(p in ("tests", "test", "examples") for p in parts[:-1]):
            return False
        return any(path.startswith(s + os.sep) for s in self.sources)

    def register(self, path, mod):
        """Returns a stable id; the same file always gets the same points."""
        path = os.path.realpath(path)
        with self.lock:
            if path not in self.ids:
                points = [Point("statement", at, line) for at, line in mod.statements]
                points += [Point("function", f.body, f.line, f.name or f"<anonymous:{f.line}>")
                           for f in mod.all_functions]
                points += [Point("branch", a.offset, a.line, implicit=a.implicit)
                           for a in mod.arms]
                self.ids[path] = len(self.points)
                self.points.append(points)
                self.hits.append(set())
            return self.ids[path]

    def load(self, data):
        if not os.path.exists(data):
            return
        with open(data, encoding="ascii", errors="replace") as f, self.lock:
            for line in f:
                file_id, _, point = line.strip().partition(":")
                if file_id.isdigit() and point.isdigit():  # a killed process may tear a line
                    if int(file_id) < len(self.hits) and int(point) < len(self.points[int(file_id)]):
                        self.hits[int(file_id)].add(int(point))

    def finish(self):
        """Count source files that no test imported, then summarise."""
        for source in self.sources:
            for path in [source] if os.path.isfile(source) else walk(source):
                real = os.path.realpath(path)
                if real in self.ids or not self.wants(path):
                    continue
                try:
                    self.register(path, parse(read_source(path)))
                except SourceError as e:
                    self.unreadable.append(f"{relative(real, self.root)}:{e.line}: {e}")
        files = [self._file(path, i) for path, i in sorted(self.ids.items())]
        totals = {k: {"covered": sum(f[k]["covered"] for f in files),
                      "total": sum(f[k]["total"] for f in files)}
                  for k in ("statements", "branches", "functions")}
        for part in totals.values():
            part["percent"] = percent(part)
        return {"schema": "pooria-test/coverage@1", "method": "source instrumentation",
                "totals": totals, "files": files, "unreadable": self.unreadable}

    def _file(self, path, file_id):
        points, hits = self.points[file_id], self.hits[file_id]

        def tally(kind):
            mine = [i for i, p in enumerate(points) if p.kind == kind]
            part = {"covered": sum(i in hits for i in mine), "total": len(mine)}
            part["percent"] = percent(part)
            return part

        lines = {}
        for i, p in enumerate(points):
            if p.kind == "statement":  # a line counts only if all its statements ran
                lines[p.line] = lines.get(p.line, True) and i in hits
        return {
            "file": relative(path, self.root),
            "statements": tally("statement"), "branches": tally("branch"),
            "functions": tally("function"),
            "lines": {str(k): v for k, v in sorted(lines.items())},
            "missing_lines": [k for k, v in sorted(lines.items()) if not v],
            "missing_branches": [
                {"line": p.line, "arm": "implicit else" if p.implicit else "taken"}
                for i, p in enumerate(points) if p.kind == "branch" and i not in hits],
            "function_hits": [[p.name, p.line, i in hits]
                              for i, p in enumerate(points) if p.kind == "function"],
            "branch_hits": [[p.line, i in hits]
                            for i, p in enumerate(points) if p.kind == "branch"],
        }


def percent(part):
    return round(100.0 * part["covered"] / part["total"], 2) if part["total"] else 100.0


def ranges(numbers):
    out = []
    for n in numbers:
        if out and out[-1][1] == n - 1:
            out[-1][1] = n
        else:
            out.append([n, n])
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in out)


def text_report(summary):
    width = max([len(f["file"]) for f in summary["files"]] + [5])
    out = [f"{'file':<{width}}  {'stmts':>11}  {'%':>6}  {'branches':>9}  missing lines"]

    def row(name, f, missing):
        s, b = f["statements"], f["branches"]
        return (f"{name:<{width}}  {s['covered']:>5}/{s['total']:<5}  {s['percent']:>6.1f}  "
                f"{b['covered']:>4}/{b['total']:<4}  {missing}").rstrip()

    out += [row(f["file"], f, ranges(f["missing_lines"])) for f in summary["files"]]
    out.append(row("total", summary["totals"], ""))
    out += [f"not measured (cannot parse): {u}" for u in summary["unreadable"]]
    return "\n".join(out)


def lcov(summary):
    """LCOV tracefile. Counts are 0 or 1: hits are recorded once, not counted."""
    out = []
    for f in summary["files"]:
        out += ["TN:", f"SF:{f['file']}"]
        functions = [(f"{name}:{line}", line, hit) for name, line, hit in f["function_hits"]]
        out += [f"FN:{line},{name}" for name, line, _ in functions]
        out += [f"FNDA:{int(hit)},{name}" for name, _, hit in functions]
        out += [f"FNF:{len(functions)}", f"FNH:{sum(h for *_, h in functions)}"]
        out += [f"BRDA:{line},0,{i},{int(hit)}" for i, (line, hit) in enumerate(f["branch_hits"])]
        out += [f"BRF:{f['branches']['total']}", f"BRH:{f['branches']['covered']}"]
        out += [f"DA:{line},{int(hit)}" for line, hit in f["lines"].items()]
        out += [f"LF:{len(f['lines'])}", f"LH:{sum(f['lines'].values())}", "end_of_record"]
    return "\n".join(out) + "\n"


def write(summary, path, render=None):
    text = render(summary) if render else json.dumps(summary, indent=2) + "\n"
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
