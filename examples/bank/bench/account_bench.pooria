# Run with: pooria-test benchmark bench
use "../src/account".

function bench_fee() as Void
  account.fee(1250).
end

function fixture_acct() as Account
  return account.open_account("ada").
end

function bench_deposit(acct as Account) as Void
  account.deposit(acct, 1).
end
