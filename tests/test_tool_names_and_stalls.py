"""Dec 9 public-company job 3f9ec635: bare tool names and relaunched sessions that could not progress."""
import ast
import io
import json
import re
import tempfile
import time
from pathlib import Path
from unittest import TestCase, mock

from tyche_arena import host, native_counts
from scripts import codex_tyche as runner
import research_tools
import run_attempt
import tyche_tools

BARE = re.compile(r"(?<!\w)tyche_(?:inspect|start|lookup|claim|review|finish)(?!\w)")
SHORT = re.compile(r"(?<![\w.])(?:inspect|lookup|finish|review|claim|start)\(")
FULL_NAMES = ["mcp__tyche__" + name for name in research_tools.TOOLS]


def source(url):
    return {"tool": "firecrawl_scrape", "payload": {"url": url, "formats": ["markdown"],
            "onlyMainContent": True, "proxy": "basic", "parsers": []}}


APPROVED = [source("https://company.example/news/first.html"), source("https://company.example/about/second.htm")]


class ToolNameTests(TestCase):
    def test_rewrite_is_exact_and_idempotent(self):
        text = ("Use tyche_inspect first, then tools.tyche_lookup({...}); call tyche_finish. Keep mcp__tyche__tyche_review, "
                "tyche_tools.py, tyche_review_ref and TYCHE_FINALIZATION_ONLY unchanged.")
        once = research_tools.callable_tool_names(text)
        self.assertEqual(once, research_tools.callable_tool_names(once))
        self.assertIn("Use mcp__tyche__tyche_inspect first", once)
        self.assertIn("tools.mcp__tyche__tyche_lookup(", once)
        self.assertIn("call mcp__tyche__tyche_finish.", once)
        self.assertIn("Keep mcp__tyche__tyche_review,", once)
        for kept in ("tyche_tools.py", "tyche_review_ref", "TYCHE_FINALIZATION_ONLY"):
            self.assertIn(kept, once)
        self.assertIsNone(BARE.search(once))

    def test_developer_instructions_state_the_rule_once_and_use_callable_names(self):
        for requests in (APPROVED, None):
            with self.subTest(public_company=requests is not None):
                text = host.instructions(requests)
                self.assertTrue(text.startswith(research_tools.tool_name_rule()))
                self.assertEqual(text.count("callable only by their full names"), 1)
                for name in FULL_NAMES:
                    self.assertIn(name, text)
                self.assertIsNone(BARE.search(text), BARE.findall(text)[:5])
        self.assertIsNone(BARE.search(runner.standing_instructions()))

    def test_public_tool_reference_matches_the_codex_tool_mode(self):
        direct = research_tools.native_tool_card(code_mode=False)
        self.assertNotIn("exec", direct)
        self.assertIn("direct tool calls, not shell commands", direct)
        self.assertIn("mcp__tyche__tyche_lookup({checks})", direct)
        self.assertNotIn("tools.", direct)
        self.assertIn("TYCHE's native tools in exec", research_tools.native_tool_card())  # code mode unchanged
        with mock.patch.object(host, "CODE_MODE", False):
            self.assertIn(direct, host.instructions(APPROVED))
        with mock.patch.object(host, "CODE_MODE", True):
            self.assertIn(research_tools.native_tool_card(), host.instructions(APPROVED))

    def test_harness_string_literals_use_callable_names(self):
        """Guidance the code writes (prompts, next hints, errors) names tools as callable at its source, so tool
        replies need no rewriting. Exact tool names (comparisons, keys) and docstrings are allowed."""
        root = Path(host.__file__).resolve().parents[1]
        scripts = root / ".agents/skills/lead-sourcing/scripts"
        files = [*scripts.glob("*.py"), *(root / "tyche_arena").glob("*.py"), *(root / "scripts").glob("*.py")]
        found = []
        for path in files:
            tree = ast.parse(path.read_text(encoding="utf-8"))
            docstrings = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr)
                          and isinstance(node.value, ast.Constant)}
            for node in ast.walk(tree):
                if (isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings
                        and node.value not in research_tools.TOOLS
                        and (BARE.search(node.value) or SHORT.search(node.value))):
                    found.append(f"{path.name}:{node.lineno}")
        self.assertEqual(found, [])

    def test_public_guidance_captures_every_approved_page(self):
        text = host.instructions(APPROVED)
        self.assertIn("Capture every approved page once before the final review", text)
        self.assertNotIn("Choose the relevant approved pages", text)

    def test_harness_hints_use_callable_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            from tyche_arena.tools import ArenaResearchTools
            result = ArenaResearchTools(Path(tmp) / "results.json").call("tyche_inspect", {})
        self.assertEqual(result, {"status": "not_started", "next": "Use mcp__tyche__tyche_start with the interpreted request"})

    def test_captured_text_and_approved_payloads_stay_byte_identical(self):
        page = "Developer docs: call tyche_inspect(ref) or tyche_review to read saved pages."
        with tempfile.TemporaryDirectory() as tmp:
            receipt = Path(tmp) / "receipts" / "lookup-a.json"
            receipt.parent.mkdir()
            receipt.write_text(json.dumps({"provider_response": {"body": {"markdown": page}}, "rows": [
                {"evidence_text": page}]}), encoding="utf-8")
            stored = receipt.read_bytes()

            class Session:
                def call(self, name, arguments):
                    if name == "tyche_inspect":
                        return dict(json.loads(receipt.read_text(encoding="utf-8")), next="Quote it exactly.")
                    raise ValueError("Closest captured text: " + json.dumps(page))

            replies = self.serve(Session(), [
                {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "tyche_inspect", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "tyche_review", "arguments": {}}}])
            returned = json.loads(replies[1]["content"][0]["text"])
            self.assertEqual(returned["rows"][0]["evidence_text"], page)
            self.assertEqual(returned["provider_response"]["body"]["markdown"], page)
            self.assertEqual(replies[2]["content"][0]["text"], "Closest captured text: " + json.dumps(page))
            self.assertEqual(receipt.read_bytes(), stored)
        # An approved request whose URL contains a tool name reaches the model exactly as approved.
        approved = [source("https://company.example/docs/tyche_inspect")]
        self.assertIn(json.dumps(approved, ensure_ascii=True, sort_keys=True), host.instructions(approved))
        with tempfile.TemporaryDirectory() as tmp:
            prompt = "Choose evidence:\n" + json.dumps(approved, sort_keys=True)
            self.assertEqual(self._codex_once(Path(tmp), prompt, b"done\n", 0)[0], prompt)

    def test_tool_descriptions_use_callable_names(self):
        replies = self.serve(object(), [{"jsonrpc": "2.0", "id": 1, "method": "tools/list"}])
        listed = json.dumps(replies[1])
        self.assertEqual(sorted(tool["name"] for tool in replies[1]["tools"]), sorted(research_tools.TOOLS))
        self.assertIsNone(BARE.search(listed.replace('"name": "', '"name": "x')))
        self.assertIn("mcp__tyche__tyche_lookup", listed)

    @staticmethod
    def serve(session, messages):
        outgoing = io.StringIO()

        def incoming():  # keep input open until every call has replied, as Codex does
            yield from (json.dumps(message) + "\n" for message in messages)
            until = time.monotonic() + 10
            while outgoing.getvalue().count("\n") < len(messages) and time.monotonic() < until:
                time.sleep(0.01)

        tyche_tools.serve(session, incoming(), outgoing)
        return {m["id"]: m["result"] for m in map(json.loads, outgoing.getvalue().splitlines())}

    @staticmethod
    def _codex_once(run_dir, prompt, output, returncode):
        seen = []

        class Process:
            pid = 999999

            def __init__(self, command, stdin, stdout, **options):
                seen.append(stdin.read().decode())
                stdout.write(output)
                self.returncode = returncode

            def wait(self, timeout=None):
                return self.returncode

        receipt = {}
        runtime = mock.Mock(CODEX_BINARY="/test/codex")
        with mock.patch.object(host.subprocess, "Popen", Process), mock.patch.object(host.os, "killpg"):
            code = host._codex_once(runtime, {}, run_dir, prompt, lambda: 60, host._Receipt(receipt, lambda: None))
        return seen[0], code, receipt


