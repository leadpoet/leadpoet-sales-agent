"""Receipt-owned evidence metadata is read from the receipt, and refusals stop wasting the model's calls.

Round J (Dec 9, job 453de92a) researched Upstart correctly but never finished its own review: 15 refusals and the
$0.20 budget ran out. Replaying its recorded calls showed three tool defects, not evidence defects:
  * account_fit named its receipt by source {provider, operation, route_id} without `tool`, and copied a published
    source date that the capture does not carry; the check refused metadata the receipt already owns;
  * the refused accept was saved held with that invalid account_fit, so later accepts failed on it even when they
    omitted it;
  * the 10-K headcount sentence has a non-breaking space ("December 31") the model typed as a space, and the headcount
    check compared raw text, unlike every other evidence check.
These tests drive the real tools, broker, host and supervisor; only the provider transport is replaced."""
import json
import threading
from unittest import mock

from tests.test_public_source_closure import (ABOUT, APPROVED, APPROVED_FILING, FILING, FILING_URL, FINDING, HEADCOUNT,
                                              LAUNCH, PAGES, TARGET, SavedRunCase)
from tyche_arena import host
import tyche_tools

NBSP_FILING = FILING.replace("As of December 31, 2025", "As of December 31, 2025")
CAPTURED_HEADCOUNT = HEADCOUNT.replace("December 31", "December 31")
ABOUT_URL = APPROVED[1]["payload"]["url"]
LAUNCH_URL = APPROVED[0]["payload"]["url"]


class ReceiptMetadataCase(SavedRunCase):
    approved = APPROVED_FILING

    def setUp(self):
        super().setUp()
        pages = mock.patch.dict(PAGES, {FILING_URL: (PAGES[FILING_URL][0], PAGES[FILING_URL][1], NBSP_FILING)})
        pages.start()
        self.addCleanup(pages.stop)

    def captured(self, environment):
        self.research(environment, [0, 1, 2], accept=False)
        return self.page_refs()

    def source_fit(self, about, **changes):
        """account_fit as round J's model wrote it: the receipt named by source, no tool, a copied source date."""
        fit = {"source": {"provider": "deepline", "operation": "execute", "route_id": about.split(":")[0]},
               "evidence_url": ABOUT_URL, "evidence_date": "2026-01-15", "evidence_date_basis": "published",
               "evidence_text": ABOUT, "fit_claim": "Its own about page calls it a software company."}
        fit.update(changes)
        return fit

    def accept(self, tools, refs, account_fit, *, company=None, headcount=HEADCOUNT, industries=None):
        launch, about, filing = refs
        details = {"canonical_name": "Acme Data Inc.", "domain": TARGET, "website": "https://acme-data.example",
                   "hq_state": "Texas", "hq_country": "United States", "industry": "Data and Analytics",
                   "sub_industry": "Data Integration",
                   "description": "Acme Data Inc. is a software company that provides market data services. "
                                  "It serves software teams that need real-time market data.",
                   "employee_count_evidence": {"ref": filing, "text": headcount}}
        details.update(company or {})
        item = {"target": TARGET, "decision": "accept",
                "reason": "Its own pages show a software company that announced a new data service.",
                "company": details,
                "qualification_checks": [
                    {"criterion_id": "icp:industries", "status": "pass", "claim": "Acme Data Inc. is a software company.",
                     "evidence": industries or [{"ref": about, "text": ABOUT}]},
                    {"criterion_id": "signal:0", "status": "pass",
                     "claim": "Acme Data Inc. announced DataStream, a new data service, on November 12, 2026.",
                     "evidence": [{"ref": launch, "event_date": "2026-11-12", "text": LAUNCH}]}]}
        if account_fit is not None:
            item["account_fit"] = account_fit
        return tools.call("tyche_review", {"companies": [item]})

    def saved(self):
        document = json.loads(self.run_file.read_text())
        return {state: [row for row in document[state] if TARGET in json.dumps(row)]
                for state in ("accepted", "unresolved")}


