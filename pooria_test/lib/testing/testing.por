# testing: the POORIA Test runtime library.
#
#   use testing.
#   testing.equal(add(2, 2), 4).
#
# Every failed assertion raises a normal, catchable POORIA Error with
# kind "assertion", so tests also work under plain `por run` and pordbg.
# The pooria-test runner passes context through PT_* environment
# variables; every function has a sensible default when they are unset.
use Strings.
use Files.
use JSON.
use Collections.
use Conversion.

# ---- rendering and structural equality ----------------------------------

function quoted(t as Text) as Text
  let out as Text be Strings.replace(t, "\\", "\\\\").
  set out to Strings.replace(out, "\"", "\\\"").
  set out to Strings.replace(out, "\n", "\\n").
  set out to Strings.replace(out, "\t", "\\t").
  return "\"" + Strings.replace(out, "\r", "\\r") + "\"".
end

function sorted_keys(m as Map[Any, Any]) as List[Any]
  return Collections.sort(Collections.keys(m)).
end

function show_at(v as Any, depth as Int) as Text
  let kind as Text be type_of(v).
  if kind == "Text" then
    return quoted(to_text(v)).
  end
  if depth > 60 then
    return "...".
  end
  if kind == "List" then
    let parts as List[Any] be [].
    for item in Conversion.expect_list(v) do
      Collections.push(parts, show_at(item, depth + 1)).
    end
    return "[" + Strings.join(parts, ", ") + "]".
  end
  if kind == "Map" then
    let m as Map[Any, Any] be Conversion.expect_map(v).
    let parts as List[Any] be [].
    for k in sorted_keys(m) do
      Collections.push(parts, show_at(k, depth + 1) + ": " + show_at(m[k], depth + 1)).
    end
    return "{" + Strings.join(parts, ", ") + "}".
  end
  return to_text(v).
end

# Unambiguous one-line rendering: Text is quoted, maps are key-sorted.
function show(v as Any) as Text
  return show_at(v, 0).
end

# JSON form of a record, or "" when it holds unrepresentable values.
function record_json(v as Any) as Text
  attempt
    return JSON.stringify(v).
  rescue e as Error
    return "".
  end
end

# Describes the first difference between two values, or "" when they are
# structurally equal. Int and Num are different types (1 is not 1.0).
function difference_at(a as Any, b as Any, path as Text, depth as Int) as Text
  let where as Text be path.
  if where == "" then
    set where to "value".
  end
  if depth > 60 then
    raise "testing: values nested deeper than 60 levels (or cyclic) cannot be compared".
  end
  let kind as Text be type_of(a).
  if kind != type_of(b) then
    return where + ": expected " + type_of(b) + " " + show(b) + ", got " + kind + " " + show(a).
  end
  if kind == "List" then
    let xs as List[Any] be Conversion.expect_list(a).
    let ys as List[Any] be Conversion.expect_list(b).
    let i as Int be 0.
    while i < len(xs) and i < len(ys) do
      let d as Text be difference_at(xs[i], ys[i], path + "[" + to_text(i) + "]", depth + 1).
      if d != "" then
        return d.
      end
      set i to i + 1.
    end
    if len(xs) != len(ys) then
      return where + ": expected " + to_text(len(ys)) + " items, got " + to_text(len(xs)).
    end
    return "".
  end
  if kind == "Map" then
    let m as Map[Any, Any] be Conversion.expect_map(a).
    let n as Map[Any, Any] be Conversion.expect_map(b).
    for k in sorted_keys(n) do
      if not Collections.has(m, k) then
        return where + ": missing key " + show(k).
      end
      let d as Text be difference_at(m[k], n[k], path + "[" + show(k) + "]", depth + 1).
      if d != "" then
        return d.
      end
    end
    for k in sorted_keys(m) do
      if not Collections.has(n, k) then
        return where + ": unexpected key " + show(k).
      end
    end
    return "".
  end
  if Collections.eq(a, b) then
    return "".
  end
  # Records have no reflection API: equal type names, equal text and equal
  # JSON means equal fields. Records holding functions, errors or modules
  # have no JSON form and are only equal to themselves.
  if kind != "Text" and kind != "Int" and kind != "Num" and kind != "Bool" then
    let ja as Text be record_json(a).
    if ja != "" and ja == record_json(b) and to_text(a) == to_text(b) then
      return "".
    end
  end
  return where + ": expected " + show(b) + ", got " + show(a).
