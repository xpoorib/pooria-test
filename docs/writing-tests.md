# Writing tests

A test file is named `*_test.pooria` or `test_*.pooria`. Every `test_*` function in it
is a test. Directives are comments of the form `# @name ...` directly above the
function they apply to. A misspelt directive is an error, not a silent no-op.

A file without `test_*` functions runs as one test, like under `por test`: it
passes when it finishes without an uncaught error.

## Assertions

| Call | Passes when |
| --- | --- |
| `equal(actual, expected)`, `not_equal` | deep structural (in)equality of lists, maps and records |
| `same(actual, expected)` | both are the same object |
| `close(actual, expected, tolerance)` | two `Num` differ by at most `tolerance`; never for NaN |
| `is_true(v)`, `is_false(v)`, `is_nil(v)`, `not_nil(v)` | |
| `is_type(v, "Int")` | `type_of(v)` is that name |
| `greater`, `at_least`, `less`, `at_most` `(actual, bound)` | ordered comparison |
| `contains(container, item)`, `not_contains` | substring, list element or map key |
| `has_length(v, n)` | |
| `fail(message)` | never |
| `skip(reason)` | ends the test as skipped |

`Int` and `Num` are different types in POORIA, so `equal(1, 1.0)` fails. Failed
assertions raise an ordinary error of kind `assertion`. The built-in
`assert(cond, message)` works too.

Always write the assertion as a call on the module: `testing.equal(...)`.

## Expected errors

```pooria
use testing.

# @raises fault "out of bounds"
function test_with_a_directive() as Void
  let xs be [1, 2].
  print(xs[9]).
end

function test_with_a_call() as Void
  let e be testing.raises_kind(function() as Void
    raise "no such account".
  end, "error").
  testing.contains(e.message, "account").
end
```

`@raises KIND ["PART"]` covers the whole test. `raises(f)`, `raises_kind(f, kind)`
and `raises_message(f, part)` cover one call and return the error. `raise "text".`
always has kind `error`; runtime faults such as a bad index have kind `fault`.

## Fixtures, setup and teardown

A test parameter called `NAME` receives the result of `fixture_NAME()`.

```pooria
use testing.
use Files.

type Store { path as Text, items as List[Text] }

# tmp_dir is built in: a fresh directory, removed after the test.
function fixture_store(tmp_dir as Text) as Store
  return Store { path: Files.join(tmp_dir, "store.txt"), items: [] }.
end

function teardown_store(store as Store) as Void
  if Files.exists(store.path) then
    Files.remove(store.path).
  end
end

# @scope module
function fixture_greeting() as Text
  return "hello".
end

function setup_each() as Void
  print("before every test").
end

function test_store(store as Store, greeting as Text) as Void
  Files.write(store.path, greeting).
  testing.equal(Files.read(store.path), "hello").
end
```

- `# @scope test` (default) creates a fixture for each test, `# @scope module`
  once per process running the file.
- `setup_all`, `teardown_all`, `setup_each` and `teardown_each` are hooks.
- Teardown runs after failures too. An error in it fails the test.
- After a crash or timeout the process is gone, so its teardowns do not run.

## Parameters

```pooria
use testing.

# @params cases
function test_square(n as Int, expected as Int) as Void
  testing.equal(n * n, expected).
end

function cases() as List[Any]
  return [[2, 4], [3, 9], [-4, 16]].
end
```

Each row becomes its own test: `test_square[0]`, `test_square[1]` and so on. With
one parameter the rows are plain values: `[1, 2, 3]`. Parameters and fixtures can
be combined.

## Suites, tags and other directives

| Directive | Placed | Effect |
| --- | --- | --- |
| `@suite NAME` | anywhere at top level | groups the tests below it |
| `@tag a, b` | above a test | select with `--tag` and `--not-tag` |
| `@skip REASON` | above a test | do not run |
| `@xfail REASON` | above a test | must fail; passing is reported as `xpassed`, a failure |
| `@timeout 2s` | above a test | overrides `--timeout` |
| `@raises KIND "PART"` | above a test | must raise this error |
| `@params FUNCTION` | above a test | one test per row |
| `@scope test\|module` | above a fixture | lifetime |
| `@serial` | file | never run at the same time as other files |
| `@substitute`, `@service` | file | see below |

## Mocks

POORIA module members are read-only and there is no reflection, so a function in
another module cannot be patched at run time. There are two supported ways.

**Function values.** When code takes a `Func`, pass it a mock:

```pooria
use testing.

function notify_all(names as List[Text], send as Func) as Void
  for name in names do
    send(name).
  end
end

function test_everyone_is_notified() as Void
  let send be testing.mock(nil).
  notify_all(["ada", "bob"], testing.fn1(send)).
  testing.called(send, 2).
  testing.called_with(send, ["bob"]).
end
```

`fn0` to `fn4` turn a mock into a function with that many parameters.
`then_return(m, v)` queues one-time results, `then_raise(m, message)` makes every
call fail, and `then_call(m, f)` forwards the argument list to `f`. All calls are
in `m.calls`.

**Whole modules.** A file directive replaces a module everywhere in the program
under test:

```pooria-fragment
# @substitute ../src/clock.pooria fakes/clock.pooria
# @substitute Time fakes/Time.pooria
```

The first form replaces a project file, the second a standard library module or
package. Paths are relative to the test file, and the replacement needs the same
base name. A replacement must provide whatever the program uses from the
original; the compiler checks this. Tests that need the real and the fake module
belong in separate files.

`with_env(name, value, f)` sets an environment variable while `f` runs.

## Snapshots

```pooria-fragment
testing.snapshot("receipt", receipt(cart)).
```

The value is compared with `__snapshots__/<file>/<test>-receipt.snap` next to the
test. `pooria-test run --update-snapshots` writes the files; review and commit
them. A missing snapshot is a failure. Give each snapshot in a test its own name.

## Property-based tests

```pooria
use testing.
use Collections.

function test_reversing_twice_changes_nothing() as Void
  testing.for_all(testing.lists(testing.ints(-50, 50), 20), function(xs as List[Int]) as Void
    testing.equal(Collections.reverse(Collections.reverse(xs)), xs).
  end).
end
```

The property fails by returning `false` or raising. The first failing value is
shrunk to a simpler one, and the report names the seed to reproduce it:

```text
  property failed on run 3 of 100
    counterexample: [50]
    first found as: [100]
    reason: property returned false
    reproduce with: --seed 1
```

Generators: `ints(lo, hi)`, `nums(lo, hi)`, `bools()`, `texts(max_len)`,
`one_of(list)`, `lists(item, max_len)`, `tuples([gen, ...])`, and `gen(make, shrink)`
for your own. `--property-runs N` or `for_all_runs(g, n, f)` changes the number of
values. Each run picks a new seed unless you pass `--seed`.

## Integration tests

```pooria-fragment
# @service bank ../../src/server.pooria ready "listening on http://127.0.0.1:(\d+)"
```

The runner starts the program, waits until its output matches the regular
expression, and stops it after the file's tests. `testing.service("bank")`
returns the first captured group, here the port. Let the server choose a free port
so that files can run in parallel. A service that exits or never becomes ready
is an error, with its output in the report.

## Benchmarks

Functions named `bench_*` in `*_bench.pooria` or test files. They can use fixtures.

```pooria
function bench_join() as Void
  let s be "".
  for i from 1 to 20 do
    set s to s + "x".
  end
end
```
