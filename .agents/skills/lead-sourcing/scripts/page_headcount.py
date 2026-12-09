"""A company's employee band from one quoted headcount sentence on a captured page (public-company profile).

The public-company profile has no LinkedIn source, so the band Arena publishes may instead come from an exact quote
of an approved page that states the company's headcount, such as a 10-K's "As of December 31, 2025, we had 1,405
full-time employees". The number is read deterministically and mapped to the LinkedIn band Arena writes
(tyche_arena.output.BUCKETS). Statements that do not give one band are refused: no number, "thousands of", a range
spanning bands, more than one number tied to people or a kind of employment, a count that includes contractors, or
contractors only. A bare 1900-2100 without a thousands comma is a year, never a headcount."""
import re

from source_receipts import quote_form

BANDS = ((2, 10, "2-10"), (11, 50, "11-50"), (51, 200, "51-200"), (201, 500, "201-500"), (501, 1000, "501-1,000"),
         (1001, 5000, "1,001-5,000"), (5001, 10000, "5,001-10,000"), (10001, None, "10,001+"))
_NUMBER = r"\d{1,3}(?:,\d{3})+(?!\d)|\d+(?![\d,])"
_ABOVE = r"more\s+than|over|in\s+excess\s+of|upwards\s+of"
_BELOW = r"fewer\s+than|less\s+than|under|nearly|almost|just\s+under"
_ABOUT = r"approximately|about|around|roughly|some|an\s+estimated|a\s+total\s+of"
_QUALIFIER = rf"(?P<qualifier>{_ABOVE}|{_BELOW}|{_ABOUT})\s+"
_KIND = r"(?:(?:full[\s-]time|part[\s-]time|total|permanent|regular|active|global|worldwide)\s+){0,2}"
_PEOPLE = r"(?:employees|team\s+members|staff\s+members|staff|people|personnel|workers|associates)"
_COUNT = re.compile(rf"(?<![\w$.,])(?:{_QUALIFIER})?(?P<count>{_NUMBER})(?P<plus>\s*\+)?\s+{_KIND}{_PEOPLE}\b", re.I)
_OF_COUNT = re.compile(rf"\b(?:headcount|workforce|staff)\s+(?:was\s+|of\s+|totaled\s+|totalled\s+)(?:{_QUALIFIER})?"
                       rf"(?P<count>{_NUMBER})(?P<plus>\s*\+)?(?![\w,])", re.I)
# A number tied to a kind of employment ("1,405 full-time and 120 part-time employees") is a headcount too, so a
# sentence with two such numbers is refused rather than read as one of them.
_KIND_COUNT = re.compile(rf"(?<![\w$.,])(?P<count>{_NUMBER})\s+(?:full[\s-]time|part[\s-]time|permanent|regular|"
                         rf"temporary|seasonal)\b", re.I)
_RANGE = re.compile(rf"(?<![\w$.,])(?:between\s+)?(?P<low>{_NUMBER})\s*(?:-|–|—|to|and)\s*(?P<high>{_NUMBER})\s+"
                    rf"{_KIND}{_PEOPLE}\b", re.I)
_VAGUE = re.compile(r"\b(?:thousands|hundreds|dozens|tens\s+of\s+thousands)\s+of\b", re.I)
_CONTRACTORS = re.compile(r"\b(?:employees|staff|people|personnel|workers)\s*(?:,\s*)?(?:and|or|including|plus|&)\s+"
                          r"(?:independent\s+)?(?:contractors|consultants|freelancers|contingent)", re.I)


class HeadcountError(ValueError):
    pass


def _year(number):
    """A bare 1900-2100 without a thousands comma reads as a year ("In fiscal 2025 employees ..."), not a headcount."""
    return "," not in number and 1900 <= int(number) <= 2100


def band(count):
    for lower, upper, label in BANDS:
        if count >= lower and (upper is None or count <= upper):
            return label
    raise HeadcountError(f"a headcount of {count} has no publishable LinkedIn band (the smallest is 2-10)")