end

function difference(actual as Any, expected as Any) as Text
  return difference_at(actual, expected, "", 0).
end

# Deep structural equality as used by testing.equal.
function same_value(a as Any, b as Any) as Bool
  return difference(a, b) == "".
end

# ---- assertions ---------------------------------------------------------

function fail(message as Text) as Void
  assert(false, message).
end

# Ends the current test and reports it as skipped, not passed.
function skip(reason as Text) as Void
  raise "@@pt-skip:" + reason.
end

function equal(actual as Any, expected as Any) as Void
  let d as Text be difference(actual, expected).
  if d != "" then
    fail("values are not equal\n  expected: " + show(expected) + "\n  actual:   " + show(actual) + "\n  first difference: " + d).
  end
end

function not_equal(actual as Any, unexpected as Any) as Void
  if same_value(actual, unexpected) then
    fail("expected a value different from " + show(unexpected)).
  end
end

# Identity for lists, maps, records and functions.
function same(actual as Any, expected as Any) as Void
  if not Collections.eq(actual, expected) then
    fail("expected the same object as " + show(expected) + ", got " + show(actual)).
  end
end

function close(actual as Num, expected as Num, tolerance as Num) as Void
  let gap as Num be actual - expected.
  if gap < 0.0 then
    set gap to -gap.
  end
  # Strict comparisons only: the 0.1.0 VM evaluates `NaN <= x` as true.
  if not (actual == expected or gap < tolerance or gap == tolerance) then
    fail("expected " + to_text(expected) + " within " + to_text(tolerance) + ", got " + to_text(actual)).
  end
end

function is_true(v as Bool) as Void
  if not v then
    fail("expected true, got false").
  end
end

function is_false(v as Bool) as Void
  if v then
    fail("expected false, got true").
  end
end

function is_nil(v as Any) as Void
  if type_of(v) != "Nil" then
    fail("expected nil, got " + show(v)).
  end
end

function not_nil(v as Any) as Void
  if type_of(v) == "Nil" then
    fail("expected a value, got nil").
  end
end

# `name` is a runtime type name: "Int", "List", or a record type.
function is_type(v as Any, name as Text) as Void
  if type_of(v) != name then
    fail("expected type " + name + ", got " + type_of(v) + " " + show(v)).
  end
end

function comparable(a as Any, b as Any) as Void
  let ta as Text be type_of(a).
  let tb as Text be type_of(b).
  let numbers as Bool be (ta == "Int" or ta == "Num") and (tb == "Int" or tb == "Num").
  if not numbers and not (ta == "Text" and tb == "Text") then
    fail("cannot order " + ta + " and " + tb).
  end
  if not Collections.eq(a, a) or not Collections.eq(b, b) then
    fail("cannot order NaN").
  end
end

# cmp() orders by type tag first, so mixed Int/Num goes through Num.
function order(a as Any, b as Any) as Int
  comparable(a, b).
  if type_of(a) != type_of(b) then
    return Collections.cmp(Conversion.expect_num(a), Conversion.expect_num(b)).
  end
  return Collections.cmp(a, b).
end

function greater(actual as Any, bound as Any) as Void
  if order(actual, bound) <= 0 then
    fail("expected " + show(actual) + " > " + show(bound)).
  end
end

function at_least(actual as Any, bound as Any) as Void
  if order(actual, bound) < 0 then
    fail("expected " + show(actual) + " >= " + show(bound)).
  end
end

function less(actual as Any, bound as Any) as Void
  if order(actual, bound) >= 0 then
    fail("expected " + show(actual) + " < " + show(bound)).
  end
end

function at_most(actual as Any, bound as Any) as Void
  if order(actual, bound) > 0 then
    fail("expected " + show(actual) + " <= " + show(bound)).
  end
end

