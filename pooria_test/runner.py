"""Runs planned tests in real `por` processes and judges the results.

One process runs one file. A process that hangs, crashes or exits early is
charged to the test it was running, and a new process continues with the
rest. A test only counts as passed when its own `end` event arrived.
"""

import os
import queue
import re
import secrets
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field, replace

from .discovery import PlanError
from .driver import generate, parse_event
from .shadow import SUBJECT, Shadow
from .syntax import write_source

FAILING = ("failed", "error", "timeout", "xpassed")
STATUSES = ("passed", *FAILING, "skipped", "xfailed")
OUTPUT_LIMIT = 256 * 1024  # captured per test
SKIP_MARK = "@@pt-skip:"


@dataclass
class Options:
    por: str
    root: str
    timeout: float = 30.0
    jobs: int = 1
    fail_fast: bool = False
    isolate: bool = False
    update_snapshots: bool = False
    seed: int = 1
    property_runs: int = 100
    keep: bool = False


@dataclass
class Result:
    id: str
    file: str
    name: str
    status: str
    suite: str = ""
    tags: list = field(default_factory=list)
    case: str | None = None
    seconds: float = 0.0
    line: int = 0  # where it failed, or where the test is declared
    kind: str = ""  # error kind of the first failure
    message: str = ""
    output: str = ""

    def as_dict(self):
        return asdict(self)


class SetupError(Exception):
    """The toolchain itself is unusable (no compiler, for example)."""


def find_compiler(explicit=None):
    choice = explicit or os.environ.get("POORIA_POR")
    if choice:
        found = shutil.which(choice)
        if not found:
            raise SetupError(f"POORIA compiler not found or not executable: {choice}")
    else:
        found = shutil.which("por")
        if not found:
            raise SetupError("no POORIA compiler: put `por` on PATH, set POORIA_POR, or pass --por")
    return os.path.abspath(found)


def compiler_version(por):
    try:
        done = subprocess.run([por, "version"], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise SetupError(f"cannot run {por}: {e}") from None
    if done.returncode != 0 or not done.stdout.startswith("pooria "):
        raise SetupError(f"{por} does not look like the POORIA compiler")
    return done.stdout.split()[1]


# ---- processes -------------------------------------------------------------

class Process:
    """A child process whose output is read without ever blocking the caller."""

    def __init__(self, argv, cwd, env):
        extra = {"start_new_session": True} if os.name == "posix" else {}
        self.child = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE, **extra)
        self.lines = queue.Queue(maxsize=256)
        self.stderr = b""
        self.dead = False
        self.threads = [threading.Thread(target=self._stdout, daemon=True),
                        threading.Thread(target=self._stderr, daemon=True)]
        for t in self.threads:
            t.start()

    def _stdout(self):
        rest = b""
        while chunk := self.child.stdout.read1(65536):
            *lines, rest = (rest + chunk).split(b"\n")
            if len(rest) > OUTPUT_LIMIT * 4:
                lines, rest = [*lines, rest], b""
            for line in lines:
                self._put(line.decode("utf-8", "replace") + "\n")
        if rest:
            self._put(rest.decode("utf-8", "replace"))
        self._put(None)

    def _put(self, item):
        while not self.dead:
            try:
                return self.lines.put(item, timeout=0.2)
            except queue.Full:
                continue

    def _stderr(self):
        while chunk := self.child.stderr.read1(65536):
            if len(self.stderr) < OUTPUT_LIMIT:
                self.stderr += chunk

    def next_line(self, deadline):
        """The next line, None at the end of output; raises queue.Empty at the deadline."""
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise queue.Empty
        return self.lines.get(timeout=remaining)

    def errors(self):
        self.threads[1].join(timeout=2)
        return self.stderr.decode("utf-8", "replace")

    def stop(self):
        self.dead = True
        if self.child.poll() is None:
            try:
                if os.name == "posix":
                    os.killpg(self.child.pid, signal.SIGKILL)
                else:
                    self.child.kill()
            except (ProcessLookupError, PermissionError):
                pass
        self.child.wait()
        for t in self.threads:
            t.join(timeout=2)
        for stream in (self.child.stdout, self.child.stderr):
            stream.close()

    def exit_text(self):
        code = self.child.wait()
        if code < 0:
            try:
                return f"was killed by {signal.Signals(-code).name}"
            except ValueError:
                return f"was killed by signal {-code}"
        return f"exited with code {code}"