class ReceiptMetadataTests(ReceiptMetadataCase):
    def test_round_j_shaped_review_is_accepted_and_delivers(self):
        """Correct passages with receipt metadata left to code: accepted, confirmed and validated end to end."""
        def research(environment):
            refs = self.captured(environment)
            tools = self.tools(environment)
            reviewed = self.accept(tools, refs, self.source_fit(refs[1]))
            self.assertEqual(reviewed["progress"]["summary"]["accepted_companies"], 1)
            self.assertTrue(any("read from its saved receipt" in note for note in reviewed["normalized"]))
            # The copied date differs from the capture's published date; its basis (published) agrees and is kept.
            self.assertTrue(any("dropped evidence_date;" in note for note in reviewed["normalized"]))
            confirmed = tools.call("tyche_review", {"review_ref": reviewed["review_ref"], "review_findings": [
                {"target": TARGET, "source_refs": self.packet_refs(reviewed), "finding": FINDING}]})
            self.assertEqual(confirmed["confirmed_leads"]["confirmed_count"], 1)
            return tools.call("tyche_finish", {})

        code, launched, results, publisher = self.supervise([research, self.final_review])
        self.assertEqual((code, [phase for phase, _ in launched]), (0, ["0", "1"]))
        self.assertEqual(results[1]["status"], "arena_output_validated")
        review = host.final_review_status(self.run_file)
        self.assertEqual((review["status"], review["delivery_allowed"]), ("validated", True))
        self.assertEqual((publisher.latest_held, publisher.latest_unconfirmed), (0, 0))
        row = json.loads(self.run_file.read_text())["accepted"][0]
        fit = row["account_fit"]
        # Every receipt-owned field comes from the about page's receipt; the copied date was not saved.
        about_route = self.page_refs()[1].split(":")[0]
        self.assertEqual(fit["source"], {"provider": "deepline", "operation": "execute", "tool": "firecrawl_scrape",
                                         "route_id": about_route})
        self.assertEqual((fit["evidence_url"], fit["evidence_date"], fit["evidence_date_basis"], fit["evidence_text"]),
                         (ABOUT_URL, "2026-11-20", "published", ABOUT))
        # The headcount typed with a plain space is saved as the captured sentence, byte for byte.
        evidence = row["company"]["employee_count_evidence"]
        self.assertEqual((evidence["text"], row["company"]["employee_range"]), (CAPTURED_HEADCOUNT, "1,001-5,000"))
        self.assertIn(evidence["text"], NBSP_FILING)

    def test_wrong_or_fabricated_metadata_is_still_refused(self):
        environment = dict(self.env, TYCHE_FINALIZATION_ONLY="0")
        refs = self.captured(environment)
        tools = self.tools(environment)
        about = refs[1]
        refusals = [
            (self.source_fit(about, source={"provider": "deepline", "operation": "execute", "tool": "harvestapi_get_company",
                                            "route_id": about.split(":")[0]}), "records tool='firecrawl_scrape'"),
            (self.source_fit(about, source={"provider": "deepline", "operation": "execute",
                                            "route_id": "lookup-000000000000000000000000"}), "names no saved receipt"),
            (self.source_fit(about, evidence_url=LAUNCH_URL), "was not captured in saved receipt"),
            (self.source_fit(about, source={"provider": "deepline", "operation": "execute",
                                            "route_id": refs[0].split(":")[0]}), "was not captured in saved receipt"),
            (self.source_fit(about, evidence_text=ABOUT.replace("Austin", "Dallas")), "must quote captured source text"),
            ({"ref": about, "text": ABOUT.replace("software company", "software firm"), "fit_claim": "Software."},
             "must quote captured source text"),
        ]
        for fit, message in refusals:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                self.accept(tools, refs, fit)
        with self.assertRaisesRegex(ValueError, "headcount quote is not in the saved capture"):
            self.accept(tools, refs, self.source_fit(about), headcount=HEADCOUNT.replace("1,405", "1,450"))
        with self.assertRaisesRegex(ValueError, "company.domain requires the company's own domain"):
            self.accept(tools, refs, self.source_fit(about), company={"domain": about})
        with self.assertRaisesRegex(ValueError, "no LinkedIn company record: omit company.ref"):
            self.accept(tools, refs, self.source_fit(about), company={"ref": about})
        self.assertEqual(self.saved()["accepted"], [])
        # An unapproved page is never fetched, so it can never become evidence.
        lookup = tools.call("tyche_lookup", {"checks": [{"target": TARGET, "purpose": "unapproved page",
            "phase": "account_verification", "provider": "deepline", "tool": "firecrawl_scrape",
            "inputs": dict(APPROVED[0]["payload"], url="https://acme-data.example/careers")}]})
        self.assertEqual((lookup["lookups"][0]["status"], lookup["lookups"][0]["error"]["code"]),
                         ("config_error", "outside_public_company_sources"))


    def test_evidence_named_by_route_closes_its_page_and_compares_urls_like_web_passage(self):
        environment = dict(self.env, TYCHE_FINALIZATION_ONLY="0")
        refs = self.captured(environment)
        tools = self.tools(environment)
        about_route = refs[1].split(":")[0]
        loose_url = ABOUT_URL.replace("https://acme-data.example", "https://ACME-DATA.example") + "/"
        reviewed = self.accept(tools, refs, self.source_fit(refs[1], evidence_url=loose_url),
                               industries=[{"source": {"route_id": about_route}, "text": ABOUT}])
        self.assertEqual(reviewed["progress"]["summary"]["accepted_companies"], 1)
        row = json.loads(self.run_file.read_text())["accepted"][0]
        self.assertEqual(row["account_fit"]["evidence_url"], ABOUT_URL)  # the captured URL, not the model's form
        frontier = {r["route_id"]: r["state"] for r in
                    json.loads(self.run_file.read_text())["stop_audit"]["route_frontier"]}
        # Cited only through source.route_id, the single-page lookup is still closed as reviewed.
        self.assertEqual(frontier[about_route], "exhausted")