function includes(container as Any, item as Any) as Bool
  let kind as Text be type_of(container).
  if kind == "Text" then
    return Strings.contains(to_text(container), Conversion.expect_text(item)).
  end
  if kind == "Map" then
    return Collections.has(Conversion.expect_map(container), item).
  end
  for x in Conversion.expect_list(container) do
    if same_value(x, item) then
      return true.
    end
  end
  return false.
end

# Substring of a Text, element of a List, or key of a Map.
function contains(container as Any, item as Any) as Void
  if not includes(container, item) then
    fail("expected " + show(container) + " to contain " + show(item)).
  end
end

function not_contains(container as Any, item as Any) as Void
  if includes(container, item) then
    fail("expected " + show(container) + " not to contain " + show(item)).
  end
end

function has_length(v as Any, n as Int) as Void
  if len(v) != n then
    fail("expected length " + to_text(n) + ", got " + to_text(len(v)) + ": " + show(v)).
  end
end

# ---- expected errors ----------------------------------------------------

# Calls f (no arguments) and returns the Error it raises; fails when f
# returns normally.
function raises(f as Func) as Error
  attempt
    f().
  rescue e as Error
    return e.
  end
  fail("expected an error, but the function returned normally").
  raise "unreachable".
end

function raises_kind(f as Func, kind as Text) as Error
  let e as Error be raises(f).
  if e.kind != kind then
    fail("expected an error of kind " + quoted(kind) + ", got " + quoted(e.kind) + ": " + e.message).
  end
  return e.
end

function raises_message(f as Func, part as Text) as Error
  let e as Error be raises(f).
  if not Strings.contains(e.message, part) then
    fail("expected an error message containing " + quoted(part) + ", got " + quoted(e.message)).
  end
  return e.
end

# ---- mocks --------------------------------------------------------------
# POORIA module members are read-only, so mocks replace *values*: pass
# testing.fn1(m) wherever the code under test takes a Func parameter or
# reads a Func record field. Whole modules: see `# @substitute`.

type Mock { calls as List[Any], results as List[Any], fallback as Any, error as Text, action as List[Any] }

# A mock returning `result` from every call.
function mock(result as Any) as Mock
  return Mock { calls: [], results: [], fallback: result, error: "", action: [] }.
end

# Queue one-shot results; `fallback` is used after they run out.
function then_return(m as Mock, result as Any) as Mock
  Collections.push(m.results, result).
  return m.
end

# Every call raises `message` (kind "error").
function then_raise(m as Mock, message as Text) as Mock
  set m.error to message.
  return m.
end

# Calls are recorded, then forwarded to f(args as List[Any]).
function then_call(m as Mock, f as Func) as Mock
  set m.action to [f].
  return m.
end

function invoke(m as Mock, args as List[Any]) as Any
  Collections.push(m.calls, args).
  if m.error != "" then
    raise m.error.
  end
  if len(m.action) > 0 then
    let f as Func be Conversion.expect_func(m.action[0]).
    return f(args).
  end
  if len(m.results) > 0 then
    return Collections.remove_at(m.results, 0).
  end
  return m.fallback.
end

function fn0(m as Mock) as Func
  return function() as Any
    return invoke(m, []).
  end.
end

function fn1(m as Mock) as Func
  return function(a as Any) as Any
    return invoke(m, [a]).
  end.
end

function fn2(m as Mock) as Func
  return function(a as Any, b as Any) as Any
    return invoke(m, [a, b]).
  end.
end

function fn3(m as Mock) as Func
  return function(a as Any, b as Any, c as Any) as Any
    return invoke(m, [a, b, c]).
  end.
end

function fn4(m as Mock) as Func
  return function(a as Any, b as Any, c as Any, d as Any) as Any
    return invoke(m, [a, b, c, d]).
  end.
end

function called(m as Mock, times as Int) as Void
  if len(m.calls) != times then
    fail("expected " + to_text(times) + " calls, got " + to_text(len(m.calls)) + ": " + show(m.calls)).
  end
end

function called_with(m as Mock, args as List[Any]) as Void
  for call in m.calls do
    if same_value(call, args) then
      return.
    end
  end
  fail("expected a call with " + show(args) + "\n  recorded calls: " + show(m.calls)).
