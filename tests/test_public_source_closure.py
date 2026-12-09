"""Public-company runs whose approved pages are all attempted close research with a delivery stop.

Dec 9 review of PR #12: with 1 accepted company of a target of 5 the stop check stayed `continue`, so
mcp__tyche__tyche_finish never returned a review packet and the final review could not deliver. These tests build a
real saved run with the real tools, broker, host, publisher and supervisor; only the provider transport and the Codex
process are replaced (the replacement makes the tool calls a model would make)."""
import json
import re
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
FILING_URL = "https://www.sec.gov/Archives/edgar/data/1647639/000164763926000027/acme-20251231.htm"
HEADCOUNT = "As of December 31, 2025, we had 1,405 full-time employees."
# A 10-K-sized capture (~700 KB, like the 668 KB Upstart filing) with the headcount sentence near the end.
FILING = ("# Acme Data Inc. Annual Report on Form 10-K\n\n"
          + "Item 1A. Risk Factors. Our results depend on demand for market data and on the reliability of our platform. "
            "Changes in regulation, competition or customer budgets could reduce our revenue in any period.\n" * 3500
          + "\nHuman Capital. " + HEADCOUNT + " None of our employees is represented by a labor union.\n"
          + "Item 2. Properties. We lease our headquarters in Austin, Texas.\n" * 20)
APPROVED_FILING = APPROVED + [source(FILING_URL)]
PAGES[FILING_URL] = ("Acme Data Inc. Form 10-K", "2026-02-12", FILING)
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


