use testing.
use Strings.
use Collections.

# Runs a property that must fail and returns its report.
function failure(g as Gen, property as Func) as Text
  let e be testing.raises(function() as Void
    testing.for_all_runs(g, 500, property).
  end).
  testing.equal(e.kind, "assertion").
  return e.message.
end

function test_true_properties_pass() as Void
  testing.for_all(testing.texts(20), function(t as Text) as Bool
    return Strings.reverse(Strings.reverse(t)) == t.
  end).
end

function test_generators_respect_their_bounds() as Void
  testing.for_all(testing.ints(-3, 7), function(n as Int) as Bool
    return n >= -3 and n <= 7.
  end).
  testing.for_all(testing.nums(-1.0, 1.0), function(n as Num) as Bool
    return n >= -1.0 and n <= 1.0.
  end).
  testing.for_all(testing.lists(testing.bools(), 5), function(xs as List[Any]) as Bool
    return len(xs) <= 5.
  end).
  testing.for_all(testing.one_of([2, 4]), function(n as Int) as Bool
    return n == 2 or n == 4.
  end).
end

function test_ints_shrink_to_the_boundary() as Void
  let report be failure(testing.ints(0, 100000), function(n as Int) as Bool
    return n < 1234.
  end).
  testing.contains(report, "counterexample: 1234\n").
end

function test_lists_shrink_in_length_and_content() as Void
  let report be failure(testing.lists(testing.ints(0, 99), 30), function(xs as List[Any]) as Bool
    return len(xs) < 4.
  end).
  testing.contains(report, "counterexample: [0, 0, 0, 0]\n").
end

function test_tuples_shrink_each_position() as Void
  let g be testing.tuples([testing.ints(0, 1000), testing.bools()]).
  let report be failure(g, function(t as List[Any]) as Void
    testing.less(t[0], 10).
  end).
  testing.contains(report, "counterexample: [10, false]\n").
  testing.contains(report, "expected 10 < 10").
end

function test_errors_inside_properties_are_failures() as Void
  let report be failure(testing.ints(-5, 5), function(n as Int) as Void
    let x be 1 / n.
  end).
  testing.contains(report, "counterexample: 0\n").
  testing.contains(report, "fault: division by zero").
end

function test_same_seed_same_values() as Void
  let draws as List[Any] be [].
  for round from 1 to 2 do
    testing.seed_random(42).
    Collections.push(draws, [testing.random_int(0, 999), testing.random_int(0, 999)]).
  end
  testing.equal(draws[0], draws[1]).
end
