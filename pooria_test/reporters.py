"""Terminal, JSON, JUnit XML and GitHub Actions output."""

import json
import os
import re
import sys
import xml.etree.ElementTree as ET

from . import __version__
from .runner import FAILING, STATUSES

LABELS = {"passed": "PASS", "failed": "FAIL", "error": "ERROR", "timeout": "TIMEOUT",
          "skipped": "SKIP", "xfailed": "XFAIL", "xpassed": "XPASS"}
COLORS = {"passed": "32", "failed": "31", "error": "31", "timeout": "31", "xpassed": "31",
          "skipped": "33", "xfailed": "33"}


def duration(seconds):
    if seconds < 0.001:
        return f"{seconds * 1e6:.0f}us"
    if seconds < 0.0995:
        return f"{seconds * 1000:.1f}ms"
    return f"{seconds:.2f}s"


class Terminal:
    def __init__(self, stream=None, verbose=False, quiet=False, color=None):
        self.stream = stream or sys.stdout
        self.verbose, self.quiet = verbose, quiet
        if color is None:
            color = self.stream.isatty() and "NO_COLOR" not in os.environ
        self.color = color
        self.sources = {}

    def paint(self, text, code):
        return f"\x1b[{code}m{text}\x1b[0m" if self.color else text

    def line(self, text=""):
        encoding = self.stream.encoding or "utf-8"
        print(text.encode(encoding, "replace").decode(encoding), file=self.stream, flush=True)

    def file_done(self, tf, results, seconds):
        if self.quiet or not results:
            return
        bad = sum(r.status in FAILING for r in results)
        good = sum(r.status == "passed" for r in results)
        label = self.paint("FAIL", "31") if bad else self.paint(
            "PASS", "32") if good else self.paint("SKIP", "33")
        self.line(f"{label}  {tf.rel}  {good}/{len(results)} passed  {duration(seconds)}")
        for r in results:
            if self.verbose or r.status != "passed":
                note = f"  ({r.message.splitlines()[0]})" if (
                    r.message and r.status in ("skipped", "xfailed", "xpassed")) else ""
                self.line(f"  {self.paint(LABELS[r.status], COLORS[r.status]):<5} {r.name}"
                          f"  {duration(r.seconds)}{note}")

    def excerpt(self, root, r):
        if r.file not in self.sources:
            try:
                with open(os.path.join(root, r.file), encoding="utf-8", errors="replace") as f:
                    self.sources[r.file] = f.read().split("\n")
            except OSError:
                self.sources[r.file] = []
        lines = self.sources[r.file]
        out = []
        for n in range(max(1, r.line - 1), min(len(lines), r.line + 1) + 1):
            out.append(f"  {'>' if n == r.line else ' '} {n:>4} | {lines[n - 1].rstrip()}")
        return out

    def summary(self, report, root):
        for r in report.results:
            if r.status not in FAILING:
                continue
            self.line()
            self.line(self.paint(f"{LABELS[r.status]} {r.id}", "1;31"))
            self.line(f"  at {r.file}:{r.line}" + (f"  case: {r.case}" if r.case else ""))
            for text in self.excerpt(root, r):
                self.line(text)
            for text in r.message.splitlines():
                self.line("  " + text)
            if r.output.strip():
                self.line("  output:")
                for text in r.output.rstrip("\n").splitlines()[-40:]:
                    self.line("    | " + text)
        self.line()
        parts = [self.paint(f"{report.count(s)} {s}", COLORS[s])
                 for s in STATUSES if report.count(s)]
        if report.not_run:
            parts.append(self.paint(f"{len(report.not_run)} not run", "31"))
        if report.deselected:
            parts.append(f"{report.deselected} deselected")
        self.line(", ".join(parts or ["nothing ran"]) + f"  in {duration(report.seconds)}"
                  f"  (seed {report.seed}, pooria {report.compiler})")


