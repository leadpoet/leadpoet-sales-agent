"""A gateway budget refusal closes public-company research, so the final review can deliver an accepted company.

Round L job 7125d5e2 (Dec 9): Upstart was accepted and confirmed, but one approved page was never captured, so the
sources were not exhausted, and the gateway refused the next research turn at 159,981 of 200,000 microusd because its
worst-case hold for that turn (about 48,000 microusd at a 220 KB context) did not fit. The local research ceiling
(180,000) was never reached, so no closure existed: the stop check stayed `continue`, mcp__tyche__tyche_finish returned
no review packet in two final-review sessions, and the job failed with 40,000 microusd of room left. These tests drive
the real tools, broker, host and supervisor; only the provider transport, the quota snapshot and the Codex process are
replaced."""
import json
import time
from unittest import mock

from tyche_arena import host, pacing
from scripts import codex_tyche as runner
import arena_research_stop
from tests.test_public_source_closure import APPROVED_FILING, SavedRunCase, source

UNCAPTURED = source("https://acme-data.example/investors/filing-index.html")
CAP = 200000


def snapshot(spent, *, cap=CAP, remaining=40):
    return {"sourcing_cost": {"settled_microusd": spent, "success_unresolved_microusd": 0,
                              "per_qualified_pair_cap_microusd": cap, "admission_cap_microusd": cap},
            "providers": {"openrouter": {"remaining": remaining}}}


BUDGET_LINE = b'ERROR: unexpected status 402 Payment Required: {"error":{"code":"budget_exhausted"}}\n'
NOT_BUDGET_LINES = (
    b'ERROR: unexpected status 402 Payment Required: {"error":{"code":"call_refused"}}\n',
    b'ERROR: unexpected status 402 Payment Required: {"error":{"code":"miner_credentials_unavailable"}}\n',
    b"ERROR: unexpected status 402 Payment Required\n",
    b"[2026-12-10T00:00:00] ERROR: exceeded retry limit, last status: 402 Payment Required\n",
)