class InvisibleMarkHeadcountTests(ReceiptMetadataCase):
    def setUp(self):
        super().setUp()
        marked = mock.patch.dict(PAGES, {FILING_URL: (PAGES[FILING_URL][0], PAGES[FILING_URL][1],
                                                      FILING.replace("1,405", "1,\u200b405"))})
        marked.start()
        self.addCleanup(marked.stop)

    def test_a_mark_inside_the_number_does_not_change_the_band(self):
        import page_headcount
        environment = dict(self.env, TYCHE_FINALIZATION_ONLY="0")
        refs = self.captured(environment)
        reviewed = self.accept(self.tools(environment), refs, self.source_fit(refs[1]))
        self.assertEqual(reviewed["progress"]["summary"]["accepted_companies"], 1)
        company = json.loads(self.run_file.read_text())["accepted"][0]["company"]
        evidence = company["employee_count_evidence"]
        self.assertEqual((evidence["text"], evidence["employee_count"], company["employee_range"]),
                         (HEADCOUNT.replace("1,405", "1,\u200b405"), 1405, "1,001-5,000"))
        self.assertEqual(page_headcount.evidence_errors(company, "accepted[0].company", run_file=self.run_file), [])


class HeldRefusalTests(ReceiptMetadataCase):
    def setUp(self):
        super().setUp()
        self.env = dict(self.env, TYCHE_REVIEW_REFUSAL_LIMIT="6", TYCHE_FINALIZATION_ONLY="0")

    def test_a_refused_account_fit_is_not_saved_with_the_held_company(self):
        refs = self.captured(self.env)
        tools = self.tools(self.env)
        bad = {"ref": refs[1], "text": ABOUT.replace("Austin", "Dallas"), "fit_claim": "Software company."}
        with self.assertRaisesRegex(ValueError, "Its account_fit failed that check and was not saved"):
            self.accept(tools, refs, bad)
        held = self.saved()["unresolved"]
        self.assertEqual(len(held), 1)
        self.assertNotIn("account_fit", held[0])  # round J: the saved invalid passage failed every later accept
        # The next accept omits account_fit: it is refused for the missing passage, not a stale saved one.
        with self.assertRaisesRegex(ValueError, "account_fit requires dated source evidence"):
            self.accept(tools, refs, None)
        accepted = self.accept(tools, refs, self.source_fit(refs[1]))
        self.assertEqual(accepted["progress"]["summary"]["accepted_companies"], 1)

    def test_public_profile_hold_does_not_send_the_model_to_other_companies(self):
        self.env["TYCHE_REVIEW_REFUSAL_LIMIT"] = "2"
        refs = self.captured(self.env)
        tools = self.tools(self.env)
        bad = {"ref": refs[1], "text": ABOUT.replace("Austin", "Dallas"), "fit_claim": "Software company."}
        with self.assertRaises(ValueError):
            self.accept(tools, refs, bad)
        held = self.accept(tools, refs, bad)["held_after_refusals"]
        self.assertIn("no other company to research", held["instruction"])
        self.assertNotIn("next company", held["instruction"])


