"""Generates the POORIA program that runs the tests of one file.

The driver imports the test file, calls each planned test and reports what
happened as one-line JSON events on stdout. Every line carries a random
marker, so program output can neither be mistaken for an event nor hide one.
"""

import json

from .discovery import BUILTIN_FIXTURES, fixture_params
from .shadow import SUBJECT
from .syntax import quote

RUNTIME = """\
use "%(subject)s".
native json_stringify(v as Any) as Text.
native clock_s() as Num.
native list_push(xs as List[Any], v as Any) as List[Any].
native map_has(m as Map[Any, Any], k as Any) as Bool.
native fs_env_set(name as Text, value as Text) as Void.
native fs_temp_dir() as Text.
native fs_remove_all(path as Text) as Void.
native expect_func(v as Any) as Func.

fix marker as Text be %(marker)s.
let phase as Text be "".
let failures as List[Any] be [].
let shared as Map[Any, Any] be {}.
let shared_down as List[Any] be [].

function emit(v as Any) as Void
  print(marker + json_stringify(v)).
end

function caught(e as Error) as Void
  list_push(failures, {"phase": phase, "kind": e.kind, "message": e.message, "line": %(line)s}).
end

function unwind(down as List[Any]) as Void
  set phase to "teardown".
  for i from len(down) - 1 to 0 by -1 do
    %(reset)s
    attempt
      let f as Func be expect_func(down[i]).
      f().
    rescue e as Error
      caught(e).
    end
  end
end

function drop_tmp(path as Text) as Func
  return function() as Void
    fs_remove_all(path).
  end.
end

function run_test(id as Text, name as Text, body as Func, shown as Any) as Void
  fs_env_set("PT_TEST_NAME", name).
  set failures to [].
  let down as List[Any] be [].
  emit({"event": "start", "test": id, "case": shown}).
  set phase to "setup".
  %(reset)s
  let started as Num be clock_s().
  attempt
    body(down).
  rescue e as Error
    caught(e).
  end
  let took as Num be clock_s() - started.
  unwind(down).
  emit({"event": "end", "test": id, "seconds": took, "failures": failures}).
end
"""

BENCH_RUNTIME = """
function measure(id as Text, name as Text, prepare as Func) as Void
  fs_env_set("PT_TEST_NAME", name).
  set failures to [].
  let down as List[Any] be [].
  emit({"event": "start", "test": id, "case": nil}).
  set phase to "setup".
  attempt
    let made as Any be prepare(down).
    let loop as Func be expect_func(made).
    set phase to "call".
    let n as Int be 1.
    let first as Any be loop(1).
    let took as Num be 0.0.
    let running as Bool be true.
    while running do
      let t as Num be clock_s().
      loop(n).
      set took to clock_s() - t.
      if took >= %(sample)s or n >= 1000000000 then
        set running to false.
      else
        set n to n * 2.
      end
    end
    let samples as List[Any] be [].
    for i from 1 to %(samples)d do
      let t as Num be clock_s().
      loop(n).
      list_push(samples, clock_s() - t).
    end
    emit({"event": "samples", "test": id, "iterations": n, "seconds": samples}).
  rescue e as Error
    caught(e).
  end
  unwind(down).
  emit({"event": "end", "test": id, "seconds": 0.0, "failures": failures}).
end
"""


def _indent(lines, by="  "):
    return [by + line if line else line for line in lines]


