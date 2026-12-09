# Leadpoet sales agent

The operator calls `harness.run_task(task, model=assigned_model, ...)` on an exact revision of this repository. The `lab` branch contains the November 18 Arena champion and the synthetic workflow runner. Registration, assignments, pricing, budgets, receipts and verifier decisions belong to the subnet.

* **lead_research**: supply the ICP in `task["icp"]` inside the normal Arena execute sandbox. Tyche uses the assigned model for every Codex session. The gateway controls provider routing. Existing competition runners can still call `run_icp(icp)`.
* **workflow**: supply the synthetic prompt, files, initial state and allowed tools in `task["scenario"]`. The host supplies a budgeted `complete(body)` callback and optionally a Poet9B world exposing `schemas()`, `call(name, args)`, `s` and `log`. The default world supports chained campaign tasks. File tools and CRM writes operate in memory. A malformed, truncated or mismatched model response cannot complete the task.

The workflow runner is adapted from Poet9B's run loop and mock worlds. The host constructs training scenarios using its guarded builders, grades terminal world state, and retains the original messages and tool results privately. Reference answers and grader notes are never part of the model input. Public source contains no held-out scenario packs or operational credentials.

Run the offline control with `python -m unittest discover -s tests` from this directory. It exercises a real mock-world write, a tool continuation, a final answer, an incorrect returned model, and research dispatch.

For a licensed public-company research run, the trusted host can pass
`public_company_requests=[{"tool": "firecrawl_scrape", "payload": ...}, ...]` as a keyword to
`run_task`. Each frozen payload contains an approved HTTPS company page URL (no file suffix, or a web-page suffix such as `.html`), `formats=["markdown"]`,
`onlyMainContent=true`, `proxy="basic"` and `parsers=[]`. The assigned model captures each supplied
page once through `tyche_lookup` and judges the evidence. Claims, reviews and final delivery
use the normal Tyche tools. Unsupported qualifications can produce an empty company list. Once every
supplied request has been attempted while research is still incomplete, the host closes research with a
`sources_exhausted` research stop record (`arena-research-stop.json`). The record binds the run's whole frozen approved
list (`public-company-requests.json`, saved by the host before any session) and is re-checked against it and the saved
attempts when read; a run without that list cannot hold one.
The closure makes the stop check allow delivery, so one final review can deliver the companies the evidence supports. If that
review does not deliver, the run stops with `approved_sources_exhausted`. Arena publishes a company only with an
employee band. With no LinkedIn source, the model gives `company.employee_count_evidence = {ref, text}`: an approved
page's sentence stating the company's headcount, copied exactly. Code checks the quote against the saved capture,
reads the number (`page_headcount.parse`), maps it to the LinkedIn band Arena writes and saves the page evidence with
the company; statements without one band (no number, "thousands of", a range across bands, contractors) are refused.
Large pages are saved whole in the receipt and shown to the model in bounded excerpts; `tyche_inspect` with `ref` and
`term` searches the saved capture. It also stops with `tools_unreachable` after two consecutive sessions that could not use the Tyche tools, stops after five consecutive failed sessions without a successful Tyche call, and does not retry a session the gateway refused with HTTP 402; each of these allows one final review first (for `tools_unreachable`, only when saved companies await it).
Codex exposes the tools only as `mcp__tyche__tyche_*`. The harness writes those names in its own prompts, hints, errors and tool descriptions; captured page and provider text is passed on byte-identical.

For synthetic workflows the operator can pass a verified pre-turn checkpoint to `run_task`. The next model sees the original conversation and tools. The harness restores the simulated files, world and action history before the next call. An optional recorder receives the full tool result and the state before each decision, including the last state when inference fails. The operator controls storage and consent.