end

# Runs f with an environment variable set, then restores it even when f
# raises. (A previously unset variable is restored to "": POORIA has no
# unset primitive, and Files.env reports both the same way.)
function with_env(name as Text, value as Text, f as Func) as Void
  let before as Text be Files.env(name).
  Files.set_env(name, value).
  attempt
    f().
  rescue e as Error
    Files.set_env(name, before).
    raise e.
  end
  Files.set_env(name, before).
end

# ---- services (integration tests) ---------------------------------------

# The text captured by the `ready` pattern of `# @service name ...`.
function service(name as Text) as Text
  let value as Text be Files.env("PT_SERVICE_" + Strings.upper(name)).
  if value == "" then
    fail("no running service named " + quoted(name) + " (declare it with `# @service` and run under pooria-test)").
  end
  return value.
end

# ---- snapshots ----------------------------------------------------------

function safe_name(t as Text) as Text
  let out as Text be "".
  for c in t do
    if Strings.contains("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-", c) then
      set out to out + c.
    else
      set out to out + "_".
    end
  end
  return out.
end

function pretty_at(v as Any, pad as Text) as Text
  let kind as Text be type_of(v).
  let deeper as Text be pad + "  ".
  if kind == "List" and len(v) > 0 then
    let out as Text be "[\n".
    for item in Conversion.expect_list(v) do
      set out to out + deeper + pretty_at(item, deeper) + ",\n".
    end
    return out + pad + "]".
  end
  if kind == "Map" and len(v) > 0 then
    let m as Map[Any, Any] be Conversion.expect_map(v).
    let out as Text be "{\n".
    for k in sorted_keys(m) do
      set out to out + deeper + show(k) + ": " + pretty_at(m[k], deeper) + ",\n".
    end
    return out + pad + "}".
  end
  return show(v).
end

function first_line_difference(actual as Text, expected as Text) as Text
  let xs as List[Any] be Strings.split(actual, "\n").
  let ys as List[Any] be Strings.split(expected, "\n").
  let i as Int be 0.
  while i < len(xs) and i < len(ys) do
    if to_text(xs[i]) != to_text(ys[i]) then
      return "line " + to_text(i + 1) + "\n  - " + to_text(ys[i]) + "\n  + " + to_text(xs[i]).
    end
    set i to i + 1.
  end
  return "expected " + to_text(len(ys)) + " lines, got " + to_text(len(xs)).
end

# Compares a value with __snapshots__/<test file>/<test>-<name>.snap.
# Snapshots are only ever written by `pooria-test run --update-snapshots`;
# a missing one is a failure, never a silent pass.
function snapshot(name as Text, value as Any) as Void
  let dir as Text be Files.env("PT_SNAPSHOT_DIR").
  if dir == "" then
    fail("snapshots need the pooria-test runner").
  end
  let body as Text be "".
  if type_of(value) == "Text" then
    set body to to_text(value).
  else
    set body to pretty_at(value, "").
  end
  let path as Text be Files.join(dir, safe_name(Files.env("PT_TEST_NAME")) + "-" + safe_name(name) + ".snap").
  if Files.env("PT_UPDATE_SNAPSHOTS") == "1" then
    if not Files.is_dir(dir) then
      Files.mkdir(dir).
    end
    Files.write(path, body).
    return.
  end
  if not Files.exists(path) then
    fail("no snapshot " + path + " (create it with --update-snapshots)\n  value: " + show(value)).
  end
  let expected as Text be Files.read(path).
  if expected != body then
    fail("snapshot " + path + " does not match (accept with --update-snapshots)\n  first difference: " + first_line_difference(body, expected)).
  end
end

# ---- property-based testing ---------------------------------------------
# A Gen has make(size) -> value and shrink(value) -> simpler candidates,
# simplest first. Randomness is a Lehmer generator (state fits Int).

type Gen { make as Func, shrink as Func }

let rng_state as Int be 1.

function seed_random(seed as Int) as Void
  let s as Int be seed % 2147483647.
  if s < 0 then
    set s to s + 2147483647.
  end
  if s == 0 then
    set s to 1.
  end
  set rng_state to s.
  let warm as Int be next_random().