def as_json(report, root):
    return {
        "schema": "pooria-test/results@1",
        "tool": {"name": "pooria-test", "version": __version__},
        "compiler": report.compiler, "root": root, "seed": report.seed,
        "ok": report.ok, "seconds": report.seconds,
        "summary": {**{s: report.count(s) for s in STATUSES}, "total": len(report.results),
                    "not_run": len(report.not_run), "deselected": report.deselected},
        "not_run": report.not_run,
        "tests": [r.as_dict() for r in report.results],
    }


def _xml(text):
    """Drop characters XML 1.0 cannot represent."""
    return re.sub("[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]", "\ufffd", text)


def as_junit(report):
    files = {}
    for r in report.results:
        files.setdefault(r.file, []).append(r)
    never = {}
    for test_id in report.not_run:
        name, _, test = test_id.partition("::")
        files.setdefault(name, [])
        never.setdefault(name, []).append(test)

    def counts(results, missing):
        return {"tests": str(len(results) + missing),
                "failures": str(sum(r.status in ("failed", "xpassed") for r in results)),
                "errors": str(sum(r.status in ("error", "timeout") for r in results)),
                "skipped": str(sum(r.status in ("skipped", "xfailed") for r in results) + missing),
                "time": f"{sum(r.seconds for r in results):.6f}"}

    root = ET.Element("testsuites", name="pooria-test",
                      **counts(report.results, len(report.not_run)))
    for name, results in sorted(files.items()):
        missing = never.get(name, [])
        suite = ET.SubElement(root, "testsuite", name=name, **counts(results, len(missing)))
        base = re.sub(r"\.pooria$", "", name).replace("/", ".")
        for r in results:
            case = ET.SubElement(suite, "testcase", name=_xml(r.name), file=name, line=str(r.line),
                                 classname=_xml(f"{base}.{r.suite}" if r.suite else base),
                                 time=f"{r.seconds:.6f}")
            first = _xml(r.message.splitlines()[0]) if r.message else r.status
            detail = _xml(f"{r.file}:{r.line}\n{r.message}")
            if r.status in ("failed", "xpassed"):
                ET.SubElement(case, "failure", message=first,
                              type=r.kind or r.status).text = detail
            elif r.status in ("error", "timeout"):
                ET.SubElement(case, "error", message=first, type=r.kind or r.status).text = detail
            elif r.status in ("skipped", "xfailed"):
                ET.SubElement(case, "skipped", message=first)
            if r.output:
                ET.SubElement(case, "system-out").text = _xml(r.output)
        for test in missing:
            case = ET.SubElement(suite, "testcase", name=test, classname=base, file=name, time="0")
            ET.SubElement(case, "skipped", message="not run")
    ET.indent(root)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


def write_text(path, text):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def write_json(path, data):
    write_text(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def _escape(text, prop=False):
    text = text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    return text.replace(":", "%3A").replace(",", "%2C") if prop else text


def github(report, terminal, coverage=None):
    """Annotations on stdout and a table in the job summary."""
    prefix = os.environ.get("PT_GITHUB_PREFIX", "")  # when tests run in a subdirectory
    for r in report.results:
        if r.status in FAILING:
            terminal.line(f"::error file={_escape(prefix + r.file, True)},line={r.line},"
                          f"title={_escape(r.id, True)}::{_escape(r.message or r.status)}")
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    out = [f"### POORIA Test: {'passed' if report.ok else 'failed'}", "",
           "| " + " | ".join([*STATUSES, "not run"]) + " |",
           "|" + " --- |" * (len(STATUSES) + 1),
           "| " + " | ".join(str(report.count(s)) for s in STATUSES)
           + f" | {len(report.not_run)} |", ""]
    out += [f"- `{r.id}` ({r.status}, line {r.line})" for r in report.results
            if r.status in FAILING][:50]
    if coverage:
        t = coverage["totals"]
        out += ["", f"Coverage: {t['statements']['percent']}% of statements, "
                    f"{t['branches']['percent']}% of branches"]
    with open(path, "a", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")
