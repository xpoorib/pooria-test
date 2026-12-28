"""The pooria-test command line."""

import argparse
import json
import os
import random
import shutil
import sys
import tempfile

from . import __version__, benchmark, coverage, debugger, reporters
from .discovery import PlanError, collect, filter_tests, parse_duration
from .runner import Options, SetupError, find_compiler, run_files
from .shadow import find_root, install_library
from .watch import watch

CONFIG = "pooria-test.json"
CONFIG_KEYS = {"paths": list, "timeout": str, "jobs": (int, str), "coverage": dict}
EXIT_CODES = "exit codes: 0 all passed, 1 failures, 2 usage error or no tests, 130 interrupted"


def load_config(root):
    path = os.path.join(root, CONFIG)
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            config = json.load(f)
    except ValueError as e:
        raise PlanError(f"{CONFIG}: {e}") from None
    if not isinstance(config, dict):
        raise PlanError(f"{CONFIG}: expected an object")
    for key, value in config.items():
        if key not in CONFIG_KEYS or not isinstance(value, CONFIG_KEYS[key]):
            raise PlanError(f"{CONFIG}: unknown or wrongly typed setting '{key}'")
    extra = set(config.get("coverage", {})) - {"source", "fail_under"}
    if extra:
        raise PlanError(f"{CONFIG}: unknown coverage setting '{sorted(extra)[0]}'")
    return config


def parser():
    top = argparse.ArgumentParser(prog="pooria-test", epilog=EXIT_CODES,
                                  description="The testing framework for POORIA.")
    top.add_argument("--version", action="version", version=f"pooria-test {__version__}")
    sub = top.add_subparsers(dest="command", required=True, metavar="command")

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("targets", nargs="*", metavar="path[::test]",
                        help="files, directories or test ids (default: the project)")
    common.add_argument("--root", default=".", help="project root; tests run with it as cwd")
    common.add_argument("--por", help="POORIA compiler (default: $POORIA_POR, then PATH)")
    common.add_argument("-k", dest="keyword", metavar="EXPR",
                        help="names to run: 'a b' both words, 'a,b' either, '!a' exclude")
    common.add_argument("--tag", action="append", default=[], help="only tests with this tag")
    common.add_argument("--not-tag", action="append", default=[], help="skip tests with this tag")

    execution = argparse.ArgumentParser(add_help=False)
    execution.add_argument("--timeout", help="per-test limit, e.g. 500ms or 10s (default 30s)")
    execution.add_argument("-x", "--fail-fast", action="store_true",
                           help="stop after the first failure")
    execution.add_argument("--seed", type=int, help="seed for property-based tests")
    execution.add_argument("--json", metavar="FILE", help="write a JSON report ('-' for stdout)")
    execution.add_argument("--junit", metavar="FILE", help="write a JUnit XML report")
    execution.add_argument("-v", "--verbose", action="store_true", help="list passing tests too")
    execution.add_argument("-q", "--quiet", action="store_true", help="only failures and totals")
    execution.add_argument("--color", choices=("auto", "always", "never"), default="auto")
    execution.add_argument("--keep", action="store_true",
                           help="keep the generated programs for inspection")

    tests = argparse.ArgumentParser(add_help=False)
    tests.add_argument("-j", "--jobs", help="files to run in parallel: a number or 'auto'")
    tests.add_argument("--isolate", action="store_true", help="run every test in its own process")
    tests.add_argument("--update-snapshots", action="store_true",
                       help="write snapshots instead of comparing them")
    tests.add_argument("--property-runs", type=int, default=100, metavar="N",
                       help="generated values per property (default 100)")

    both = [common, execution, tests]
    sub.add_parser("run", parents=both, help="run tests", epilog=EXIT_CODES)
    w = sub.add_parser("watch", parents=both, help="re-run affected tests when files change")
    w.add_argument("--interval", type=float, default=0.3, help="polling interval in seconds")
    w.add_argument("--max-runs", type=int, help="stop after this many runs")
    c = sub.add_parser("coverage", parents=both, help="run tests and measure coverage")
    c.add_argument("--source", action="append", metavar="PATH",
                   help="files or directories to measure (default: src and lib, else all)")
    c.add_argument("--fail-under", type=float, metavar="PCT",
                   help="fail when statement coverage is lower")
    c.add_argument("--coverage-json", metavar="FILE", help="write a JSON coverage report")
    c.add_argument("--lcov", metavar="FILE", help="write an LCOV tracefile")
    b = sub.add_parser("benchmark", parents=[common, execution], help="run bench_* functions")
    b.add_argument("--samples", type=int, default=20)
    b.add_argument("--sample-time", default="10ms", help="minimum time per sample")
    b.add_argument("--save", metavar="FILE", help="write the measurements as a baseline")
    b.add_argument("--compare", metavar="FILE", help="compare medians with a saved baseline")
    b.add_argument("--max-regression", type=float, default=25.0, metavar="PCT",
                   help="fail when a median is this much slower (default 25)")
    d = sub.add_parser("discover", parents=[common], help="list tests without running them")
    d.add_argument("--json", action="store_true", help="machine-readable, for editors")
    g = sub.add_parser("debug", parents=[common], help="run one test under pordbg")
    g.add_argument("--pordbg", help="debugger (default: $POORIA_DBG, then PATH)")
    g.add_argument("--launch-json", action="store_true",
                   help="print a VS Code launch configuration instead of starting pordbg")
    i = sub.add_parser("init", help="make `use testing.` resolvable for por, the LSP and pordbg")
    i.add_argument("--root", default=".")
    return top


