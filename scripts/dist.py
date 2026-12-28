#!/usr/bin/env python3
"""Build the release artifacts.

    python3 scripts/dist.py [--por POR] [--tag vX.Y.Z] [--url BASE] [--out dist]

Writes to dist/:
  pooria-test.pyz          the whole CLI in one executable file
  testing-<version>.ppkg   the runtime library, packed by `por publish`
  registry/                a registry tree offering that package; its entries
                           can be copied into the official registry
  SHA256SUMS
"""

import argparse
import datetime
import hashlib
import json
import os
import pathlib
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from pooria_test import __version__  # noqa: E402

REPOSITORY = "https://github.com/xpoorib/pooria-test"
MAIN = "import sys\nfrom pooria_test.cli import main\nsys.exit(main())\n"


def build_pyz(target):
    """A zipapp with sorted entries and fixed dates: same sources, same bytes."""
    with open(target, "wb") as f:
        f.write(b"#!/usr/bin/env python3\n")
        with zipfile.ZipFile(f, "w", zipfile.ZIP_DEFLATED) as z:
            def add(name, data):
                z.writestr(zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0)), data,
                           zipfile.ZIP_DEFLATED)
            add("__main__.py", MAIN)
            for path in sorted((ROOT / "pooria_test").rglob("*")):
                if path.suffix in (".py", ".pooria", ".json"):
                    add(path.relative_to(ROOT).as_posix(), path.read_bytes())
    target.chmod(target.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def build_package(por, out):
    """Pack a copy, because `por publish` writes next to the manifest."""
    with tempfile.TemporaryDirectory() as tmp:
        work = pathlib.Path(tmp, "testing")
        shutil.copytree(ROOT / "pooria_test/lib/testing", work)
        subprocess.run([por, "publish"], cwd=work, check=True, stdout=subprocess.DEVNULL)
        name = f"testing-{__version__}.ppkg"
        shutil.copy(work / "dist" / name, out / name)
    return out / name


def write_registry(out, package, url):
    manifest = json.loads((ROOT / "pooria_test/lib/testing/pooria.json").read_text())
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    about = {"name": "testing", "description": manifest["description"],
             "keywords": manifest["keywords"], "latest": __version__, "versions": [__version__]}
    documents = {
        "index.json": {"registryVersion": 1, "name": "pooria-test", "updated": now,
                       "packages": [about]},
        "packages/testing/package.json": {**about, "homepage": REPOSITORY,
                                          "repository": REPOSITORY},
        "packages/testing/versions.json": {"name": "testing", "versions": [{
            "version": __version__, "sha256": hashlib.sha256(package.read_bytes()).hexdigest(),
            "url": f"{url}/{package.name}", "repository": REPOSITORY,
            "pooria": manifest["pooria"], "released": now, "yanked": False}]},
    }
    for name, document in documents.items():
        path = out / "registry" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(document, indent=2) + "\n")


def main():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--por", default=os.environ.get("POORIA_POR", "por"))
    p.add_argument("--tag", help="fail unless this release tag matches the version")
    p.add_argument("--url", help="where the .ppkg will be downloadable "
                                 "(default: the GitHub release)")
    p.add_argument("--out", default=ROOT / "dist", type=pathlib.Path)
    a = p.parse_args()
    manifest = json.loads((ROOT / "pooria_test/lib/testing/pooria.json").read_text())
    if manifest["version"] != __version__:
        sys.exit(f"version mismatch: pooria.json {manifest['version']}, package {__version__}")
    if a.tag and a.tag != f"v{__version__}":
        sys.exit(f"tag {a.tag} does not match version {__version__}")
    por = shutil.which(a.pooria)
    if not por:
        sys.exit(f"cannot find the compiler '{a.pooria}' (use --por)")
    a.out.mkdir(parents=True, exist_ok=True)
    build_pyz(a.out / "pooria-test.pyz")
    package = build_package(os.path.abspath(por), a.out)
    write_registry(a.out, package, a.url or f"{REPOSITORY}/releases/download/v{__version__}")
    subprocess.run([por, "validate", str(a.out / "registry")], check=True)
    files = [a.out / "pooria-test.pyz", package]
    (a.out / "SHA256SUMS").write_text("".join(
        f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.name}\n" for f in files))
    for f in files:
        print(f)


if __name__ == "__main__":
    main()
