"""A passing signal is one event from one page, because it is published as one event with one URL.

Round Q (Dec 11, job 89051e46) cited three pages for signal:0 and merged their three events into one claim: a
partnership (the first page), plus a second partnership and a financing deal from two other pages. The output kept
the first page's URL with the merged claim, and the frozen grader found the claim only partially supported by that
page ("primary intent unverified"). These tests drive the real tools, broker, host and supervisor; only the provider
transport is replaced."""
import json

from tests.test_public_source_closure import ABOUT, FINDING, LAUNCH, TARGET
from tests.test_review_receipt_metadata import ReceiptMetadataCase
from tyche_arena import output

LAUNCH_CLAIM = "Acme Data Inc. announced DataStream, a new data service, on November 12, 2026."


class OneEventSignalTests(ReceiptMetadataCase):
    def merged(self, launch, about):
        """Round Q's shape: the launch page's event plus another page's fact, in one claim."""
        return [{"criterion_id": "signal:0", "status": "pass",
                 "claim": LAUNCH_CLAIM + " Corroborated by its about page describing its Austin software business.",
                 "evidence": [{"ref": launch, "event_date": "2026-11-12", "text": LAUNCH},
                              {"ref": about, "text": ABOUT}]}]

    def test_merged_signal_is_refused_then_the_one_event_signal_is_published(self):
        def research(environment):
            refs = self.captured(environment)
            tools = self.tools(environment)
            launch, about, _ = refs
            one_page = self.accept  # the fixture's accept cites the launch page alone for signal:0

            def merged_accept(*args, **kwargs):
                calls = []
                real = tools.call

                def call(name, arguments):
                    if name == "tyche_review" and "companies" in arguments:
                        arguments = json.loads(json.dumps(arguments))
                        checks = arguments["companies"][0]["qualification_checks"]
                        checks[:] = [c for c in checks if c["criterion_id"] != "signal:0"] + self.merged(launch, about)
                    calls.append(name)
                    return real(name, arguments)
                tools.call = call
                try:
                    return one_page(tools, *args, **kwargs)
                finally:
                    tools.call = real

            with self.assertRaisesRegex(ValueError, r"signal:0: its evidence cites 2 different pages .* state in its "
                                                    r"claim only the event one page shows and cite only that page"):
                merged_accept(refs, self.source_fit(about))
            reviewed = one_page(tools, refs, self.source_fit(about))
            self.assertEqual(reviewed["progress"]["summary"]["accepted_companies"], 1)
            confirmed = tools.call("tyche_review", {"review_ref": reviewed["review_ref"], "review_findings": [
                {"target": TARGET, "source_refs": self.packet_refs(reviewed), "finding": FINDING}]})
            self.assertEqual(confirmed["confirmed_leads"]["confirmed_count"], 1)
            return tools.call("tyche_finish", {})

        code, launched, results, _ = self.supervise([research, self.final_review])
        self.assertEqual((code, results[1]["status"]), (0, "arena_output_validated"))
        # What the Arena submission publishes from the confirmed leads: one event, with the one page it rests on.
        document = json.loads(self.run_file.read_text())
        leads = json.loads((self.run_dir / "leads.json").read_text())
        row, = output.companies(leads, self.icp, document["request"])
        self.assertEqual([(s["description"], s["url"]) for s in row["intent_signals"]],
                         [(LAUNCH_CLAIM, self.approved[0]["payload"]["url"])])

    def test_one_page_with_several_passages_is_still_one_signal(self):
        from validate_run import signal_page_error
        url = "https://acme-data.example/news/datastream"
        check = {"criterion_id": "signal:0", "status": "pass", "claim": LAUNCH_CLAIM}
        same_page = [{"url": url, "text": "a"}, {"url": url.upper() + "/", "text": "b"}]
        self.assertIsNone(signal_page_error(check, same_page, "accepted[0].qualification_checks"))
        two_pages = same_page + [{"url": "https://acme-data.example/about", "text": "c"}]
        self.assertIn("cites 2 different pages", signal_page_error(check, two_pages, "accepted[0].qualification_checks"))
        # Only published signals are held to one page: unknown signals and other criteria keep their evidence.
        self.assertIsNone(signal_page_error(dict(check, status="unknown"), two_pages, "p"))
        self.assertIsNone(signal_page_error(dict(check, criterion_id="icp:industries"), two_pages, "p"))

    def test_generic_signal_is_refused_then_the_named_event_is_published(self):
        """Round R (Dec 11, job dd459033) passed the native grade with a claim that only restated the ICP signal;
        its quoted page named the partner. The claim is the published description, so it must name what the page
        names."""
        generic = "Acme Data Inc. announced a new data service on November 12, 2026."

        def research(environment):
            refs = self.captured(environment)
            tools = self.tools(environment)
            launch, about, _ = refs
            real = tools.call

            def call(name, arguments):
                if name == "tyche_review" and "companies" in arguments:
                    arguments = json.loads(json.dumps(arguments))
                    for check in arguments["companies"][0]["qualification_checks"]:
                        if check["criterion_id"] == "signal:0":
                            check["claim"] = generic
                return real(name, arguments)
            tools.call = call
            try:
                with self.assertRaisesRegex(ValueError, r"signal:0: its claim names none of what its quoted evidence "
                                                        r"names \(DataStream\)\. .* instead of restating the ICP"):
                    self.accept(tools, refs, self.source_fit(about))
            finally:
                tools.call = real
            reviewed = self.accept(tools, refs, self.source_fit(about))
            confirmed = tools.call("tyche_review", {"review_ref": reviewed["review_ref"], "review_findings": [
                {"target": TARGET, "source_refs": self.packet_refs(reviewed), "finding": FINDING}]})
            self.assertEqual(confirmed["confirmed_leads"]["confirmed_count"], 1)
            return tools.call("tyche_finish", {})

        code, launched, results, _ = self.supervise([research, self.final_review])
        self.assertEqual((code, results[1]["status"]), (0, "arena_output_validated"))
        leads = json.loads((self.run_dir / "leads.json").read_text())
        row, = output.companies(leads, self.icp, json.loads(self.run_file.read_text())["request"])
        self.assertEqual([s["description"] for s in row["intent_signals"]], [LAUNCH_CLAIM])

    def test_copied_brand_case_acronym_and_own_domain_names_are_not_refused(self):
        from validate_run import signal_name_error

        request = {"buying_signals": [{"kind": "partnership", "query": "strategic partnership with a credit union"}]}

        def refused(quote, claim, company="Acme"):
            check = {"criterion_id": "signal:0", "status": "pass", "claim": claim}
            return signal_name_error(check, [{"text": quote}], "p", request, {"canonical_name": company}, None) is not None

        # Review of #22: each of these claims states what its page names, so none may be refused.
        self.assertFalse(refused("Acme partnered with iCapital and eToro.", "Acme partnered with iCapital and eToro."))
        self.assertFalse(refused("ACME BANK SELECTS ZETA LOANS", "Acme Bank selected Zeta Loans."))
        self.assertFalse(refused("Amazon.com Inc. launched a new logistics service", "Amazon launched a service.", "Amazon"))
        self.assertFalse(refused("approved by the Federal Deposit Insurance Corporation", "Acme won FDIC approval."))
        self.assertFalse(refused("the FDIC approved the charter", "The Federal Deposit Insurance Corporation approved it."))
        self.assertFalse(refused("Acme partnered with O\u2019Reilly Media", "Acme partnered with O'Reilly Media."))
        self.assertFalse(refused("Details: https://zetabank.com/News/Acme", "Acme announced a partnership."))
        # The same rules still refuse a claim that leaves the page's specifics out.
        self.assertTrue(refused("Acme selected nCino for loan origination.", "Acme selected a loan origination vendor."))
        self.assertTrue(refused("Today the Credit Union of Denver (CUD) said", "Acme partnered with a credit union."))
        self.assertFalse(refused("Today the Credit Union of Denver (CUD) said", "Acme partnered with CUD."))

    def test_signal_names_are_the_page_specifics_not_the_company_dates_or_icp(self):
        from validate_run import signal_name_error, signal_names
        usf = ("USF Credit Union (USF CU), a member-owned financial cooperative with over $1.4 billion in assets serving "
               "over 80,000 members, has partnered with Upstart (NASDAQ: UPST), the leading artificial intelligence (AI) "
               "lending marketplace, to offer personal loans to more consumers.")
        request = {"buying_signals": [{"kind": "strategic partnership with a bank, credit union, or capital provider",
                                       "query": "Announced a new strategic partnership with a bank, credit union, or "
                                                "capital provider in the last 12 months, per a press release"}]}
        company = {"canonical_name": "Upstart", "domain": "upstart.com"}
        check = {"criterion_id": "signal:0", "status": "pass",
                 "claim": "Announced a new strategic partnership with a credit union within the last 365 days, per a "
                          "press release."}
        error = signal_name_error(check, [{"text": usf}], "accepted[0].qualification_checks", request, company, "upstart.com")
        self.assertIn("names none of what its quoted evidence names (USF, CU)", error)
        named = dict(check, claim="USF Credit Union partnered with Upstart to offer personal loans, announced May 13, 2026.")
        self.assertIsNone(signal_name_error(named, [{"text": usf}], "p", request, company, "upstart.com"))
        # A passage that names nothing beyond the company, its listing and dates asks for no name.
        bare = "has partnered with Upstart (NASDAQ: UPST), the leading artificial intelligence (AI) lending marketplace."
        self.assertIsNone(signal_name_error(check, [{"text": bare}], "p", request, company, "upstart.com"))
        # Only published signals are held to it.
        self.assertIsNone(signal_name_error(dict(check, status="unknown"), [{"text": usf}], "p", request, company, None))
        self.assertIsNone(signal_name_error(dict(check, criterion_id="attribute:0"), [{"text": usf}], "p", request,
                                            company, None))
        self.assertEqual(signal_names("Under the agreement, Upstart's platform will serve members from January 2027. "
                                      "Today the Credit Union of Denver (CUD) starts lending.", {"upstart"}),
                         ["Credit", "Union", "Denver", "CUD"])
        self.assertEqual(signal_names("Acme Bank is hiring a Senior Data Engineer in Austin.", {"acme"}),
                         ["Bank", "Senior", "Data", "Engineer", "Austin"])
