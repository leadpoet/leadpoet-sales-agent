
from datetime import datetime
from decimal import Decimal
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import tempfile
import time

FILE = "arena-research-stop.json"
SCHEMA = "tyche.arena.research_stop.v1"
POLICY = "request_budget_allowance_final_review_reserve_v5"
DECISION = "arena_research_limit_reached"
RESERVE_COMPANIES = Decimal("0.1")
FINAL_REVIEW_MARGIN = Decimal("0.04")
MODEL_RESERVE = 4
MAX_SNAPSHOT_AGE_SECONDS = 20
COST_FIELDS = {"settled_microusd", "success_unresolved_microusd",
               "per_qualified_pair_cap_microusd", "admission_cap_microusd"}
# The gateway refused a research model call (HTTP 402): its worst-case hold for the next turn no longer fits
# Leadpoet's limit. At a small job cap that happens well below the local research ceiling (round L job 7125d5e2:
# refused at 160,000 of 200,000 microusd with a 40,000 microusd final-review room), so the refusal itself closes
# research and the final review may deliver what the saved evidence supports.
GATEWAY_REFUSAL = "model_budget_refused"
CAUSES = {"budget_paced", "quota_exceeded_openrouter_reserve", GATEWAY_REFUSAL}
# Public-company profile: every approved page has a saved lookup attempt, and the profile allows no other source.
SOURCES_EXHAUSTED = "sources_exhausted"
SOURCES_POLICY = "approved_public_sources_attempted_v1"
SOURCE_FIELDS = {"schema", "policy", "cause", "binding", "closed_at", "published_count", "approved_urls",
                 "provider_call_ids"}
_ROUTE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}")
# The host's frozen approved request list, saved beside the run before any session (tyche_arena.host.run). Only a run
# with this list is a public-company run, and a source closure binds the whole list.
APPROVED_FILE = "public-company-requests.json"


def save_approved(run_dir, requests):
    path = Path(run_dir) / APPROVED_FILE
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(requests, sort_keys=True, allow_nan=False), encoding="utf-8")
    os.replace(temporary, path)


def approved_urls(run_file):
    """The sorted URLs of this run's frozen approved list, or None for a run without one (not public-company)."""
    path = Path(run_file).parent / APPROVED_FILE
    if not os.path.lexists(path):
        return None
    if path.is_symlink() or not path.is_file():
        raise ValueError("The approved public-company list must be a regular file")
    requests = json.loads(path.read_text(encoding="utf-8"))
    urls = [item["payload"]["url"] for item in requests] if isinstance(requests, list) else None
    if not urls or any(not isinstance(url, str) or not url for url in urls) or len(set(urls)) != len(urls):
        raise ValueError("The approved public-company list is invalid")
    return sorted(urls)


def _sources_binding(document, ledger):
    urls = approved_urls(ledger["run_file"])
    if urls is None:
        raise ValueError("A source closure needs the run's approved public-company list; this run has none")
    return {**_binding(document, ledger),
            "approved_sha256": hashlib.sha256(json.dumps(urls, separators=(",", ":")).encode()).hexdigest()}, urls


OPTIONS_FILE = "request-options.json"