class SupervisorHost:
    """The supervisor's host interface, recording each session it is asked to run."""
    receipts_directory = "worker-executions"

    def __init__(self, exhausted=None, executions=()):
        self.exhausted, self.executions, self.sessions = exhausted, list(executions), []

    def prepare(self, request_file, env):
        return None

    def export_partial(self, run_file, env):
        return {"partial": True}

    def sourcing_exhausted(self, run_file):
        return self.exhausted

    def run_once(self, command, request_file, worker_env, profile, *, deadline, terminal, attempt):
        self.sessions.append({"terminal": terminal, "prompt": command[-1]})
        execution = self.executions.pop(0) if self.executions else {"status": "complete", "exit_code": 0}
        return {"status": "incomplete", "delivery_allowed": False}, execution


class StallTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.run_dir = Path(self.tmp.name)
        self.request_file = self.run_dir / "request.json"
        self.request_file.write_text("{}")
        self.env = {"TYCHE_RUN_STARTED_AT": "2026-12-09T00:00:00+00:00", "TYCHE_PARALLEL_WORKERS": "1"}

    def tearDown(self):
        self.tmp.cleanup()

    def supervise(self, supervisor_host, stop="continue", **saved):
        document = {"stop_check": {"started_at": self.env["TYCHE_RUN_STARTED_AT"]}, **saved}
        stops = list(stop) if isinstance(stop, list) else [stop]
        with mock.patch.object(runner, "saved_run", return_value=document), \
                mock.patch.object(run_attempt, "recover_completed_attempts", return_value={"errors": []}), \
                mock.patch.object(research_tools.ResearchTools, "_overview",
                                  side_effect=lambda: {"stop": stops.pop(0) if len(stops) > 1 else stops[0]}), \
                mock.patch.object(runner, "research_deadline", return_value=None), \
                mock.patch.object(runner, "research_close", return_value=None):
            code = runner._supervise_worker(["codex", "exec", "Use mcp__tyche__tyche_inspect first."], self.request_file,
                                            self.env, self.run_dir, host=supervisor_host)
        return code, json.loads((self.run_dir / "worker-status.json").read_text())

    def test_exhausted_public_sources_get_one_final_review_then_stop(self):
        fake = SupervisorHost(exhausted="approved_sources_exhausted")
        code, status = self.supervise(fake)
        self.assertEqual(code, 1)
        self.assertEqual([s["terminal"] for s in fake.sessions], [True])
        self.assertEqual(status["reason"], "approved_sources_exhausted")
        self.assertFalse(status["delivery_allowed"])
        self.assertIn("mcp__tyche__tyche_finish", fake.sessions[0]["prompt"])
        self.assertIsNone(BARE.search(fake.sessions[0]["prompt"]))

    def test_without_exhaustion_research_continues_as_before(self):
        fake = SupervisorHost(exhausted=None)
        code, status = self.supervise(fake)
        self.assertEqual(code, 1)
        self.assertEqual(status["reason"], "repeated_worker_no_progress")
        self.assertEqual([s["terminal"] for s in fake.sessions], [False] * runner.MAX_UNCHANGED_EXITS)
        self.assertIn("mcp__tyche__tyche_inspect first", fake.sessions[-1]["prompt"])
        self.assertIsNone(BARE.search(fake.sessions[-1]["prompt"]))

    def test_exhaustion_is_ignored_once_the_run_has_a_delivery_stop(self):
        fake = SupervisorHost(exhausted="approved_sources_exhausted")
        code, status = self.supervise(fake, stop="target_met")
        self.assertEqual((code, status["reason"]), (1, "repeated_worker_no_progress"))
        self.assertEqual([s["terminal"] for s in fake.sessions], [True] * runner.MAX_UNCHANGED_EXITS)

    def test_unreachable_tools_get_one_final_review_when_companies_are_pending(self):
        unreachable = {"status": "complete", "exit_code": 0, "failure_kind": "tools_unreachable"}
        fake = SupervisorHost(executions=[dict(unreachable), dict(unreachable)])
        code, status = self.supervise(fake, accepted=[{"company": {"domain": "acme.example"}}])
        self.assertEqual((code, status["reason"]), (1, "tools_unreachable"))
        self.assertEqual([s["terminal"] for s in fake.sessions], [False, True])

    def test_crashed_final_review_of_exhausted_sources_is_retried(self):
        crashed = {"status": "failed", "exit_code": 1}
        fake = SupervisorHost(exhausted="approved_sources_exhausted", executions=[dict(crashed)])
        code, status = self.supervise(fake)
        self.assertEqual((code, status["reason"]), (1, "approved_sources_exhausted"))
        self.assertEqual([s["terminal"] for s in fake.sessions], [True, True])
        fake = SupervisorHost(exhausted="approved_sources_exhausted", executions=[dict(crashed), dict(crashed)])
        code, status = self.supervise(fake)
        self.assertEqual((code, status["reason"], len(fake.sessions)), (1, "repeated_worker_failure", 2))

    def test_supervisor_stops_on_unreachable_tools(self):
        fake = SupervisorHost(executions=[{"status": "complete", "exit_code": 0, "failure_kind": "tools_unreachable"}])
        code, status = self.supervise(fake)
        self.assertEqual((code, status["reason"], len(fake.sessions)), (1, "tools_unreachable", 1))

    def test_budget_refusal_allows_one_final_review_then_stops(self):
        refused = {"status": "failed", "exit_code": 1, "failure_kind": "model_budget_refused"}
        fake = SupervisorHost(executions=[dict(refused), dict(refused)])
        code, status = self.supervise(fake)
        self.assertEqual((code, status["reason"]), (1, "model_budget_refused"))
        self.assertEqual([s["terminal"] for s in fake.sessions], [False, True])

    def test_approved_requests_attempted_reads_saved_receipts(self):
        run_file = self.run_dir / "results.json"
        (self.run_dir / "receipts").mkdir()
        routes = []

        def save(route_id, url, **route):
            routes.append({"route_id": route_id, "provider": "deepline", "tool": "firecrawl_scrape",
                           "provider_status": "ok", "paid_calls": 1, **route})
            (self.run_dir / "receipts" / (route_id + ".json")).write_text(json.dumps(
                {"attempt": {"request": {"tool": "firecrawl_scrape", "payload": {"url": url}}}}))
            run_file.write_text(json.dumps({"routes": routes}))

        self.assertFalse(host.approved_requests_attempted(run_file, APPROVED))
        save("lookup-a", APPROVED[0]["payload"]["url"])
        self.assertFalse(host.approved_requests_attempted(run_file, APPROVED))
        save("lookup-b", APPROVED[1]["payload"]["url"], provider_status="config_error", paid_calls=0)
        self.assertFalse(host.approved_requests_attempted(run_file, APPROVED))  # an unsent refusal may be retried
        save("lookup-c", APPROVED[1]["payload"]["url"], provider_status="provider_error")
        self.assertTrue(host.approved_requests_attempted(run_file, APPROVED))
        arena = self.host(public=False)
        public = self.host(public=True)
        self.assertIsNone(arena.sourcing_exhausted(run_file))
        self.assertEqual(public.sourcing_exhausted(run_file), "approved_sources_exhausted")

    # ArenaHost.run_once with the Codex session replaced.

    def host(self, public=True):
        session = {"TYCHE_PUBLIC_COMPANY_PROFILE": "1"} if public else {}
        publisher = mock.Mock(limit=5, rows=[])
        publisher.publish.return_value, publisher.current_rows.return_value = [], []
        now = time.monotonic()
        return host.ArenaHost(mock.Mock(CODEX_BINARY="/test/codex"), self.run_dir, session, now + 3600, now + 3600,
                              publisher, mock.Mock(denial=None), public_company_requests=APPROVED if public else None)

    def session(self, *, code=0, tool_call=False, **receipt_values):
        def once(runtime, environment, run_dir, prompt, remaining, receipt):
            if tool_call:
                native_counts.record(run_dir / "results.json", "research", "tyche_inspect", "overview", "returned")
            receipt.update(**{"model_unavailable": False, "model_budget_refused": False, **receipt_values})
            return code
        return once

    def run_once(self, arena_host, sessions):
        pending = list(sessions)
        with mock.patch.object(host, "_codex_once", side_effect=lambda *args: pending.pop(0)(*args)) as once, \
                mock.patch.object(host.time, "sleep"):
            status, execution = arena_host.run_once(["codex", "exec", "prompt"], self.request_file, {}, None,
                                                    deadline=lambda: None, terminal=False, attempt=0)
        return execution, once.call_count

    def test_toolless_sessions_stop_after_the_limit(self):
        arena_host = self.host()
        execution, calls = self.run_once(arena_host, [self.session(tool_call=True)])
        self.assertNotIn("failure_kind", execution)
        execution, calls = self.run_once(arena_host, [self.session()])
        self.assertNotIn("failure_kind", execution)
        execution, calls = self.run_once(arena_host, [self.session()])
        self.assertEqual(execution["failure_kind"], "tools_unreachable")
        # A session that failed because the tools could not start or be called is relaunched once more, not 20 times.
        execution, calls = self.run_once(self.host(), [self.session(code=1, tools_failed=True)] * 30)
        self.assertEqual((execution["failure_kind"], calls), ("tools_unreachable", host.MAX_TOOLLESS_SESSIONS))

    def test_transient_failures_are_not_counted_as_unreachable_tools(self):
        # A 500/503/504, stream disconnect or network reset is a model failure: the larger limit, not tools_unreachable.
        execution, calls = self.run_once(self.host(), [self.session(code=1)] * 30)
        self.assertEqual((execution["failure_kind"], calls), ("model_calls_refused", host.MAX_FAILED_MODEL_SESSIONS))
        tails = {b"ERROR: stream disconnected before completion: error sending request\n": False,
                 b"ERROR: unexpected status 503 Service Unavailable\n": False,
                 b"ERROR: Connection reset by peer (os error 54)\n": False,
                 b"ERROR: MCP client for `tyche` failed to start: handshake timed out\n": True,
                 b'tool output: unsupported call: tyche_inspect\nERROR: turn failed\n': True}
        for tail, failed in tails.items():
            with self.subTest(tail=tail):
                self.assertEqual(ToolNameTests._codex_once(self.run_dir, "p", tail, 1)[2]["tools_failed"], failed)

    def test_tool_progress_resets_and_unavailable_sessions_do_not_count(self):
        arena_host = self.host()
        sessions = [self.session(code=1), self.session(code=1, tool_call=True), self.session(code=1),
                    self.session(code=1, model_unavailable=True), self.session(code=1, model_unavailable=True),
                    self.session(code=0, tool_call=True)]
        execution, calls = self.run_once(arena_host, sessions)
        self.assertNotIn("failure_kind", execution)
        self.assertEqual((calls, arena_host.toolless_sessions), (6, 0))

    def test_arena_profile_keeps_its_retry_behaviour(self):
        arena_host = self.host(public=False)
        for _ in range(3):
            execution, calls = self.run_once(arena_host, [self.session()])
            self.assertNotIn("failure_kind", execution)
        arena_host.transient_failures = host.MAX_TRANSIENT_WORKER_FAILURES - 3
        execution, calls = self.run_once(arena_host, [self.session(code=1, model_budget_refused=True)] * 10)
        self.assertNotIn("failure_kind", execution)
        self.assertEqual(calls, 4)

    def test_budget_refused_session_is_not_retried(self):
        execution, calls = self.run_once(self.host(), [self.session(code=1, model_budget_refused=True)] * 30)
        self.assertEqual((execution["failure_kind"], calls), ("model_budget_refused", 1))

    def test_repeated_model_unavailable_sessions_stop(self):
        # Before: relaunched every 20 s until the research deadline (job 3f9ec635: 22 refused model calls).
        execution, calls = self.run_once(self.host(), [self.session(code=1, model_unavailable=True)] * 30)
        self.assertEqual((execution["failure_kind"], calls), ("model_calls_refused", host.MAX_FAILED_MODEL_SESSIONS))

    def test_local_guard_denial_keeps_its_handling(self):
        arena_host = self.host()
        arena_host.guard.denial = "budget_paced"
        arena_host.toolless_sessions = host.MAX_TOOLLESS_SESSIONS - 1
        execution, calls = self.run_once(arena_host, [self.session(code=1, model_budget_refused=True)] * 3)
        self.assertEqual((execution["failure_kind"], calls), ("deadline_reached", 1))

    def test_supervisor_gives_final_review_one_chance_after_repeated_model_failures(self):
        failing = {"status": "failed", "exit_code": 1, "failure_kind": "model_calls_refused"}
        fake = SupervisorHost(executions=[dict(failing), dict(failing)])
        code, status = self.supervise(fake)
        self.assertEqual((code, status["reason"]), (1, "model_calls_refused"))
        self.assertEqual([s["terminal"] for s in fake.sessions], [False, True])

    def test_codex_output_marks_a_budget_refusal(self):
        refusal = b'ERROR: unexpected status 402: {"error":{"code":"budget_exhausted"}}\n'
        seen, code, receipt = ToolNameTests._codex_once(self.run_dir, "prompt", refusal, 1)
        self.assertEqual((code, receipt["model_budget_refused"], receipt["model_unavailable"]), (1, True, False))
        seen, code, receipt = ToolNameTests._codex_once(self.run_dir, "prompt", refusal, 0)
        self.assertFalse(receipt["model_budget_refused"])
        seen, code, receipt = ToolNameTests._codex_once(self.run_dir, "prompt", b"exceeded retry limit\n", 1)
        self.assertFalse(receipt["model_budget_refused"])

    def test_gateway_402_refusals_are_budget_refusals(self):
        for output in (b'ERROR: unexpected status 402 Payment Required: {"error":{"code":"budget_exhausted"}}\n',
                       b"[2026-12-09T00:00:00] ERROR: exceeded retry limit, last status: 402 Payment Required\n",
                       b'tool output\nERROR: request refused: {"error_code":"budget_refused"}\n',
                       b'ERROR: unexpected status 402: {"error_code":"call_refused"}\n'):
            with self.subTest(output=output):
                self.assertTrue(ToolNameTests._codex_once(self.run_dir, "p", output, 1)[2]["model_budget_refused"])
        for output in (b"exceeded retry limit, last status: 429 Too Many Requests\n", b"read 4021 rows\n",
                       b"status 502 Bad Gateway\n", b'{"error":{"code":"budget_refused"}}\n',
                       b"HTTP/1.1 402 Payment Required\n",
                       b"ERROR: unexpected status 402 Payment Required\nERROR: unexpected status 429 Too Many Requests\n"):
            with self.subTest(output=output):
                self.assertFalse(ToolNameTests._codex_once(self.run_dir, "p", output, 1)[2]["model_budget_refused"])

    def test_budget_words_outside_the_codex_error_line_are_not_refusals(self):
        # tyche_finish output naming budget_exhausted, then a 429: retried as model-unavailable, not refused.
        tail = (b'mcp: tyche/tyche_finish {"status": "needs_research", "progress": {"stop": "budget_exhausted"}}\n'
                b"ERROR: exceeded retry limit, last status: 429 Too Many Requests\n")
        receipt = ToolNameTests._codex_once(self.run_dir, "p", tail, 1)[2]
        self.assertEqual((receipt["model_budget_refused"], receipt["model_unavailable"]), (False, True))
        # A captured page quoting "HTTP 402", then a stream disconnect.
        tail = (b'mcp: tyche/tyche_lookup {"evidence_text": "The API answers HTTP 402 Payment Required when a '
                b'card is declined (status: 402)."}\nERROR: stream disconnected before completion\n')
        receipt = ToolNameTests._codex_once(self.run_dir, "p", tail, 1)[2]
        self.assertEqual((receipt["model_budget_refused"], receipt["tools_failed"]), (False, False))
        sessions = [self.session(code=1, model_unavailable=True), self.session(code=0, tool_call=True)]
        execution, calls = self.run_once(self.host(), sessions)
        self.assertEqual((execution.get("failure_kind"), calls), (None, 2))
        execution, calls = self.run_once(self.host(), [self.session(code=1, model_budget_refused=True,
                                                                    model_unavailable=True)] * 30)
        self.assertEqual((execution["failure_kind"], calls), ("model_budget_refused", 1))

    # A validated final review ends the run: the supervisor returns success and starts no further session.

    def delivered(self, arena_host, stops, *, exhausted=False):
        rows = [{"company_name": "Acme"}]
        arena_host.publisher.publish.return_value = arena_host.publisher.current_rows.return_value = rows
        seen = []

        def once(runtime, environment, run_dir, prompt, remaining, receipt):
            seen.append((environment["TYCHE_FINALIZATION_ONLY"], prompt))
            receipt.update(model_unavailable=False, model_budget_refused=False)
            return 0

        validated = {"status": "validated", "delivery_allowed": True, "rows": rows}
        with mock.patch.object(host, "_codex_once", side_effect=once), \
                mock.patch.object(host, "final_review_status", return_value=validated), \
                mock.patch.object(host, "approved_requests_attempted", return_value=exhausted), \
                mock.patch.object(host, "BONUS_PASS", False):
            code, status = self.supervise(arena_host, stop=stops)
        return code, status, seen

    def test_review_handoff_then_fresh_final_review_delivers_and_stops(self):
        code, status, seen = self.delivered(self.host(public=False), ["continue", "target_met"])
        self.assertEqual((code, status["status"], status["delivery_allowed"]), (0, "complete", True))
        self.assertEqual([phase for phase, _ in seen], ["0", "1"])
        self.assertIn("Research has stopped", seen[1][1])

    def test_continuation_final_review_delivers_and_stops(self):
        for public in (False, True):
            with self.subTest(public=public):
                code, status, seen = self.delivered(self.host(public=public), ["target_met"])
                self.assertEqual((code, status["reason"], [phase for phase, _ in seen]), (0, "verified_final_review", ["1"]))
                self.assertIn("Continue the SAME saved run", seen[0][1])

    def test_exhausted_public_sources_that_validate_deliver_and_stop(self):
        code, status, seen = self.delivered(self.host(public=True), ["continue"], exhausted=True)
        self.assertEqual((code, status["delivery_allowed"], [phase for phase, _ in seen]), (0, True, ["1"]))

    def test_successful_call_count(self):
        run_file = self.run_dir / "results.json"
        self.assertEqual(native_counts.successful_calls(run_file), 0)
        native_counts.record(run_file, "research", "tyche_inspect", "overview", "started")
        native_counts.record(run_file, "research", "tyche_inspect", "overview", "returned")
        native_counts.record(run_file, "research", "tyche_finish", "other", "needs_research")
        native_counts.record(run_file, "research", "tyche_review", "other", "raised", exception=ValueError("no"))
        self.assertEqual(native_counts.successful_calls(run_file), 2)
        with (self.run_dir / native_counts.FILE_NAME).open("ab") as log:
            log.write(native_counts.TRUNCATED)
        self.assertIsNone(native_counts.successful_calls(run_file))
