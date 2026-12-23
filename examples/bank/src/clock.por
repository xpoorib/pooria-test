use Time.

function year() as Int
  return Time.now() / 31556952000 + 1970.
end
