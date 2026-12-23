"""Entry point of the GitHub Action: turns its inputs into a pooria-test call."""

import os
import pathlib
import shlex
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from pooria_test.cli import main  # noqa: E402

command = os.environ["PT_ACTION_COMMAND"]
extra = shlex.split(os.environ.get("PT_ACTION_ARGS", ""))
where = pathlib.Path(os.environ.get("PT_ACTION_DIRECTORY") or ".")
argv = [command]
if command in ("run", "coverage", "benchmark"):
    reports = pathlib.Path(os.environ["RUNNER_TEMP"], "pooria-test-reports")
    reports.mkdir(exist_ok=True)
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
        for kind, name in (("json", "json"), ("junit", "xml")):
            path = reports / f"{command}.{name}"
            path.unlink(missing_ok=True)
            argv += [f"--{kind}", str(path)]
            out.write(f"{kind}={path}\n")
if where != pathlib.Path("."):  # annotations need paths relative to the repository
    os.environ["PT_GITHUB_PREFIX"] = where.as_posix()
os.chdir(where)
sys.exit(main(argv + extra))
