"""Finds test files, reads their directives and plans what to run."""

import fnmatch
import os
import re
import shlex
from dataclasses import dataclass, field

from .syntax import SourceError, parse, read_source

SKIP_DIRS = {"node_modules", "dist", "build", "target", "vendor", "__pycache__", "__snapshots__"}
TEST_FILES = ("*_test.pooria", "test_*.pooria")
BENCH_FILES = ("*_bench.pooria",)
HOOKS = ("setup_all", "teardown_all", "setup_each", "teardown_each")
FILE_DIRECTIVES = {"suite", "serial", "service", "substitute"}
TEST_DIRECTIVES = {"skip", "tag", "timeout", "raises", "xfail", "params"}
FIXTURE_DIRECTIVES = {"scope"}
DIRECTIVE = re.compile(r"^\s*#\s*@([A-Za-z_]+)\b[ \t]*(.*?)\s*$")
BUILTIN_FIXTURES = {"tmp_dir": "Text"}


class PlanError(Exception):
    """A mistake in a test file's declarations; reported, never ignored."""

    def __init__(self, message, line=1):
        super().__init__(message)
        self.line = line


@dataclass
class Service:
    name: str
    file: str
    ready: str
    line: int


@dataclass
class Fixture:
    name: str
    params: list
    returns: str
    scope: str
    teardown: bool
    line: int


@dataclass
class Test:
    file: str  # path relative to the root, "/" separated
    name: str
    line: int
    end_line: int
    params: list = field(default_factory=list)
    suite: str = ""
    tags: list = field(default_factory=list)
    skip: str | None = None
    xfail: str | None = None
    timeout: float | None = None
    raises: tuple | None = None  # (kind or None, message part or None)
    cases: str | None = None  # name of the function that lists the cases
    only: set | None = None  # case indexes selected by id
    bench: bool = False

    @property
    def id(self):
        return f"{self.file}::{self.name}"


@dataclass
class TestFile:
    path: str
    rel: str
    module: object = None
    tests: list = field(default_factory=list)
    fixtures: dict = field(default_factory=dict)
    hooks: set = field(default_factory=set)
    services: list = field(default_factory=list)
    substitutes: list = field(default_factory=list)  # [(target, replacement, line)]
    serial: bool = False
    script: bool = False  # no test functions: the whole program is one test
    error: str | None = None
    error_line: int = 1


def parse_duration(text, line=1):
    m = re.fullmatch(r"(\d+(?:\.\d+)?)(ms|s|m)?", text.strip())
    if not m or float(m[1]) <= 0:
        raise PlanError(f"invalid duration {text!r} (use for example 500ms, 2s or 1m)", line)
    return float(m[1]) * {"ms": 0.001, "s": 1, "m": 60, None: 1}[m[2]]


def _parse_raises(args, line):
    m = re.fullmatch(r'([A-Za-z_]\w*)?\s*(?:"((?:[^"\\]|\\.)*)")?', args)
    if not m:
        raise PlanError('@raises takes an optional kind and message: @raises fault "part"', line)
    message = re.sub(r"\\(.)", r"\1", m[2]) if m[2] is not None else None
    return (m[1], message)


def _words(args, line):
    try:
        return shlex.split(args)
    except ValueError as e:
        raise PlanError(f"cannot read directive: {e}", line) from None


def _attached(module, fn):
    """Directives in the comment block directly above a function."""
    found, line = [], fn.line - 1
    while line in module.comments:
        m = DIRECTIVE.match(module.comments[line])
        if m:
            found.append((m[1], m[2], line))
        line -= 1
    return found[::-1]


def load(path, root, bench=False):
    """Parse one file into a TestFile. Declaration mistakes become `.error`."""
    rel = os.path.relpath(path, root).replace(os.sep, "/")
    tf = TestFile(os.path.abspath(path), rel)
    try:
        tf.module = parse(read_source(path))
        _plan(tf, bench)
    except (SourceError, PlanError) as e:
        tf.error, tf.error_line, tf.tests = str(e), e.line, []
    except OSError as e:
        tf.error = f"cannot read file: {e.strerror}"
    return tf


