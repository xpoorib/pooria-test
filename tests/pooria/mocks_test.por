use testing.
use Files.

type Mailer { send as Func }

function rejects(f as Func, part as Text) as Void
  let e be testing.raises_message(f, part).
  testing.equal(e.kind, "assertion").
end

function test_records_calls_and_returns() as Void
  let m be testing.mock("ok").
  let mailer be Mailer { send: testing.fn2(m) }.
  testing.equal(mailer.send("ada", 1), "ok").
  mailer.send("bob", 2).
  testing.called(m, 2).
  testing.called_with(m, ["bob", 2]).
  testing.equal(m.calls, [["ada", 1], ["bob", 2]]).
  rejects(function() as Void testing.called(m, 1). end, "expected 1 calls, got 2").
  rejects(function() as Void testing.called_with(m, ["eve", 3]). end, "expected a call with").
end

function test_queued_results_then_fallback() as Void
  let m be testing.mock(0).
  testing.then_return(testing.then_return(m, 1), 2).
  let f be testing.fn0(m).
  testing.equal([f(), f(), f(), f()], [1, 2, 0, 0]).
end

function test_mock_can_raise() as Void
  let f be testing.fn1(testing.then_raise(testing.mock(nil), "offline")).
  let e be testing.raises(function() as Void
    f(1).
  end).
  testing.equal(e.message, "offline").
end

function test_mock_can_compute() as Void
  let m be testing.then_call(testing.mock(nil), function(args as List[Any]) as Any
    return len(args).
  end).
  let f be testing.fn3(m).
  testing.equal(f(1, 2, 3), 3).
end

function test_with_env_restores_after_an_error() as Void
  Files.set_env("PT_DEMO", "before").
  testing.with_env("PT_DEMO", "inside", function() as Void
    testing.equal(Files.env("PT_DEMO"), "inside").
  end).
  testing.raises(function() as Void
    testing.with_env("PT_DEMO", "inside", function() as Void
      raise "x".
    end).
  end).
  testing.equal(Files.env("PT_DEMO"), "before").
end