# ---- one file --------------------------------------------------------------

class FileRun:
    track = True  # record the current line of the test file

    def __init__(self, tf, options, workspace, coverage=None, stop=None):
        self.tf, self.options, self.stop = tf, options, stop or threading.Event()
        self.shadow = Shadow(tempfile.mkdtemp(prefix="run-", dir=workspace), coverage)
        self.results = []
        self.services = []
        self.reported = set()

    def result(self, test, status, case_id=None, **details):
        details.setdefault("line", test.line)
        name = case_id or test.name
        r = Result(f"{self.tf.rel}::{name}", self.tf.rel, name, status, test.suite,
                   list(test.tags), **details)
        self.results.append(r)
        self.reported.add(name)
        if r.status in FAILING and self.options.fail_fast:
            self.stop.set()
        return r

    def file_error(self, message, line=1, part="<load>", output=""):
        """A failure that belongs to the file and not to any single test."""
        self.results.append(Result(f"{self.tf.rel}::{part}", self.tf.rel, part, "error",
                                   line=line, message=message, output=output))
        if self.options.fail_fast:
            self.stop.set()

    def environment(self):
        stem = os.path.splitext(os.path.basename(self.tf.path))[0]
        env = {k: v for k, v in os.environ.items() if not k.startswith("PT_")}
        snapshots = os.path.join(os.path.dirname(self.tf.path), "__snapshots__")
        env.update(PT_SNAPSHOT_DIR=os.path.join(snapshots, stem),
                   PT_UPDATE_SNAPSHOTS="1" if self.options.update_snapshots else "0",
                   PT_SEED=str(self.options.seed),
                   PT_PROPERTY_RUNS=str(self.options.property_runs),
                   PT_TEST_NAME="")
        if self.options.update_snapshots:
            os.makedirs(snapshots, exist_ok=True)
        for service, _, value in self.services:
            env["PT_SERVICE_" + service.name.upper()] = value
        return env

    def spawn(self, program):
        return Process([self.options.pooria, "run", program], self.options.root, self.environment())

    def run(self):
        started = time.monotonic()
        try:
            self._run()
        finally:
            for _, process, _ in self.services:
                process.stop()
            if self.shadow.coverage:
                self.shadow.coverage.load(self.shadow.data)
            if not self.options.keep:
                shutil.rmtree(self.shadow.dir, ignore_errors=True)
        self.seconds = time.monotonic() - started
        return self.results

    def _run(self):
        tf = self.tf
        if tf.error:
            detail = self.check(tf.path)
            return self.file_error(detail or tf.error, tf.error_line)
        runnable = []
        for t in tf.tests:
            if t.skip is not None:
                self.result(t, "skipped", message=t.skip)
            else:
                runnable.append(t)
        if not runnable:
            return None
        try:
            subject = self.shadow.add_program(tf.path, subject=True, track=self.track,
                                              substitutes=tf.substitutes)
            for service in tf.services:
                self.start_service(service)
        except PlanError as e:
            return self.file_error(str(e), e.line)
        if tf.script:
            return self.run_script(subject, runnable[0])
        batches = [[t] for t in runnable] if self.options.isolate else [runnable]
        for batch in batches:
            self.run_batch(subject, batch)
        return None

    def check(self, path):
        done = subprocess.run([self.options.pooria, "check", path], capture_output=True, text=True,
                              errors="replace", cwd=self.options.root, timeout=60)
        if done.returncode == 0:
            return ""
        return done.stderr.strip().replace(path, self.tf.rel)

    # ---- services

    def start_service(self, service):
        path = os.path.normpath(os.path.join(os.path.dirname(self.tf.path), service.file))
        if not os.path.isfile(path):
            raise PlanError(f"@service {service.name}: no such file {service.file}", service.line)
        program = self.shadow.add_program(path, substitutes=self.tf.substitutes)
        process = self.spawn(program)
        entry = [service, process, ""]
        self.services.append(entry)
        deadline = time.monotonic() + self.options.timeout
        seen = []
        while True:
            try:
                line = process.next_line(deadline)
            except queue.Empty:
                raise PlanError(f"@service {service.name}: not ready after "
                                f"{self.options.timeout:g}s\n" + "".join(seen[-20:]),
                                service.line) from None
            if line is None:
                detail = self.shadow.explain(process.errors(), self.options.root)
                raise PlanError(f"@service {service.name}: {process.exit_text()} before it was "
                                f"ready\n{detail}", service.line)
            seen.append(line)
            m = re.search(service.ready, line)
            if m:
                entry[2] = (m[1] if m.re.groups else m[0]) or "ready"
                break
        # keep draining so a chatty server never blocks on a full pipe
        def drain():
            while not process.dead:
                try:
                    if process.next_line(time.monotonic() + 0.5) is None:
                        return
                except queue.Empty:
                    continue
        threading.Thread(target=drain, daemon=True).start()

    # ---- test programs without test functions (`por test` style)

    def run_script(self, program, test):
        process = self.spawn(program)
        started = time.monotonic()
        limit = test.timeout or self.options.timeout
        output, timed_out = [], False
        size = 0
        try:
            while True:
                line = process.next_line(started + limit)
                if line is None:
                    break
                size += len(line)
                if size <= OUTPUT_LIMIT:
                    output.append(line)
            process.child.wait(max(0.01, started + limit - time.monotonic()))
        except (queue.Empty, subprocess.TimeoutExpired):
            timed_out = True
            process.stop()
        seconds, text = time.monotonic() - started, "".join(output)
        errors = self.shadow.explain(process.errors(), self.options.root).strip()
        code = process.child.returncode
        process.stop()
        if timed_out:
            self.result(test, "timeout", message=f"timed out after {limit:g}s", seconds=seconds,
                        output=text)
        elif code == 0:
            self.result(test, "passed", seconds=seconds, output=text)
        else:
            m = re.match(r"pooria: uncaught error \((\w+)\): (.*?)(?=\n  at |\Z)", errors, re.S)
            kind = m[1] if m else ""
            skipped = m and m[2].startswith(SKIP_MARK)
            if skipped:
                self.result(test, "skipped", message=m[2][len(SKIP_MARK):], seconds=seconds)
                return
            line = self.error_line(errors)
            self.result(test, "failed" if kind == "assertion" else "error", kind=kind, line=line,
                        message=errors or f"the program {process.exit_text()}", seconds=seconds,
                        output=text)

    # ---- driver-based files

    def run_batch(self, subject, tests):
        """Run tests, restarting after a test that kills or hangs its process."""
        first_case, done = {}, set()
        while not self.stop.is_set():
            remaining = [t for t in tests if t.name not in done]
            if not remaining:
                return
            self.attempt(subject, remaining, first_case, done)

    def attempt(self, subject, tests, first_case, done):
        """One process. Always moves `done` or `first_case` forward."""
        marker = f"@@pt-{secrets.token_hex(8)} "
        source = self.source(replace(self.tf, tests=tests), marker, first_case)
        driver = os.path.join(os.path.dirname(subject), "__pt_driver.pooria")
        write_source(driver, source)
        process = self.spawn(driver)
        try:
            self.listen(process, marker, tests, first_case, done)
        finally:
            process.stop()

    def source(self, planned, marker, first_case):
        return generate(planned, marker, first_case)

    def on_samples(self, event):
        raise AssertionError("only benchmarks report samples")

    def listen(self, process, marker, tests, first_case, done):
        by_name = {t.name: t for t in tests}
        default = self.options.timeout
        current, case, output, size = None, None, [], 0
        stage, load_output, finished = "load", [], False
        listing, expected = None, {}  # the test whose cases are being listed; case ids due
        limit = default
        deadline = time.monotonic() + limit
        order = [t.name for t in tests]

        def settle(name):
            """The test and everything planned before it is finished."""
            done.update(order[:order.index(name) + 1])

        def give_up_on_current(status, message):
            base = by_name[current.partition("[")[0]]
            self.judge(base, current, case, limit if status == "timeout" else 0.0,
                       "".join(output), None, status, message)
            if base.cases:
                first_case[base.name] = int(current[len(base.name) + 1:-1]) + 1
                done.update(order[:order.index(base.name)])
            else:
                settle(base.name)

        def stopped(status, message, detail):
            """The process hung or died; charge whatever it was doing."""
            if current:
                give_up_on_current(status, message)
            elif listing:
                self.result(by_name[listing], status,
                            message=f"{by_name[listing].cases}(): {message}")
                settle(listing)
            elif stage in ("load", "setup_all"):
                where = "" if stage == "load" else "setup_all: "
                self.file_error(where + detail, self.error_line(detail),
                                output="".join(load_output))
                done.update(order)
            else:
                self.file_error(f"in teardown: {detail}", part="<teardown>")
                done.update(order)

        while True:
            try:
                raw = process.next_line(deadline)
            except queue.Empty:
                process.stop()
                message = f"timed out after {limit:g}s"
                return stopped("timeout", message, message)
            if raw is None:
                break
            text, event = parse_event(raw, marker)
            if text:
                size += len(text)
                if size <= OUTPUT_LIMIT:
                    (output if current else load_output).append(text)
                elif size - len(text) <= OUTPUT_LIMIT:
                    (output if current else load_output).append("\n[output truncated]\n")
            if not event:
                continue
            kind = event["event"]
            if kind == "start":
                current, case, output, size = event["test"], event["case"], [], 0
                stage = "tests"
                limit = by_name[current.partition("[")[0]].timeout or default
            elif kind == "end":
                base = by_name[current.partition("[")[0]]
                self.judge(base, current, case, event["seconds"], "".join(output),
                           event["failures"])
                if base.cases:
                    first_case[base.name] = int(current[len(base.name) + 1:-1]) + 1
                    done.update(order[:order.index(base.name)])
                else:
                    settle(base.name)
                current, limit, size = None, default, 0
                if self.stop.is_set():
                    return
            elif kind == "samples":
                self.on_samples(event)
            elif kind == "listing":
                listing, stage = event["test"], "tests"
                limit = by_name[listing].timeout or default
            elif kind == "cases":
                base, listing, limit = by_name[event["test"]], None, default
                expected[base.name] = [
                    f"{base.name}[{i}]" for i in range(event["count"])
                    if i >= first_case.get(base.name, 0) and (not base.only or i in base.only)]
                problem = "".join(f["message"] for f in event["failures"])
                wanted = base.only or set()
                if problem:
                    self.result(base, "error", message=f"{base.cases}() failed: {problem}")
                elif event["count"] == 0:
                    self.result(base, "error", message=f"{base.cases}() returned no cases")
                elif wanted and max(wanted) >= event["count"]:
                    self.result(base, "error", message=f"no case {max(wanted)}: {base.cases}() "
                                                       f"returned {event['count']}")
            elif kind == "setup_all":
                for t in tests:
                    status, message, extra = verdict(replace(t, raises=None), event["failures"])
                    self.result(t, status, message=message, output="".join(load_output), **extra)
            elif kind == "done":
                finished = True
                done.update(order)
                for f in event["failures"]:
                    self.file_error(f"{f['kind']}: {f['message']}", f["line"] or 1, "<teardown>",
                                    "".join(load_output))
            elif kind == "ready":
                stage = "setup_all"
            elif kind == "teardown":
                stage = "teardown"
            deadline = time.monotonic() + limit

        how = process.exit_text()
        if finished and process.child.returncode == 0:
            for t in tests:  # a planned test that never reported is not a pass
                for name in expected.get(t.name) or [t.name]:
                    if name not in self.reported and t.name not in self.reported:
                        self.result(t, "error", name, message="planned but never reported")
            return
        errors = self.shadow.explain(process.errors(), self.options.root).strip()
        message = f"the test process {how}" + (f"\n{errors}" if errors else "")
        stopped("error", message, errors or message)

    def error_line(self, message):
        """The line of the test file a load failure points at."""
        found = re.findall(re.escape(self.tf.rel) + r":(\d+):\d+: error:", message)
        if found:
            return int(found[0])
        # a stack trace names functions, and modules by path or import name
        here = {f.name for f in self.tf.module.all_functions} if self.tf.module else set()
        for name, line in re.findall(r"  at (.+) \(line (\d+)\)", message):
            if name in here or name == SUBJECT or name.endswith(self.tf.rel):
                return int(line)
        return 1

    # ---- verdicts

    def judge(self, test, name, case, seconds, output, failures, status=None, message=""):
        details = {"case": case, "seconds": seconds, "output": output}
        if status is None:
            status, message, extra = verdict(test, failures)
            details.update(extra)
        if test.xfail is not None:
            if status == "passed":
                status = "xpassed"
                message = f"expected to fail ({test.xfail}) but passed"
            elif status in FAILING:
                status = "xfailed"
                message = f"{test.xfail}\n{message}"
        self.result(test, status, name, message=message, **details)


