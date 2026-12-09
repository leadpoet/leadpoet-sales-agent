"""Public-company runs whose approved pages are all attempted close research with a delivery stop.

Dec 9 review of PR #12: with 1 accepted company of a target of 5 the stop check stayed `continue`, so
mcp__tyche__tyche_finish never returned a review packet and the final review could not deliver. These tests build a
real saved run with the real tools, broker, host, publisher and supervisor; only the provider transport and the Codex
process are replaced (the replacement makes the tool calls a model would make)."""
import json
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest import TestCase, mock

from tyche_arena import host, pacing
from tyche_arena.tools import ArenaResearchTools, PacedBroker, PublicCompanyResearchTools
from scripts import codex_tyche as runner
import arena_research_stop
import run_attempt


def source(url):
    return {"tool": "firecrawl_scrape", "payload": {"url": url, "formats": ["markdown"],
            "onlyMainContent": True, "proxy": "basic", "parsers": []}}


TARGET = "acme-data.example"
APPROVED = [source("https://acme-data.example/news/launch.html"), source("https://acme-data.example/about/company.html")]
PAGES = {
    APPROVED[0]["payload"]["url"]: ("Acme Data launches DataStream", "2026-11-12",
        "# Acme Data launches DataStream\n\nNovember 12, 2026\n\nAcme Data Inc. today announced DataStream, a new data "
        "service that delivers real-time market data to software teams.\n"),
    APPROVED[1]["payload"]["url"]: ("About Acme Data", "2026-11-20",
        "# About Acme Data\n\nAcme Data Inc. is a software company headquartered in Austin, Texas, United States.\n"),
}
LAUNCH = "Acme Data Inc. today announced DataStream, a new data service that delivers real-time market data to software teams."
ABOUT = "Acme Data Inc. is a software company headquartered in Austin, Texas, United States."
RECORD = {"name": "Acme Data Inc.", "linkedinUrl": "https://www.linkedin.com/company/acme-data/",
          "website": "https://acme-data.example", "employeeCountRange": {"start": 51, "end": 200},
          "headquarter": {"city": "Austin", "geographicArea": "Texas", "country": "US"}}
FINDING = ("Acme Data Inc. is identified by its own pages as a software company; its launch page dated November 12, "
           "2026 shows the new DataStream data service, and every client field matches the sources.")


def provider_reply(operation, parameters, **_):
    """The Deepline transport, as the Arena worker socket returns it."""
    if parameters["tool"] == "harvestapi_get_company":
        return 200, {"x-request-id": "req-record"}, {
            "status": "completed", "job_id": "job-record", "toolResponse": {"rawV2": {"element": RECORD, "status": 200}},
            "billing": {"credits_charged": 0.03, "pricing_status": "final"}}
    url = parameters["payload"]["url"]
    title, published, markdown = PAGES[url]
    return 200, {"x-request-id": "req-" + url.rsplit("/", 1)[-1]}, {
        "status": "completed", "job_id": "job-" + url.rsplit("/", 1)[-1],
        "result": {"data": {"markdown": markdown, "metadata": {"sourceURL": url, "url": url, "title": title,
                                                             "statusCode": 200, "publishedTime": published}}},
        "billing": {"credits_charged": 0.02, "pricing_status": "final"}}


