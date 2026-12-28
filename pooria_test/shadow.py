"""Builds the instrumented copy of a program that actually gets executed.

The stock compiler has no hooks, so the runner mirrors a test file and every
project file it imports into a temporary tree, keeping absolute paths below
the tree root so relative imports resolve unchanged. Code is only ever
inserted *within* existing lines, so line numbers stay true; `Shadow.explain`
maps compiler diagnostics back to the original files and columns.
"""

import json
import os
import re
import shutil
from importlib import resources

from . import __version__
from .discovery import PlanError
from .syntax import SourceError, parse, quote, read_source, write_source

SUBJECT = "__pt_subject"  # the test file, under a name that is always importable
CHUNK = 128  # list literals are nested: very large flat literals exhaust the compiler


def find_root(directory, marker="pooria.json"):
    while True:
        if os.path.isfile(os.path.join(directory, marker)):
            return directory
        parent = os.path.dirname(directory)
        if parent == directory:
            return None
        directory = parent


def resolve_import(from_file, path):
    """The compiler's rule: relative to the importer, `.pooria` optional."""
    full = os.path.join(os.path.dirname(from_file), path)
    if not os.path.isfile(full) and "." not in os.path.basename(path):
        full += ".pooria"
    full = os.path.normpath(full)
    return full if os.path.isfile(full) else None


def import_graph(start):
    """Every project file reachable from `start` through quoted imports."""
    seen, queue = {}, [os.path.abspath(start)]
    while queue:
        path = queue.pop()
        if path in seen:
            continue
        try:
            seen[path] = parse(read_source(path))
        except (SourceError, OSError):
            seen[path] = None
            continue
        for use in seen[path].uses:
            target = use.path and resolve_import(path, use.path)
            if target:
                queue.append(target)
    return seen


