"""Read a grant agreement and propose the grant it describes, for a person to check and add to a draft.

Code reads first: rules find the holder, type, shares, exercise price, dates and vesting, each with the sentence it
came from. A configured model is asked only when the person chooses to; then the names of known stakeholders are
replaced by labels before the text is sent, and a value the model proposes is kept only if the text it quotes is in
the document word for word. Nothing is issued: the proposal becomes a row of a draft, and the draft is checked and
issued like any other.

Readable: .docx and .txt with the standard library; .pdf when ``pypdf`` is installed (``pip install
yoraito-captable[documents]``).
"""

from __future__ import annotations

import io
import json
import re
import zipfile
from datetime import datetime
from typing import Any
from xml.etree import ElementTree

from . import service

FIELDS = ("stakeholder", "grant_type", "quantity", "exercise_price", "grant_date", "vesting", "cliff_months", "vesting_months",
          "board_approval_date", "expiration_date")
MONTHS = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august", "september",
                                      "october", "november", "december"], start=1)}
WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "twelve": 12, "eighteen": 18, "twenty-four": 24,
         "thirty-six": 36, "forty-eight": 48}


def document_text(name: str, data: bytes) -> str:
    """The plain text of a .docx, .txt or (with pypdf) .pdf file."""
    lower = (name or "").lower()
    if lower.endswith(".docx"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                root = ElementTree.fromstring(z.read("word/document.xml"))
        except (zipfile.BadZipFile, KeyError):
            raise service.CapTableError("the file is not a readable .docx") from None
        ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        return "\n".join("".join(t.text or "" for t in p.iter(f"{ns}t")) for p in root.iter(f"{ns}p"))
    if lower.endswith(".pdf"):
        try:
            from pypdf import PdfReader
        except ImportError:
            raise service.CapTableError("reading PDFs needs pypdf: pip install yoraito-captable[documents]; or upload the .docx") from None
        try:
            return "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages)
        except Exception:
            raise service.CapTableError("the file is not a readable .pdf") from None
    if lower.endswith((".txt", ".md")):
        return data.decode("utf-8-sig", errors="replace")
    raise service.CapTableError("upload the agreement as .docx, .pdf or .txt")


def _date(text: str) -> str | None:
    text = text.strip().rstrip(".,")
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%d %B %Y", "%B %d %Y"):
        try:
            return datetime.strptime(text.replace(",", ""), fmt).date().isoformat()
        except ValueError:
            continue
    return None


DATE = r"([A-Z][a-z]+ \d{1,2},? \d{4}|\d{1,2} [A-Z][a-z]+ \d{4}|\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4})"


def _sentence(text: str, start: int, end: int) -> str:
    left = max(text.rfind(".", 0, start), text.rfind("\n", 0, start)) + 1
    right_dot, right_nl = text.find(".", end), text.find("\n", end)
    candidates = [i for i in (right_dot, right_nl) if i != -1]
    right = min(candidates) + 1 if candidates else len(text)
    return " ".join(text[left:right].split())[:300]


def rule_fields(text: str) -> dict[str, dict]:
    """Fields the rules find, each as {value, source, by: "document"}."""
    found: dict[str, dict] = {}

    def put(field: str, value: Any, match: re.Match | None) -> None:
        if value not in (None, "") and field not in found:
            found[field] = {"value": value, "source": _sentence(text, match.start(), match.end()) if match else "", "by": "document"}

    for pattern, kind in ((r"incentive stock option", "iso"), (r"non-?statutory|non-?qualified|\bNSO\b", "nso"),
                          (r"restricted stock units?|\bRSUs?\b", "rsu"), (r"restricted stock (?:award|purchase)", "rsa"),
                          (r"stock appreciation right", "sar")):
        m = re.search(pattern, text, re.I)
        if m:
            put("grant_type", kind, m)
            break
    m = re.search(r"(?i:participant|optionee|grantee|holder|employee)(?:'s)?(?i: name)?\s*[:\-]\s*([A-Z][A-Za-z.'\-]+(?: [A-Z][A-Za-z.'\-]+){1,3})", text)
    if m:
        put("stakeholder", m.group(1).strip(), m)
    m = re.search(r"(?:number of (?:option )?shares|shares subject to (?:the|this) (?:option|award)|total (?:number of )?(?:shares|units|options))"
                  r"[^\d\n]{0,40}([\d,]{1,15})", text, re.I) or \
        re.search(r"(?:option to (?:purchase|buy)|award of|grant of)\s+([\d,]{1,15})\s+(?:shares|units|restricted)", text, re.I)
    if m:
        put("quantity", int(m.group(1).replace(",", "")), m)
    m = re.search(r"(?:exercise|purchase|strike) price(?: per share)?[^$\d\n]{0,30}\$?\s*([\d,]*\.?\d+)", text, re.I)
    if m:
        put("exercise_price", float(m.group(1).replace(",", "")), m)
    m = re.search(r"(?:date of grant|grant date)\s*[:\-]?\s*" + DATE, text, re.I)
    if m:
        put("grant_date", _date(m.group(1)), m)
    m = re.search(r"(?:board approval date|approved by the board[^.\n]{0,40}?on)\s*[:\-]?\s*" + DATE, text, re.I)
    if m:
        put("board_approval_date", _date(m.group(1)), m)
    m = re.search(r"(?:expiration date|expires on|term expires)\s*[:\-]?\s*" + DATE, text, re.I)
    if m:
        put("expiration_date", _date(m.group(1)), m)
    # Vesting: a cliff ("1/4 ... after twelve (12) months" / "25% on the first anniversary") and monthly after it.
    cliff = re.search(r"(?:1/4|25%|one[- ]quarter)[^.\n]{0,120}?(?:(\w+(?:-\w+)?)\s*\(?(\d+)?\)?\s*months|first anniversary|one \(1\) year|one year)", text, re.I)
    monthly = re.search(r"1/(\d{2})(?:th)?[^.\n]{0,80}?(?:each|every|monthly|month)", text, re.I) or \
        re.search(r"(?:monthly|equal monthly installments)[^.\n]{0,80}?(\w+(?:-\w+)?)\s*\(?(\d+)?\)?\s*months", text, re.I)
    if cliff or monthly:
        months = None
        if monthly and monthly.group(1):
            word = monthly.group(1).lower()
            months = int(word) if word.isdigit() else WORDS.get(word)
            if len(monthly.groups()) > 1 and monthly.group(2):
                months = int(monthly.group(2))
        cliff_months = 12
        if cliff and cliff.group(1) and cliff.group(1).lower() not in ("first",):
            word = cliff.group(1).lower()
            cliff_months = int(cliff.group(2)) if cliff.group(2) else WORDS.get(word, int(word) if word.isdigit() else 12)
        source = cliff or monthly
        if cliff:
            put("vesting", "4y1c", source)
            put("cliff_months", cliff_months, source)
        else:
            put("vesting", "4y", source)
        put("vesting_months", months or 48, source)
    elif re.search(r"fully vested (?:on|upon|at) (?:the )?(?:date of )?grant|vested in full on the grant date", text, re.I):
        m = re.search(r"fully vested (?:on|upon|at) (?:the )?(?:date of )?grant|vested in full on the grant date", text, re.I)
        put("vesting", "immediate", m)
    return found


def _ask_model(text: str, store, company_id: str) -> tuple[dict[str, dict], str | None, list[str]]:
    """Fields a configured model proposes, each with the text it quotes; names of known stakeholders hidden."""
    from .ai import MAX_PAYLOAD_CHARS, hide, restore
    from .llm import get_llm_call
    call = get_llm_call()
    if call is None:
        return {}, "no model is configured (open AI settings to choose one); the fields found by the rules stand", []
    people = sorted(row["name"] for row in store.get_stakeholders(company_id))
    labels = {f"Stakeholder {i}": name for i, name in enumerate(people, start=1)}   # label -> name
    hidden = hide(text, labels)
    if len(hidden) > MAX_PAYLOAD_CHARS:
        return {}, (f"the document is {len(hidden):,} characters, more than the {MAX_PAYLOAD_CHARS:,} sent in one request; "
                    "nothing was sent"), []
    prompt = ("Read this equity grant agreement and return only JSON: an object with any of the keys "
              f"{', '.join(FIELDS)}. Each value is an object {{\"value\": ..., \"quote\": \"the exact words of the agreement it "
              "comes from\"}. grant_type is iso, nso, rsu, rsa or sar; vesting is 4y1c, 4y or immediate; dates are YYYY-MM-DD; "
              "numbers are numbers. Leave out what the agreement does not say. Do not calculate anything.\n\nAgreement:\n" + hidden)
    try:
        raw = call("You extract fields from legal documents and quote your sources exactly. Return only JSON.", prompt)
        data = json.loads(raw[raw.find("{"): raw.rfind("}") + 1])
    except Exception as error:  # the model's failure is reported; the rules' fields stand
        return {}, f"the model's answer could not be read: {error}", []
    out, dropped = {}, []
    flat = " ".join(text.split())
    for field in FIELDS:
        item = data.get(field) if isinstance(data, dict) else None
        if not isinstance(item, dict) or item.get("value") in (None, ""):
            continue
        quote = restore(str(item.get("quote", "")), labels)
        value = restore(item["value"], labels) if isinstance(item["value"], str) else item["value"]
        if not quote.strip() or " ".join(quote.split()) not in flat:
            dropped.append(f"{field}: the model's quote is not in the document, so its value was not used")
            continue
        out[field] = {"value": value, "source": " ".join(quote.split())[:300], "by": "AI proposal"}
    return out, None, dropped


def propose(store, company_id: str, name: str, data: bytes, use_model: bool = False) -> dict[str, Any]:
    """The grant an agreement describes, field by field with its source, ready to add to a draft."""
    service.get_company(store, company_id)
    text = document_text(name, data)
    if not text.strip():
        raise service.CapTableError("no text could be read from the document (a scanned PDF needs OCR first)")
    fields = rule_fields(text)
    notes: list[str] = []
    model_error = None
    if use_model:
        proposed, model_error, notes = _ask_model(text, store, company_id)
        for field, item in proposed.items():
            fields.setdefault(field, item)  # the rules' reading wins where both found a value
    people = {service._key(r["name"]): r for r in store.get_stakeholders(company_id)}
    holder = fields.get("stakeholder", {}).get("value")
    if holder and service._key(holder) not in people:
        notes.append(f"{holder!r} is not a stakeholder yet; add them before issuing")
    # Agreements name the plan, not the share class: when the company has exactly one class for this kind of grant
    # (options, or RSUs), that is the class, and the proposal says where it came from.
    kind = fields.get("grant_type", {}).get("value")
    if "share_class" not in fields and kind:
        wanted = "rsu" if kind == "rsu" else "option"
        matches = [r for r in store.get_share_classes(company_id) if r["type"] == wanted]
        if len(matches) == 1:
            fields["share_class"] = {"value": matches[0]["name"], "by": "company",
                                     "source": f"the company's only {'RSU' if wanted == 'rsu' else 'options'} class"}
    missing = [f for f in ("stakeholder", "grant_type", "quantity", "grant_date") if f not in fields]
    row = {k: v["value"] for k, v in fields.items()}
    return {"document": name, "fields": fields, "row": row, "missing": missing, "notes": notes, "model_error": model_error,
            "characters": len(text)}