class Session:
    def __init__(self, args):
        self.args = args
        self.root = os.path.realpath(args.root)
        if not os.path.isdir(self.root):
            raise PlanError(f"no such directory: {args.root}")
        self.config = load_config(self.root)
        self.targets = args.targets or self.config.get("paths") or ["."]

    def terminal(self):
        a = self.args
        stream = sys.stderr if a.json == "-" else sys.stdout
        return reporters.Terminal(stream, a.verbose, a.quiet,
                                  {"always": True, "never": False}.get(a.color))

    def options(self):
        a = self.args
        jobs = getattr(a, "jobs", None) or self.config.get("jobs", 1)
        if jobs == "auto":
            jobs = os.cpu_count() or 1
        try:
            jobs = int(jobs)
        except ValueError:
            raise PlanError(f"--jobs takes a number or 'auto', not {jobs!r}") from None
        runs = getattr(a, "property_runs", 100)
        if jobs < 1 or runs < 1:
            raise PlanError("--jobs and --property-runs must be at least 1")
        return Options(
            por=find_compiler(a.pooria), root=self.root,
            timeout=parse_duration(a.timeout or self.config.get("timeout", "30s")),
            jobs=jobs, fail_fast=a.fail_fast, isolate=getattr(a, "isolate", False),
            update_snapshots=getattr(a, "update_snapshots", False),
            seed=a.seed if a.seed is not None else random.randrange(1, 2**31 - 1),
            property_runs=runs, keep=a.keep)

    def select(self, files):
        a = self.args
        return filter_tests(files, a.keyword, a.tag, a.not_tag)

    def finish(self, report, terminal, measured=None, extra=None):
        a = self.args
        terminal.summary(report, self.root)
        data = reporters.as_json(report, self.root)
        if extra:
            data.update(extra)
        if a.json == "-":
            print(json.dumps(data, indent=2, ensure_ascii=False))
        elif a.json:
            reporters.write_json(a.json, data)
        if a.junit:
            reporters.write_text(a.junit, reporters.as_junit(report))
        if os.environ.get("GITHUB_ACTIONS") == "true":
            reporters.github(report, terminal, measured)


def nothing_ran(report):
    if report.results or report.not_run:
        return False
    detail = f" ({report.deselected} deselected)" if report.deselected else ""
    print(f"pooria-test: no tests found{detail}", file=sys.stderr)
    return True


def cmd_run(args):
    s = Session(args)
    options, terminal = s.options(), s.terminal()

    def run(files):
        dropped = s.select(files)
        report = run_files(files, options, terminal.file_done)
        report.deselected = dropped
        if nothing_ran(report):
            return 2
        s.finish(report, terminal)
        if options.update_snapshots:
            terminal.line("snapshots were written, not compared")
        return 0 if report.ok else 1

    if args.command == "watch":
        return watch(s.targets, s.root, run, args.interval, args.max_runs, terminal.line)
    return run(collect(s.targets, s.root))


def cmd_coverage(args):
    s = Session(args)
    options, terminal = s.options(), s.terminal()
    config = s.config.get("coverage", {})
    try:
        collector = coverage.Collector(s.root, args.source or config.get("source"))
    except ValueError as e:
        raise PlanError(str(e)) from None
    files = collect(s.targets, s.root)
    dropped = s.select(files)
    report = run_files(files, options, terminal.file_done, collector)
    report.deselected = dropped
    if nothing_ran(report):
        return 2
    summary = collector.finish()
    s.finish(report, terminal, summary, {"coverage": summary["totals"]})
    terminal.line()
    terminal.line(coverage.text_report(summary))
    if args.coverage_json:
        coverage.write(summary, args.coverage_json)
    if args.lcov:
        coverage.write(summary, args.lcov, coverage.lcov)
    floor = args.fail_under if args.fail_under is not None else config.get("fail_under")
    actual = summary["totals"]["statements"]
    if floor is not None:
        if not actual["total"]:
            terminal.line("coverage: nothing to measure, so --fail-under cannot be met")
            return 1
        if actual["percent"] < floor:
            terminal.line(f"coverage: {actual['percent']}% is below the required {floor:g}%")
            return 1
    return 0 if report.ok else 1


