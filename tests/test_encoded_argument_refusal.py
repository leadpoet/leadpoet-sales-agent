"""A JSON-string argument that does not parse is refused with its cause.

Round L job 7125d5e2 (Dec 9): six of 21 mcp__tyche__tyche_review calls sent `companies` as a JSON string whose text
values held unescaped double quotes (`small dollar "relief" loans`). The refusal said only "input.companies requires
array", and in each of the three episodes the next call sent a string again."""
import json
import unittest

from tyche_arena import host  # noqa: F401  (adds the skill scripts to sys.path)
import research_tools


class EncodedArgumentRefusalTests(unittest.TestCase):
    def test_a_string_that_does_not_parse_names_its_cause(self):
        companies = '[{"target": "upstart.com", "reason": "offers small dollar "relief" loans."}]'
        with self.assertRaises(ValueError) as caught:
            research_tools.tolerant_arguments("tyche_review", {"companies": companies})
        message = str(caught.exception)
        self.assertIn("input.companies must be the array itself, not a string", message)
        self.assertIn("A double quote inside a text value must be escaped", message)
        self.assertIn('small dollar "relief', message)

    def test_other_parse_errors_get_no_quote_hint(self):
        for companies in ('[{"target": "upstart.com"},]', "[{'target': 'upstart.com'}]", '[] trailing'):
            with self.subTest(companies=companies), self.assertRaises(ValueError) as caught:
                research_tools.tolerant_arguments("tyche_review", {"companies": companies})
            self.assertIn("input.companies must be the array itself, not a string", str(caught.exception))
            self.assertNotIn("must be escaped", str(caught.exception))

    def test_a_blank_string_keeps_the_schema_refusal(self):
        arguments = research_tools.tolerant_arguments("tyche_review", {"companies": "  "})
        with self.assertRaisesRegex(ValueError, "input.companies requires array"):
            research_tools.validate(arguments, research_tools.TOOLS["tyche_review"][1])

    def test_a_string_that_parses_is_still_accepted(self):
        companies = [{"target": "upstart.com", "reason": 'offers small dollar "relief" loans.'}]
        arguments = research_tools.tolerant_arguments("tyche_review", {"companies": json.dumps(companies)})
        self.assertEqual(arguments, {"companies": companies})

    def test_a_string_of_another_type_keeps_the_schema_refusal(self):
        arguments = research_tools.tolerant_arguments("tyche_review", {"companies": '{"target": "upstart.com"}'})
        with self.assertRaisesRegex(ValueError, "input.companies requires array"):
            research_tools.validate(arguments, research_tools.TOOLS["tyche_review"][1])


class MissingOuterCloserTests(unittest.TestCase):
    """Round N job 0215e5eb (Dec 10): every one of the 18 tyche_review calls that sent companies as a string was
    complete except for its final "]". The refusal blamed double quotes, the model concluded there was a size limit,
    and it spent the run's budget shrinking its review instead of submitting it."""

    COMPANY = {"target": "upstart.com", "decision": "accept", "reason": 'calls itself the "leading" AI lender.',
               "qualification_checks": [{"criterion_id": "signal:0", "claim": "Partnered with a credit union.",
                                         "status": "pass", "evidence": {
                                             "ref": "lookup-15fa0bd7628c46ba8f7fdd51:0", "text": "has partnered",
                                             "date": "2026-05-13", "date_basis": "observed_current"}}]}

    def test_a_string_missing_only_its_final_bracket_is_decoded(self):
        companies = json.dumps([self.COMPANY])
        self.assertTrue(companies.endswith('"observed_current"}}]}]'))
        for text in (companies[:-1], companies[:-1] + "\n  "):
            with self.subTest(text=text[-12:]):
                arguments = research_tools.tolerant_arguments("tyche_review", {"companies": text})
                self.assertEqual(arguments, {"companies": [self.COMPANY]})

    def test_an_object_missing_only_its_final_brace_is_decoded(self):
        arguments = research_tools.tolerant_arguments("tyche_start", {"request": '{"target_count": 1, "icp": {"a": [1]}'})
        self.assertEqual(arguments, {"request": {"target_count": 1, "icp": {"a": [1]}}})

    def test_a_decoded_string_still_meets_the_schema(self):
        arguments = research_tools.tolerant_arguments("tyche_review", {"companies": '[{"decision": "accept"}'})
        self.assertEqual(arguments, {"companies": [{"decision": "accept"}]})
        with self.assertRaisesRegex(ValueError, r"input.companies\[0\] missing fields: .*target"):
            research_tools.validate(arguments, research_tools.TOOLS["tyche_review"][1])

    def test_any_other_unfinished_string_is_still_refused(self):
        whole = json.dumps([self.COMPANY])
        for text in (whole[:-2], whole[:-3], whole[: whole.index("has partnered") + 4], '[{"target": "upstart.com"}]]',
                     '{"target": "upstart.com"} [', '[{"target": "upstart.com"}, ', '[{"target": "upstart.com"} {'):
            with self.subTest(text=text[-16:]), self.assertRaises(ValueError) as caught:
                research_tools.tolerant_arguments("tyche_review", {"companies": text})
            self.assertIn("input.companies must be the array itself, not a string", str(caught.exception))

    def test_an_unclosed_string_is_not_blamed_on_quotes(self):
        with self.assertRaises(ValueError) as caught:
            research_tools.tolerant_arguments("tyche_review", {"companies": '[{"target": "upstart.com"'})
        self.assertIn("The string ends before all of its brackets are closed.", str(caught.exception))
        self.assertNotIn("must be escaped", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