def parse(quote):
    """{employee_count, qualifier, employee_range} read from the quoted sentence, or HeadcountError."""
    if not isinstance(quote, str) or not quote.strip():
        raise HeadcountError("quote the sentence that states the company's headcount")
    # Read under the evidence quote normalization: a soft hyphen or zero-width mark inside "1,405" would otherwise
    # split the number, and a non-breaking space or typographic dash would hide a range.
    quote = quote_form(quote)
    if _VAGUE.search(quote):
        raise HeadcountError("the quote gives no exact headcount ('thousands of' and similar do not set a band)")
    if _CONTRACTORS.search(quote):
        raise HeadcountError("the quoted count includes contractors or consultants, not only the company's employees")
    candidates, ranges = {}, []
    for match in _RANGE.finditer(quote):
        low, high = (int(match[key].replace(",", "")) for key in ("low", "high"))
        if not _year(match["low"]) and not _year(match["high"]):
            ranges.append((match.start("low"), match.end("high")))
            candidates[match.start("low")] = (low, "range", high)
    for pattern in (_COUNT, _OF_COUNT, _KIND_COUNT):
        for match in pattern.finditer(quote):
            at = match.start("count")
            if _year(match["count"]) or any(low <= at < high for low, high in ranges):
                continue
            count = int(match["count"].replace(",", ""))
            qualifier = " ".join((match.groupdict().get("qualifier") or "").lower().split()) or (
                "more than" if match.groupdict().get("plus") else "")
            previous = candidates.get(at)
            if previous is None or not previous[1] and qualifier:
                candidates[at] = (count, qualifier, None)
    if not candidates:
        raise HeadcountError("the quote states no headcount of the company's employees (a number followed by "
                             "employees, staff or people, or 'a workforce of' a number)")
    if len(candidates) != 1:
        raise HeadcountError("the quote states more than one headcount; quote the one sentence for the whole company")
    (count, qualifier, high), = candidates.values()
    if qualifier == "range":
        if band(count) != band(high):
            raise HeadcountError("the quoted headcount is a range that spans more than one LinkedIn band")
        return {"employee_count": count, "qualifier": "range", "employee_range": band(count)}
    # The band follows the stated figure: "more than 5,000" is above 5,000, "nearly 1,000" is below 1,000.
    effective = count + 1 if re.fullmatch(_ABOVE, qualifier or "-", re.I) else (
        count - 1 if re.fullmatch(_BELOW, qualifier or "-", re.I) else count)
    return {"employee_count": count, "qualifier": qualifier or "exact", "employee_range": band(effective)}


EVIDENCE_FIELDS = {"url", "date", "date_basis", "text", "source", "employee_count", "count_qualifier", "employee_range"}


def evidence_errors(company, path, *, run_file=None):
    """Re-check a saved company.employee_count_evidence: its band is re-read from the quote, and with the run the
    quote must be an exact substring of that captured page in its saved receipt."""
    evidence = company.get("employee_count_evidence") if isinstance(company, dict) else None
    if evidence is None:
        return []
    where = path + ".employee_count_evidence"
    if not isinstance(evidence, dict) or set(evidence) != EVIDENCE_FIELDS:
        return [f"{where} must hold exactly {', '.join(sorted(EVIDENCE_FIELDS))}; code writes it from "
                "company.employee_count_evidence {ref, text}"]
    errors = []
    if company.get("employee_range_evidence") is not None:
        errors.append(f"{where} cannot stand beside a LinkedIn record's employee_range_evidence")
    source = evidence["source"]
    if (not isinstance(source, dict) or source.get("provider") != "deepline" or source.get("operation") != "execute"
            or source.get("tool") != "firecrawl_scrape" or not isinstance(source.get("route_id"), str)):
        errors.append(f"{where}.source must be a saved firecrawl_scrape page capture")
        return errors
    try:
        parsed = parse(evidence["text"])
    except HeadcountError as exc:
        return errors + [f"{where}: {exc}"]
    saved = {"employee_count": evidence["employee_count"], "qualifier": evidence["count_qualifier"],
             "employee_range": evidence["employee_range"]}
    if saved != parsed or company.get("employee_range") != parsed["employee_range"]:
        errors.append(f"{where}: the quote gives {parsed['employee_count']} ({parsed['qualifier']}), band "
                      f"{parsed['employee_range']!r}; the saved count and company.employee_range must match it")
    if run_file is not None:
        import deepline
        from source_receipts import read_receipt
        try:
            receipt = read_receipt(run_file, source["route_id"])["result"]
            if (receipt.get("receipt_status") != "complete" or receipt.get("tool") != "firecrawl_scrape"
                    or receipt.get("status") != "ok"):
                raise ValueError("requires a completed successful page capture")
            body, _ = deepline.normalize_response(receipt["attempt"]["request"], receipt["provider_response"])
            pages = [row.get("evidence_text") for row in body.get("results", []) if isinstance(row, dict)
                     and row.get("content_kind") == "captured_page" and row.get("evidence_url") == evidence["url"]]
            if not any(isinstance(page, str) and evidence["text"] in page for page in pages):
                raise ValueError("the quote is not an exact passage of the saved capture of " + str(evidence["url"]))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            errors.append(f"{where}: {exc}")
    return errors
