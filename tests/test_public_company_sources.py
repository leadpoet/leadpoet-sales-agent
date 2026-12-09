import contextlib
import copy
import json
import tempfile
import time
from pathlib import Path
from unittest import TestCase, mock

from harness import run_task
from tyche_arena import host
from tyche_arena.broker import Broker, BrokerRefusal


def source(url):
    return {"tool": "firecrawl_scrape", "payload": {"url": url, "formats": ["markdown"],
            "onlyMainContent": True, "proxy": "basic", "parsers": []}}


class PublicCompanySourceTests(TestCase):
    def setUp(self):
        self.model = "assigned/provider-model"
        self.task = {"type": "lead_research", "icp": {"industry": "software", "intent_signals": ["Announced a new data service"]}}
        self.approved = [source("https://company.example/news/first.html"),
                         source("https://company.example/about/second.htm")]

    def test_lookup_prices_an_approved_page_at_the_base_scrape_tariff(self):
        import provider_pricing

        broker = Broker("/tmp/test-tyche.socket", time.monotonic()+60, public_company_requests=self.approved)
        body, code = broker.execute({"operation": "describe", "tool": "firecrawl_scrape"}, lambda _raw: None)
        self.assertEqual((code, body["status"], len(body["results"])), (0, "ok", 1))
        contract = body["results"][0]
        self.assertEqual(provider_pricing.call_credits(contract, self.approved[0]["payload"]), 0.02)
        self.assertEqual(provider_pricing.call_credits(contract, self.approved[0]["payload"], 0.02), 0.02)
        with self.assertRaises(ValueError):
            provider_pricing.call_credits(contract, self.approved[0]["payload"], 0.01)
        bundled = json.loads((Path(host.__file__).with_name("catalog.json")).read_text())["tools"]["firecrawl_scrape"]
        self.assertIsNone(bundled["pricing"]["creditsPerUnit"])  # the bundled catalog stays the provider's text tariff
        changed = copy.deepcopy(bundled)
        changed["pricing"]["summary"] = "JSON format adds 0.05 Deepline credits per page."
        with self.assertRaises(ValueError):
            Broker("/tmp/test-tyche.socket", time.monotonic()+60,
                   catalog={"firecrawl_scrape": changed}, public_company_requests=self.approved)

    def test_normal_entry_point_passes_trusted_profile(self):
        with mock.patch.object(host, "run", return_value=[]) as run:
            self.assertEqual(run_task(self.task, model=self.model, public_company_requests=self.approved), [])
        run.assert_called_once_with(self.task["icp"], assigned_model=self.model, public_company_requests=self.approved)
        with self.assertRaises(ValueError):
            run_task({"type": "workflow", "scenario": {}}, model=self.model, public_company_requests=self.approved)

    def test_profile_runtime_and_actual_research_prompt(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp)
            sessions = []
            observed = []

            class Runtime:
                CODEX_BINARY = "/test/codex"

                @contextlib.contextmanager
                def session(self, **settings):
                    directory = workspace / ("session-" + str(len(sessions)))
                    directory.mkdir()
                    (directory / "config.toml").write_text('model_provider = "lab"\n')
                    sessions.append(settings)
                    yield {"CODEX_HOME": str(directory)}

            def supervisor(cmd, request_file, env, profile, *, host):
                lines = (profile / "config.toml").read_text().splitlines()
                args = json.loads(next(line.removeprefix("args = ") for line in lines if line.startswith("args = ")))
                instructions = json.loads(next(line.removeprefix("developer_instructions = ") for line in lines
                                               if line.startswith("developer_instructions = ")))
                self.assertEqual(env["TYCHE_PARALLEL_WORKERS"], "1")
                self.assertNotIn("TYCHE_BONUS_PASS", env)
                self.assertEqual(host.bonus_pass(request_file, env), None)
                self.assertEqual(host.publisher.rows, [])
                observed.append((request_file.read_text(), cmd[-1], instructions, args))
                return 0

            with mock.patch.object(host, "require_lab", return_value=(Runtime(), mock.Mock())), \
                    mock.patch.object(host.tempfile, "mkdtemp", return_value=str(workspace)), \
                    mock.patch.object(host, "opening_plan", side_effect=AssertionError("unapproved opening plan")), \
                    mock.patch.object(host, "worker_lanes", side_effect=AssertionError("unapproved worker lanes")), \
                    mock.patch.object(host.runner, "supervise_worker", side_effect=supervisor), \
                    mock.patch.object(host, "final_review_status", wraps=host.final_review_status) as review:
                result = run_task(self.task, model=self.model, public_company_requests=self.approved)
            self.assertEqual(result, [])
            self.assertTrue(review.called)
            self.assertEqual([s["model"] for s in sessions], [self.model])
            self.assertEqual([s["web_search"] for s in sessions], ["disabled"])
            request, prompt, instructions, args = observed[0]
            for entry in self.approved:
                self.assertIn(entry["payload"]["url"], prompt)
                self.assertIn(entry["payload"]["url"], instructions)
            self.assertIn("tyche_review", instructions)
            self.assertNotIn("Opening discovery", prompt)
            self.assertNotIn("exa_search", instructions)
            self.assertNotIn("bonus rule", request)
            self.assertEqual(json.loads(args[args.index("--public-company-requests") + 1]), self.approved)
            self.assertEqual(json.loads((workspace / "scrapingdog-allowance.json").read_text())["scrapingdog_credits"], 0)
            for finalizing in ("0", "1"):
                arguments = host.codex_settings({"TYCHE_PUBLIC_COMPANY_PROFILE": "1", "TYCHE_FINALIZATION_ONLY": finalizing})
                self.assertIn('web_search="disabled"', arguments)
            self.assertIn('web_search="live"', host.codex_settings({}))
            self.assertIn("Opening discovery", host.opening_plan(self.task["icp"], host.evaluation_date()))

    def test_restricted_tools_reject_unverified_web_and_keep_normal_review(self):
        from tyche_arena.tools import ArenaResearchTools, PublicCompanyResearchTools
        with tempfile.TemporaryDirectory() as tmp:
            tools = PublicCompanyResearchTools(Path(tmp) / "results.json")
            self.assertIsNone(tools._record_first("company.example", None, "Company"))
            with self.assertRaisesRegex(ValueError, "captured source"):
                tools.review(web=[{"url": "https://unapproved.example/page"}])
            with mock.patch.object(ArenaResearchTools, "review", return_value={"reviewed": True}) as ordinary:
                self.assertEqual(tools.review(sources=[{"ref": "a:0", "state": "exhausted"}]), {"reviewed": True})
                self.assertEqual(ordinary.call_args.args[2], [{"ref": "a:0", "state": "exhausted"}])

    def test_native_lookup_cannot_spend_on_an_outside_request(self):
        broker = Broker("/tmp/test-tyche.socket", time.monotonic()+60, public_company_requests=self.approved)
        capture = mock.Mock()
        with mock.patch.object(broker, "request", side_effect=AssertionError("unauthorized dispatch")):
            for operation in ({"operation": "execute", **source("https://else.example/news.html")},
                              {"operation": "scrape", "provider": "scrapingdog"}):
                with self.subTest(operation=operation):
                    reply, code = broker.execute(operation, capture)
                    self.assertNotEqual(code, 0)
                    self.assertFalse(reply["request_sent"])
                    self.assertEqual(reply["error"]["code"], "outside_public_company_sources")
            self.assertEqual(capture.call_count, 2)
            described, code = broker.execute({"operation": "describe", "tool": "firecrawl_scrape"}, capture)
            self.assertEqual(code, 0)
            self.assertEqual(described["results"][0]["toolId"], "firecrawl_scrape")

    def test_page_rule_matches_the_gateway(self):
        from tyche_arena.broker import public_company_sources, public_html_page_url
        accepted = ["https://www.upstart.com/news/pr/usf-credit-union-selects-upstart-for-personal-lending",
                    "https://www.example.com/", "https://ir.example.com/x/acme-inc.-announces-y",
                    "https://www.example.com/news", "https://company.example/a/b.HTML", "https://company.example/p.aspx",
                    "https://company.example/p.php", "https://company.example/p.shtml", "https://company.example/p.cfm"]
        refused = ["https://company.example/report.pdf", "https://company.example/feed.xml",
                   "https://company.example/logo.png", "https://company.example/news?id=1",
                   "https://company.example/news#top", "https://company.example/.env", "https://company.example/a/.htaccess",
                   "http://company.example/news", "https://user@company.example/news", "https:///news",
                   "https://company.example/a b", "https://company.example/" + "a" * 2048, None]
        for url in accepted:
            with self.subTest(accepted=url):
                self.assertTrue(public_html_page_url(url))
                self.assertEqual(public_company_sources([source(url)]), [source(url)])
        for url in refused:
            with self.subTest(refused=url):
                self.assertFalse(public_html_page_url(url))
                with self.assertRaises(ValueError):
                    public_company_sources([source(url)])
        for url in ("https://company.example:8443/news", "https://localhost/news", "https://company.example/a\\b"):
            with self.subTest(broker_policy=url):  # the broker's own HTTPS policy still applies (defense in depth)
                with self.assertRaises(ValueError):
                    public_company_sources([source(url)])
        newsroom = source(accepted[0])
        with self.assertRaises(ValueError):  # distinct URLs and the exact frozen payload still apply
            public_company_sources([newsroom, newsroom])
        with self.assertRaises(ValueError):
            public_company_sources([{"tool": "firecrawl_scrape", "payload": {**newsroom["payload"], "proxy": "stealth"}}])

    def test_exact_requests_are_checked_before_provider_io(self):
        broker = Broker("/tmp/test-tyche.socket", time.monotonic()+60, public_company_requests=self.approved)
        self.assertEqual(set(broker.catalog), {"firecrawl_scrape"})
        with mock.patch.object(broker, "_admit", side_effect=AssertionError("no provider I/O")):
            attempts = [
                ("scrapingdog.google", {"query": "company"}),
                ("deepline.execute", source("https://company.example/else.html")),
                ("deepline.execute", self.approved[0] | {"tool": "exa_search"}),
                ("deepline.execute", self.approved[0] | {"payload": {**self.approved[0]["payload"], "onlyMainContent": 1}}),
                ("deepline.execute", self.approved[0] | {"response_contract": "anything"}),
            ]
            for op, params in attempts:
                with self.subTest(op=op, params=params), self.assertRaises(BrokerRefusal):
                    broker.request(op, params)
            with self.assertRaisesRegex(AssertionError, "no provider I/O"):
                broker.request("deepline.execute", self.approved[1])
        for bad in ([], self.approved + [self.approved[0]], [source("https://company.example/home.pdf")],
                    [source("https://company.example/news.html?q=secret")], [self.approved[0] | {"tool": "exa_search"}]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                Broker("/tmp/test-tyche.socket", time.monotonic()+60, public_company_requests=bad)