class SavedRunCase(TestCase):
    """A public-company saved run driven through the real tools; subclasses hold the tests."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.run_dir = Path(self.directory.name)
        self.icp = {"industry": "Software", "intent_signals": ["Announced a new data service"]}
        self.request_file = host.prepare_request(self.run_dir, self.icp, 5, 3600, public_company=True)
        (self.run_dir / host.ICP_FILE).write_text(json.dumps(self.icp))
        arena_research_stop.save_approved(self.run_dir, self.approved)  # as tyche_arena.host.run does
        self.run_file = self.run_dir / "results.json"
        self.env = {"TYCHE_REQUEST_FILE": str(self.request_file), "TYCHE_PARALLEL_WORKERS": "1",
                    "TYCHE_RUN_STARTED_AT": datetime.now(timezone.utc).isoformat(), "TYCHE_WIND_DOWN_SECONDS": "120",
                    "TYCHE_UNPRICED_CALLS": "hold", "TYCHE_ISOLATED_RUN": "1"}
        transport = mock.patch.object(PacedBroker, "request", side_effect=provider_reply)
        transport.start()
        self.addCleanup(transport.stop)
        self.addCleanup(self.directory.cleanup)

    # The tool calls a model makes, through the real tools and the public-company broker.
    approved = APPROVED

    def tools(self, environment, *, public=True):
        broker = PacedBroker(str(self.run_dir / "worker.sock"), time.monotonic() + 3600, run_file=self.run_file,
                             public_company_requests=self.approved if public else None)
        if not public:
            return ArenaResearchTools(self.run_file, execute=broker.execute, environment=environment)
        return PublicCompanyResearchTools(self.run_file, execute=broker.execute, environment=environment,
                                          public_company_requests=self.approved)

    def capture(self, tools, index):
        return tools.call("tyche_lookup", {"checks": [{"target": TARGET, "purpose": "approved page " + str(index),
                          "phase": "account_verification", "provider": "deepline", "tool": "firecrawl_scrape",
                          "inputs": self.approved[index]["payload"]}]})

    def research(self, environment, pages, *, linkedin_record=False, accept=True, headcount=False):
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
            self.assertEqual(self.capture(tools, index)["lookups"][0]["status"], "ok")
        if not accept:
            return tools.call("tyche_finish", {})
        launch, about = self.page_refs()[:2]
        company = {"canonical_name": "Acme Data Inc.", "domain": TARGET, "website": "https://acme-data.example",
                   "hq_state": "Texas", "hq_country": "United States", "industry": "Data and Analytics",
                   "sub_industry": "Data Integration",
                   "description": "Acme Data Inc. is a software company that provides market data services. "
                                  "It serves software teams that need real-time market data."}
        if headcount:
            company["employee_count_evidence"] = {"ref": self.page_refs()[2], "text": HEADCOUNT}
        reviewed = tools.call("tyche_review", {"companies": [{"target": TARGET, "decision": "accept",
            "reason": "Its own pages show a software company that announced a new data service.",
            "company": company,
            "account_fit": {"ref": about, "fit_claim": "Its own about page calls it a software company.", "text": ABOUT},
            "qualification_checks": [
                {"criterion_id": "icp:industries", "status": "pass", "claim": "Acme Data Inc. is a software company.",
                 "evidence": [{"ref": about, "text": ABOUT}]},
                {"criterion_id": "signal:0", "status": "pass",
                 "claim": "Acme Data Inc. announced DataStream, a new data service, on November 12, 2026.",
                 "evidence": [{"ref": launch, "event_date": "2026-11-12", "text": LAUNCH}]}]}]})
        confirmed = tools.call("tyche_review", {"review_ref": reviewed["review_ref"], "review_findings": [
            {"target": TARGET, "source_refs": self.packet_refs(reviewed), "finding": FINDING}]})
        self.assertEqual(confirmed["confirmed_leads"]["confirmed_count"], 1)
        return tools.call("tyche_finish", {})

    def final_review(self, environment):
        tools = self.tools(environment)
        packet = tools.call("tyche_finish", {})
        self.assertEqual((packet["status"], packet["review_scope"]), ("review_required", "final_delivery"))
        return tools.call("tyche_finish", {"review_ref": packet["review_ref"], "review_findings": [
            {"target": TARGET, "source_refs": self.packet_refs(packet), "finding": FINDING}]})

    def page_refs(self):
        routes = json.loads(self.run_file.read_text())["routes"]
        pages = {route["request_summary"]: route["route_id"] + ":0" for route in routes
                 if route.get("tool") == "firecrawl_scrape"}
        return tuple(pages["approved page " + str(index)] for index in range(len(self.approved))
                     if "approved page " + str(index) in pages)

    @staticmethod
    def packet_refs(packet):
        """The source refs the review packet lists for the company (a review finding may cite only these)."""
        found = re.findall(r"lookup-[0-9a-f]+:\d+", json.dumps(packet))
        return sorted(set(found))

    def overview(self):
        return PublicCompanyResearchTools(self.run_file, environment=self.env)._overview()

    def supervise(self, sessions):
        """Run the real supervisor and Arena host; each Codex session runs the next scripted model turn."""
        publisher = host.Publisher(self.run_dir, self.icp, 5, mock.Mock())
        arena = host.ArenaHost(None, self.run_dir, {"TYCHE_PUBLIC_COMPANY_PROFILE": "1"}, time.monotonic() + 3000,
                               time.monotonic() + 3500, publisher, pacing.ModelRequestGuard(self.run_file),
                               public_company_requests=self.approved)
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


class PublicSourceClosureTests(SavedRunCase):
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

    def test_source_closure_binds_the_whole_approved_list(self):
        environment = dict(self.env, TYCHE_FINALIZATION_ONLY="0")
        self.research(environment, [0, 1], accept=False)
        urls = sorted(item["payload"]["url"] for item in APPROVED)
        event = {"cause": "sources_exhausted", "published_count": 0}
        with self.assertRaisesRegex(ValueError, "every page of the run's approved list"):
            arena_research_stop.write(self.run_file, dict(event, approved_urls=urls[:1]))
        arena = host.ArenaHost(None, self.run_dir, {}, 0, 0, None, None, public_company_requests=APPROVED)
        self.assertEqual(arena.sourcing_exhausted(self.run_file), "approved_sources_exhausted")
        record_file = self.run_dir / arena_research_stop.FILE
        record = json.loads(record_file.read_text())
        self.assertEqual(pacing.closure(self.run_file)["approved_urls"], urls)
        # A record naming only part of the list, or a list changed after closure, is refused when read.
        record_file.write_text(json.dumps(dict(record, approved_urls=urls[:1])))
        with self.assertRaisesRegex(ValueError, "every page"):
            pacing.closure(self.run_file)
        self.assertEqual(self.overview()["stop"], "repair_state")
        record_file.write_text(json.dumps(record))
        approved_file = self.run_dir / arena_research_stop.APPROVED_FILE
        arena_research_stop.save_approved(self.run_dir, APPROVED[:1])
        with self.assertRaisesRegex(ValueError, "approved list"):
            pacing.closure(self.run_file)
        # A run without an approved public-company list (not the public profile) cannot hold this record.
        approved_file.unlink()
        with self.assertRaisesRegex(ValueError, "has none"):
            pacing.closure(self.run_file)
        record_file.unlink()
        with self.assertRaisesRegex(ValueError, "has none"):
            arena_research_stop.write(self.run_file, dict(event, approved_urls=urls))
        self.assertEqual(arena.sourcing_exhausted(self.run_file), "approved_sources_exhausted")
        self.assertFalse(record_file.exists())
        self.assertEqual(self.overview()["stop"], "continue")

    def test_public_profile_without_an_employee_band_still_stops_after_one_review(self):
        def research(environment):
            return self.research(environment, [0, 1])

        def review(environment):
            result = self.final_review(environment)
            # Research is closed and the packet was approved; with no approved headcount page the band is missing.
            self.assertEqual(result["status"], "output_unpublishable")
            self.assertEqual(result["unpublishable"], [{"target": TARGET, "fields": ["company.employee_range"]}])
            return result

        code, launched, _, _ = self.supervise([research, review])
        self.assertEqual(code, 1)
        self.assertEqual([phase for phase, _ in launched], ["0", "1"])
        status = json.loads((self.run_dir / "worker-status.json").read_text())
        self.assertEqual((status["status"], status["reason"]), ("blocked", "approved_sources_exhausted"))


class PageHeadcountTests(SavedRunCase):
    """Public profile: the employee band from an approved page's headcount sentence, and bounded large captures."""
    approved = APPROVED_FILING
    RESULT_LIMIT = 64000  # characters of one tool result as the model receives it

    def test_public_profile_delivers_with_a_page_headcount(self):
        from tyche_arena.tools import PublicCompanyResearchTools as Tools
        sizes, original = [], Tools.call

        def measured(tools, name, arguments):
            result = original(tools, name, arguments)
            sizes.append((name, len(json.dumps(result, ensure_ascii=True))))
            return result

        with mock.patch.object(Tools, "call", measured):
            code, launched, results, publisher = self.supervise([
                lambda environment: self.research(environment, [0, 1, 2], headcount=True), self.final_review])
        self.assertEqual(code, 0)
        self.assertEqual([phase for phase, _ in launched], ["0", "1"])
        self.assertEqual(results[1]["status"], "arena_output_validated")
        review = host.final_review_status(self.run_file)
        self.assertEqual((review["status"], review["delivery_allowed"]), ("validated", True))
        self.assertEqual([(row["company_website"], row["employee_count"]) for row in review["rows"]],
                         [("https://acme-data.example", "1,001-5,000")])
        status = json.loads((self.run_dir / "worker-status.json").read_text())
        self.assertEqual((status["delivery_allowed"], status["published_count"]), (True, 1))
        self.assertEqual((publisher.latest_held, publisher.rows), (0, review["rows"]))
        # The page evidence is saved with the company in the run and in the confirmed leads (the training capture).
        company = json.loads((self.run_dir / "leads.json").read_text())["leads"][0]["company"]
        evidence = company["employee_count_evidence"]
        self.assertEqual((company["employee_range"], evidence["url"], evidence["text"], evidence["employee_count"],
                          evidence["count_qualifier"], evidence["employee_range"], evidence["source"]["tool"]),
                         ("1,001-5,000", FILING_URL, HEADCOUNT, 1405, "exact", "1,001-5,000", "firecrawl_scrape"))
        self.assertNotIn("employee_range_evidence", company)
        self.assertEqual(json.loads(self.run_file.read_text())["accepted"][0]["company"], company)
        # The ~700 KB filing never reached the model whole: every tool result stayed bounded.
        self.assertLess(max(size for _, size in sizes), self.RESULT_LIMIT, sizes)

    def test_large_page_is_saved_whole_and_shown_in_bounded_form(self):
        environment = dict(self.env, TYCHE_FINALIZATION_ONLY="0")
        tools = self.tools(environment)
        self.research(environment, [], accept=False)
        captured = self.capture(tools, 2)
        self.assertLess(len(json.dumps(captured, ensure_ascii=True)), self.RESULT_LIMIT)
        self.assertNotIn("1,405 full-time employees", json.dumps(captured))
        facts = captured["lookups"][0]["results"][0]["facts"]
        self.assertTrue(facts["evidence_text_truncated"])
        self.assertEqual(facts["evidence_text_total_characters"], len(FILING.strip()))
        ref = captured["lookups"][0]["results"][0]["ref"]
        receipt = json.loads((self.run_dir / "receipts" / (ref.split(":")[0] + ".json")).read_text())
        self.assertEqual(receipt["provider_response"]["body"]["result"]["data"]["markdown"], FILING)  # lossless
        found = tools.call("tyche_inspect", {"ref": ref, "field": "evidence_text", "term": "1,405 full-time employees"})
        self.assertIn(HEADCOUNT, json.dumps(found))
        self.assertGreater(found["windows"][0]["match_start"], 700000)
        for result in (found, self.capture(tools, 2), tools.call("tyche_inspect", {"ref": ref}),
                       tools.call("tyche_inspect", {"ref": ref, "field": "evidence_text"})):
            self.assertLess(len(json.dumps(result, ensure_ascii=True)), self.RESULT_LIMIT)

    def test_the_band_comes_only_from_a_verified_quote(self):
        environment = dict(self.env, TYCHE_FINALIZATION_ONLY="0")
        self.research(environment, [0, 1, 2], accept=False)
        tools = self.tools(environment)
        launch, about, filing = self.page_refs()

        def accept(**company):
            return tools.call("tyche_review", {"companies": [{"target": TARGET, "decision": "accept",
                "reason": "Software company with a new data service.",
                "company": {"canonical_name": "Acme Data Inc.", "domain": TARGET, "website": "https://acme-data.example",
                            "hq_country": "United States", **company}}]})

        refusals = [({"employee_range": "1,001-5,000"}, "written by code"),
                    ({"employee_count_evidence": {"ref": filing, "text": "we had 1,500 full-time employees"}},
                     "not in the saved capture"),
                    ({"employee_count_evidence": {"ref": launch, "text": LAUNCH}}, "No employee band"),
                    ({"employee_count_evidence": {"ref": filing, "text": HEADCOUNT, "employee_range": "10,001+"}},
                     "takes \\{ref, text\\}")]
        for company, message in refusals:
            with self.subTest(company=company), self.assertRaisesRegex(ValueError, message):
                accept(**company)
        self.assertEqual(json.loads(self.run_file.read_text())["accepted"], [])
        with self.assertRaisesRegex(ValueError, "only in the public-company profile"):
            self.tools(environment, public=False).call("tyche_review", {"companies": [{"target": TARGET,
                "decision": "hold_account", "reason": "Band check.",
                "company": {"employee_count_evidence": {"ref": filing, "text": HEADCOUNT}}}]})
        # A saved record is re-checked: the band is re-read from the quote, and the quote must be on the saved page.
        import page_headcount
        evidence = {"url": FILING_URL, "date": "2026-02-12", "date_basis": "published", "text": HEADCOUNT,
                    "source": {"provider": "deepline", "operation": "execute", "tool": "firecrawl_scrape",
                               "route_id": filing.split(":")[0]},
                    "employee_count": 1405, "count_qualifier": "exact", "employee_range": "1,001-5,000"}
        company = {"employee_range": "1,001-5,000", "employee_count_evidence": evidence}
        self.assertEqual(page_headcount.evidence_errors(company, "accepted[0].company", run_file=self.run_file), [])
        for change in ({"employee_range": "5,001-10,000"},
                       {"employee_count_evidence": dict(evidence, employee_range="5,001-10,000")},
                       {"employee_count_evidence": dict(evidence, text="As of December 31, 2025, we had 1,505 "
                                                        "full-time employees.", employee_count=1505)}):
            with self.subTest(change=change):
                self.assertTrue(page_headcount.evidence_errors(dict(company, **change), "accepted[0].company",
                                                               run_file=self.run_file))

    def test_headcount_sentences(self):
        import page_headcount
        from tyche_arena.output import BUCKETS
        self.assertEqual([label for _, _, label in page_headcount.BANDS], list(BUCKETS))
        bands = {
            HEADCOUNT: "1,001-5,000",
            "Between 2021 and 2024 our team grew to 300 employees.": "201-500",  # the years are not a range
            "1,405 full-time employees and 200 contractors": "1,001-5,000",  # contractors are not counted
            "We have approximately 1,400 employees.": "1,001-5,000",
            "We serve 1,000 credit unions, over 100 banks and 10,000+ customers with 450 employees.": "201-500",
            "Acme has 10,000+ employees.": "10,001+",
            "Acme has more than 2,000 employees worldwide.": "1,001-5,000",
            "We employ approximately 450 people.": "201-500",
            "Our workforce of 12,500 spans 30 countries.": "10,001+",
            "nearly 1,000 employees": "501-1,000",
            "over 5,000 employees": "5,001-10,000",
            "a team of 120-180 employees": "51-200",
            "headcount was 980": "501-1,000",
            "In 2024, 2,025 employees joined.": "1,001-5,000",  # a thousands comma makes it a count
            "We have 15 employees and 1,405 customers.": "11-50",
        }
        for sentence, band in bands.items():
            with self.subTest(sentence=sentence):
                self.assertEqual(page_headcount.parse(sentence)["employee_range"], band)
        for sentence in ("In fiscal 2025 employees received stock awards.",  # a year, not a headcount
                         "We had 1,405 full-time and 120 part-time employees.",  # two counts
                         "we had 1,405 full-time employees and 210 part-time employees",
                         "We serve 1,000 credit unions, over 100 banks and 10,000+ customers.",  # no people word
                         "thousands of employees", "between 1,000 and 2,000 employees", "We rely on 300 contractors.",
                         "1,405 employees and contractors", "Founded in 2010, Acme is growing.", "a team of 1 employee"):
            with self.subTest(sentence=sentence), self.assertRaises(page_headcount.HeadcountError):
                page_headcount.parse(sentence)