class Shadow:
    def __init__(self, directory, coverage=None):
        self.dir = os.path.realpath(directory)
        self.coverage = coverage  # a coverage.Collector, or None
        self.inserted = {}  # shadow path -> {line: [(column, length)]}
        self.sources = {}  # shadow path -> original path
        self.data = os.path.join(self.dir, "coverage-hits")

    def place(self, original):
        drive, rest = os.path.splitdrive(os.path.abspath(original))
        return os.path.join(self.dir, drive.replace(":", ""), rest.lstrip("/\\"))

    def add_program(self, start, subject=False, track=False, substitutes=()):
        """Mirror `start` and its imports; returns the shadow path of `start`."""
        start = os.path.abspath(start)
        std, files = self._substitutions(start, substitutes)
        queue, done, entry = [start], set(), None
        while queue:
            original = queue.pop()
            if original in done:
                continue
            done.add(original)
            content = files.get(original, original)
            target = self.place(original)
            if subject and original == start:
                target = os.path.join(os.path.dirname(target), SUBJECT + ".pooria")
            if original == start:
                entry = target
            queue += self._copy(original, content, target, std,
                                track=track and original == start)
            self._packages(os.path.dirname(original))
        return entry

    def _substitutions(self, start, substitutes):
        std, files, base = {}, {}, os.path.dirname(start)
        for target, replacement, line in substitutes:
            fake = os.path.normpath(os.path.join(base, replacement))
            if not os.path.isfile(fake):
                raise PlanError(f"@substitute: no such file {replacement}", line)
            if re.fullmatch(r"[A-Za-z_]\w*", target):
                if os.path.basename(fake) != target + ".pooria":
                    raise PlanError(f"@substitute {target}: the replacement must be named "
                                    f"{target}.pooria", line)
                std[target] = fake
            else:
                real = os.path.normpath(os.path.join(base, target))
                if not os.path.isfile(real):
                    raise PlanError(f"@substitute: no such file {target}", line)
                files[real] = fake
        return std, files

    def _copy(self, original, content, target, std, track):
        text = read_source(content)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        self.sources[target] = content
        try:
            mod = parse(text)
        except SourceError:  # let the compiler explain what is wrong
            write_source(target, text)
            return []

        edits, follow = [], []
        here = os.path.dirname(target)

        def relative(path):
            return os.path.relpath(self.place(path), here).replace(os.sep, "/")

        for use in mod.uses:
            if use.name in std and std[use.name] != content:
                # `use Time.` -> `use "path/to/fake/Time".` (same binding name)
                fake = std[use.name]
                edits.append((use.start, use.end, quote(relative(fake)[:-4])))
                follow.append(fake)
            elif use.path:
                found = resolve_import(content, use.path)
                if found:
                    follow.append(found)
                    if content != original:  # the substitute moved: re-anchor
                        edits.append((use.start, use.end, quote(relative(found))))
        if track:
            edits += self._track_lines(mod)
        if self.coverage and self.coverage.wants(content):
            edits += self._instrument(mod, self.coverage.register(content, mod))
        self._write(target, text, edits)
        return follow

    # ---- instrumentation (insertions only: (offset, offset, text))

    def _track_lines(self, mod):
        """Keep __pt_line at the running statement of the innermost active call.

        Functions remember the caller's line and put it back when they return
        normally, so `equal(helper(), 1)` is reported at its own line and not
        at the last line of `helper`. An error leaves the line where it was
        raised.
        """
        edits = [(0, 0, "let __pt_line as Int be 0. "
                        "function __pt_reset() as Void set __pt_line to 0. end ")]
        edits += [(at, at, f"set __pt_line to {line}. ") for at, line in mod.statements]
        restore, serial = " set __pt_line to __pt_caller. ", 0
        for fn in mod.all_functions:
            edits.append((fn.body, fn.body, " let __pt_caller as Int be __pt_line. "))
            if fn.returns in (None, "Void"):
                edits.append((fn.end, fn.end, restore))
            for start, value, end in fn.exits:
                if value is None:
                    edits.append((start, start, restore))
                else:  # evaluate first: the value may raise
                    serial += 1
                    edits.append((start, value, f"let __pt_r{serial} as {fn.returns} be "))
                    edits.append((end, end, f"{restore}return __pt_r{serial}."))
        return edits

    def _instrument(self, mod, file_id):
        points = self.coverage.points[file_id]
        if not points:
            return []
        chunks = [min(CHUNK, len(points) - i) for i in range(0, len(points), CHUNK)]
        table = ", ".join("[" + ", ".join(["0"] * n) + "]" for n in chunks)
        if "append_file" not in mod.names:
            call = "append_file"
            prefix = "native append_file(path as Text, data as Text) as Void. "
        else:  # the name is taken; repeating `use Files.` is legal
            call, prefix = "Files.append", "use Files. "
        # Each point is written out on its first hit, so results survive
        # timeouts, crashes and IO.exit.
        prefix += (
            f"let __pt_seen as List[List[Int]] be [{table}]. "
            "function __pt_hit(i as Int) as Void "
            f"if __pt_seen[i / {CHUNK}][i % {CHUNK}] == 0 then "
            f"set __pt_seen[i / {CHUNK}][i % {CHUNK}] to 1. "
            f'{call}({quote(self.data.replace(os.sep, "/"))}, "{file_id}:" + to_text(i) + "\\n"). '
            "end end "
        )
        edits = [(0, 0, prefix)]
        for i, p in enumerate(points):
            code = f"__pt_hit({i}). "
            if p.kind == "branch" and p.implicit:
                code = f"else {code}"
            elif p.kind != "statement":
                code = " " + code
            edits.append((p.offset, p.offset, code))
        return edits

    def _write(self, target, text, edits):
        # A BOM is not legal POORIA, so offset 0 is always a safe place.
        out, last, notes = [], 0, {}
        line, line_start, grown = 1, 0, 0
        for start, end, code in sorted(edits, key=lambda e: e[:2]):  # insertions first
            chunk = text[last:start]
            out.append(chunk)
            breaks = chunk.count("\n")
            if breaks:
                line += breaks
                line_start = last + chunk.rindex("\n") + 1
                grown = 0
            column = start - line_start + grown
            notes.setdefault(line, []).append((column, len(code) - (end - start)))
            grown += len(code) - (end - start)
            out.append(code)
            last = end
        out.append(text[last:])
        write_source(target, "".join(out))
        self.inserted[target] = notes

    # ---- packages

    def _packages(self, directory):
        """Give shadow files the packages the originals see, plus `testing`."""
        root = find_root(directory)
        shadow_root = self.place(root) if root else self.dir
        packages = os.path.join(shadow_root, ".pooria", "packages")
        if os.path.isdir(packages):
            return
        os.makedirs(packages)
        installed = os.path.join(root, ".pooria", "packages") if root else ""
        if root:
            for name in ("pooria.json", "pooria.lock"):
                if os.path.isfile(os.path.join(root, name)):
                    shutil.copy(os.path.join(root, name), shadow_root)
        else:
            with open(os.path.join(shadow_root, "pooria.json"), "w") as f:
                json.dump({"name": "shadow", "version": "0.0.0"}, f)
        for name in sorted(os.listdir(installed)) if os.path.isdir(installed) else []:
            source, target = os.path.join(installed, name), os.path.join(packages, name)
            try:
                os.symlink(source, target, target_is_directory=True)
            except OSError:  # Windows without the symlink privilege
                shutil.copytree(source, target)
        if not os.path.exists(os.path.join(packages, "testing")):
            install_library(packages)

    # ---- diagnostics

    def original(self, path):
        path = os.path.normpath(path)
        if path in self.sources:
            return self.sources[path]
        for candidate in self.sources:  # the compiler may omit nothing but "./"
            if os.path.realpath(path) == candidate:
                return self.sources[candidate]
        if path.startswith(self.dir + os.sep):
            return os.sep + os.path.relpath(path, self.dir)
        return path

    def explain(self, text, root):
        """Rewrite shadow paths and columns in compiler output."""
        # Errors in the generated driver are only news when nothing else is wrong.
        real = [x for x in text.splitlines(True) if "__pt_driver.pooria" not in x]
        if any(": error:" in x for x in real):
            text = "".join(real)

        def location(m):
            shadow = os.path.normpath(m[1])
            line, column = int(m[2]), int(m[3])
            real = column
            for at, length in self.inserted.get(shadow, {}).get(line, ()):
                if column - 1 >= at + max(length, 0):
                    real -= length
            return f"{relative(self.original(shadow), root)}:{line}:{max(real, 1)}:"

        text = re.sub(r"(" + re.escape(self.dir) + r"[^\n:]*):(\d+):(\d+):", location, text)
        return re.sub(re.escape(self.dir) + r"[^\s:'\"]*",
                      lambda m: relative(self.original(m[0]), root), text)


def relative(path, root):
    rel = os.path.relpath(path, root)
    return (path if rel.startswith("..") else rel).replace(os.sep, "/")


def install_library(packages_dir):
    """Copy the bundled `testing` package below a .pooria/packages directory."""
    target = os.path.join(packages_dir, "testing", __version__)
    if os.path.isdir(target):
        shutil.rmtree(target)
    os.makedirs(target)
    library = resources.files("pooria_test").joinpath("lib").joinpath("testing")
    for name in ("pooria.json", "testing.pooria"):  # also works from a .pyz archive
        with open(os.path.join(target, name), "wb") as f:
            f.write(library.joinpath(name).read_bytes())
    return target