def request_budget(run_file):
    try:
        value = json.loads((Path(run_file).parent / OPTIONS_FILE).read_text(encoding="utf-8"))["max_usd"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        return None
    return Decimal(str(value)) * 1_000_000


def allowance(cost, budget):
    leadpoet = min(Decimal(cost["admission_cap_microusd"]), Decimal(cost["per_qualified_pair_cap_microusd"]))
    return leadpoet if budget is None else min(budget, leadpoet)


def research_ceiling(cost, budget):
    unit = allowance(cost, budget)
    return unit - unit * RESERVE_COMPANIES


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def _binding(document, ledger):
    import budget_guard
    path = Path(ledger["run_file"])
    budget_guard.check_run_identity(path, ledger)
    if ledger["version"] != 2 or document["budget"].get("policy") != "actual_cost":
        raise ValueError("Arena closure requires the unchanged actual-cost ledger")
    request = _hash(document["request"])
    started = document["stop_check"]["started_at"]
    if request != ledger.get("initial_request_fingerprint") or started != ledger.get("initial_started_at"):
        raise ValueError("Arena closure original request or clock mismatch")
    return {"run_fingerprint": ledger["run_fingerprint"], "request_fingerprint": request,
            "started_at": started,
            "icp_sha256": hashlib.sha256((path.parent / "arena-icp.json").read_bytes()).hexdigest()}


def attempted_urls(run_file, document):
    """The page URLs of this run's saved firecrawl_scrape attempts.

    An unsent local refusal (config_error before any paid call) does not count: the lookup tool lets the model send
    that request again. A route whose receipt is unreadable does not count either."""
    attempted = set()
    routes = document.get("routes") if isinstance(document, dict) else None
    for route in routes if isinstance(routes, list) else []:
        if (not isinstance(route, dict) or route.get("provider") != "deepline" or route.get("tool") != "firecrawl_scrape"
                or route.get("provider_status") == "config_error" and not route.get("paid_calls")
                or not isinstance(route.get("route_id"), str) or not _ROUTE_ID.fullmatch(route["route_id"])):
            continue
        try:
            saved = json.loads((Path(run_file).parent / "receipts" / (route["route_id"] + ".json")).read_text(encoding="utf-8"))
            url = saved["attempt"]["request"]["payload"]["url"]
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if isinstance(url, str):
            attempted.add(url)
    return attempted


def _check_sources(proof, document, ledger, now):
    if set(proof) != SOURCE_FIELDS or proof["schema"] != SCHEMA or proof["policy"] != SOURCES_POLICY:
        raise ValueError("Arena source closure shape, schema or policy is invalid")
    binding, approved = _sources_binding(document, ledger)
    if proof["binding"] != binding:
        raise ValueError("Arena closure belongs to another run, input or approved list")
    closed = proof["closed_at"]
    started = datetime.fromisoformat(proof["binding"]["started_at"].replace("Z", "+00:00"))
    if (type(closed) not in (int, float) or not math.isfinite(closed) or started.utcoffset() is None
            or not started.timestamp() <= closed <= now):
        raise ValueError("Arena closure chronology is invalid")
    count, urls = proof["published_count"], proof["approved_urls"]
    if type(count) is not int or not 0 <= count <= 5:
        raise ValueError("Arena closure count is invalid")
    if (not isinstance(urls, list) or not urls or any(not isinstance(url, str) or not url for url in urls)
            or urls != sorted(set(urls))):
        raise ValueError("Arena source closure needs the approved page list")
    if urls != approved:
        raise ValueError("Arena source closure must name every page of the run's approved list")
    if not set(urls) <= attempted_urls(ledger["run_file"], document):
        raise ValueError("Arena source closure names an approved page without a saved attempt")
    ids = proof["provider_call_ids"]
    if (not isinstance(ids, list) or any(not isinstance(value, str) for value in ids)
            or ids != sorted(ledger["calls"])):
        raise ValueError("Arena closure provider reservations changed; review dispatch accounting")
    return proof


def _check(proof, document, ledger, now):
    if isinstance(proof, dict) and proof.get("cause") == SOURCES_EXHAUSTED:
        return _check_sources(proof, document, ledger, now)
    fields = {"schema", "policy", "cause", "binding", "observed_at", "denied_at", "closed_at",
              "published_count", "cost", "remaining_model_calls", "provider_call_ids"}
    if not isinstance(proof, dict) or set(proof) != fields:
        raise ValueError("Arena closure shape is invalid")
    if proof["schema"] != SCHEMA or proof["policy"] != POLICY or proof["cause"] not in CAUSES:
        raise ValueError("Arena closure schema, policy or cause is unsupported")
    if proof["binding"] != _binding(document, ledger):
        raise ValueError("Arena closure belongs to another run or input")
    moments = [proof[key] for key in ("observed_at", "denied_at", "closed_at")]
    if any(type(value) not in (int, float) or not math.isfinite(value) for value in moments):
        raise ValueError("Arena closure timestamps are invalid")
    observed, denied, closed = moments
    started = datetime.fromisoformat(proof["binding"]["started_at"].replace("Z", "+00:00"))
    if started.utcoffset() is None or not started.timestamp() <= observed <= denied <= closed <= now:
        raise ValueError("Arena closure chronology is invalid")
    if denied - observed > MAX_SNAPSHOT_AGE_SECONDS:
        raise ValueError("Arena closure used a stale quota snapshot")
    count = proof["published_count"]
    cost = proof["cost"]
    remaining = proof["remaining_model_calls"]
    if type(count) is not int or not 0 <= count <= 5 or type(remaining) is not int or remaining < 0:
        raise ValueError("Arena closure count or quota is invalid")
    if (not isinstance(cost, dict) or set(cost) != COST_FIELDS
            or any(type(value) is not int or value < 0 for value in cost.values())
            or min(cost["admission_cap_microusd"], cost["per_qualified_pair_cap_microusd"]) <= 0):
        raise ValueError("Arena closure cost snapshot is invalid")
    spent = cost["settled_microusd"] + cost["success_unresolved_microusd"]
    ceiling = research_ceiling(cost, request_budget(ledger["run_file"]))
    if spent >= cost["admission_cap_microusd"]:
        raise ValueError("Arena closure cannot claim a final-review reserve at the hard cap")
    if proof["cause"] == "budget_paced":
        if spent < ceiling:
            raise ValueError("Arena closure budget threshold was not reached")
    elif proof["cause"] == GATEWAY_REFUSAL:
        pass  # the gateway's refusal is the threshold; the hard-cap check above still applies
    elif spent >= ceiling or remaining > MODEL_RESERVE:
        raise ValueError("Arena closure model reserve threshold was not reached")
    ids = proof["provider_call_ids"]
    if (not isinstance(ids, list) or any(not isinstance(value, str) for value in ids)
            or ids != sorted(ledger["calls"])):
        raise ValueError("Arena closure provider reservations changed; review dispatch accounting")
    return proof


def read(document, ledger, *, now=None):
    if ledger is None:
        return None
    path = Path(ledger["run_file"]).parent / FILE
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    try:
        details = os.fstat(fd)
        if not stat.S_ISREG(details.st_mode) or details.st_size > 65536:
            raise ValueError("Arena closure must be a bounded regular file")
        raw = os.read(fd, 65537)
    finally:
        os.close(fd)
    try:
        proof = json.loads(raw)
    except RecursionError as exc:
        raise ValueError("Arena closure nesting is invalid") from exc
    return _check(proof, document, ledger, time.time() if now is None else now)


def write(run_file, event):
    import budget_guard
    run_file = Path(run_file)
    document = budget_guard.read_object(run_file)
    ledger = budget_guard.load_ledger(run_file)
    sources = event.get("cause") == SOURCES_EXHAUSTED
    proof = {"schema": SCHEMA, "policy": SOURCES_POLICY if sources else POLICY,
             "binding": _sources_binding(document, ledger)[0] if sources else _binding(document, ledger),
             **event, "closed_at": time.time(), "provider_call_ids": sorted(ledger["calls"])}
    _check(proof, document, ledger, proof["closed_at"])
    temporary = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=run_file.parent,
                                         prefix=".arena-stop-", delete=False) as handle:
            temporary = Path(handle.name)
            json.dump(proof, handle, allow_nan=False)
        os.replace(temporary, run_file.parent / FILE)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
