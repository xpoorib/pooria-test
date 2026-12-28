use "clock".
use "account".

function summary(a as Account) as Map[Text, Any]
  return {
    "owner": a.owner,
    "balance": a.balance,
    "fee": account.fee(a.balance),
    "year": clock.year()
  }.
end
