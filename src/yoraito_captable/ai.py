"""AI features for yoraito-captable.

What reaches a model, and what comes back:

* **Checks are code first.** ``check_compliance`` and ``detect_anomalies`` return the findings of checks.py. A model
  only adds notes on top; when none is configured, or it fails, the findings are still there and the error is said,
  never turned into "no issues found".
* **Nothing identifying leaves the machine.** Stakeholders are sent as "Stakeholder 1 (employee)" with no name or
  email; names are put back into the model's answer locally. With Ollama nothing leaves the machine at all.
* **Nothing is cut.** A cap table too large for one request is refused with that reason, instead of sending the
  first 2,000 characters and checking part of it.
* **Numbers come from code.** A grant-size suggestion is returned as an AI proposal, marked as one, and never written
  to the cap table.
"""

from __future__ import annotations

import json
import re
from datetime import date
from typing import Any

from yoraito_captable.llm import get_llm_call

MAX_PAYLOAD_CHARS = 60_000
NO_MODEL = "No AI model is configured (open AI settings to choose Ollama or add a provider key); the checks done by code are complete without it."


def pseudonymize(records) -> tuple[dict, dict[str, str]]:
    """The cap table as data a model may see (no names or emails), and the labels to put names back."""
    labels: dict[str, str] = {}
    people = []
    for index, stakeholder in enumerate(records.stakeholders, 1):
        label = f"Stakeholder {index}"
        labels[stakeholder.id] = label
        people.append({"ref": label, "type": stakeholder.type.value})
    payload = {
        "stakeholders": people,
        "grants": [{"id": g.id, "holder": labels.get(g.stakeholder_id, "unknown"), "type": g.grant_type.value, "quantity": g.quantity,
                    "grant_date": g.grant_date, "exercise_price": g.exercise_price, "status": g.status.value,
                    "vesting_schedule": bool(g.vesting_schedule_id), "board_approval_date": g.board_approval_date or None,
                    "expiration_date": g.expiration_date or None} for g in records.grants],
        "safes": [{"id": s.id, "holder": labels.get(s.investor_id, "unknown"), "amount": s.amount, "cap": s.cap, "discount": s.discount,
                   "type": s.type.value, "status": s.status.value} for s in records.safes],
        "valuations": [{"date": v.date, "fmv_per_share": v.fmv_per_share, "type": v.type} for v in records.valuations],
    }
    names = {labels[s.id]: s.name for s in records.stakeholders}
    return payload, names


def restore(text: str, names: dict[str, str]) -> str:
    # Longest labels first, so "Stakeholder 1" does not rewrite the start of "Stakeholder 12".
    for label in sorted(names, key=len, reverse=True):
        text = re.sub(rf"\b{re.escape(label)}\b", names[label], text)
    return text


def hide(text: str, names: dict[str, str]) -> str:
    """Put labels in place of names (whole words, longest names first) before text goes to a model."""
    for label, name in sorted(names.items(), key=lambda pair: len(pair[1]), reverse=True):
        if name:
            text = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", label, text)
    return text


def _ask_for_list(instruction: str, payload: dict, findings: list[dict], names: dict[str, str]) -> tuple[list[str] | None, str | None]:
    llm = get_llm_call()
    if llm is None:
        return None, NO_MODEL
    # The findings name people; the model gets labels.
    body = json.dumps({"cap_table": payload, "findings_from_code": [hide(f["message"], names) for f in findings]}, default=str)
    if len(body) > MAX_PAYLOAD_CHARS:
        return None, f"The cap table is {len(body):,} characters as data, more than the {MAX_PAYLOAD_CHARS:,} sent in one request; nothing was sent."
    prompt = (f"{instruction}\n\nThe checks done by code already found the items under findings_from_code; do not repeat them, "
              f"and do not compute or restate numbers.\n\n{body}\n\nReturn a JSON array of short notes. If none, return [].")
    try:
        answer = llm("You review startup cap tables. Return only a valid JSON array of strings.", prompt)
    except Exception as error:  # the model's own failure is reported, not hidden
        return None, f"The AI model failed: {error}"
    match = re.search(r"\[.*\]", answer or "", re.DOTALL)
    try:
        notes = json.loads(match.group()) if match else None
    except json.JSONDecodeError:
        notes = None
    if not isinstance(notes, list):
        return None, "The AI model did not answer with a list of notes."
    return [restore(str(note), names) for note in notes], None


def check_compliance(records, as_of: date | None = None) -> dict[str, Any]:
    """409A and approval findings from code, plus a model's notes when one is configured."""
    from .checks import compliance_findings

    findings = compliance_findings(records, as_of)
    payload, names = pseudonymize(records)
    notes, error = _ask_for_list("Look for compliance risks in this cap table (409A, ASC 718, approvals, vesting) beyond the code's findings.",
                                 payload, findings, names)
    return {"findings": findings, "ai_notes": notes, "ai_error": error}


def detect_anomalies(records, as_of: date | None = None) -> dict[str, Any]:
    """Anomaly findings from code, plus a model's notes when one is configured."""
    from .checks import anomaly_findings

    findings = anomaly_findings(records, as_of)
    payload, names = pseudonymize(records)
    notes, error = _ask_for_list("Look for unusual patterns in this cap table beyond the code's findings.", payload, findings, names)
    return {"findings": findings, "ai_notes": notes, "ai_error": error}


def suggest_grant_size(role: str, level: str, company_stage: str) -> dict[str, Any]:
    """A grant size proposed by a model: an opinion to review, not a calculation, and never recorded by itself."""
    marked = {"kind": "AI proposal", "note": "Proposed by an AI model from general practice, not calculated from this cap table. Review it before granting."}
    llm = get_llm_call()
    if llm is None:
        return {**marked, "proposal": None, "error": NO_MODEL}
    prompt = (f"Suggest an equity grant for a {level} {role} at a {company_stage} startup. "
              'Return JSON: {"percent_fully_diluted": number, "vesting": "4y1c", "rationale": "..."}')
    try:
        answer = llm("You are a compensation expert. Return only valid JSON.", prompt)
        match = re.search(r"\{.*\}", answer or "", re.DOTALL)
        proposal = json.loads(match.group()) if match else None
    except Exception as error:
        return {**marked, "proposal": None, "error": f"The AI model failed: {error}"}
    if not isinstance(proposal, dict):
        return {**marked, "proposal": None, "error": "The AI model did not answer with a proposal."}
    return {**marked, "proposal": proposal}


def explain_scenario(scenario_result: dict) -> str:
    """A model's plain-English reading of a scenario the code computed. Holder names in ownership_before and
    ownership_after are sent as labels and put back into the answer."""
    llm = get_llm_call()
    if llm is None:
        return "AI not available. Scenario results shown above."
    holders = [name for name in scenario_result.get("ownership_before", {}) if name not in ("New Investor", "Option Pool (new)")]
    names = {f"Holder {index}": name for index, name in enumerate(holders, 1)}
    hidden = {key: ({hide(name, names): pct for name, pct in value.items()} if key in ("ownership_before", "ownership_after") and isinstance(value, dict) else value)
              for key, value in scenario_result.items()}
    body = json.dumps(hidden, default=str)
    if len(body) > MAX_PAYLOAD_CHARS:
        return "The scenario is too large to explain in one request; the results above are complete."
    prompt = f"Explain this dilution scenario in plain English for a founder, using only the numbers given:\n{body}\n\nBe concise (3-4 sentences)."
    try:
        return restore(llm("You are a startup finance advisor. Be concise. Do not compute new numbers.", prompt), names)
    except Exception as error:
        return f"Could not generate explanation: {error}"