def cmd_benchmark(args):
    s = Session(args)
    options, terminal = s.options(), s.terminal()
    if args.samples < 2:
        raise PlanError("--samples must be at least 2")
    baseline = None
    if args.compare:
        try:
            baseline = benchmark.load_baseline(args.compare)
        except (OSError, ValueError) as e:
            raise PlanError(f"--compare: {e}") from None
    files = collect(s.targets, s.root, bench=True)
    dropped = s.select(files)
    workspace = tempfile.mkdtemp(prefix="pooria-bench-")

    def on_file(tf, found, measured):
        terminal.line(tf.rel)
        for m in measured:
            name = m["id"].partition("::")[2]
            spread = 100 * m["stddev"] / m["mean"] if m["mean"] else 0
            terminal.line(f"  {name:<32} {benchmark.time_text(m['median']):>10}/call  "
                          f"min {benchmark.time_text(m['min'])}  +/-{spread:.0f}%  "
                          f"({m['samples']} x {m['iterations']})")

    try:
        report, data = benchmark.run(files, options, workspace, args.samples,
                                     parse_duration(args.sample_time), on_file)
    finally:
        if args.keep:
            terminal.line(f"kept generated programs in {workspace}")
        else:
            shutil.rmtree(workspace, ignore_errors=True)
    report.deselected = dropped
    if nothing_ran(report):
        return 2
    code = 0 if report.ok else 1
    if baseline:
        rows, gone = benchmark.compare(data, baseline, args.max_regression)
        data["comparison"] = [{"id": i, "change_percent": c, "regressed": r} for i, c, r in rows]
        terminal.line()
        for name, change, regressed in rows:
            text = "new" if change is None else f"{change:+.1f}%"
            terminal.line(f"  {'REGRESSED' if regressed else 'ok':<9} {text:>8}  {name}")
        for name in gone:
            terminal.line(f"  {'missing':<9} {'':>8}  {name} (in the baseline, not measured now)")
        if any(r for *_, r in rows):
            code = 1
    s.finish(report, terminal, extra={"benchmarks": data})
    if args.save and report.ok:
        reporters.write_json(args.save, data)
    return code


def cmd_discover(args):
    s = Session(args)
    files = collect(s.targets, s.root)
    s.select(files)
    if args.json:
        print(json.dumps({
            "schema": "pooria-test/discovery@1", "root": s.root,
            "files": [{
                "file": f.rel, "error": f.error and {"line": f.error_line, "message": f.error},
                "serial": f.serial, "fixtures": sorted(f.fixtures),
                "tests": [{"id": t.id, "name": t.name, "line": t.line, "end_line": t.end_line,
                           "suite": t.suite, "tags": t.tags, "parameterized": bool(t.cases),
                           "skip": t.skip} for t in f.tests],
            } for f in files if f.error or f.tests]}, indent=2))
    else:
        for f in files:
            if f.error:
                print(f"{f.rel}:{f.error_line}: error: {f.error}", file=sys.stderr)
            for t in f.tests:
                print(t.id + ("[*]" if t.cases else ""))
    if any(f.error for f in files):
        return 1
    if not any(f.tests for f in files):
        print("pooria-test: no tests found", file=sys.stderr)
        return 2
    return 0


def cmd_debug(args):
    s = Session(args)
    pordbg = debugger.find_debugger(args.pooriadbg)
    files = [f for f in collect(args.targets, s.root) if f.error or f.tests]
    s.select(files)
    if len(files) != 1:
        raise PlanError("debug takes exactly one test, for example tests/math_test.pooria::test_add")
    driver, spec = debugger.prepare(files[0], s.root)
    if args.launch_json:
        print(debugger.launch_json(driver, pordbg))
        return 0
    return debugger.run(pordbg, driver, spec, s.root, files[0])


def cmd_init(args):
    start = os.path.realpath(args.root)
    if not os.path.isdir(start):
        raise PlanError(f"no such directory: {args.root}")
    root = find_root(start)
    if not root:
        root = start
        name = "".join(c if c.isalnum() else "-" for c in os.path.basename(start).lower())
        reporters.write_json(os.path.join(root, "pooria.json"),
                             {"name": name.strip("-") or "project", "version": "0.1.0"})
        print(f"created {os.path.join(root, 'pooria.json')} (packages are looked up from here)")
    target = install_library(os.path.join(root, ".pooria", "packages"))
    print(f"installed testing {__version__} in {target}")
    print("`use testing.` now also works for por run, por check, the language server and pordbg")
    print("keep .pooria/ out of version control and re-run this after a fresh clone")
    return 0


COMMANDS = {"run": cmd_run, "watch": cmd_run, "coverage": cmd_coverage,
            "benchmark": cmd_benchmark, "discover": cmd_discover, "debug": cmd_debug,
            "init": cmd_init}


def main(argv=None):
    args = parser().parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    try:
        return COMMANDS[args.command](args)
    except (PlanError, SetupError) as e:
        print(f"pooria-test: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\npooria-test: interrupted", file=sys.stderr)
        return 130
