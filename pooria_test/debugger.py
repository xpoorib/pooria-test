"""Runs a single test under pordbg, the POORIA debugger.

The debugger needs the original files, so nothing is instrumented: a small
driver in .pooria-test/debug/ imports the real test file.
"""

import json
import os
import re
import shutil
import subprocess

from .discovery import PlanError
from .driver import generate
from .runner import SetupError
from .shadow import find_root, import_graph
from .syntax import write_source


def find_debugger(explicit=None):
    choice = explicit or os.environ.get("POORIA_DBG") or "pordbg"
    found = shutil.which(choice)
    if not found:
        raise SetupError(f"debugger not found: {choice} (build it from xpoorib/pooria-debugger, "
                         "then use --pordbg or POORIA_DBG)")
    return os.path.abspath(found)


def library_missing(tf):
    """The first file that uses `testing` but cannot resolve it outside the runner."""
    for path, mod in import_graph(tf.path).items():
        if mod and any(u.name == "testing" for u in mod.uses):
            root = find_root(os.path.dirname(path))
            if not root or not os.path.isdir(os.path.join(root, ".pooria", "packages", "testing")):
                return path
    return None


def prepare(tf, root):
    """Write the debug driver; returns (driver path, breakpoint spec)."""
    if tf.error:
        raise PlanError(f"{tf.rel}:{tf.error_line}: {tf.error}")
    if tf.substitutes or tf.services:
        raise PlanError("@substitute and @service only work under `pooria-test run`; "
                        "the debugger runs the original program")
    if len(tf.tests) != 1:
        raise PlanError("debug takes exactly one test, for example tests/math_test.pooria::test_add")
    test = tf.tests[0]
    first = min((line for _, line in tf.module.statements
                 if test.line <= line <= test.end_line), default=1)
    if library_missing(tf):
        raise PlanError("`use testing.` cannot be resolved without the runner; "
                        "run `pooria-test init` once in this project")
    spec = f"{tf.path}:{first}"
    if tf.script:
        return tf.path, spec
    name = os.path.splitext(os.path.basename(tf.path))[0]
    if not re.fullmatch(r"[A-Za-z_]\w*", name):
        raise PlanError(f"rename {tf.rel}: a debugged file must have an importable name")
    folder = os.path.join(root, ".pooria-test", "debug")
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(root, ".pooria-test", ".gitignore"), "w") as f:
        f.write("*\n")
    path = os.path.relpath(tf.path, folder).replace(os.sep, "/")
    driver = os.path.join(folder, "driver.pooria")
    write_source(driver, generate(tf, "@@pt ", subject=name, path=path, track=False))
    return driver, spec


def launch_json(driver, pordbg):
    return json.dumps({"version": "0.2.0", "configurations": [{
        "type": "pooria", "request": "launch", "name": "Debug POORIA test",
        "program": driver, "stopOnEntry": False, "pordbgPath": pordbg}]}, indent=2)


def run(pordbg, driver, spec, root, tf):
    folder, name = os.path.split(tf.path)
    env = {"PT_SEED": "1", **os.environ,
           "PT_SNAPSHOT_DIR": os.path.join(folder, "__snapshots__", os.path.splitext(name)[0])}
    return subprocess.run([pordbg, "-b", spec, driver], cwd=root, env=env).returncode
