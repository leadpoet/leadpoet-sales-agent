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


if __name__ == "__main__":
    unittest.main()