class GatewayRefusalClosureTests(SavedRunCase):
    approved = APPROVED_FILING + [UNCAPTURED]

    def supervise(self, sessions, *, quota):
        """The real supervisor and Arena host; each session is (scripted model turns, Codex exit, gateway refused)."""
        publisher = host.Publisher(self.run_dir, self.icp, 5, mock.Mock())
        arena = host.ArenaHost(None, self.run_dir, {"TYCHE_PUBLIC_COMPANY_PROFILE": "1"}, time.monotonic() + 3000,
                               time.monotonic() + 3500, publisher, pacing.ModelRequestGuard(self.run_file),
                               public_company_requests=self.approved)
        launched, results = [], []

        def codex(runtime, environment, run_dir, prompt, remaining, receipt):
            launched.append((environment["TYCHE_FINALIZATION_ONLY"], prompt))
            turns, code, refused = sessions.pop(0)
            results.append(turns(environment))
            if refused:  # the Codex error line for a gateway refusal (True: the run's own budget)
                receipt.update(**host.refusal_flags(code, BUDGET_LINE if refused is True else refused))
            return code

        with mock.patch.object(host, "_codex_once", side_effect=codex), \
                mock.patch.object(pacing, "_snapshot", side_effect=quota), \
                mock.patch.object(host.time, "sleep", side_effect=AssertionError("no retry pause expected")):
            code = runner.supervise_worker(["/test/codex", "exec", "first prompt"], self.request_file, self.env,
                                           self.run_dir, host=arena)
        return code, launched, results, publisher

    def accepted_with_one_page_uncaptured(self, environment):
        result = self.research(environment, [0, 1, 2], headcount=True)
        # The round L state: one company accepted, an approved page never captured, and no closure.
        self.assertEqual(result["status"], "needs_research")
        self.assertEqual(self.overview()["stop"], "continue")
        self.assertFalse((self.run_dir / arena_research_stop.FILE).exists())
        return result

    def test_a_gateway_refusal_lets_the_final_review_deliver(self):
        code, launched, results, publisher = self.supervise(
            [(self.accepted_with_one_page_uncaptured, 1, True), (self.final_review, 0, False)],
            quota=lambda: snapshot(159981))
        self.assertEqual(code, 0)
        self.assertEqual([phase for phase, _ in launched], ["0", "1"])  # one research session, one final review
        self.assertNotIn("Every approved source has been attempted", launched[1][1])
        self.assertEqual(results[1], {"status": "arena_output_validated", "delivery_allowed": True, "company_count": 1})
        closure = json.loads((self.run_dir / arena_research_stop.FILE).read_text())
        self.assertEqual((closure["cause"], closure["policy"], closure["cost"]["settled_microusd"]),
                         ("model_budget_refused", arena_research_stop.POLICY, 159981))
        progress = self.overview()
        self.assertEqual((progress["stop"], progress["stop_reason"], progress["errors"]),
                         (arena_research_stop.DECISION, "model_budget_refused", []))
        review = host.final_review_status(self.run_file)
        self.assertEqual((review["status"], review["delivery_allowed"]), ("validated", True))
        status = json.loads((self.run_dir / "worker-status.json").read_text())
        self.assertEqual((status["delivery_allowed"], status["reason"], status["published_count"]),
                         (True, "verified_final_review", 1))
        self.assertEqual((publisher.latest_held, publisher.latest_unconfirmed, publisher.rows),
                         (0, 0, review["rows"]))
        # Research model calls stay refused once closed; final review calls do not.
        self.assertEqual(pacing.refusal(self.run_file, snapshot={}), "model_budget_refused")
        self.assertIsNone(pacing.refusal(self.run_file, snapshot={}, final_review=True))

    def test_a_refusal_that_is_not_the_run_budget_never_closes_research(self):
        """A credential, funding or authorization 402, or one without a budget body, stops the session but leaves the
        run blocked: no closure, no delivery packet, even with room left in the snapshot."""
        def finish_only(environment):
            result = self.tools(environment).call("tyche_finish", {})
            self.assertEqual((result["status"], result.get("review_ref")), ("needs_research", None))
            return result

        for line in NOT_BUDGET_LINES:
            with self.subTest(line=line):
                self.setUp()
                code, launched, _, _ = self.supervise(
                    [(self.accepted_with_one_page_uncaptured, 1, line), (finish_only, 1, line)],
                    quota=lambda: snapshot(159981))
                self.assertEqual((code, [phase for phase, _ in launched]), (1, ["0", "1"]))
                self.assertFalse((self.run_dir / arena_research_stop.FILE).exists())
                status = json.loads((self.run_dir / "worker-status.json").read_text())
                self.assertEqual((status["delivery_allowed"], status["reason"]), (False, "model_budget_refused"))
                # The final review never validates, so the subnet's completion check (one exit whose final review
                # is validated) cannot count this run as complete.
                self.assertNotEqual(host.final_review_status(self.run_file)["status"], "validated")

    def test_refusal_flags_read_only_the_codex_error_line(self):
        self.assertEqual(host.refusal_flags(1, b"tool said budget_exhausted\n" + BUDGET_LINE),
                         {"model_budget_refused": True, "run_budget_refused": True})
        for line in NOT_BUDGET_LINES:
            self.assertEqual(host.refusal_flags(1, line), {"model_budget_refused": True, "run_budget_refused": False})
        # A budget code on a refusal that is not a 402 stops nothing and closes nothing.
        self.assertEqual(host.refusal_flags(1, b'ERROR: unexpected status 429 Too Many Requests: '
                                               b'{"error":{"code":"budget_exhausted"}}\n'),
                         {"model_budget_refused": True, "run_budget_refused": False})
        # A page or model message naming the code is not a refusal; nor is a clean exit.
        self.assertEqual(host.refusal_flags(1, b'page text {"code":"budget_exhausted"}\nERROR: stream closed\n'),
                         {"model_budget_refused": False, "run_budget_refused": False})
        self.assertEqual(host.refusal_flags(0, BUDGET_LINE), {"model_budget_refused": False, "run_budget_refused": False})

    def test_without_a_quota_snapshot_nothing_changes(self):
        """No snapshot, no record: the run keeps the old outcome (no packet, blocked after the final review)."""
        def finish_only(environment):
            result = self.tools(environment).call("tyche_finish", {})
            self.assertEqual((result["status"], result.get("review_ref")), ("needs_research", None))
            return result

        code, launched, _, _ = self.supervise(
            [(self.accepted_with_one_page_uncaptured, 1, True), (finish_only, 1, True)], quota=lambda: None)
        self.assertEqual(code, 1)
        self.assertEqual([phase for phase, _ in launched], ["0", "1"])
        self.assertFalse((self.run_dir / arena_research_stop.FILE).exists())
        status = json.loads((self.run_dir / "worker-status.json").read_text())
        self.assertEqual((status["delivery_allowed"], status["reason"]), (False, "model_budget_refused"))

    def test_a_record_that_cannot_be_written_changes_nothing(self):
        def finish_only(environment):
            return self.tools(environment).call("tyche_finish", {})

        with mock.patch.object(pacing.ModelRequestGuard, "record_gateway_refusal", side_effect=AttributeError("x")):
            code, launched, _, _ = self.supervise(
                [(self.accepted_with_one_page_uncaptured, 1, True), (finish_only, 1, True)],
                quota=lambda: snapshot(159981))
        self.assertEqual((code, [phase for phase, _ in launched]), (1, ["0", "1"]))  # the final review still ran
        status = json.loads((self.run_dir / "worker-status.json").read_text())
        self.assertEqual((status["delivery_allowed"], status["reason"]), (False, "model_budget_refused"))

    def test_the_record_is_bounded(self):
        environment = dict(self.env, TYCHE_FINALIZATION_ONLY="0")
        self.research(environment, [0], accept=False)
        guard = pacing.ModelRequestGuard(self.run_file)
        with mock.patch.object(pacing, "_snapshot", return_value=snapshot(CAP)):
            self.assertFalse(guard.record_gateway_refusal())  # at the hard cap the final review has no room
        with mock.patch.object(pacing, "_snapshot", return_value={"sourcing_cost": snapshot(1000)["sourcing_cost"]}):
            self.assertFalse(guard.record_gateway_refusal())  # no model-call quota in the snapshot
        guard.final_review = True
        with mock.patch.object(pacing, "_snapshot", return_value=snapshot(1000)):
            self.assertFalse(guard.record_gateway_refusal())  # a refusal during final review closes nothing
        self.assertFalse((self.run_dir / arena_research_stop.FILE).exists())
        # The local pacing threshold is unchanged: a budget_paced record below the ceiling is still refused.
        event = {"observed_at": time.time(), "denied_at": time.time(), "published_count": 0,
                 "cost": snapshot(1000)["sourcing_cost"], "remaining_model_calls": 40}
        with self.assertRaisesRegex(ValueError, "budget threshold was not reached"):
            arena_research_stop.write(self.run_file, dict(event, cause="budget_paced"))
        guard.final_review = False
        with mock.patch.object(pacing, "_snapshot", return_value=snapshot(1000)):
            self.assertTrue(guard.record_gateway_refusal())
            self.assertFalse(guard.record_gateway_refusal())  # written once
        self.assertEqual(pacing.closure(self.run_file)["cause"], "model_budget_refused")