def _plan(tf, bench):
    mod = tf.module
    prefix = "bench_" if bench else "test_"
    suites, used = [], set()

    for line, text in sorted(mod.comments.items()):
        m = DIRECTIVE.match(text)
        if not m or m[1] not in FILE_DIRECTIVES:
            continue
        used.add(line)
        name, args = m[1], m[2]
        if name == "suite":
            suites.append((line, args))
        elif name == "serial":
            tf.serial = True
        elif name == "service":
            w = _words(args, line)
            if len(w) != 4 or w[2] != "ready" or not re.fullmatch(r"[A-Za-z_]\w*", w[0]):
                raise PlanError('usage: @service NAME file.pooria ready "regex"', line)
            try:
                re.compile(w[3])
            except re.error as e:
                raise PlanError(f"@service ready pattern: {e}", line) from None
            tf.services.append(Service(w[0], w[1], w[3], line))
        else:
            w = _words(args, line)
            if len(w) != 2:
                raise PlanError("usage: @substitute <module or file.pooria> <replacement.pooria>", line)
            tf.substitutes.append((w[0], w[1], line))

    functions = {}
    for fn in mod.functions:
        if fn.name in functions:
            raise PlanError(f"function '{fn.name}' is declared twice", fn.line)
        functions[fn.name] = fn

    for fn in mod.functions:
        directives = [d for d in _attached(mod, fn) if d[0] not in FILE_DIRECTIVES]
        used.update(d[2] for d in directives)
        is_test = fn.name.startswith(("test_", "bench_"))
        is_fixture = fn.name.startswith("fixture_")
        allowed = TEST_DIRECTIVES if is_test else FIXTURE_DIRECTIVES if is_fixture else set()
        for name, _, line in directives:
            if name not in allowed:
                raise PlanError(f"@{name} does not apply to function '{fn.name}'", line)
        if is_test or is_fixture or fn.name in HOOKS:
            if fn.generic:
                raise PlanError(f"'{fn.name}' cannot be generic", fn.line)
        if fn.name in HOOKS:
            if fn.params:
                raise PlanError(f"{fn.name} takes no parameters", fn.line)
            tf.hooks.add(fn.name)
        elif is_fixture:
            _add_fixture(tf, fn, directives, functions)
        elif is_test and fn.name.startswith(prefix):
            tf.tests.append(_make_test(tf, fn, directives, suites, functions, bench))

    for line, text in mod.comments.items():
        m = DIRECTIVE.match(text)
        if m and line not in used and m[1] in TEST_DIRECTIVES | FIXTURE_DIRECTIVES:
            raise PlanError(f"@{m[1]} must be directly above a test or fixture function", line)

    _check_fixtures(tf)
    if not tf.tests and not bench and not any(
        n.startswith(("test_", "bench_")) for n in functions
    ):
        tf.script = True
        tf.tests = [Test(tf.rel, "<script>", 1, 1, suite=suites[0][1] if suites else "")]


def _add_fixture(tf, fn, directives, functions):
    name = fn.name[len("fixture_"):]
    if name in ("each", "all"):
        raise PlanError(f"a fixture cannot be named '{name}' (teardown_{name} is a hook)", fn.line)
    if fn.returns in (None, "Void"):
        raise PlanError(f"{fn.name} must return a value", fn.line)
    scope = "test"
    for _, args, line in directives:
        if args not in ("test", "module"):
            raise PlanError("@scope must be 'test' or 'module'", line)
        scope = args
    down = functions.get("teardown_" + name)
    if down:
        if len(down.params) != 1 or down.params[0][1] not in (fn.returns, "Any"):
            raise PlanError(f"{down.name} must take exactly one {fn.returns} parameter", down.line)
    tf.fixtures[name] = Fixture(name, fn.params, fn.returns, scope, bool(down), fn.line)


def _make_test(tf, fn, directives, suites, functions, bench):
    t = Test(tf.rel, fn.name, fn.line, fn.end_line, list(fn.params), bench=bench)
    for line, name in suites:
        if line < fn.line:
            t.suite = name
    for name, args, line in directives:
        if name == "skip":
            t.skip = args or "skipped"
        elif name == "xfail":
            t.xfail = args or "expected failure"
        elif name == "tag":
            if not args:
                raise PlanError("@tag needs at least one name", line)
            t.tags += re.split(r"[\s,]+", args)
        elif name == "timeout":
            t.timeout = parse_duration(args, line)
        elif name == "raises":
            t.raises = _parse_raises(args, line)
        elif name == "params":
            if bench:
                raise PlanError("@params is not supported on benchmarks", line)
            source = functions.get(args)
            if not source:
                raise PlanError(f"@params: no function named '{args}'", line)
            if source.params or not (source.returns or "").startswith("List["):
                raise PlanError(f"@params: {args} must take no parameters and return a List", line)
            t.cases = args
    return t


def fixture_params(tf, test):
    """Split parameters into (case parameters, fixture parameters)."""
    known = {**BUILTIN_FIXTURES, **{n: f.returns for n, f in tf.fixtures.items()}}
    cases = [p for p in test.params if test.cases and p[0] not in known]
    return cases, [p for p in test.params if p not in cases]