def verdict(test, failures):
    """Turn the failures of one test into (status, message, details)."""
    call = [f for f in failures if f["phase"] == "call"]
    rest = [f for f in failures if f["phase"] != "call"]
    skipped = [f for f in failures if f["message"].startswith(SKIP_MARK)]
    if skipped and len(failures) == 1:
        return "skipped", skipped[0]["message"][len(SKIP_MARK):], {}
    if test.raises:
        kind, part = test.raises
        wanted = " ".join(x for x in (f"kind {kind}" if kind else "an error",
                                      f'containing "{part}"' if part else "") if x)
        if not call:
            if not rest:
                return "failed", f"expected {wanted}, but nothing was raised", {"kind": "assertion"}
        else:
            got = call[0]
            matches = (got["kind"] == kind if kind else got["kind"] != "assertion")
            if matches and (part is None or part in got["message"]):
                call = []
            else:
                call = [{**got, "message": f"expected {wanted}, got {got['kind']}: "
                                           f"{got['message']}"}]
    problems = call + rest
    if not problems:
        return "passed", "", {}
    parts = []
    for f in problems:
        text = f["message"].removeprefix("assertion failed: ")
        if f["phase"] != "call":
            text = f"in {f['phase']}: {text}"
        parts.append(text if f["kind"] == "assertion" else f"{f['kind']}: {text}")
    first = problems[0]
    status = "failed" if all(f["kind"] == "assertion" for f in problems) else "error"
    details = {"kind": first["kind"]}
    if first["line"]:
        details["line"] = first["line"]
    return status, "\n".join(parts), details


