# Coverage

```sh
pooria-test coverage --fail-under 90 --lcov coverage.lcov --coverage-json coverage.json
```

```text
file                     stmts       %   branches  missing lines
src/account.pooria       16/16      100.0     7/7
src/clock.pooria          0/1         0.0     0/0     4
```

Sources come from `--source`, then `coverage.source` in `pooria-test.json`, then
`src` and `lib`, then the whole project. Test files, installed packages and
directories named `tests`, `test` or `examples` are left out. Source files that no
test imports count as uncovered.

## How it is measured

**The POORIA compiler and VM have no coverage hooks.** `pooria-test` therefore
inserts counters into a temporary copy of the source and runs that copy with the
stock `por`. Your files are never modified. Counters are inserted without adding
lines, so error locations stay correct.

Measured are statements, functions (entered or not), and the arms of `if`,
including the implicit `else` when none is written.

## Limitations

- **Expressions are not measured.** `a and b` counts as covered once the
  statement runs, whichever operands were evaluated.
- **Loops have no branch data.** A `while` or `for` that never runs shows up
  only through the uncovered statements in its body.
- **`rescue` blocks** are likewise visible only as statements, not as branches.
- **Hit or not hit**, no execution counts. LCOV output reports 1 or 0.
- **The standard library, native functions and installed packages** are not
  measured.
- **Other programs are not measured**, except those started with `@service`.
- **Files replaced by `@substitute`** count as not executed by that test file.
- **Code runs slower.** Do not combine coverage with tight timeouts, and never
  benchmark under it; `pooria-test benchmark` never instruments the program under test.
- **Names starting with `__pt_`** are reserved in measured files.
- **A program that inspects its own source path** sees the temporary copy.
- A file that does not parse is listed as unreadable and is not counted.

Real compiler support, such as a `por run --trace-lines` option, would remove most of
these. The report format would not need to change.
