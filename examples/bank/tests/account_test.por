# Unit tests: assertions, expected errors, fixtures, parameters and mocks.
use testing.
use "../src/account".

# @suite balance

# A parameter named `acct` receives the result of fixture_acct().
function fixture_acct() as Account
  let a be account.open_account("ada").
  account.deposit(a, 500).
  return a.
end

function test_deposit_adds_to_the_balance(acct as Account) as Void
  testing.equal(account.deposit(acct, 50), 550).
end

# Every test gets a fresh account, so the deposit above is not visible here.
function test_withdraw(acct as Account) as Void
  testing.equal(account.withdraw(acct, 100), 400).
end

# @raises error "insufficient funds"
function test_overdraft_is_rejected(acct as Account) as Void
  account.withdraw(acct, 501).
end

function test_bad_deposits_leave_the_balance_alone(acct as Account) as Void
  let e be testing.raises(function() as Void
    account.deposit(acct, -1).
  end).
  testing.equal(e.message, "amount must be positive").
  testing.equal(acct.balance, 500).
end

# @suite fees

# @params fee_cases
function test_fee(balance as Int, expected as Int) as Void
  testing.equal(account.fee(balance), expected).
end

function fee_cases() as List[Any]
  return [
    [0, 1],
    [199, 1],
    [200, 2],
    [9999, 99],
    [10000, 0]
  ].
end

# @suite transfers

function test_transfer_notifies_the_receiver(acct as Account) as Void
  let bob be account.open_account("bob").
  let notify be testing.mock(nil).
  account.transfer(acct, bob, 200, testing.fn2(notify)).
  testing.equal([acct.balance, bob.balance], [300, 200]).
  testing.called(notify, 1).
  testing.called_with(notify, ["bob", 200]).
end
