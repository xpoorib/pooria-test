# POORIA Test

The testing framework for the [POORIA](https://github.com/xpoorib/pooria-language)
programming language. Tests are plain functions, assertions are plain calls, and
the stock `por` compiler runs them.

```pooria
use testing.

function total(prices as List[Int]) as Int
  let sum be 0.
  for p in prices do
    set sum to sum + p.
  end
  return sum.
end

function test_total() as Void
  testing.equal(total([2, 3]), 5).
end

# @raises fault "out of bounds"
function test_reading_past_the_end() as Void
  let xs be [1].
  print(xs[4]).
end

function test_total_does_not_depend_on_order() as Void
  testing.for_all(testing.tuples([testing.ints(0, 99), testing.ints(0, 99)]),
    function(pair as List[Int]) as Bool
      return total(pair) == total([pair[1], pair[0]]).
    end).
end
```

```console
$ pooria-test run
PASS  cart_test.pooria  3/3 passed  9.0ms
```

A failure shows the line, both values and the first difference:

```text
FAIL cart_test.pooria::test_receipt
  at cart_test.pooria:16
      15 | function test_receipt() as Void
  >   16 |   testing.equal({"items": [1, 2, 3], "total": total([1, 2])}, {"items": [1, 2, 3], "total": 6}).
      17 | end
  values are not equal
    expected: {"items": [1, 2, 3], "total": 6}
    actual:   {"items": [1, 2, 3], "total": 3}
    first difference: ["total"]: expected 6, got 3
```

## Install

You need Python 3.10 or newer (no other Python packages) and a `por` binary,
found through `--por`, `$POORIA_POR` or `PATH`. Linux and macOS are supported;
Windows is untested.

```sh
pip install git+https://github.com/xpoorib/pooria-test
```

Releases also carry `pooria-test.pyz`, a single executable file.

`use testing.` works in tests without any setup. To make it resolve in editors,
the debugger and plain `por` too, run `pooria-test init` once per checkout.

## Commands

| Command | Purpose |
| --- | --- |
| `pooria-test run [path[::test] ...]` | run tests |
| `pooria-test watch` | re-run the test files affected by each change |
| `pooria-test coverage` | run tests and report statement, branch and function coverage |
| `pooria-test benchmark` | time `bench_*` functions and compare them with a baseline |
| `pooria-test discover` | list tests without running them |
| `pooria-test debug path::test` | run one test under `pordbg` |
| `pooria-test init` | install the `testing` package into the project |

## Features

- Automatic discovery of `*_test.pooria` and `test_*.pooria`, including the
  assertion-script files that `por test` runs
- Fixtures, setup and teardown hooks, suites, tags, parameters, skip and
  expected failure
- Expected errors by kind and message
- Mocks for function values, and replacement of whole modules
- Snapshots, and property-based tests with shrinking
- Services for integration tests: real processes, started and stopped for you
- Per-test timeouts, optional process isolation, parallel files
- JSON, JUnit XML and LCOV reports, GitHub annotations and job summaries

A test passes only when its own completion has been observed. A program that
exits early, crashes, hangs or prints something that looks like a result is
reported as an error, never as a pass.

## GitHub Actions

```yaml
- uses: actions/checkout@v4
- uses: xpoorib/pooria-test@main   # or a release tag
  with:
    command: coverage
```

The action builds `por` from source, because no binary release exists yet.

## Documentation

- [Writing tests](docs/writing-tests.md)
- [Command line, configuration and reports](docs/cli.md)
- [Coverage and its limitations](docs/coverage.md)
- [Compiler, editor, debugger, packages and CI](docs/integrations.md)
- [How it works, known limitations and releasing](docs/development.md)

[`examples/bank`](examples/bank) is a small project that uses most features.