class RepeatedRefusalNoteTests(SavedRunCase):
    def serve(self, calls, errors):
        """The MCP server loop, fed one call at a time as a model does (each request waits for its reply)."""
        class Session:
            def call(self, name, arguments):
                raise ValueError(errors.pop(0))

        replies, replied = [], threading.Condition()

        class Outgoing:
            def write(self, text):
                with replied:
                    replies.extend(json.loads(line) for line in text.splitlines() if line.strip())
                    replied.notify_all()

            def flush(self):
                pass

        def incoming():
            for n, (name, arguments) in enumerate(calls):
                yield json.dumps({"jsonrpc": "2.0", "id": n, "method": "tools/call",
                                  "params": {"name": name, "arguments": arguments}}) + "\n"
                with replied:
                    self.assertTrue(replied.wait_for(lambda: len(replies) > n, timeout=10))

        tyche_tools.serve(Session(), incoming(), Outgoing())
        return [reply["result"]["content"][0]["text"] for reply in sorted(replies, key=lambda r: r["id"])]

    def test_a_repeated_refusal_is_flagged_on_its_second_occurrence(self):
        message = "company.website requires a direct HTTP/HTTPS company URL"
        texts = self.serve([("tyche_review", {"a": 1}), ("tyche_review", {"a": 2}), ("tyche_review", {"a": 2}),
                            ("tyche_review", {"a": 3})], [message, message, message, "another refusal"])
        self.assertEqual(texts[0], message)
        self.assertIn("same refusal was returned 2 times in a row although the input changed", texts[1])
        self.assertIn("This identical call was refused 2 times", texts[2])
        self.assertEqual(texts[3], "another refusal")


class ReferenceErrorPathTests(ReceiptMetadataCase):
    def test_a_company_ref_equal_to_the_target_is_told_to_omit_company_ref(self):
        """Rounds J and K call 14: company.ref "upstart.com" (the target domain) was answered with lookup refs as
        "saved choices"; the next review put a page ref there and was told to omit company.ref. This profile has no
        company record to select, so the first answer is the one that ends the detour."""
        refs = self.captured(self.env)
        tools = self.tools(self.env)
        with self.assertRaises(ValueError) as refused:
            self.accept(tools, refs, self.source_fit(refs[1]), company={"ref": TARGET})
        message = str(refused.exception)
        self.assertTrue(message.startswith("This public company run has no LinkedIn company record: omit company.ref"),
                        message)
        self.assertNotIn("Saved choices", message)
        self.assertEqual(self.saved()["accepted"], [])

    def test_a_bad_reference_names_only_the_reference_field(self):
        """Target and company.domain hold the same domain correctly, so an invalid ref equal to it names only the
        field that holds a saved reference (round K had named target too)."""
        refs = self.captured(self.env)
        tools = self.tools(self.env)
        with self.assertRaises(ValueError) as refused:
            self.accept(tools, refs, self.source_fit(refs[1]), company={"discovery_source": {"ref": TARGET}})
        message = str(refused.exception)
        self.assertTrue(message.startswith("input.companies[0].company.discovery_source.ref: Invalid saved reference"),
                        message)
        self.assertIn("Saved choices:", message)