end

function next_random() as Int
  set rng_state to rng_state * 48271 % 2147483647.
  return rng_state.
end

# Uniform Int in lo..hi (inclusive); the span must be below 2^31 - 2.
function random_int(lo as Int, hi as Int) as Int
  if hi < lo or hi - lo >= 2147483646 then
    raise "testing: random range must satisfy 0 <= hi - lo < 2147483646".
  end
  return lo + next_random() % (hi - lo + 1).
end

function no_shrink(v as Any) as List[Any]
  return [].
end

function gen(make as Func, shrink as Func) as Gen
  return Gen { make: make, shrink: shrink }.
end

# Ints in lo..hi; shrinks toward 0 (or the bound nearest to it). About
# one value in eight is an edge: a bound or the shrink origin.
function ints(lo as Int, hi as Int) as Gen
  let origin as Int be 0.
  if lo > 0 then
    set origin to lo.
  end
  if hi < 0 then
    set origin to hi.
  end
  let make be function(size as Int) as Int
    let pick as Int be random_int(0, 23).
    if pick == 0 then
      return lo.
    end
    if pick == 1 then
      return hi.
    end
    if pick == 2 then
      return origin.
    end
    return random_int(lo, hi).
  end.
  let shrink be function(v as Int) as List[Any]
    let out as List[Any] be [].
    let gap as Int be v - origin.
    while gap != 0 do
      Collections.push(out, v - gap).
      set gap to gap / 2.
    end
    return out.
  end.
  return Gen { make: make, shrink: shrink }.
end

function bools() as Gen
  let make be function(size as Int) as Bool
    return random_int(0, 1) == 1.
  end.
  let shrink be function(v as Bool) as List[Any]
    if v then
      return [false].
    end
    return [].
  end.
  return Gen { make: make, shrink: shrink }.
end

function nums(lo as Num, hi as Num) as Gen
  let make be function(size as Int) as Num
    let r as Num be random_int(0, 1000000000).
    return lo + (hi - lo) * (r / 1000000000.0).
  end.
  let shrink be function(v as Num) as List[Any]
    let out as List[Any] be [].
    for c in [0.0, lo, v / 2.0] do
      let smaller as Bool be c * c < v * v.
      if smaller and c >= lo and c <= hi then
        Collections.push(out, c).
      end
    end
    return out.
  end.
  return Gen { make: make, shrink: shrink }.
end

function one_of(choices as List[Any]) as Gen
  if len(choices) == 0 then
    raise "testing: one_of needs at least one choice".
  end
  let make be function(size as Int) as Any
    return choices[random_int(0, len(choices) - 1)].
  end.
  let shrink be function(v as Any) as List[Any]
    let out as List[Any] be [].
    for c in choices do
      if same_value(c, v) then
        return out.
      end
      Collections.push(out, c).
    end
    return out.
  end.
  return Gen { make: make, shrink: shrink }.
end

# Candidates for a sequence: drop halves, drop one item, shrink one item.
function shrink_list(xs as List[Any], item as Gen) as List[Any]
  let out as List[Any] be [].
  let n as Int be len(xs).
  if n == 0 then
    return out.
  end
  Collections.push(out, []).
  if n > 2 then
    let front as List[Any] be [].
    let back as List[Any] be [].
    for i from 0 to n - 1 do
      if i < n / 2 then
        Collections.push(front, xs[i]).
      else
        Collections.push(back, xs[i]).
      end
    end
    Collections.push(out, front).
    Collections.push(out, back).
  end
  for i from 0 to n - 1 do
    let rest as List[Any] be Collections.concat(xs, []).
    let gone as Any be Collections.remove_at(rest, i).
    Collections.push(out, rest).
  end
  let shrink as Func be item.shrink.
  for i from 0 to n - 1 do
    let smaller as Any be shrink(xs[i]).
    for c in Conversion.expect_list(smaller) do
      let copy as List[Any] be Collections.concat(xs, []).
      set copy[i] to c.
      Collections.push(out, copy).
    end
  end
  return out.
end

