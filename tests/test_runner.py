"""End-to-end tests: every check runs the real CLI against the real compiler."""

import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
import xml.etree.ElementTree as ET

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORDBG = os.environ.get("POORIA_DBG")
LSP = os.environ.get("POORIA_LSP")  # pooria-lsp's compiled server.js
BASE_ENV = {k: v for k, v in os.environ.items()
            if k not in ("GITHUB_ACTIONS", "GITHUB_STEP_SUMMARY")}
BASE_ENV["PYTHONPATH"] = REPO
BASE_ENV["PYTHONDONTWRITEBYTECODE"] = "1"


class Project(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="pt-self-")
        self.addCleanup(tmp.cleanup)
        self.root = os.path.realpath(tmp.name)

    def write(self, path, text):
        full = os.path.join(self.root, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8", newline="") as f:
            f.write(textwrap.dedent(text).lstrip("\n"))
        return full

    def cli(self, *args, env=None, stdin="", timeout=60):
        return subprocess.run([sys.executable, "-m", "pooria_test", *args], cwd=self.root,
                              env={**BASE_ENV, **(env or {})}, input=stdin,
                              capture_output=True, text=True, timeout=timeout)

    def run_json(self, *args, command="run", **kw):
        """Run, check that exit code and report agree, and index results by test name."""
        path = os.path.join(self.root, "out.json")
        done = self.cli(command, *args, "--json", path, **kw)
        self.assertIn(done.returncode, (0, 1), done.stdout + done.stderr)
        with open(path, encoding="utf-8") as f:
            self.report = json.load(f)
        self.stdout = done.stdout
        self.assertEqual(done.returncode == 0, self.report["ok"], done.stdout)
        return {t["name"]: t for t in self.report["tests"]}

    def statuses(self, *args, **kw):
        return {name: t["status"] for name, t in self.run_json(*args, **kw).items()}


class Verdicts(Project):
    def test_pass_fail_and_error_with_locations(self):
        self.write("a_test.pooria", """
            use testing.
            function helper(n as Int) as Int
              return 10 / n.
            end
            function test_ok() as Void
              testing.equal(helper(5), 2).
            end
            function test_wrong() as Void
              print("some output").
              testing.equal(helper(5), 3).
            end
            function test_builtin_assert() as Void
              assert(1 == 2, "plain").
            end
            function test_boom() as Void
              helper(0).
            end
            """)
        got = self.run_json()
        self.assertEqual(self.statuses(), {"test_ok": "passed", "test_wrong": "failed",
                                           "test_builtin_assert": "failed", "test_boom": "error"})
        self.assertEqual(got["test_wrong"]["line"], 10)
        self.assertIn("expected: 3", got["test_wrong"]["message"])
        self.assertEqual(got["test_wrong"]["output"], "some output\n")
        self.assertEqual(got["test_builtin_assert"]["message"], "plain")
        self.assertEqual((got["test_boom"]["line"], got["test_boom"]["kind"]), (3, "fault"))
        self.assertIn("division by zero", got["test_boom"]["message"])
        self.assertIn(">   10 |   testing.equal(helper(5), 3).", self.stdout)

    def test_expected_errors(self):
        self.write("a_test.pooria", """
            use testing.
            # @raises
            function test_any() as Void
              raise "x".
            end
            # @raises fault "zero"
            function test_match() as Void
              let x be 1 / 0.
            end
            # @raises error
            function test_wrong_kind() as Void
              let x be 1 / 0.
            end
            # @raises "abc"
            function test_wrong_message() as Void
              raise "xyz".
            end
            # @raises
            function test_nothing_raised() as Void
            end
            # A failed assertion is not "an error" unless asked for.
            # @raises
            function test_assertion_is_not_masked() as Void
              testing.equal(1, 2).
            end
            # @raises assertion
            function test_assertion_on_request() as Void
              testing.equal(1, 2).
            end
            """)
        self.assertEqual(self.statuses(), {
            "test_any": "passed", "test_match": "passed", "test_wrong_kind": "error",
            "test_wrong_message": "error", "test_nothing_raised": "failed",
            "test_assertion_is_not_masked": "failed", "test_assertion_on_request": "passed"})

    def test_skip_and_xfail(self):
        self.write("a_test.pooria", """
            use testing.
            # @skip not on this platform
            function test_static() as Void
              raise "never runs".
            end
            function test_dynamic() as Void
              testing.skip("no network").
            end
            # @xfail known bug
            function test_known() as Void
              testing.fail("bug").
            end
            # @xfail fixed already
            function test_fixed() as Void
            end
            """)
        got = self.run_json()
        self.assertEqual({k: v["status"] for k, v in got.items()}, {
            "test_static": "skipped", "test_dynamic": "skipped", "test_known": "xfailed",
            "test_fixed": "xpassed"})
        self.assertEqual(got["test_static"]["message"], "not on this platform")
        self.assertEqual(got["test_dynamic"]["message"], "no network")
        self.assertFalse(self.report["ok"])

    def test_script_style_files_match_por_test(self):
        self.write("ok_test.pooria", 'print("hi").\nassert(1 + 1 == 2, "math").\n')
        self.write("bad_test.pooria", '# comment\nassert(false, "nope").\n')
        self.write("exit_test.pooria", "use IO.\nIO.exit(3).\n")
        self.write("loop_test.pooria", "while true do\nend\n")
        got = {t["file"]: t for t in
               (self.run_json("--timeout", "300ms") and self.report["tests"])}
        self.assertEqual({k: v["status"] for k, v in got.items()}, {
            "ok_test.pooria": "passed", "bad_test.pooria": "failed", "exit_test.pooria": "error",
            "loop_test.pooria": "timeout"})
        self.assertEqual(got["bad_test.pooria"]["line"], 2)
        self.assertIn("exited with code 3", got["exit_test.pooria"]["message"])


    def test_lines_survive_every_way_out_of_a_helper(self):
        self.write("a_test.pooria", """
            use testing.
            function early(n as Int) as Void
              if n > 0 then
                return.
              end
            end
            function empty_list() as List[Int]
              return [].
            end
            function nested() as Int
              let f be function(x as Int) as Num
                return x.
              end.
              f(1).
              return 1. return 2.
            end
            function test_early() as Void
              early(1). testing.fail("here").
            end
            function test_inside() as Void
              testing.equal(empty_list(), [nested()]).
            end
            function test_continues() as Void
              if early_is(nested()) and nested() == 2 then
              end
              for x in [1, 2] do nested(). end testing.fail("here").
            end
            function early_is(n as Int) as Bool
              return n == 1.
            end
            """)
        got = self.run_json()
        self.assertEqual({k: v["line"] for k, v in got.items()},
                         {"test_early": 18, "test_inside": 21, "test_continues": 26})


class NeverFalselyPassing(Project):
    """A test may only be reported as passed when it ran to completion."""

    def test_exit_zero_inside_a_test_is_an_error(self):
        self.write("a_test.pooria", """
            use IO.
            function test_before() as Void
            end
            function test_quits() as Void
              IO.exit(0).
            end
            function test_after() as Void
            end
            """)
        self.assertEqual(self.statuses(), {
            "test_before": "passed", "test_quits": "error", "test_after": "passed"})

    def test_timeout_only_costs_the_hanging_test(self):
        self.write("a_test.pooria", """
            function test_before() as Void
            end
            # @timeout 200ms
            function test_hangs() as Void
              while true do
                print("noise").
              end
            end
            # @params cases
            function test_case(n as Int) as Void
              while n == 1 do
              end
            end
            function cases() as List[Int]
              return [0, 1, 2].
            end
            function test_after() as Void
            end
            """)
        start = time.monotonic()
        got = self.run_json("--timeout", "400ms")
        self.assertLess(time.monotonic() - start, 10)
        self.assertEqual({k: v["status"] for k, v in got.items()}, {
            "test_before": "passed", "test_hangs": "timeout", "test_case[0]": "passed",
            "test_case[1]": "timeout", "test_case[2]": "passed", "test_after": "passed"})
        self.assertLess(len(got["test_hangs"]["output"]), 300 * 1024)

    def test_exit_or_hang_while_listing_cases(self):
        self.write("a_test.pooria", """
            use IO.
            # @params quits
            function test_a(n as Int) as Void
            end
            function quits() as List[Int]
              IO.exit(0).
              return [1].
            end
            # @params hangs
            function test_b(n as Int) as Void
            end
            function hangs() as List[Int]
              while true do
              end
              return [1].
            end
            # @params none
            function test_c(n as Int) as Void
            end
            function none() as List[Int]
              return [].
            end
            # @params broken
            function test_d(n as Int) as Void
            end
            function broken() as List[Int]
              raise "no data".
            end
            function test_after() as Void
            end
            """)
        self.assertEqual(self.statuses("--timeout", "300ms"), {
            "test_a": "error", "test_b": "timeout", "test_c": "error", "test_d": "error",
            "test_after": "passed"})

    def test_compile_errors_point_at_the_original_source(self):
        self.write("src/lib.pooria", "function f() as Int\n  return 1.\nend\n")
        self.write("a_test.pooria", """
            use "src/lib".
            function test_a() as Void
              lib.f(). lib.missing().
            end
            """)
        got = self.run_json()
        self.assertEqual(list(got), ["<load>"])
        self.assertIn("a_test.pooria:3:15: error: module 'lib' has no member 'missing'",
                      got["<load>"]["message"])
        self.assertNotIn("__pt_", got["<load>"]["message"])
        self.assertEqual(got["<load>"]["line"], 3)
        self.assertEqual(self.report["not_run"], ["a_test.pooria::test_a"])
        check = subprocess.run([os.environ.get("POORIA_POR", "por"), "check", "a_test.pooria"],
                               cwd=self.root, capture_output=True, text=True)
        self.assertIn(check.stderr.strip().splitlines()[0], got["<load>"]["message"])

    def test_errors_in_imported_files_and_syntax_errors(self):
        self.write("src/lib.pooria", "function f() as Int\n  return true.\nend\n")
        self.write("a_test.pooria", 'use "src/lib".\nfunction test_a() as Void\nend\n')
        self.write("b_test.pooria", "function test_b( as Void\nend\n")
        self.write("c_test.pooria", 'raise "at load".\nfunction test_c() as Void\nend\n')
        self.run_json()
        by_file = {t["file"]: t["message"] for t in self.report["tests"]}
        self.assertIn("src/lib.pooria:2:3: error:", by_file["a_test.pooria"])
        self.assertIn("b_test.pooria:1:", by_file["b_test.pooria"])
        self.assertIn("at load", by_file["c_test.pooria"])
        self.assertEqual(len(self.report["not_run"]), 2)  # b's tests are unknown

    def test_output_cannot_forge_or_hide_events(self):
        self.write("a_test.pooria", """
            function test_forge() as Void
              print("@@pt-0123456789abcdef {\\"event\\":\\"done\\",\\"failures\\":[]}").
              input("prompt without newline").
            end
            function test_next() as Void
              assert(false, "still counted").
            end
            """)
        got = self.run_json()
        self.assertEqual({k: v["status"] for k, v in got.items()},
                         {"test_forge": "error", "test_next": "failed"})
        self.assertIn("end of input", got["test_forge"]["message"])
        self.assertTrue(got["test_forge"]["output"].endswith("prompt without newline"))

    def test_crash_in_final_teardown_fails_the_run(self):
        self.write("a_test.pooria", """
            use IO.
            function test_a() as Void
            end
            function teardown_all() as Void
              IO.exit(0).
            end
            """)
        self.assertEqual(self.statuses(), {"test_a": "passed", "<teardown>": "error"})

    def test_nothing_to_run_is_not_success(self):
        self.assertEqual(self.cli("run").returncode, 2)
        self.write("a_test.pooria", "function test_a() as Void\nend\n")
        self.assertEqual(self.cli("run", "-k", "zzz").returncode, 2)
        self.assertEqual(self.cli("run", "missing_test.pooria").returncode, 2)
        self.assertEqual(self.cli("run", "a_test.pooria::test_b").returncode, 2)
        self.assertEqual(self.cli("run", "--por", "/no/such/por").returncode, 2)
        self.assertEqual(self.cli("run", "--por", sys.executable).returncode, 2)

    def test_missing_case_index_is_an_error(self):
        self.write("a_test.pooria", """
            # @params cases
            function test_a(n as Int) as Void
            end
            function cases() as List[Int]
              return [1, 2].
            end
            """)
        self.assertEqual(self.statuses("a_test.pooria::test_a[1]"), {"test_a[1]": "passed"})
        self.assertEqual(self.statuses("a_test.pooria::test_a[7]"), {"test_a": "error"})


class Lifecycle(Project):
    def test_order_of_hooks_and_fixtures(self):
        self.write("a_test.pooria", """
            use Files.
            function log(t as Text) as Void
              Files.append("log.txt", t + " ").
            end
            function setup_all() as Void log("all+"). end
            function teardown_all() as Void log("all-"). end
            function setup_each() as Void log("each+"). end
            function teardown_each() as Void log("each-"). end
            # @scope module
            function fixture_db() as Int
              log("db+").
              return 7.
            end
            function teardown_db(n as Int) as Void log("db-"). end
            function fixture_user(db as Int) as Text
              log("user+").
              return "u" + to_text(db).
            end
            function teardown_user(u as Text) as Void log("user-"). end
            function fixture_pair(user as Text) as Text
              return user + user.
            end
            function test_one(pair as Text, user as Text) as Void
              assert(pair == "u7u7" and user == "u7", "injected").
              log("one").
            end
            function test_two(user as Text) as Void
              log("two").
              raise "x".
            end
            function test_three() as Void log("three"). end
            """)
        self.assertEqual(self.statuses(), {"test_one": "passed", "test_two": "error",
                                           "test_three": "passed"})
        with open(os.path.join(self.root, "log.txt")) as f:
            self.assertEqual(f.read().split(), (
                "all+ each+ db+ user+ one user- each- each+ user+ two user- each- "
                "each+ three each- db- all-").split())

    def test_failures_in_setup_and_teardown(self):
        self.write("each_test.pooria", """
            function teardown_each() as Void
              raise "cleanup".
            end
            function test_a() as Void
              assert(false, "body").
            end
            function test_b() as Void
            end
            """)
        self.write("all_test.pooria", """
            function setup_all() as Void
              raise "no database".
            end
            function test_c() as Void
            end
            """)
        self.write("fix_test.pooria", """
            function fixture_x() as Int
              raise "broken".
            end
            function teardown_x(x as Int) as Void
              raise "must not run".
            end
            function test_d(x as Int) as Void
            end
            # @raises
            function test_e(x as Int) as Void
              raise "expected".
            end
            """)
        got = self.run_json()
        self.assertEqual(set(t["status"] for t in got.values()), {"error"})
        self.assertIn("body\nerror: in teardown: cleanup", got["test_a"]["message"])
        self.assertIn("in setup_all: no database", got["test_c"]["message"])
        self.assertEqual(got["test_d"]["message"], "error: in setup: broken")
        self.assertIn("in setup: broken", got["test_e"]["message"])

    def test_tmp_dir_is_removed(self):
        self.write("a_test.pooria", """
            use Files.
            function test_a(tmp_dir as Text) as Void
              Files.write(Files.join(tmp_dir, "x"), "1").
              Files.write("where.txt", tmp_dir).
              assert(Files.is_dir(tmp_dir), "exists").
            end
            """)
        self.assertEqual(self.statuses(), {"test_a": "passed"})
        with open(os.path.join(self.root, "where.txt")) as f:
            self.assertFalse(os.path.exists(f.read()))

    def test_isolate_gives_each_test_fresh_module_state(self):
        self.write("a_test.pooria", """
            let count as Int be 0.
            function bump() as Int
              set count to count + 1.
              return count.
            end
            function test_a() as Void
              assert(bump() == 1, "fresh").
            end
            function test_b() as Void
              assert(bump() == 1, "fresh").
            end
            """)
        self.assertEqual(self.statuses(), {"test_a": "passed", "test_b": "failed"})
        self.assertEqual(self.statuses("--isolate"), {"test_a": "passed", "test_b": "passed"})

    def test_declaration_mistakes_are_errors(self):
        cases = {
            "function test_a(db as Int) as Void\nend\n": "no fixture_db for parameter 'db'",
            "function fixture_db() as Int\nreturn 1.\nend\n"
            "function test_a(db as Text) as Void\nend\n": "is Text but the fixture returns Int",
            "# @tiemout 3s\nfunction test_a() as Void\nend\n": "@tiemout does not apply",
            "# @skip\n\nfunction test_a() as Void\nend\n": "must be directly above",
            "# @params rows\nfunction test_a(n as Int) as Void\nend\n": "no function named 'rows'",
            "# @timeout soon\nfunction test_a() as Void\nend\n": "invalid duration",
            "function fixture_a(b as Int) as Int\nreturn b.\nend\n"
            "function fixture_b(a as Int) as Int\nreturn a.\nend\n"
            "function test_a(a as Int) as Void\nend\n": "fixture cycle",
            "# @substitute nope.pooria x.pooria\nfunction test_a() as Void\nend\n": "no such file x.pooria",
            "# @service s nope.pooria ready \"x\"\nfunction test_a() as Void\nend\n":
                "no such file nope.pooria",
        }
        for source, message in cases.items():
            with self.subTest(message):
                self.write("a_test.pooria", source)
                got = self.run_json()
                self.assertEqual(list(got), ["<load>"])
                self.assertIn(message, got["<load>"]["message"])


class Selection(Project):
    def setUp(self):
        super().setUp()
        self.write("tests/a_test.pooria", """
            # @suite maths
            # @tag slow net
            function test_one() as Void
            end
            # @suite words
            function test_two() as Void
            end
            """)
        self.write("tests/test_b.pooria", "function test_three() as Void\nend\n")
        self.write("tests/helper.pooria", "function test_no() as Void\nend\n")
        self.write("node_modules/x_test.pooria", "function test_no() as Void\nend\n")
        self.write(".hidden/x_test.pooria", "function test_no() as Void\nend\n")

    def test_discovery_and_filters(self):
        self.assertEqual(set(self.statuses()), {"test_one", "test_two", "test_three"})
        self.assertEqual(set(self.statuses("--tag", "slow")), {"test_one"})
        self.assertEqual(self.report["summary"]["deselected"], 2)
        self.assertEqual(set(self.statuses("--not-tag", "net")), {"test_two", "test_three"})
        self.assertEqual(set(self.statuses("-k", "maths,three")), {"test_one", "test_three"})
        self.assertEqual(set(self.statuses("-k", "a_test !one")), {"test_two"})
        self.assertEqual(set(self.statuses("tests/a_test.pooria::test_two")), {"test_two"})

    def test_discover_json(self):
        done = self.cli("discover", "--json")
        files = {f["file"]: f for f in json.loads(done.stdout)["files"]}
        one = files["tests/a_test.pooria"]["tests"][0]
        self.assertEqual((one["id"], one["line"], one["end_line"], one["suite"], one["tags"]),
                         ("tests/a_test.pooria::test_one", 3, 4, "maths", ["slow", "net"]))

    def test_config_file(self):
        self.write("pooria-test.json", '{"paths": ["tests/test_b.pooria"]}')
        self.assertEqual(set(self.statuses()), {"test_three"})
        self.write("pooria-test.json", '{"path": []}')
        done = self.cli("run")
        self.assertEqual(done.returncode, 2)
        self.assertIn("unknown or wrongly typed setting 'path'", done.stderr)

    def test_fail_fast_reports_what_did_not_run(self):
        self.write("tests/a_test.pooria", """
            function test_bad() as Void
              assert(false, "x").
            end
            function test_later() as Void
            end
            """)
        self.assertEqual(self.statuses("-x"), {"test_bad": "failed"})
        self.assertEqual(self.report["not_run"],
                         ["tests/a_test.pooria::test_later", "tests/test_b.pooria::test_three"])


class Features(Project):
    def test_snapshot_lifecycle(self):
        source = """
            use testing.
            function test_s() as Void
              testing.snapshot("data", {"b": [1, "x"], "a": VALUE}).
            end
            """
        self.write("a_test.pooria", source.replace("VALUE", "true"))
        got = self.run_json(env={"CI": "1"})
        self.assertEqual(got["test_s"]["status"], "failed")
        self.assertIn("no snapshot", got["test_s"]["message"])
        self.assertFalse(os.path.exists(os.path.join(self.root, "__snapshots__")))
        self.assertEqual(self.statuses("--update-snapshots"), {"test_s": "passed"})
        with open(os.path.join(self.root, "__snapshots__/a_test/test_s-data.snap")) as f:
            self.assertEqual(f.read(), '{\n  "a": true,\n  "b": [\n    1,\n    "x",\n  ],\n}')
        self.assertEqual(self.statuses(), {"test_s": "passed"})
        self.write("a_test.pooria", source.replace("VALUE", "false"))
        got = self.run_json()
        self.assertEqual(got["test_s"]["status"], "failed")
        self.assertIn('line 2\n  -   "a": true,\n  +   "a": false,', got["test_s"]["message"])

    def test_property_failure_is_reproducible(self):
        self.write("a_test.pooria", """
            use testing.
            function test_p() as Void
              testing.for_all(testing.ints(0, 100000), function(n as Int) as Bool
                return n % 7 != 3.
              end).
            end
            """)
        first = self.run_json("--seed", "99")["test_p"]
        self.assertEqual(first["status"], "failed")
        self.assertIn("--seed 99", first["message"])
        self.assertEqual(first["message"], self.run_json("--seed", "99")["test_p"]["message"])
        self.assertEqual(self.report["seed"], 99)

    def test_substitute_project_and_standard_modules(self):
        self.write("src/clock.pooria", "function now() as Int\n  return 1.\nend\n")
        self.write("src/app.pooria", """
            use Time.
            use "clock".
            use "sub/deep".
            function both() as Int
              return Time.now() + clock.now() + deep.now().
            end
            """)
        self.write("src/sub/deep.pooria", 'use "../clock".\nfunction now() as Int\n'
                                       '  return clock.now().\nend\n')
        self.write("tests/fakes/clock.pooria", 'use "extra".\nfunction now() as Int\n'
                                            '  return extra.n.\nend\n')
        self.write("tests/fakes/extra.pooria", "fix n as Int be 20.\n")
        self.write("tests/fakes/Time.pooria", "function now() as Int\n  return 1000.\nend\n")
        self.write("tests/a_test.pooria", """
            # @substitute ../src/clock.pooria fakes/clock.pooria
            # @substitute Time fakes/Time.pooria
            use testing.
            use "../src/app".
            function test_a() as Void
              testing.equal(app.both(), 1040).
            end
            """)
        self.write("tests/b_test.pooria", """
            use testing.
            use "../src/app".
            function test_b() as Void
              testing.greater(app.both(), 1000000).
            end
            """)
        self.assertEqual(self.statuses(), {"test_a": "passed", "test_b": "passed"})

    def test_service(self):
        self.write("server.pooria", """
            use Net.
            let s be Net.tcp_listen("127.0.0.1", 0, 5).
            print("port " + to_text(Net.tcp_local_port(s))).
            while true do
              let c be Net.tcp_accept(s, 0).
              Net.tcp_send(c, "hello").
              Net.tcp_close(c).
            end
            """)
        self.write("a_test.pooria", """
            # @service echo server.pooria ready "port (\\d+)"
            use testing.
            use Net.
            function test_talks() as Void
              let c be Net.tcp_connect("127.0.0.1", to_int(testing.service("echo")), 2000).
              testing.equal(Net.tcp_recv(c, 100, 2000), "hello").
              Net.tcp_close(c).
            end
            """)
        self.assertEqual(self.statuses(), {"test_talks": "passed"})
        left = subprocess.run(["pgrep", "-f", self.root], capture_output=True, text=True).stdout
        self.assertEqual(left, "")
        self.write("server.pooria", 'print("starting").\nraise "port in use".\n')
        got = self.run_json()
        self.assertEqual(list(got), ["<load>"])
        self.assertIn("port in use", got["<load>"]["message"])
        self.write("server.pooria", "while true do\nend\n")
        self.assertIn("not ready after 0.3s",
                      self.run_json("--timeout", "300ms")["<load>"]["message"])

    def test_parallel_runs_agree_and_overlap(self):
        for i in range(4):
            self.write(f"p{i}_test.pooria", f"""
                use Time.
                function test_{i}() as Void
                  Time.sleep(400).
                  assert({i} != 2, "two").
                end
                """)
        self.write("serial_test.pooria", "# @serial\nfunction test_s() as Void\nend\n")
        want = {"test_0": "passed", "test_1": "passed", "test_2": "failed", "test_3": "passed",
                "test_s": "passed"}
        self.assertEqual(self.statuses("-j", "4"), want)
        self.assertLess(self.report["seconds"], 1.5)
        self.assertEqual(self.statuses(), want)
        self.assertGreater(self.report["seconds"], 1.5)

    def test_odd_files(self):
        self.write("my-odd.name_test.pooria", "function test_a() as Void\nend\n")
        self.write("crlf_test.pooria", "# é\r\nfunction test_b() as Void\r\n"
                                    "  assert(false, \"é\").\r\nend\r\n")
        got = self.run_json()
        self.assertEqual(got["test_a"]["status"], "passed")
        self.assertEqual((got["test_b"]["message"], got["test_b"]["line"]), ("é", 3))

    def test_installed_packages_resolve(self):
        self.write("pooria.json", '{"name": "app", "version": "0.1.0"}')
        self.write(".pooria/packages/greet/1.0.0/pooria.json",
                   '{"name": "greet", "version": "1.0.0", "main": "main.pooria"}')
        self.write(".pooria/packages/greet/1.0.0/main.pooria",
                   'function hi() as Text\n  return "hi".\nend\n')
        self.write("tests/a_test.pooria", """
            use testing.
            use greet.
            function test_a() as Void
              testing.equal(greet.hi(), "hi").
            end
            """)
        self.assertEqual(self.statuses(), {"test_a": "passed"})

    def test_init_makes_testing_visible_to_the_compiler(self):
        self.write("a_test.pooria", "use testing.\ntesting.equal(1, 1).\n")
        por = os.environ.get("POORIA_POR", "por")
        run = [por, "run", "a_test.pooria"]
        self.assertNotEqual(subprocess.run(run, cwd=self.root, capture_output=True).returncode, 0)
        self.assertEqual(self.cli("init").returncode, 0)
        self.assertEqual(subprocess.run(run, cwd=self.root, capture_output=True).returncode, 0)


class Reports(Project):
    SOURCE = """
        # @suite s
        function test_ok() as Void
        end
        function test_bad() as Void
          print("a<b>&\u0001").
          assert(false, "x < y & \\"z\\"").
        end
        function test_err() as Void
          raise "boom".
        end
        # @skip later
        function test_skip() as Void
        end
        """

    def test_junit(self):
        self.write("tests/a_test.pooria", self.SOURCE)
        self.assertEqual(self.cli("run", "--junit", "r/out.xml").returncode, 1)
        root = ET.parse(os.path.join(self.root, "r/out.xml")).getroot()
        self.assertEqual({k: root.get(k) for k in ("tests", "failures", "errors", "skipped")},
                         {"tests": "4", "failures": "1", "errors": "1", "skipped": "1"})
        cases = {c.get("name"): c for c in root.iter("testcase")}
        self.assertEqual(cases["test_ok"].get("classname"), "tests.a_test.s")
        self.assertEqual(len(cases["test_ok"]), 0)
        self.assertEqual(cases["test_bad"].find("failure").get("message"), 'x < y & "z"')
        self.assertEqual(cases["test_err"].find("error").get("message"), "error: boom")

    def test_json_on_stdout_is_pure(self):
        self.write("a_test.pooria", self.SOURCE)
        done = self.cli("run", "--json", "-")
        self.assertEqual(json.loads(done.stdout)["summary"]["passed"], 1)
        self.assertIn("1 passed", done.stderr)

    def test_github_annotations_and_summary(self):
        self.write("a_test.pooria", self.SOURCE)
        summary = os.path.join(self.root, "summary.md")
        done = self.cli("run", env={"GITHUB_ACTIONS": "true", "GITHUB_STEP_SUMMARY": summary})
        self.assertIn("::error file=a_test.pooria,line=6,title=a_test.pooria%3A%3Atest_bad::x < y",
                      done.stdout)
        with open(summary) as f:
            self.assertIn("`a_test.pooria::test_err` (error, line 9)", f.read())


class Coverage(Project):
    def setUp(self):
        super().setUp()
        self.write("src/a.pooria", """
            function grade(n as Int) as Text
              if n > 90 then
                return "A".
              else if n > 50 then
                return "B".
              end
              return "C".
            end
            function safe(f as Func) as Bool
              attempt
                f().
              rescue
                return false.
              end
              return true.
            end
            let unused be function() as Int
              return 1.
            end.
            """)
        self.write("src/never.pooria", "function x() as Int\n  return 1.\nend\n")
        self.write("tests/a_test.pooria", """
            use testing.
            use "../src/a".
            function test_grade() as Void
              testing.equal(a.grade(95), "A").
              testing.equal(a.grade(1), "C").
              testing.is_false(a.safe(function() as Void raise "x". end)).
            end
            """)

    def measure(self, *args):
        done = self.cli("coverage", "--coverage-json", "c.json", "--lcov", "c.info", *args)
        with open(os.path.join(self.root, "c.json")) as f:
            data = json.load(f)
        return done, data, {f["file"]: f for f in data["files"]}

    def test_exact_numbers(self):
        done, data, files = self.measure()
        self.assertEqual(done.returncode, 0, done.stdout)
        a = files["src/a.pooria"]
        self.assertEqual(a["missing_lines"], [5, 15, 18])
        self.assertEqual((a["statements"]["covered"], a["statements"]["total"]), (7, 10))
        self.assertEqual((a["branches"]["covered"], a["branches"]["total"]), (2, 3))
        self.assertEqual((a["functions"]["covered"], a["functions"]["total"]), (2, 3))
        self.assertEqual(files["src/never.pooria"]["statements"]["percent"], 0)
        with open(os.path.join(self.root, "c.info")) as f:
            text = f.read()
        self.assertIn("SF:src/a.pooria\n", text)
        self.assertIn("DA:3,1\n", text)
        self.assertIn("DA:5,0\n", text)

    def test_fail_under_and_failing_tests(self):
        self.assertEqual(self.measure("--fail-under", "99")[0].returncode, 1)
        self.assertEqual(self.measure("--fail-under", "50")[0].returncode, 0)
        self.write("tests/b_test.pooria", "function test_b() as Void\n  raise \"x\".\nend\n")
        self.assertEqual(self.measure()[0].returncode, 1)

    def test_hits_survive_a_killed_process(self):
        self.write("tests/a_test.pooria", """
            use "../src/a".
            function test_hang() as Void
              a.grade(60).
              while true do
              end
            end
            """)
        done, _, files = self.measure("--timeout", "300ms")
        self.assertEqual(done.returncode, 1)
        self.assertNotIn(5, files["src/a.pooria"]["missing_lines"])

    def test_modules_that_declare_the_injected_native(self):
        self.write("src/a.pooria", """
            native append_file(path as Text, data as Text) as Void.
            let big as Int be 0.
            """ + "            set big to big + 1.\n" * 700)
        self.write("src/b.pooria", "function append_file(n as Int) as Int\n  return n.\nend\n"
                                "let x be append_file(1).\n")
        self.write("tests/a_test.pooria", """
            use "../src/a".
            use "../src/b".
            function test_a() as Void
              assert(a.big == 700 and b.x == 1, "ran").
            end
            """)
        done, _, files = self.measure()
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertEqual(files["src/a.pooria"]["statements"]["covered"], 701)
        self.assertEqual(files["src/b.pooria"]["statements"]["percent"], 100)


class Benchmarks(Project):
    def bench(self, body, *args):
        self.write("b_bench.pooria", f"""
            function fixture_n() as Int
              return 3.
            end
            function bench_loop(n as Int) as Void
              {body}
            end
            """)
        return self.cli("benchmark", "--samples", "5", "--sample-time", "2ms", *args)

    def test_measures_saves_and_detects_regressions(self):
        fast, slow = "let x be n * 2.", "for i from 1 to 2000 do let x be i * n. end"
        done = self.bench(fast, "--save", "base.json")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        with open(os.path.join(self.root, "base.json")) as f:
            row = json.load(f)["benchmarks"][0]
        self.assertEqual(row["samples"], 5)
        self.assertTrue(0 < row["min"] <= row["median"] <= row["max"] < 0.001)
        done = self.bench(slow, "--compare", "base.json")
        self.assertEqual(done.returncode, 1)
        self.assertIn("REGRESSED", done.stdout)
        self.assertEqual(self.bench(fast, "--compare", "base.json",
                                    "--max-regression", "900").returncode, 0)

    def test_failing_benchmark_fails(self):
        done = self.bench('raise "no".', "--save", "base.json")
        self.assertEqual(done.returncode, 1)
        self.assertFalse(os.path.exists(os.path.join(self.root, "base.json")))


class Documentation(Project):
    def test_examples_in_the_documents_run(self):
        count = 0
        for name in ("README.md", "docs/writing-tests.md"):
            text = pathlib.Path(REPO, name).read_text(encoding="utf-8")
            for code in re.findall(r"^```pooria\n(.*?)^```", text, re.M | re.S):
                count += 1
                bench = "function bench_" in code
                self.write(f"{count}_{'bench' if bench else 'test'}.pooria", code)
        self.assertGreaterEqual(count, 7)
        self.assertEqual(set(self.statuses().values()), {"passed"}, self.stdout)
        done = self.cli("benchmark", "--samples", "2", "--sample-time", "1ms")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)


