"""A refused review names every fixable gap at once, and exactly where.

Round O job 70552f64 (Dec 10): research was complete after 11 model calls, and the next 17 mcp__tyche__tyche_review
calls were all refused before the job's budget ran out. The model learned one gap per refusal: a misplaced and
then missing target, account_fit's form, an unknown field and then two more, and near-copy quotes (a period added
where a heading meets its paragraph, typographic quote marks rewritten) that the closest-window hint did not point to.
"""
import json
import unittest

from tyche_arena import host  # noqa: F401  (adds the skill scripts to sys.path)
from tyche_arena.tools import _quote_difference
import research_tools

SCHEMA = research_tools.TOOLS["tyche_review"][1]


def refusal(arguments):
    with unittest.TestCase().assertRaises(ValueError) as caught:
        research_tools.validate(arguments, SCHEMA)
    return str(caught.exception)


class SchemaFeedbackTests(unittest.TestCase):
    def test_one_gap_keeps_its_plain_message(self):
        self.assertEqual(refusal({"companies": [{"target": "upstart.com", "decision": "accept"}]}),
                         "input.companies[0] missing fields: reason")

    def test_every_gap_is_named_in_one_refusal(self):
        message = refusal({"companies": [{"decision": "accept", "reason": "fits", "signal_evidence": {},
                                           "account_fit": [{"ref": "lookup-1:0"}],
                                           "qualification_checks": [{"criterion_id": "signal:0", "signal": "x",
                                                                     "claim": "c", "evidence": [], "status": "pass"}]}]})
        self.assertTrue(message.startswith("4 problems; fix all of them in one call: (1) "), message)
        for part in ("['signal_evidence']", "missing fields: target", "account_fit requires object",
                     "qualification_checks[0] has unknown fields: ['signal']"):
            self.assertIn(part, message)

    def test_a_missing_target_says_what_it_is(self):
        self.assertIn("target: The target mcp__tyche__tyche_claim returned for this company (normally its domain)",
                      refusal({"companies": [{"decision": "accept", "reason": "fits"}]}))

    def test_an_enum_field_lists_every_value(self):
        self.assertEqual(refusal({"companies": [{"target": "upstart.com", "reason": "fits"}]}),
                         "input.companies[0] missing fields: decision. decision: one of ['hold_account', 'reject', 'accept']")

    def test_same_named_fields_of_different_schemas_are_each_explained(self):
        message = refusal({"companies": [{"decision": "accept", "reason": "fits"}],
                           "review_findings": [{"source_refs": ["lookup-1:0"], "finding": "fits"}]})
        self.assertIn("target: The target mcp__tyche__tyche_claim returned", message)
        self.assertIn("target: Copy the exact company target from the current review packet", message)

    def test_a_top_level_item_field_points_into_the_array(self):
        message = refusal({"target": "upstart.com", "companies": [{"target": "upstart.com", "decision": "accept",
                                                                   "reason": "fits"}]})
        self.assertIn("Nested fields belong at: ['input.companies[].target', ", message)

    def test_the_review_description_shows_a_whole_entry(self):
        description = research_tools.TOOLS["tyche_review"][0]
        self.assertIn("Each companies entry: {target, decision, reason, company, qualification_checks:", description)
        self.assertIn("never as a JSON string", description)
        self.assertNotIn("signal_evidence", description)


class EncodedCompaniesTests(unittest.TestCase):
    ENTRY = {"target": "upstart.com", "decision": "hold_account", "reason": "size unknown",
             "supporting_findings": [{"kind": "context", "label": "Listing", "claim": "Listed on Nasdaq.",
                                      "evidence": [{"ref": "lookup-1:0", "text": "UPST | Nasdaq"}]}]}

    def test_a_complete_array_with_extra_closers_decodes(self):
        text = json.dumps([self.ENTRY]) + "}]"
        decoded = research_tools.tolerant_arguments("tyche_review", {"companies": text})
        self.assertEqual(decoded["companies"], [self.ENTRY])

    def test_extra_closers_from_an_early_close_are_refused_with_their_cause(self):
        # The supporting findings array closed after its first item, so the second became a company of its own.
        finding = self.ENTRY["supporting_findings"][0]
        text = json.dumps([{**self.ENTRY, "supporting_findings": [finding]}, finding]) + "}]"
        with self.assertRaises(ValueError) as caught:
            research_tools.tolerant_arguments("tyche_review", {"companies": text})
        message = str(caught.exception)
        self.assertIn("a bracket earlier in the string closed too soon", message)
        self.assertIn("input.companies[1] has unknown fields: ['claim', 'evidence', 'kind', 'label']", message)

    def test_a_text_value_without_its_closing_quote_is_named(self):
        text = '[{"target": "upstart.com", "account_fit": {"ref": "lookup-c986:0}}, "decision": "accept"}]'
        with self.assertRaises(ValueError) as caught:
            research_tools.tolerant_arguments("tyche_review", {"companies": text})
        message = str(caught.exception)
        self.assertIn("runs on into brackets: it is missing its closing quote", message)
        self.assertNotIn("must be escaped", message)


class QuoteDifferenceTests(unittest.TestCase):
    PAGE = ("# Upstart is the leading AI lending marketplace\n\nWe connect millions of consumers to banks. Our "
            "platform includes small dollar “relief” loans.\n\nprincipal executive offices are in San Mateo, "
            "California 94403, and our telephone number is (833) 212-2461.")

    def test_a_period_added_between_heading_and_paragraph(self):
        self.assertEqual(_quote_difference("Upstart is the leading AI lending marketplace. We connect millions", self.PAGE),
                         'after "e leading AI lending marketplace" your quote adds ".", which the page does not have')

    def test_changed_quote_marks(self):
        self.assertEqual(_quote_difference("Our platform includes small dollar 'relief' loans.", self.PAGE),
                         'after " platform includes small dollar " your quote has "\'relief\'" where the page has '
                         '"\\"relief\\""')

    def test_a_sentence_ended_early(self):
        self.assertIn('your quote continues "." but the page continues ", and our telephone',
                      _quote_difference("offices are in San Mateo, California 94403.", self.PAGE))

    def test_a_short_shared_opening_is_not_an_anchor(self):
        page = "Acme Corp. The company offers payroll software. Founded in 2004, Acme employs about 300 people."
        self.assertEqual(_quote_difference("The company was founded in 1998 and employs 300 people worldwide.", page), "")

    def test_repeated_page_text_resumes_at_the_earliest_place(self):
        self.assertEqual(_quote_difference("lorem ipsum dolor XX sit amet", "lorem ipsum dolor sit amet " * 5),
                         'after "lorem ipsum dolor " your quote adds "XX ", which the page does not have')

    def test_a_quote_past_the_end_of_the_page(self):
        self.assertIn("but the page ends there", _quote_difference("Founded in 2004, Acme employs people and more.",
                                                                   "Intro. Founded in 2004, Acme employs people"))

    def test_exact_and_unrelated_quotes_have_no_difference(self):
        self.assertEqual(_quote_difference('Our platform includes small dollar "relief" loans.', self.PAGE), "")
        self.assertEqual(_quote_difference("A sentence that this page never states anywhere.", self.PAGE), "")


if __name__ == "__main__":
    unittest.main()
