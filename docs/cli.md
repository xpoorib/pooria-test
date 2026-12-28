# Command line, configuration and reports

Run `pooria-test COMMAND --help` for the full list of options.

## Selecting tests

```sh
pooria-test run                                  # the whole project
pooria-test run tests/account_test.pooria           # a file or directory
pooria-test run tests/account_test.pooria::test_fee # one test, all its cases
pooria-test run 'tests/account_test.pooria::test_fee[2]'
pooria-test run -k 'deposit !bad'                # both words must hold
pooria-test run -k 'deposit,withdraw'            # either
pooria-test run --tag integration --not-tag slow
```

## Execution

| Option | Meaning |
| --- | --- |
| `-j N`, `-j auto` | run files in parallel (default 1). Tests within a file stay in order |
| `--isolate` | a fresh process for every test |
| `--timeout 10s` | limit per test (default 30s) |
| `-x` | stop after the first failure; unfinished tests are listed as not run |
| `--seed N`, `--property-runs N` | property-based tests |
| `--update-snapshots` | write snapshots |
| `--keep` | keep the generated programs |

Files run in separate processes, so they are safe to run in parallel unless they
share something outside the process: a fixed port, a file or a database. Mark
those files `# @serial`.

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | everything passed |
| 1 | a test failed, coverage fell below the limit, or a benchmark regressed |
| 2 | usage or configuration error, or no tests found |
| 130 | interrupted |

## Configuration

`pooria-test.json` in the project root; every key is optional, and unknown keys
are errors.

```json
{
  "paths": ["tests"],
  "timeout": "10s",
  "jobs": "auto",
  "coverage": { "source": ["src"], "fail_under": 90 }
}
```

Tests run with the project root (`--root`, default the current directory) as
their working directory.

## Reports

- `--json FILE` writes schema `pooria-test/results@1`; `-` writes only JSON to
  standard output. Each test has its id, status, file, line, error kind, message,
  captured output and duration.
- `--junit FILE` writes JUnit XML. `error` and `timeout` become `<error>`,
  `failed` and `xpassed` become `<failure>`.
- In GitHub Actions, failures become annotations and the job summary gets a table.

| Status | Meaning | Fails the run |
| --- | --- | --- |
| `passed` | finished without an error | no |
| `failed` | an assertion failed | yes |
| `error` | any other error, a crash, an early exit or a compile error | yes |
| `timeout` | took too long and was killed | yes |
| `xpassed` | marked `@xfail` but passed | yes |
| `skipped`, `xfailed` | as declared | no |

## Benchmarks

```sh
pooria-test benchmark bench --save baseline.json
pooria-test benchmark bench --compare baseline.json --max-regression 25
```

Each benchmark is repeated until one sample takes `--sample-time` (10ms), then
`--samples` (20) samples are taken. Medians are compared. Baselines are only
meaningful on the same, quiet machine; shared CI runners vary a lot.

## Watching

`pooria-test watch` polls for changes and re-runs only the test files that
import, substitute or start a changed file.
