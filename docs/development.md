# How it works

| Part | Role |
| --- | --- |
| `pooria_test/lib/testing/testing.pooria` | the library tests import, written in POORIA |
| `syntax.py`, `discovery.py` | find tests and directives without running anything |
| `shadow.py` | temporary copy of the program, with substitutions and counters |
| `driver.py` | generates the POORIA program that calls the tests |
| `runner.py` | processes, timeouts, services, results |
| `coverage.py`, `benchmark.py`, `watch.py`, `debugger.py`, `reporters.py`, `cli.py` | as named |

The runner is written in Python because POORIA has no way to start processes, no
reflection and no threads, so it cannot enforce a timeout or survive a crash in
the tests.

One process runs one test file. The generated driver reports each start and end on
standard output behind a random marker. If the process dies or hangs, the current
test is charged and a new process continues with the next one.

## Known limitations

- Error locations: `por` stack traces name functions but not files. The line comes
  from a tracker the runner inserts into test files. An error raised in your
  source code is reported at the line of the test that called it.
- Tests in one file share module state. Use `--isolate` when that matters.
- Captured output is standard output and error of the test's process.
- `por fmt` misindents the bodies of anonymous functions, so `testing.pooria` is
  formatted by hand. Do not run `por fmt` on it.
- In the current VM `NaN <= x` and `NaN >= x` are true, contrary to IEEE 754.
  `testing.close` and the ordering assertions reject NaN explicitly; a plain
  `assert(value <= limit, ...)` does not.

## Testing the framework

```sh
export POORIA_POR=/path/to/por
python3 -m unittest discover -s tests          # runs the real CLI and compiler
python3 -m pooria_test run tests/pooria        # the library, tested with itself
```

The first suite checks failures as much as passes: wrong assertions, early exits,
crashes, hangs, forged output and broken declarations must all be reported as such.
It also runs the complete examples in these documents. Set `POORIA_DBG` to a
`pordbg` binary and `POORIA_LSP` to pooria-lsp's compiled `server.js` to include
those integrations; without them their tests are skipped.

## Releasing

1. Set the version in `pooria_test/__init__.py` and
   `pooria_test/lib/testing/pooria.json`.
2. Push the tag `vX.Y.Z`. The release workflow runs the CI, builds the archive,
   wheel and package, and creates the GitHub release.
3. To offer `testing` through the official registry, copy the entry from the
   release's `registry-entry.tar.gz` into `registry/` of pooria-language and add it
   to `index.json` there.

`python3 scripts/dist.py` builds the same files locally.
