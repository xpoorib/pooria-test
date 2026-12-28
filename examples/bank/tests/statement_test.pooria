# Dependency substitution and snapshots: the real clock module is replaced,
# so the statement is the same every year.
# @substitute ../src/clock.por fakes/clock.por
use testing.
use "../src/account".
use "../src/statement".

function test_statement_matches_the_snapshot() as Void
  let a be account.open_account("ada").
  account.deposit(a, 1250).
  testing.snapshot("statement", statement.summary(a)).
end
