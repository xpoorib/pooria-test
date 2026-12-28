"""Runs `bench_*` functions and compares results against a saved baseline.

Each benchmark is calibrated until one sample takes `sample_time`, then
`samples` samples are measured with the VM's monotonic clock. Benchmarks run
strictly one at a time, uninstrumented.
"""

import json
import os
import platform
import statistics
import time

from . import __version__
from .driver import generate
from .runner import FileRun, Report, compiler_version


class BenchRun(FileRun):
    track = False

    def __init__(self, tf, options, workspace, samples, sample_time):
        super().__init__(tf, options, workspace)
        self.samples, self.sample_time = samples, sample_time
        self.measured = {}

    def source(self, planned, marker, first_case):
        return generate(planned, marker, first_case,
                        bench={"sample": repr(self.sample_time), "samples": self.samples})

    def on_samples(self, event):
        per_call = [s / event["iterations"] for s in event["seconds"]]
        self.measured[event["test"]] = {
            "id": f"{self.tf.rel}::{event['test']}",
            "iterations": event["iterations"], "samples": len(per_call),
            "min": min(per_call), "median": statistics.median(per_call),
            "mean": statistics.fmean(per_call), "max": max(per_call),
            "stddev": statistics.stdev(per_call) if len(per_call) > 1 else 0.0,
        }


def run(files, options, workspace, samples=20, sample_time=0.01, on_file=None):
    started = time.monotonic()
    version = compiler_version(options.pooria)
    results, measured, not_run = [], [], []
    for tf in files:
        if not (tf.error or tf.tests):
            continue
        job = BenchRun(tf, options, workspace, samples, sample_time)
        found = job.run()
        # a benchmark without samples did not measure anything: never "passed"
        for r in found:
            if r.status == "passed" and r.name not in job.measured:
                r.status, r.message = "error", "no samples were recorded"
        good = {r.name for r in found if r.status == "passed"}
        mine = [m for name, m in job.measured.items() if name in good]
        results += found
        measured += mine
        names = {r.name for r in found}
        not_run += [t.id for t in tf.tests if t.name not in names]
        if on_file:
            on_file(tf, found, mine)
        if job.stop.is_set():
            break
    report = Report(results, time.monotonic() - started, options.seed, version, not_run=not_run)
    return report, {
        "schema": "pooria-test/benchmarks@1",
        "tool": {"name": "pooria-test", "version": __version__}, "compiler": version,
        "machine": {"system": platform.system(), "arch": platform.machine(),
                    "cpus": os.cpu_count()},
        "unit": "seconds per call", "benchmarks": measured,
    }


def load_baseline(path):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict) or data.get("schema") != "pooria-test/benchmarks@1":
        raise ValueError(f"{path} is not a pooria-test benchmark file")
    return data


def compare(current, baseline, max_regression):
    """[(id, percent change of the median, regressed)] plus ids missing from either side."""
    before = {b["id"]: b for b in baseline["benchmarks"]}
    rows = []
    for b in current["benchmarks"]:
        old = before.pop(b["id"], None)
        if old and old["median"] > 0:
            change = 100.0 * (b["median"] / old["median"] - 1)
            rows.append((b["id"], round(change, 1), change > max_regression))
        else:
            rows.append((b["id"], None, False))
    return rows, sorted(before)


def time_text(seconds):
    for unit, scale in (("s", 1), ("ms", 1e3), ("us", 1e6)):
        if seconds * scale >= 1:
            return f"{seconds * scale:.2f} {unit}"
    return f"{seconds * 1e9:.1f} ns"