class Rpc:
    """Content-Length framed JSON over stdio, as used by LSP and DAP."""

    def __init__(self, command, cwd, env):
        self.child = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.PIPE,
                                      stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.watchdog = threading.Timer(30, self.child.kill)
        self.watchdog.start()

    def send(self, message):
        body = json.dumps(message).encode()
        self.child.stdin.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)
        self.child.stdin.flush()

    def read_until(self, wanted):
        while True:
            size = None
            while (line := self.child.stdout.readline()) not in (b"\r\n", b""):
                if line.lower().startswith(b"content-length:"):
                    size = int(line.split(b":")[1])
            if size is None:
                raise AssertionError("server closed its output or timed out")
            message = json.loads(self.child.stdout.read(size))
            if wanted(message):
                return message

    def close(self):
        self.watchdog.cancel()
        self.child.kill()
        self.child.wait()
        self.child.stdin.close()
        self.child.stdout.close()


class Tools(Project):
    def test_watch_reruns_only_affected_tests(self):
        self.write("src/a.pooria", "fix n as Int be 1.\n")
        self.write("a_test.pooria", 'use "src/a".\nfunction test_a() as Void\n'
                                 '  assert(a.n == 1, "one").\nend\n')
        self.write("b_test.pooria", "function test_b() as Void\nend\n")
        child = subprocess.Popen(
            [sys.executable, "-u", "-m", "pooria_test", "watch", "--max-runs", "2",
             "--interval", "0.05"], cwd=self.root, env=BASE_ENV, stdout=subprocess.PIPE, text=True)
        first = ""
        while "2 passed" not in first:
            line = child.stdout.readline()
            self.assertTrue(line, first)
            first += line
        self.write("src/a.pooria", "fix n as Int be 2.  # changed\n")
        rest, _ = child.communicate(timeout=20)
        self.assertEqual(child.returncode, 1)
        self.assertIn("changed: src/a.pooria", rest)
        self.assertIn("1 failed", rest)
        self.assertNotIn("b_test.pooria", rest)

    def test_release_artifacts_and_package_manager(self):
        out = pathlib.Path(self.root, "dist")
        done = subprocess.run([sys.executable, os.path.join(REPO, "scripts/dist.py"),
                               "--out", str(out), "--url", out.as_uri()],
                              env=BASE_ENV, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.write("pooria.json", '{"name": "app", "version": "0.1.0"}')
        self.write("a_test.pooria", "use testing.\ntesting.equal([1], [1]).\nprint(\"ran\").\n")
        por = os.environ.get("POORIA_POR", "por")
        env = {**BASE_ENV, "POORIA_HOME": os.path.join(self.root, "home")}
        for command, text in (
                (["install", "testing", "--registry", str(out / "registry")], ""),
                (["verify"], ""), (["run", "a_test.pooria"], "ran"), (["test", "a_test.pooria"], "1 passed")):
            done = subprocess.run([por, *command], cwd=self.root, env=env,
                                  capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, (command, done.stdout, done.stderr))
            self.assertIn(text, done.stdout)
        archive = subprocess.run([sys.executable, str(out / "pooria-test.pyz"), "run", "a_test.pooria"],
                                 cwd=self.root, env={k: v for k, v in env.items() if k != "PYTHONPATH"},
                                 capture_output=True, text=True)
        self.assertEqual(archive.returncode, 0, archive.stdout + archive.stderr)
        self.assertIn("1 passed", archive.stdout)

    def test_debug_needs_init_and_one_test(self):
        self.write("a_test.pooria", "use testing.\nfunction test_a() as Void\n  testing.equal(1, 1).\n"
                                 "end\nfunction test_b() as Void\nend\n")
        any_program = ["--pordbg", sys.executable]
        done = self.cli("debug", "a_test.pooria::test_a", *any_program)
        self.assertEqual(done.returncode, 2)
        self.assertIn("pooria-test init", done.stderr)
        self.assertEqual(self.cli("debug", "a_test.pooria", *any_program).returncode, 2)

    @unittest.skipUnless(PORDBG, "set POORIA_DBG to a pordbg binary")
    def test_debugger_stops_in_the_original_test_file(self):
        self.write("tests/a_test.pooria", """
            use testing.
            # @params cases
            function test_a(n as Int) as Void
              let twice be n * 2.
              testing.equal(twice, 8).
            end
            function cases() as List[Int]
              return [3, 4].
            end
            """)
        self.assertEqual(self.cli("init").returncode, 0)
        done = self.cli("debug", "tests/a_test.pooria::test_a[1]", stdin="print n\ncontinue\n")
        self.assertIn("tests/a_test.pooria:4 in test_a\n", done.stdout)
        self.assertTrue(re.search(r"^4$", done.stdout, re.M), done.stdout)
        self.assertNotIn("test_a[0]", done.stdout)

    @unittest.skipUnless(PORDBG, "set POORIA_DBG to a pordbg binary")
    def test_generated_launch_configuration_works_over_dap(self):
        source = self.write("a_test.pooria", """
            use testing.
            function test_a() as Void
              let x be 41.
              testing.equal(x + 1, 42).
            end
            """)
        self.assertEqual(self.cli("init").returncode, 0)
        done = self.cli("debug", "a_test.pooria::test_a", "--launch-json")
        self.assertEqual(done.returncode, 0, done.stderr)
        config = json.loads(done.stdout)
        launch = config.get("configurations", [config])[0]
        resolve = lambda v: v.replace("${workspaceFolder}", self.root) if isinstance(v, str) else v
        launch = {k: resolve(v) for k, v in launch.items()}
        dap = Rpc([PORDBG, "--dap"], launch.get("cwd", self.root),
                  {**BASE_ENV, **launch.get("env", {})})
        self.addCleanup(dap.close)

        def request(seq, command, arguments):
            dap.send({"seq": seq, "type": "request", "command": command, "arguments": arguments})
            reply = dap.read_until(lambda m: m.get("request_seq") == seq)
            self.assertTrue(reply["success"], reply)
            return reply.get("body", {})

        request(1, "initialize", {"adapterID": "pooria"})
        request(2, "launch", launch)
        request(3, "setBreakpoints", {"source": {"path": source}, "breakpoints": [{"line": 4}]})
        request(4, "configurationDone", {})
        # stopOnEntry may stop in the generated driver first
        for seq in range(5, 9):
            dap.read_until(lambda m: m.get("event") == "stopped")
            frame = request(seq * 10, "stackTrace", {"threadId": 1})["stackFrames"][0]
            if frame["name"] == "test_a":
                break
            request(seq * 10 + 1, "continue", {"threadId": 1})
        self.assertEqual((frame["name"], frame["line"]), ("test_a", 4))
        self.assertTrue(os.path.samefile(frame["source"]["path"], source), frame)

    @unittest.skipUnless(LSP, "set POORIA_LSP to pooria-lsp's server.js")
    def test_language_server_resolves_the_library_after_init(self):
        good = "use testing.\nfunction test_a() as Void\n  testing.equal(1, 1).\nend\n"
        bad = good.replace("equal(1, 1)", "is_true(1)")
        self.write("a_test.pooria", good)
        self.assertEqual(self.cli("init").returncode, 0)
        root = pathlib.Path(self.root).as_uri()
        lsp = Rpc(["node", LSP, "--stdio"], self.root, BASE_ENV)
        self.addCleanup(lsp.close)
        lsp.send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "processId": None, "rootUri": root, "capabilities": {},
            "workspaceFolders": [{"uri": root, "name": "x"}]}})
        lsp.read_until(lambda m: m.get("id") == 1)
        lsp.send({"jsonrpc": "2.0", "method": "initialized", "params": {}})

        def diagnostics(name, text):
            uri = f"{root}/{name}"
            lsp.send({"jsonrpc": "2.0", "method": "textDocument/didOpen", "params": {
                "textDocument": {"uri": uri, "languageId": "pooria", "version": 1, "text": text}}})
            reply = lsp.read_until(lambda m: m.get("method") == "textDocument/publishDiagnostics"
                                   and m["params"]["uri"] == uri)
            return [d["message"] for d in reply["params"]["diagnostics"]]

        self.assertEqual(diagnostics("a_test.pooria", good), [])
        found = diagnostics("b_test.pooria", bad)
        self.assertEqual(len(found), 1, found)
        self.assertIn("Bool", found[0])


if __name__ == "__main__":
    unittest.main()
