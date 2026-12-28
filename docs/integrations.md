# Integrations

## Compiler

The framework needs only `por run`. Compile errors, including those in imported
files, are reported at their original file, line and column.

`por test` and `pooria-test` find the same `*_test.pooria` files. Assertion scripts
behave the same in both. Do not use `por test` for files with `test_*` functions:
it only defines the functions, never calls them, and reports a pass.

## Packages

`testing` is an ordinary POORIA package. The runner supplies its own copy, so
`use testing.` always works under `pooria-test`. `pooria-test init` installs the
same copy into `.pooria/packages/`, which makes it visible to `por`, editors and
the debugger. It creates `pooria.json` when there is none. Keep `.pooria/` out of
version control.

Packages installed with `por install` are available in tests.

The package is not in the official registry yet. Each release carries a registry
tree with its entry; see [releasing](development.md#releasing). Any such
tree also works directly: `por install testing --registry PATH`.

## Editors (pooria-lsp)

After `pooria-test init`, completion, types and diagnostics work for `testing`
with no plugin or configuration. For test explorers, `pooria-test discover --json`
lists every test with its line range, suite and tags, and
`pooria-test run ID --json -` runs one.

pooria-lsp itself offers no extension point for tests, so there are no
"run test" links in the editor yet.

## Debugger (pordbg)

```sh
pooria-test init
pooria-test debug 'tests/account_test.pooria::test_fee[2]' --pordbg /path/to/pordbg
```

This stops at the first line of the test, in your own file, with fixtures set up.
Any `pordbg` command works from there. The debugger is also found through
`$POORIA_DBG` or `PATH`. Stepping past the end of a test leads into a generated
file, `.pooria-test/debug/driver.pooria`; use `continue` there.

For VS Code, `pooria-test debug ID --launch-json` prints a launch configuration for
the pooria-debugger extension. Set breakpoints in the test as usual.

Tests using `@substitute` or `@service` need the runner and cannot be debugged
this way.

## GitHub Actions

```yaml
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: xpoorib/pooria-test@main   # or a release tag
        id: tests
        with:
          command: coverage
          args: --fail-under 90
      - uses: actions/upload-artifact@v4
        if: always()
        with:
          name: test-reports
          path: |
            ${{ steps.tests.outputs.junit }}
            ${{ steps.tests.outputs.json }}
```

| Input | Default | Meaning |
| --- | --- | --- |
| `command` | `run` | `run`, `coverage` or `benchmark`; empty only installs the tools |
| `args` | | further arguments, quoted as in a shell |
| `working-directory` | `.` | project root |
| `por` | | an already built compiler |
| `pooria-repository`, `pooria-ref` | pooria-language at a fixed commit | what to build `por` from |

After the step, `por` and `pooria-test` are on `PATH`. The runner needs a C
compiler, `make` and Python 3.10 or newer, as the hosted Ubuntu images have.

### Official repositories

A repository that builds its own `por`, such as pooria-api, passes it in:

```yaml
- run: make por
- uses: xpoorib/pooria-test@main
  with:
    por: ./por
    args: tests
```

This repository's CI runs pooria-api's five existing test files this way,
unchanged.
