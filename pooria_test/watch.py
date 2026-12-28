"""Polls the project and re-runs the test files a change can affect."""

import os
import time

from .discovery import SKIP_DIRS, collect
from .shadow import import_graph


def scan(root):
    """{path: (mtime, size)} for sources and snapshots."""
    found = {}
    for base, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if not d.startswith(".")
                   and (d not in SKIP_DIRS or d == "__snapshots__")]
        for name in names:
            if name.endswith((".pooria", ".snap")):
                path = os.path.join(base, name)
                try:
                    st = os.stat(path)
                except OSError:
                    continue
                found[path] = (st.st_mtime_ns, st.st_size)
    return found


def dependencies(tf):
    """Every file whose change can alter the outcome of a test file."""
    base = os.path.dirname(tf.path)
    starts = [tf.path]
    starts += [os.path.normpath(os.path.join(base, s.file)) for s in tf.services]
    starts += [os.path.normpath(os.path.join(base, fake)) for _, fake, _ in tf.substitutes]
    found = set()
    for start in starts:
        found.add(start)
        found.update(import_graph(start))
    return found


def affected(files, changed):
    out = []
    for tf in files:
        stem = os.path.splitext(os.path.basename(tf.path))[0]
        snapshots = os.path.join(os.path.dirname(tf.path), "__snapshots__", stem) + os.sep
        if dependencies(tf) & changed or any(c.startswith(snapshots) for c in changed):
            out.append(tf)
    return out


def watch(targets, root, run, interval=0.3, max_runs=None, say=print):
    """Call run(files) now and after every relevant change, until interrupted."""
    before = scan(root)
    ok = run(collect(targets, root))
    runs = 1
    while max_runs is None or runs < max_runs:
        time.sleep(interval)
        now = scan(root)
        changed = {p for p in before.keys() | now.keys() if before.get(p) != now.get(p)}
        if not changed:
            continue
        before = now
        files = affected(collect(targets, root), changed)
        names = ", ".join(sorted(os.path.relpath(p, root) for p in changed))
        if not files:
            say(f"\nchanged: {names} (no affected tests)")
            continue
        say(f"\nchanged: {names}")
        ok = run(files)
        runs += 1
    return ok
