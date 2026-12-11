"""A finish refused for open saved lookups names the exact call that closes them.

Round P (Dec 11, job 37df8189) researched and accepted Upstart, then finish refused delivery: "Review attempted routes
before delivery" for two saved lookups the accepted company did not cite, with the hint "review/inspect". The model
inspected both lookups and resubmitted finish, twice in research and again in final review, until the budget ran out.
Inspecting a lookup does not close it; only a tyche_review source decision does. These tests drive the real tools,
broker, host and supervisor; only the provider transport is replaced."""
import json
import re

from tests.test_review_receipt_metadata import ABOUT, FINDING, TARGET, ReceiptMetadataCase


class OpenLookupRepairTests(ReceiptMetadataCase):
    def accepted_one_company(self, tools):
        """Case O's shape: a one-company target, three approved pages saved, the accept citing two of them."""
        tools.call("tyche_start", {"request": {"target_count": 1, "icp": {"industries": ["Software"]},
                   "buying_signals": [{"kind": "new_data_service", "query": "Announced a new data service"}]}})
        tools.call("tyche_claim", {"target": TARGET, "name": "Acme Data"})
        for index in range(len(self.approved)):
            self.capture(tools, index)
        refs = self.page_refs()
        reviewed = self.accept(tools, refs, {"ref": refs[1], "text": ABOUT,
                                             "fit_claim": "Its own about page calls it a software company."})
        confirmed = tools.call("tyche_review", {"review_ref": reviewed["review_ref"], "review_findings": [
            {"target": TARGET, "source_refs": self.packet_refs(reviewed), "finding": FINDING}]})
        self.assertEqual(confirmed["confirmed_leads"]["confirmed_count"], 1)

    def test_finish_names_the_call_that_closes_open_lookups_and_delivery_follows(self):
        def research(environment):
            tools = self.tools(environment)
            self.accepted_one_company(tools)
            refused = tools.call("tyche_finish", {})
            self.assertEqual(refused["status"], "needs_repair")
            open_refs = [source["ref"] for source in refused["pending_sources"]]
            self.assertTrue(open_refs)
            self.assertEqual(refused["errors"], ["Review attempted routes before delivery: " + ", ".join(open_refs)])
            hint = refused["next"]
            self.assertIn("Inspecting a saved lookup does not close it.", hint)
            self.assertIn("then call mcp__tyche__tyche_finish again in the same turn.", hint)
            # What round P's model did: inspect the open lookups, resubmit finish. Still refused, the same way.
            for ref in open_refs:
                tools.call("tyche_inspect", {"ref": ref})
            self.assertEqual(tools.call("tyche_finish", {})["errors"], refused["errors"])
            # Following the hint: the exact call it names, with the model's own reason.
            call = json.loads(re.search(r"mcp__tyche__tyche_review call: (\{.*?\}\]\})", hint).group(1))
            self.assertEqual(call["sources"][0]["refs"], open_refs)
            call["sources"][0]["reason"] = "The filing repeats the saved headcount; the accepted record needs nothing more."
            tools.call("tyche_review", call)
            return tools.call("tyche_finish", {})

        code, launched, results, publisher = self.supervise([research, self.final_review])
        self.assertNotEqual(results[0]["status"], "needs_repair")
        self.assertEqual((code, [phase for phase, _ in launched]), (0, ["0", "1"]))
        self.assertEqual(results[1]["status"], "arena_output_validated")

    def test_other_repairs_keep_their_message(self):
        from research_tools import close_lookups
        self.assertEqual(close_lookups([]), "")