# ---- the whole run ---------------------------------------------------------

@dataclass
class Report:
    results: list
    seconds: float
    seed: int
    compiler: str
    deselected: int = 0
    not_run: list = field(default_factory=list)  # ids selected but never started

    def count(self, status):
        return sum(r.status == status for r in self.results)

    @property
    def ok(self):
        return not any(r.status in FAILING for r in self.results) and not self.not_run


def run_files(files, options, on_file=None, coverage=None):
    """Run test files; `on_file(tf, results, seconds)` is called as each finishes."""
    started = time.monotonic()
    version = compiler_version(options.pooria)
    results, stop, lock = {}, threading.Event(), threading.Lock()
    workspace = tempfile.mkdtemp(prefix="pooria-test-")

    def one(tf):
        if stop.is_set():
            return
        run = FileRun(tf, options, workspace, coverage, stop)
        found = run.run()
        with lock:
            results[tf.path] = found
            if on_file:
                on_file(tf, found, run.seconds)

    files = [f for f in files if f.error or f.tests]
    try:
        parallel = [f for f in files if not f.serial] if options.jobs > 1 else []
        if parallel:
            with ThreadPoolExecutor(options.jobs) as pool:
                for future in [pool.submit(one, f) for f in parallel]:
                    future.result()
        for tf in files:
            if tf not in parallel:
                one(tf)
    finally:
        if options.keep:
            print(f"kept generated programs in {workspace}")
        else:
            shutil.rmtree(workspace, ignore_errors=True)

    ordered = [r for f in files for r in results.get(f.path, [])]
    not_run = []
    for f in files:
        names = {r.name.partition("[")[0] for r in results.get(f.path, [])}
        not_run += [t.id for t in f.tests if t.name not in names]
    return Report(ordered, time.monotonic() - started, options.seed, version, not_run=not_run)