# Lists of 0..max_len items; early runs use short lists.
function lists(item as Gen, max_len as Int) as Gen
  let make be function(size as Int) as List[Any]
    let bound as Int be max_len.
    if size < bound then
      set bound to size.
    end
    let out as List[Any] be [].
    let make_item as Func be item.make.
    for i from 1 to random_int(0, bound) do
      Collections.push(out, make_item(size)).
    end
    return out.
  end.
  let shrink be function(xs as List[Any]) as List[Any]
    return shrink_list(xs, item).
  end.
  return Gen { make: make, shrink: shrink }.
end

# Text of 0..max_len characters, including quotes, newlines and non-ASCII.
function texts(max_len as Int) as Gen
  let chars as List[Any] be Strings.split("a b0Z,.\"\\/\n\té✓", "").
  let inner as Gen be lists(one_of(chars), max_len).
  let make be function(size as Int) as Text
    let f as Func be inner.make.
    let made as Any be f(size).
    return Strings.join(Conversion.expect_list(made), "").
  end.
  let shrink be function(t as Text) as List[Any]
    let out as List[Any] be [].
    for c in shrink_list(Strings.split(t, ""), one_of(chars)) do
      Collections.push(out, Strings.join(Conversion.expect_list(c), "")).
    end
    return out.
  end.
  return Gen { make: make, shrink: shrink }.
end

# A list of fixed shape, one generator per position: tuples([ints(0,9), bools()]).
function tuples(parts as List[Gen]) as Gen
  let make be function(size as Int) as List[Any]
    let out as List[Any] be [].
    for g in parts do
      let f as Func be g.make.
      Collections.push(out, f(size)).
    end
    return out.
  end.
  let shrink be function(xs as List[Any]) as List[Any]
    let out as List[Any] be [].
    for i from 0 to len(parts) - 1 do
      let f as Func be parts[i].shrink.
      let smaller as Any be f(xs[i]).
      for c in Conversion.expect_list(smaller) do
        let copy as List[Any] be Collections.concat(xs, []).
        set copy[i] to c.
        Collections.push(out, copy).
      end
    end
    return out.
  end.
  return Gen { make: make, shrink: shrink }.
end

# "" when the property holds for v, otherwise the reason it does not.
function counterexample(property as Func, v as Any) as Text
  attempt
    let verdict as Any be property(v).
    if type_of(verdict) == "Bool" and show(verdict) == "false" then
      return "property returned false".
    end
    return "".
  rescue e as Error
    if Strings.starts_with(e.message, "@@pt-skip:") then
      raise e.
    end
    return e.kind + ": " + e.message.
  end
end

function env_int(name as Text, fallback as Int) as Int
  let raw as Text be Files.env(name).
  if raw == "" then
    return fallback.
  end
  return to_int(raw).
end

# Checks `property` against `runs` generated values, then shrinks the
# first failure. A property fails by returning false or raising.
function for_all_runs(g as Gen, runs as Int, property as Func) as Void
  if runs < 1 then
    raise "testing: a property needs at least one run".
  end
  let seed as Int be env_int("PT_SEED", 1).
  seed_random(seed).
  let make as Func be g.make.
  let shrink as Func be g.shrink.
  for i from 1 to runs do
    let v as Any be make(i).
    let why as Text be counterexample(property, v).
    if why != "" then
      let original as Any be v.
      let steps as Int be 0.
      let progress as Bool be true.
      while progress and steps < 2000 do
        set progress to false.
        let options as Any be shrink(v).
        for c in Conversion.expect_list(options) do
          set steps to steps + 1.
          let again as Text be counterexample(property, c).
          if again != "" then
            set v to c.
            set why to again.
            set progress to true.
            break.
          end
          if steps >= 2000 then
            break.
          end
        end
      end
      fail("property failed on run " + to_text(i) + " of " + to_text(runs) + "\n  counterexample: " + show(v) + "\n  first found as: " + show(original) + "\n  reason: " + why + "\n  reproduce with: --seed " + to_text(seed)).
    end
  end
end

function for_all(g as Gen, property as Func) as Void
  for_all_runs(g, env_int("PT_PROPERTY_RUNS", 100), property).
end