class _Generator:
    def __init__(self, tf, marker, first_case, subject):
        self.tf = tf
        self.subject = subject
        self.marker = marker
        self.first_case = first_case
        self.shared = set()
        self.bound = set()  # fixtures already created in the current test

    def fixture(self, name, down):
        """Statements that bind fixture `name` to the local `v_<name>`, once per test."""
        if name in self.bound:
            return []
        self.bound.add(name)
        value = "v_" + name
        if name in BUILTIN_FIXTURES and name not in self.tf.fixtures:
            return [f"let {value} as Text be fs_temp_dir().",
                    f"list_push({down}, drop_tmp({value}))."]
        fx = self.tf.fixtures[name]
        if fx.scope == "module":
            self.need_shared(name)
            return [f"let {value} as Any be shared_{name}()."]
        return self.build(fx, down)

    def build(self, fx, down):
        out, args, value = [], [], "v_" + fx.name
        for dep, _ in fx.params:
            out += self.fixture(dep, down)
            args.append("v_" + dep)
        out.append(f"let {value}_f as Func be {self.subject}.fixture_{fx.name}.")
        out.append(f"let {value} as Any be {value}_f({', '.join(args)}).")
        if fx.teardown:
            out.append(f"let {value}_d as Func be {self.subject}.teardown_{fx.name}.")
            out += [f"list_push({down}, function() as Void", f"  {value}_d({value}).", "end)."]
        return out

    def need_shared(self, name):
        if name in self.shared:
            return
        self.shared.add(name)
        for dep, _ in self.tf.fixtures[name].params:
            self.need_shared(dep)

    def shared_functions(self):
        out = []
        for name in sorted(self.shared):
            self.bound = set()
            body = self.build(self.tf.fixtures[name], "shared_down")
            out += [f"function shared_{name}() as Any",
                    f"  if not map_has(shared, {quote(name)}) then",
                    *_indent(body, "    "),
                    f"    set shared[{quote(name)}] to v_{name}.",
                    "  end",
                    f"  return shared[{quote(name)}].",
                    "end", ""]
        return out

    def arguments(self, test):
        """(setup statements, argument list, number of case parameters)."""
        cases, _ = fixture_params(self.tf, test)
        setup, args, c = [], [], 0
        self.bound = set()
        for param in test.params:
            if param in cases:
                args.append("case" if len(cases) == 1 else f"parts[{c}]")
                c += 1
            else:
                setup += self.fixture(param[0], "down")
                args.append("v_" + param[0])
        return setup, args, len(cases)

    def body(self, test):
        setup, args, n_cases = self.arguments(test)
        out = []
        if "setup_each" in self.tf.hooks:
            out.append(f"{self.subject}.setup_each().")
        if "teardown_each" in self.tf.hooks:
            out += ["list_push(down, function() as Void",
                    f"  {self.subject}.teardown_each().", "end)."]
        out += setup
        if n_cases > 1:
            out += ["let parts as List[Any] be expect_list(case).",
                    f"if len(parts) != {n_cases} then",
                    f'  raise "case has " + to_text(len(parts)) + " values, {test.name} '
                    f'takes {n_cases}".',
                    "end"]
        out += ['set phase to "call".']
        if args:
            out += [f"let f as Func be {self.subject}.{test.name}.", f"f({', '.join(args)})."]
        else:
            out.append(f"{self.subject}.{test.name}().")
        return out

    def call(self, test):
        run = f"run_test({quote(test.name)}, {quote(test.name)}, function(down as List[Any]) as Void"
        if not test.cases:
            return [run, *_indent(self.body(test)), "end, nil)."]
        first = self.first_case.get(test.name, 0)
        chosen = f"i >= {first}"
        if test.only is not None:
            chosen += " and (" + " or ".join(f"i == {i}" for i in sorted(test.only)) + ")"
        return [
            f'emit({{"event": "listing", "test": {quote(test.name)}}}).',
            'set phase to "cases".',
            "set failures to [].",
            "let cases as List[Any] be [].",
            "attempt",
            # copied: the source list is typed, and tests may mutate it
            f"  for c in {self.subject}.{test.cases}() do",
            "    list_push(cases, c).",
            "  end",
            "rescue e as Error",
            "  caught(e).",
            "end",
            f'emit({{"event": "cases", "test": {quote(test.name)}, "count": len(cases), '
            '"failures": failures}).',
            "for i from 0 to len(cases) - 1 do",
            f"  if {chosen} then",
            "    let case as Any be cases[i].",
            f"    let label as Text be {quote(test.name)} + \"[\" + to_text(i) + \"]\".",
            "    run_test(label, label, function(down as List[Any]) as Void",
            *_indent(self.body(test), "      "),
            "    end, to_text(case)).",
            "  end",
            "end",
        ]

    def bench(self, test):
        setup, args, _ = self.arguments(test)
        inner = [*setup]
        if args:
            inner.append(f"let f as Func be {self.subject}.{test.name}.")
            step = f"f({', '.join(args)})."
        else:
            step = f"{self.subject}.{test.name}()."
        inner += ["return function(n as Int) as Void", "  for i from 1 to n do",
                  f"    {step}", "  end", "end."]
        return [f"measure({quote(test.name)}, {quote(test.name)}, "
                "function(down as List[Any]) as Func", *_indent(inner), "end)."]

    def program(self, bench, path, tracked):
        out = [RUNTIME % {
            "subject": path,
            "marker": quote(self.marker),
            "line": f"{self.subject}.__pt_line" if tracked else "0",
            "reset": f"{self.subject}.__pt_reset()." if tracked else "",
        }]
        if any(fixture_params(self.tf, t)[0][1:] for t in self.tf.tests if t.cases):
            out.append("native expect_list(v as Any) as List[Any].\n")
        if bench:
            out.append(BENCH_RUNTIME % bench)

        main, steps = ['emit({"event": "ready"}).'], []
        for i, test in enumerate(self.tf.tests):
            steps += [f"function step_{i}() as Void",
                      *_indent(self.bench(test) if bench else self.call(test)), "end", ""]
        out += self.shared_functions() + steps

        run = [f"step_{i}()." for i in range(len(self.tf.tests))]
        if "setup_all" in self.tf.hooks:
            main += ['set phase to "setup_all".', "attempt", f"  {self.subject}.setup_all().",
                     "rescue e as Error", "  caught(e).", "end",
                     "if len(failures) > 0 then",
                     '  emit({"event": "setup_all", "failures": failures}).', "else",
                     *_indent(run), "end"]
        else:
            main += run
        main += ["set failures to [].", 'emit({"event": "teardown"}).']
        if "teardown_all" in self.tf.hooks:
            main += ["unwind(shared_down).", "attempt", f"  {self.subject}.teardown_all().",
                     "rescue e as Error", "  caught(e).", "end"]
        else:
            main.append("unwind(shared_down).")
        main.append('emit({"event": "done", "failures": failures}).')
        return "\n".join(out + main) + "\n"


def generate(tf, marker, first_case=None, bench=None, subject=SUBJECT, path=SUBJECT, track=None):
    """POORIA source for the driver. `bench` holds sample/samples settings.

    `path` is the import path of the test file and `subject` the module name
    it gets; `track` says whether the file was instrumented with __pt_line.
    """
    track = bench is None if track is None else track
    return _Generator(tf, marker, first_case or {}, subject).program(bench, path, track)


def parse_event(line, marker):
    """Split a stdout line into (program output, event or None)."""
    at = line.find(marker)
    if at < 0:
        return line, None
    try:
        return line[:at], json.loads(line[at + len(marker):])
    except ValueError:
        return line, None
