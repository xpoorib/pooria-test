# The assertion library, tested with itself. Failure cases go through
# testing.raises so a broken assertion cannot hide a broken assertion:
# the plain `assert` builtin anchors the first checks.
use testing.
use Strings.

type Point { x as Int, y as Int }
type Other { x as Int, y as Int }
type Holder { f as Func }

# Fails unless calling f fails an assertion mentioning `part`.
function rejects(f as Func, part as Text) as Void
  let e be testing.raises_message(f, part).
  assert(e.kind == "assertion", "kind is " + e.kind).
end

function test_raises_itself() as Void
  let e be testing.raises(function() as Void
    let x be 1 / 0.
  end).
  assert(e.kind == "fault", "kind").
  let missed be false.
  attempt
    testing.raises(function() as Void
    end).
  rescue problem as Error
    set missed to Strings.contains(problem.message, "returned normally").
  end
  assert(missed, "raises accepted a function that did not raise").
end

# @params equal_pairs
function test_equal_accepts(a as Any, b as Any) as Void
  testing.equal(a, b).
  rejects(function() as Void
    testing.not_equal(a, b).
  end, "different from").
end

function equal_pairs() as List[Any]
  return [
    [1, 1], [1.5, 1.5], ["é✓", "é✓"], [nil, nil], [true, true], [[], []],
    [[1, [2, "x"]], [1, [2, "x"]]],
    [{"a": 1, "b": [2]}, {"b": [2], "a": 1}],
    [Point { x: 1, y: 2 }, Point { x: 1, y: 2 }],
    [[Point { x: 1, y: 2 }], [Point { x: 1, y: 2 }]]
  ].
end

# @params different_pairs
function test_equal_rejects(a as Any, b as Any, reason as Text) as Void
  rejects(function() as Void
    testing.equal(a, b).
  end, reason).
  testing.not_equal(a, b).
end

function different_pairs() as List[Any]
  return [
    [1, 2, "expected 2, got 1"],
    [1, 1.0, "expected Num 1.0, got Int 1"],
    [1, "1", "expected Text \"1\", got Int 1"],
    [nil, false, "expected Bool"],
    [[1, 2], [1, 3], "[1]: expected 3, got 2"],
    [[1], [1, 2], "expected 2 items, got 1"],
    [["a, b"], ["a", "b"], "[0]: expected \"a\", got \"a, b\""],
    [{"a": 1}, {"b": 1}, "missing key \"b\""],
    [{"a": 1, "b": 2}, {"a": 1}, "unexpected key \"b\""],
    [{"a": [1, 9]}, {"a": [1, 2]}, "[\"a\"][1]: expected 2, got 9"],
    [Point { x: 1, y: 2 }, Point { x: 1, y: 3 }, "Point { x: 1, y: 3 }"],
    [Point { x: 1, y: 2 }, Other { x: 1, y: 2 }, "expected Other"],
    [Holder { f: print }, Holder { f: print }, "Holder"]
  ].
end

function test_cyclic_values_do_not_hang() as Void
  let a as List[Any] be [].
  set a to [a].
  let loop as List[Any] be [nil].
  set loop[0] to loop.
  testing.raises_message(function() as Void
    testing.equal(loop, [loop]).
  end, "nested deeper").
end

function test_booleans_and_nil() as Void
  testing.is_true(true).
  testing.is_false(false).
  testing.is_nil(nil).
  testing.not_nil(0).
  rejects(function() as Void testing.is_true(false). end, "expected true").
  rejects(function() as Void testing.is_false(true). end, "expected false").
  rejects(function() as Void testing.is_nil(0). end, "expected nil, got 0").
  rejects(function() as Void testing.not_nil(nil). end, "got nil").
end

function test_identity() as Void
  let xs be [1].
  testing.same(xs, xs).
  rejects(function() as Void testing.same(xs, [1]). end, "same object").
end

function test_ordering() as Void
  testing.greater(2, 1).
  testing.greater(1.5, 1).
  testing.at_least(2, 2).
  testing.less("a", "b").
  testing.at_most(1, 1.0).
  rejects(function() as Void testing.greater(1, 1). end, "1 > 1").
  rejects(function() as Void testing.at_least(1, 2). end, "1 >= 2").
  rejects(function() as Void testing.less(2, 1.5). end, "2 < 1.5").
  rejects(function() as Void testing.at_most("b", "a"). end, "<=").
  rejects(function() as Void testing.less(1, "a"). end, "cannot order Int and Text").
end

function test_close() as Void
  testing.close(0.1 + 0.2, 0.3, 0.000001).
  rejects(function() as Void testing.close(1.0, 1.2, 0.1). end, "within 0.1").
  testing.close(1.5, 1.0, 0.5).
end

# The 0.1.0 VM says `NaN <= 1.0` is true; assertions must not.
function test_nan_never_satisfies_an_assertion() as Void
  let nan be 0.0 / 0.0.
  rejects(function() as Void testing.close(nan, 1.0, 1.0). end, "got nan").
  rejects(function() as Void testing.equal(nan, nan). end, "expected nan").
  rejects(function() as Void testing.at_least(nan, 1.0). end, "NaN").
  rejects(function() as Void testing.at_most(1, nan). end, "NaN").
end

function test_containers() as Void
  testing.contains("hello", "ell").
  testing.contains([1, [2]], [2]).
  testing.contains({"k": 1}, "k").
  testing.not_contains([1], 2).
  testing.has_length("é✓", 2).
  testing.is_type(Point { x: 1, y: 1 }, "Point").
  rejects(function() as Void testing.contains([1], 2). end, "to contain 2").
  rejects(function() as Void testing.not_contains("abc", "b"). end, "not to contain").
  rejects(function() as Void testing.has_length([1], 2). end, "expected length 2, got 1").
  rejects(function() as Void testing.is_type(1, "Text"). end, "expected type Text, got Int").
end

function test_expected_error_kinds() as Void
  testing.raises_kind(function() as Void raise "x". end, "error").
  rejects(function() as Void
    testing.raises_kind(function() as Void raise "x". end, "fault").
  end, "expected an error of kind \"fault\"").
  rejects(function() as Void
    testing.raises_message(function() as Void raise "x". end, "y").
  end, "containing \"y\"").
end

function test_show_is_unambiguous() as Void
  testing.equal(testing.show(["1", 1, "a\"b\n"]), "[\"1\", 1, \"a\\\"b\\n\"]").
  testing.equal(testing.show({"b": 1, "a": [nil]}), "{\"a\": [nil], \"b\": 1}").
end