class ReachableTargetTests(SavedRunCase):
    def test_the_target_counts_companies_the_approved_pages_can_support(self):
        upstart = [source(u) for u in ("https://www.upstart.com/our-story", "https://www.upstart.com/",
                                       "https://ir.upstart.com/news-releases/news-release-details/usf",
                                       "https://www.sec.gov/Archives/edgar/data/1647639/upst-20251231.htm",
                                       "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=1647639")]
        self.assertEqual(host.approved_company_count(upstart), 1)  # round L: one company, not five
        self.assertEqual(host.approved_company_count(upstart + [source("https://www.acme.co.uk/about")]), 2)
        self.assertEqual(host.approved_company_count(upstart + [source("https://www.upstart.com./x")]), 1)
        # Pages that cannot name their companies by host leave the count unknown (the target stays uncapped).
        for pages in (["https://www.sec.gov/Archives/edgar/x.htm", "https://www.sec.gov/Archives/edgar/y.htm"],
                      ["https://www.businesswire.com/news/home/1/en/a", "https://www.businesswire.com/news/home/2/en/b"],
                      ["https://en.wikipedia.org/wiki/Upstart", "https://en.wikipedia.org/wiki/Affirm"],
                      ["https://s27.q4cdn.com/a.html", "https://www.upstart.com/"],
                      ["https://foo.github.io/", "https://bar.github.io/"]):
            with self.subTest(pages=pages):
                self.assertIsNone(host.approved_company_count([source(url) for url in pages]))

    def test_a_public_company_run_targets_only_reachable_companies(self):
        seen = {}

        def prepare(run_dir, icp, limit, seconds, *, public_company):
            seen.update(limit=limit, public_company=public_company)
            raise RuntimeError("stop after the request")

        with mock.patch.object(host, "prepare_request", side_effect=prepare), \
                mock.patch.object(host, "require_lab", return_value=(None, None)), \
                mock.patch.object(host, "public_company_sources", side_effect=lambda requests: requests):
            for requests, expected in ((APPROVED_FILING, 1), (None, 5)):
                with self.assertRaisesRegex(RuntimeError, "stop after the request"):
                    host.run({"max_companies": 5}, public_company_requests=requests)
                self.assertEqual(seen, {"limit": expected, "public_company": requests is not None})