def _check_fixtures(tf):
    known = {**BUILTIN_FIXTURES, **{n: f.returns for n, f in tf.fixtures.items()}}

    def check(params, owner, line):
        for name, kind in params:
            if name not in known:
                raise PlanError(f"{owner}: no fixture_{name} for parameter '{name}'", line)
            if kind not in (known[name], "Any"):
                raise PlanError(
                    f"{owner}: parameter '{name}' is {kind} but the fixture returns {known[name]}",
                    line)

    for t in tf.tests:
        cases, fixtures = fixture_params(tf, t)
        if t.cases and not cases:
            raise PlanError(f"{t.name} has @params but no parameter to receive a case", t.line)
        check(fixtures, t.name, t.line)
    for f in tf.fixtures.values():
        check(f.params, "fixture_" + f.name, f.line)
        for name, _ in f.params:
            dep = tf.fixtures.get(name)
            if f.scope == "module" and (dep.scope if dep else "test") == "test":
                raise PlanError(
                    f"module-scoped fixture_{f.name} cannot use test-scoped '{name}'", f.line)

    def visit(name, trail):
        if name in trail:
            raise PlanError("fixture cycle: " + " -> ".join([*trail, name]),
                            tf.fixtures[name].line)
        if name in tf.fixtures:
            for dep, _ in tf.fixtures[name].params:
                visit(dep, [*trail, name])

    for name in tf.fixtures:
        visit(name, [])


# ---- finding and selecting -----------------------------------------------

def walk(top):
    """Yield every .pooria file below a directory, skipping hidden and vendored trees."""
    for base, dirs, files in os.walk(top):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in SKIP_DIRS)
        for name in sorted(files):
            if name.endswith(".pooria") and not name.startswith("."):
                yield os.path.join(base, name)


def is_test_file(path, bench=False):
    patterns = TEST_FILES + BENCH_FILES if bench else TEST_FILES
    return any(fnmatch.fnmatch(os.path.basename(path), p) for p in patterns)


def collect(targets, root, bench=False):
    """Load the test files named by paths or ids (`file::test`, `file::test[3]`)."""
    files, selected, order = {}, {}, []
    for target in targets or ["."]:
        path, _, test_id = target.partition("::")
        full = os.path.abspath(os.path.join(root, path))
        if os.path.isdir(full):
            if test_id:
                raise PlanError(f"'{target}': a test id needs a file, not a directory")
            found = [p for p in walk(full) if is_test_file(p, bench)]
        elif os.path.isfile(full):
            found = [full]
        else:
            raise PlanError(f"no such file or directory: {path}")
        for p in found:
            if p not in files:
                files[p] = load(p, root, bench)
                order.append(p)
                selected[p] = [] if test_id else None
            if not test_id:
                selected[p] = None
            elif selected[p] is not None:
                selected[p].append((test_id, target))
    for p, wanted in selected.items():
        if wanted is not None and not files[p].error:
            _select_ids(files[p], wanted)
    result = [files[p] for p in sorted(order)]
    if bench:  # a test file without benchmarks is not interesting here
        result = [f for f in result if f.error or f.tests]
    return result


def _select_ids(tf, wanted):
    by_name = {t.name: t for t in tf.tests}
    keep = {}
    for test_id, target in wanted:
        m = re.fullmatch(r"(.+?)(?:\[(\d+)\])?", test_id)
        t = by_name.get(m[1])
        if not t or (m[2] is not None and not t.cases):
            raise PlanError(f"no such test: {target}")
        if m[2] is None:
            keep[t.name] = None
        elif keep.get(t.name, set()) is not None:
            keep.setdefault(t.name, set()).add(int(m[2]))
    tf.tests = [t for t in tf.tests if t.name in keep]
    for t in tf.tests:
        t.only = keep[t.name]


def filter_tests(files, keyword=None, tags=(), not_tags=()):
    """Narrow in place by name and tag; returns how many tests were deselected."""
    dropped = 0
    for tf in files:
        kept = []
        for t in tf.tests:
            label = f"{t.id} {t.suite}".lower()
            ok = not keyword or _match_keyword(keyword, label)
            ok = ok and (not tags or bool(set(tags) & set(t.tags)))
            ok = ok and not (set(not_tags) & set(t.tags))
            if ok:
                kept.append(t)
        dropped += len(tf.tests) - len(kept)
        tf.tests = kept
    return dropped


def _match_keyword(expression, label):
    """`a b` needs both words, `a,b` needs either, `!a` excludes."""
    def word(w):
        return w[1:].lower() not in label if w.startswith("!") else w.lower() in label
    return any(all(word(w) for w in part.split()) for part in expression.split(",") if part.strip())
