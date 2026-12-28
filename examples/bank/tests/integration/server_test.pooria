# Integration test: runs src/server.por as a real process and talks to it
# over HTTP. The runner starts it, waits for the `ready` line and stops it.
# @service bank ../../src/server.por ready "listening on http://127.0.0.1:(\d+)"
use testing.
use HTTP.

# @tag integration
function test_fee_over_http() as Void
  let reply be HTTP.get("http://127.0.0.1:" + testing.service("bank") + "/fee/1250").
  testing.equal(reply["status"], 200).
  testing.equal(reply["body"], "12").
end
