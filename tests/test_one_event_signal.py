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
