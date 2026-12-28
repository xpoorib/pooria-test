# HTTP front end; port 0 asks the operating system for a free port.
use Web.
use "account".

let app be Web.app().
Web.get(app, "/fee/:balance", function(req as Request) as Map[Any, Any]
  return Web.text(to_text(account.fee(to_int(req.params["balance"])))).
end).
Web.serve(app, "127.0.0.1", 0).
