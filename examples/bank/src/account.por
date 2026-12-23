# A tiny account module used by the POORIA Test examples.
type Account { owner as Text, balance as Int, history as List[Any] }

function open_account(owner as Text) as Account
  return Account { owner: owner, balance: 0, history: [] }.
end

function deposit(a as Account, amount as Int) as Int
  if amount <= 0 then
    raise "amount must be positive".
  end
  set a.balance to a.balance + amount.
  return a.balance.
end

function withdraw(a as Account, amount as Int) as Int
  if amount > a.balance then
    raise "insufficient funds".
  end
  set a.balance to a.balance - amount.
  return a.balance.
end

# Monthly fee: 1% rounded down, at least 1, free from 10 000 upwards.
function fee(balance as Int) as Int
  if balance >= 10000 then
    return 0.
  else if balance < 200 then
    return 1.
  end
  return balance / 100.
end

# `notify` is a parameter so tests can pass a mock.
function transfer(from_account as Account, target as Account, amount as Int, notify as Func) as Void
  withdraw(from_account, amount).
  deposit(target, amount).
  notify(target.owner, amount).
end