class PublicSourceClosureTests(TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.run_dir = Path(self.directory.name)
        self.icp = {"industry": "Software", "intent_signals": ["Announced a new data service"]}
        self.request_file = host.prepare_request(self.run_dir, self.icp, 5, 3600, public_company=True)
        (self.run_dir / host.ICP_FILE).write_text(json.dumps(self.icp))
        self.run_file = self.run_dir / "results.json"
        self.env = {"TYCHE_REQUEST_FILE": str(self.request_file), "TYCHE_PARALLEL_WORKERS": "1",
                    "TYCHE_RUN_STARTED_AT": datetime.now(timezone.utc).isoformat(), "TYCHE_WIND_DOWN_SECONDS": "120",
                    "TYCHE_UNPRICED_CALLS": "hold", "TYCHE_ISOLATED_RUN": "1"}
        transport = mock.patch.object(PacedBroker, "request", side_effect=provider_reply)
        transport.start()
        self.addCleanup(transport.stop)
        self.addCleanup(self.directory.cleanup)

    # The tool calls a model makes, through the real tools and the public-company broker.
    def tools(self, environment, *, public=True):
        broker = PacedBroker(str(self.run_dir / "worker.sock"), time.monotonic() + 3600, run_file=self.run_file,
                             public_company_requests=APPROVED if public else None)
        kind = PublicCompanyResearchTools if public else ArenaResearchTools
        return kind(self.run_file, execute=broker.execute, environment=environment)

    def research(self, environment, pages, *, linkedin_record=False, accept=True):
        tools = self.tools(environment)
        if not self.run_file.exists():
            tools.call("tyche_start", {"request": {"target_count": 5, "icp": {"industries": ["Software"]},
                       "buying_signals": [{"kind": "new_data_service", "query": "Announced a new data service"}]}})
            tools.call("tyche_claim", {"target": TARGET, "name": "Acme Data"})
        if linkedin_record:
            # Test-only: the public profile has no LinkedIn source, and only a LinkedIn company record supplies the
            # employee band Arena publishes (research_tools._harvest). It is captured through the ordinary Arena broker.
            self.tools(environment, public=False).call("tyche_lookup", {"checks": [{"target": TARGET,
                "purpose": "LinkedIn record", "phase": "account_verification", "provider": "deepline",
                "tool": "harvestapi_get_company", "inputs": {"url": RECORD["linkedinUrl"]}}]})
        for index in pages:
            result = tools.call("tyche_lookup", {"checks": [{"target": TARGET, "purpose": "approved page " + str(index),
                                "phase": "account_verification", "provider": "deepline", "tool": "firecrawl_scrape",
                                "inputs": APPROVED[index]["payload"]}]})
            self.assertEqual(result["lookups"][0]["status"], "ok")
        if not accept:
            return tools.call("tyche_finish", {})
        launch, about = self.page_refs()
        reviewed = tools.call("tyche_review", {"companies": [{"target": TARGET, "decision": "accept",
            "reason": "Its own pages show a software company that announced a new data service.",
            "company": {"canonical_name": "Acme Data Inc.", "domain": TARGET, "website": "https://acme-data.example",
                        "hq_state": "Texas", "hq_country": "United States", "industry": "Data and Analytics",
                        "sub_industry": "Data Integration",
                        "description": "Acme Data Inc. is a software company that provides market data services. "
                                       "It serves software teams that need real-time market data."},
            "account_fit": {"ref": about, "fit_claim": "Its own about page calls it a software company.", "text": ABOUT},
            "qualification_checks": [
                {"criterion_id": "icp:industries", "status": "pass", "claim": "Acme Data Inc. is a software company.",
                 "evidence": [{"ref": about, "text": ABOUT}]},
                {"criterion_id": "signal:0", "status": "pass",
                 "claim": "Acme Data Inc. announced DataStream, a new data service, on November 12, 2026.",
                 "evidence": [{"ref": launch, "event_date": "2026-11-12", "text": LAUNCH}]}]}]})
        confirmed = tools.call("tyche_review", {"review_ref": reviewed["review_ref"], "review_findings": [
            {"target": TARGET, "source_refs": [launch, about], "finding": FINDING}]})
        self.assertEqual(confirmed["confirmed_leads"]["confirmed_count"], 1)
        return tools.call("tyche_finish", {})

    def final_review(self, environment):
        tools = self.tools(environment)
        packet = tools.call("tyche_finish", {})
        self.assertEqual((packet["status"], packet["review_scope"]), ("review_required", "final_delivery"))
        return tools.call("tyche_finish", {"review_ref": packet["review_ref"], "review_findings": [
            {"target": TARGET, "source_refs": list(self.page_refs()), "finding": FINDING}]})

    def page_refs(self):
        routes = json.loads(self.run_file.read_text())["routes"]
        pages = {route["request_summary"]: route["route_id"] + ":0" for route in routes
                 if route.get("tool") == "firecrawl_scrape"}
        return pages["approved page 0"], pages["approved page 1"]

    def overview(self):
        return PublicCompanyResearchTools(self.run_file, environment=self.env)._overview()

    def supervise(self, sessions):
        """Run the real supervisor and Arena host; each Codex session runs the next scripted model turn."""
        publisher = host.Publisher(self.run_dir, self.icp, 5, mock.Mock())
        arena = host.ArenaHost(None, self.run_dir, {"TYCHE_PUBLIC_COMPANY_PROFILE": "1"}, time.monotonic() + 3000,
                               time.monotonic() + 3500, publisher, pacing.ModelRequestGuard(self.run_file),
                               public_company_requests=APPROVED)
        launched, results = [], []

        def codex(runtime, environment, run_dir, prompt, remaining, receipt):
            launched.append((environment["TYCHE_FINALIZATION_ONLY"], prompt))
            results.append(sessions.pop(0)(environment))
            return 0

        with mock.patch.object(host, "_codex_once", side_effect=codex), \
                mock.patch.object(host.time, "sleep", side_effect=AssertionError("no retry pause expected")):
            code = runner.supervise_worker(["/test/codex", "exec", "first prompt"], self.request_file, self.env,
                                           self.run_dir, host=arena)
        return code, launched, results, publisher

    def test_exhausted_sources_deliver_the_reviewed_company(self):
        def research(environment):
            result = self.research(environment, [0, 1], linkedin_record=True)
            # The bug: 1 of 5 accepted keeps stop=continue, so finish has no review packet.
            self.assertEqual(result["status"], "needs_research")
            self.assertEqual(self.overview()["stop"], "continue")
            return result

        code, launched, results, publisher = self.supervise([research, self.final_review])
        self.assertEqual(code, 0)
        self.assertEqual([phase for phase, _ in launched], ["0", "1"])  # one research session, one final review
        self.assertIn("Every approved source has been attempted", launched[1][1])
        self.assertEqual(results[1], {"status": "arena_output_validated", "delivery_allowed": True, "company_count": 1})
        progress = self.overview()
        self.assertEqual((progress["stop"], progress["stop_reason"], progress["errors"]),
                         (arena_research_stop.DECISION, arena_research_stop.SOURCES_EXHAUSTED, []))
        review = host.final_review_status(self.run_file)
        self.assertEqual((review["status"], review["delivery_allowed"]), ("validated", True))
        self.assertEqual([row["company_website"] for row in review["rows"]], ["https://acme-data.example"])
        _, preflight = run_attempt.delivery_preflight(self.run_file, json.loads(self.run_file.read_text()))
        self.assertEqual(preflight["errors"], [])
        status = json.loads((self.run_dir / "worker-status.json").read_text())
        self.assertEqual((status["delivery_allowed"], status["reason"], status["published_count"]),
                         (True, "verified_final_review", 1))
        self.assertEqual((publisher.latest_held, publisher.latest_unconfirmed), (0, 0))
        self.assertEqual(publisher.rows, review["rows"])
        closure = json.loads((self.run_dir / arena_research_stop.FILE).read_text())
        self.assertEqual((closure["cause"], closure["approved_urls"]),
                         ("sources_exhausted", sorted(item["payload"]["url"] for item in APPROVED)))

    def test_sources_not_exhausted_keep_research_open(self):
        def first(environment):
            return self.research(environment, [0], accept=False)

        def second(environment):
            # One approved page is still unattempted: no closure, the stop stays continue, research continues.
            self.assertFalse((self.run_dir / arena_research_stop.FILE).exists())
            self.assertEqual((self.overview()["stop"], environment["TYCHE_FINALIZATION_ONLY"]), ("continue", "0"))
            return self.research(environment, [1], linkedin_record=True)

        code, launched, _, _ = self.supervise([first, second, self.final_review])
        self.assertEqual(code, 0)
        self.assertEqual([phase for phase, _ in launched], ["0", "0", "1"])

    def test_closure_is_public_only_and_checked_against_saved_attempts(self):
        environment = dict(self.env, TYCHE_FINALIZATION_ONLY="0")
        self.research(environment, [0], accept=False)
        arena = host.ArenaHost(None, self.run_dir, {}, 0, 0, None, None, public_company_requests=APPROVED)
        self.assertIsNone(arena.sourcing_exhausted(self.run_file))
        self.assertEqual(self.overview()["stop"], "continue")
        # A record naming an approved page that has no saved attempt is refused when read.
        with self.assertRaisesRegex(ValueError, "without a saved attempt"):
            arena_research_stop.write(self.run_file, {"cause": "sources_exhausted", "published_count": 0,
                                                      "approved_urls": sorted(i["payload"]["url"] for i in APPROVED)})
        self.assertFalse((self.run_dir / arena_research_stop.FILE).exists())
        # Arena (no approved list) never closes research this way.
        self.research(environment, [1], accept=False)
        self.assertIsNone(host.ArenaHost(None, self.run_dir, {}, 0, 0, None, None).sourcing_exhausted(self.run_file))
        self.assertFalse((self.run_dir / arena_research_stop.FILE).exists())
        self.assertEqual(arena.sourcing_exhausted(self.run_file), "approved_sources_exhausted")
        self.assertEqual(self.overview()["stop"], arena_research_stop.DECISION)
        # Research model calls and paid lookups are refused once research is closed; the final review is not.
        self.assertEqual(pacing.refusal(self.run_file, snapshot={}), "sources_exhausted")
        self.assertIsNone(pacing.refusal(self.run_file, snapshot={}, final_review=True))

    def test_public_profile_without_an_employee_band_still_stops_after_one_review(self):
        def research(environment):
            return self.research(environment, [0, 1])

        def review(environment):
            result = self.final_review(environment)
            # Research is closed and the packet was approved; only the band the profile cannot source is missing.
            self.assertEqual(result["status"], "output_unpublishable")
            self.assertEqual(result["unpublishable"], [{"target": TARGET, "fields": ["company.employee_range"]}])
            return result

        code, launched, _, _ = self.supervise([research, review])
        self.assertEqual(code, 1)
        self.assertEqual([phase for phase, _ in launched], ["0", "1"])
        status = json.loads((self.run_dir / "worker-status.json").read_text())
        self.assertEqual((status["status"], status["reason"]), ("blocked", "approved_sources_exhausted"))
