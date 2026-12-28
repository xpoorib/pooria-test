# Property-based tests: the runner generates inputs and shrinks failures.
use testing.
use "../src/account".

function test_fee_never_exceeds_one_percent_above_the_minimum() as Void
  testing.for_all(testing.ints(0, 1000000), function(balance as Int) as Bool
    let f be account.fee(balance).
    return f == 1 or f * 100 <= balance.
  end).
end

function test_deposits_add_up() as Void
  testing.for_all(testing.lists(testing.ints(1, 1000), 30), function(amounts as List[Int]) as Void
    let a be account.open_account("ada").
    let total be 0.
    for amount in amounts do
      account.deposit(a, amount).
      set total to total + amount.
    end
    testing.equal(a.balance, total).
  end).
end
