"""The assistant in the web app: ask about the cap table in plain words, and have grants put in a draft.

How it stays honest:

* **The numbers come from the app's own code.** The model has no data of its own; it calls tools that run the same
  calculations as the pages (the cap table on a date, a holder's grants, the dashboard's tasks, the health and
  compliance checks, a round and an exit). Each tool it used is listed under the answer, with a link to the page.
* **Every number in the answer is checked.** Numbers the model writes are compared with the numbers in what the tools
  returned; any that are not there are listed under the answer as not found in the data.
* **AI proposes; nothing changes until a person applies it** (the rule of Yoraito's AI layer). Asked for grants, the
  model gets them checked (errors, warnings, the effect on the pool and each holder) and nothing is saved. The person
  clicks Apply to put them in a draft through the app's normal draft endpoints, then checks and issues the draft as any
  other.
* **Names stay on this computer.** With a model that runs here (Ollama) the conversation is sent as it is. With any
  other model, stakeholder names are replaced by labels ("Stakeholder 3") in everything sent, and put back locally.
"""

from __future__ import annotations

import difflib
import json
import re
from datetime import date
from typing import Any, Callable

from . import drafts, service
from .ai import hide, restore
from .llm import describe_model, get_chat_call
from .storage import CapTableStore

MAX_ROUNDS = 5
NO_MODEL = ("No AI model is configured. Open AI settings to choose Ollama on this computer or add a provider key; "
            "every page works without one.")

SYSTEM = """You are the assistant inside yoraito-captable, the cap table of {company}. Today is {today}.
Answer questions about this company's equity using the tools: they return numbers calculated by the app. Use only
those numbers; never estimate, add up or invent one. If the tools do not give an answer, say so.
Call a tool for every question, even a follow-up. Keep answers short: one to four sentences or a short list, with
shares as whole numbers with commas and money in dollars.
To grant equity, call propose_grants: it checks the grants and shows them to the person, who applies them to a draft
and issues it. You cannot change the cap table: say the grants are proposed (never granted or issued), that they are
ready to apply, and mention any errors or warnings it found.
Percent fields are already percentages: 0.28 means 0.28%, not 28%.
Not legal or tax advice."""


class Context:
    """One question's view of the company: the store, the date, and the records loaded once."""

    def __init__(self, store: CapTableStore, company_id: str, as_of: str):
        self.store, self.company_id, self.as_of = store, company_id, as_of or date.today().isoformat()
        self._records = None
        self.proposal: dict | None = None

    @property
    def records(self):
        if self._records is None:
            from .records import load_company
            self._records = load_company(self.store, self.company_id)
        return self._records

    def holder(self, name: str):
        """The stakeholder a name means: exact, then the only one it starts with or is part of, then the only one
        sharing a word with it, then a near spelling. Anything less certain is refused with the names, so the model
        asks again instead of reading the wrong person ("Mira Castillo" is neither Mira Patel nor Rhea Castillo)."""
        people = self.records.stakeholders
        key = " ".join(str(name).lower().split())
        words = set(key.split())
        for test in (lambda p: p.name.lower() == key, lambda p: p.name.lower().startswith(key), lambda p: key in p.name.lower(),
                     lambda p: bool(words & set(p.name.lower().split())) and len(words) == 1):
            found = [p for p in people if test(p)]
            if len(found) == 1:
                return found[0]
        close = difflib.get_close_matches(key, [p.name.lower() for p in people], n=2, cutoff=0.9)
        if len(close) == 1:
            return next(p for p in people if p.name.lower() == close[0])
        raise service.CapTableError(f"no stakeholder called {name!r}; use one of these names exactly: {', '.join(p.name for p in people)}")


def _day(value: str, ctx: Context) -> date:
    from .vesting import parse_date
    return parse_date(value) if value else parse_date(ctx.as_of)


def _date_arg(args: dict, ctx: Context) -> str:
    value = str(args.get("as_of") or "").strip()
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        return ctx.as_of                                  # no date, or one the model made up badly: the page's date


# ---- Tools: each returns compact data from the app's own calculations ----------------------------------------------

def t_cap_table(ctx: Context, args: dict) -> dict:
    from .records import ownership_of
    on = _date_arg(args, ctx)
    result = ownership_of(ctx.records, ctx.company_id, on, True, None, False)
    return {"as_of": on, "issued_shares": result["total_issued"], "fully_diluted_shares": result["total_fully_diluted"],
            "holders": [{"name": r["name"], "type": r["type"], "issued_shares": r["issued"], "fully_diluted_shares": r["shares"],
                         "fully_diluted_percent": r["percentage"], "vested_shares": r["vested"], "holds": r["holdings"]}
                        for r in result["stakeholders"]]}


def t_holder(ctx: Context, args: dict) -> dict:
    from .statements import statement_data
    person = ctx.holder(args.get("name", ""))
    on = _date_arg(args, ctx)
    data = statement_data(ctx.records, service.get_company(ctx.store, ctx.company_id), person.id, _day(on, ctx))
    row = data["row"]
    return {"name": person.name, "type": person.type.value, "as_of": on, "fully_diluted_shares": row["shares"],
            "fully_diluted_percent": row["percentage"], "issued_shares": row["issued"], "vested_shares": row["vested"],
            "fmv_per_share_409a": data.get("fmv_per_share"),
            "grants": [{"type": g["type"].upper(), "class": g["share_class"], "quantity": g["quantity"], "granted": g["grant_date"],
                        "exercise_price": g["exercise_price"], "vested": g["vested"], "unvested": g["unvested"],
                        "exercised": g["exercised"], "cancelled": g["cancelled"], "cost_to_exercise_vested": g["cost_to_exercise"],
                        "board_approval": g["board_approval_date"] or "missing", "accepted": g["accepted_date"] or "not yet"}
                       for g in data["grants"]],
            "stock": [{k: s.get(k) for k in ("share_class", "certificate", "quantity", "held", "issue_date", "price_per_share") if k in s}
                      for s in data["stock"]],
            "next_vesting": data["upcoming"][:6], "_stakeholder_id": person.id}


def t_tasks(ctx: Context, args: dict) -> dict:
    from .views import dashboard
    board = dashboard(ctx.records, ctx.company_id, _day(ctx.as_of, ctx))
    tasks = [{k: t.get(k) for k in ("title", "count", "detail", "level") if t.get(k) not in (None, "")} for t in board.get("tasks", [])]
    return {"as_of": ctx.as_of, "tasks": tasks, "snapshot": board.get("snapshot", {})}


def t_health(ctx: Context, args: dict) -> dict:
    from .views import findings
    found = findings(ctx.records, _day(ctx.as_of, ctx))
    return {group: [f["message"] for f in items] for group, items in found.items()}


def t_compliance(ctx: Context, args: dict) -> dict:
    from .compliance import tracker
    data = tracker(ctx.records, _day(ctx.as_of, ctx))
    over = [{"name": r["name"], "year": r["year"], "excess_value": r["excess_value"]} for r in data.get("iso_limit", []) if r.get("over")]
    return {"409a": data.get("valuation"), "iso_100k_limit_exceeded": over or "no one over the limit",
            "rule_701": data.get("rule_701"), "form_3921": data.get("form_3921")}


def t_model_round(ctx: Context, args: dict) -> dict:
    from .rounds import model_round, waterfall
    investment, pre_money = float(args.get("investment") or 0), float(args.get("pre_money") or 0)
    result = model_round(ctx.records, investment, pre_money, float(args.get("pool_percent") or 0), ctx.as_of)
    out = {k: result[k] for k in ("investment", "pre_money", "post_money", "pool_percent", "price_per_share", "new_money_shares",
                                  "pool_top_up", "post_money_shares")}
    out["conversions"] = [{"investor": c["investor"], "kind": c["kind"], "shares": c["shares"]} for c in result["conversions"]]
    out["holders"] = [{"name": h["name"], "type": h.get("type", ""), "shares_today": h["shares_today"], "shares_after": h["shares_after"],
                       "percent_today": h["percentage_today"], "percent_after": h["percentage_after"]} for h in result["holders"]]
    exit_value = float(args.get("exit_value") or 0)
    if exit_value:
        flow = waterfall(ctx.records, exit_value, ctx.as_of, result)
        out["exit"] = {"exit_value": exit_value, "price_per_common_share": flow["price_per_common_share"],
                       "payouts": [{"name": d["name"], "proceeds": d["proceeds"]} for d in flow["distribution"]]}
    return out


def t_exit(ctx: Context, args: dict) -> dict:
    from .rounds import waterfall
    flow = waterfall(ctx.records, float(args.get("exit_value") or 0), ctx.as_of, None)
    return {"exit_value": flow["total_proceeds"], "price_per_common_share": flow["price_per_common_share"],
            "payouts": [{"name": d["name"], "type": d["type"], "proceeds": d["proceeds"], "converted": d["converted"]}
                        for d in flow["distribution"]]}


def t_recent_changes(ctx: Context, args: dict) -> dict:
    rows = ctx.store.get_changes(ctx.company_id, int(args.get("limit") or 10))
    return {"changes": [{"when": str(r["changed_at"])[:16], "from": r["source"], "action": r["action"], "what": r["entity"]}
                        for r in rows]}


def _latest_fmv(ctx: Context, on: str) -> float | None:
    dated = sorted((v for v in ctx.records.valuations if v.date <= on), key=lambda v: v.date)
    return dated[-1].fmv_per_share if dated else None


def t_propose_grants(ctx: Context, args: dict) -> dict:
    grants = args.get("grants") or []
    if isinstance(grants, dict):
        grants = [grants]
    if not grants:
        raise service.CapTableError("give at least one grant: name, quantity and grant_type")
    classes = ctx.store.get_share_classes(ctx.company_id)
    plans = ctx.records.plans
    rows = []
    for g in grants:
        person = ctx.holder(g.get("name") or g.get("stakeholder") or "")
        kind = str(g.get("grant_type") or "iso").lower()
        grant_date = str(g.get("grant_date") or ctx.as_of)
        wanted = "rsu" if kind == "rsu" else "option"
        matches = [c for c in classes if c["type"] == wanted]
        row = {"stakeholder": person.name, "grant_type": kind, "quantity": g.get("quantity"), "grant_date": grant_date,
               "vesting": str(g.get("vesting") or "4y1c")}
        if len(matches) == 1:
            row["share_class"] = matches[0]["name"]
        price = g.get("exercise_price")
        if kind in ("iso", "nso") and price in (None, "", 0):
            price = _latest_fmv(ctx, grant_date)          # the 409A on the grant date, as the draft page does
        if price not in (None, ""):
            row["exercise_price"] = price
        rows.append(row)
    plan_id = plans[0].id if len(plans) == 1 else ""
    check = drafts.check_rows(ctx.store, ctx.company_id, rows, plan_id)      # issued in a transaction, then rolled back
    errors = [e for r in check["rows"] for e in r["errors"]]
    warnings = [w for r in check["rows"] for w in r["warnings"]]
    impact = check["impact"]
    ctx.proposal = {"name": str(args.get("draft_name") or "Grants proposed by Yoraito AI"), "plan_id": plan_id, "rows": rows,
                    "ok": check["ok"], "errors": errors, "warnings": warnings,
                    "fully_diluted_before": impact["fully_diluted_before"], "fully_diluted_after": impact["fully_diluted_after"],
                    "pools": impact["pools"]}
    words = {"4y1c": "4 years, monthly after a 1-year cliff", "4y": "4 years, monthly", "immediate": "vested on the grant date"}
    shown = [{**r, "vesting": words.get(r["vesting"], r["vesting"])} for r in rows]
    return {"proposed": shown, "saved": False, "errors": errors, "warnings": warnings,
            "fully_diluted_before": impact["fully_diluted_before"], "fully_diluted_after": impact["fully_diluted_after"],
            "pool_available": [{"plan": p["name"], "before": p["available_before"], "after": p["available_after"]} for p in impact["pools"]],
            "next": "The person clicks Apply to put these grants in a draft, then issues the draft."}


Tool = tuple[dict, Callable[[Context, dict], dict]]
DATE = {"as_of": {"type": "string", "description": "YYYY-MM-DD; leave out for the date the page is showing"}}
TOOLS: dict[str, Tool] = {
    "cap_table": ({"name": "cap_table", "description": "Who holds what: every holder's issued and fully diluted shares, % and vested shares, and the totals, on a date.",
                   "parameters": {"type": "object", "properties": DATE}}, t_cap_table),
    "holder": ({"name": "holder", "description": "One stakeholder: their grants (vested, unvested, exercised, price, cost to exercise, approval), stock, % and next vesting dates.",
                "parameters": {"type": "object", "properties": {"name": {"type": "string", "description": "the stakeholder's name"}, **DATE},
                               "required": ["name"]}}, t_holder),
    "tasks": ({"name": "tasks", "description": "What needs doing now (409A, approvals, acceptances, fixes, drafts) and the snapshot: latest 409A, fully diluted shares, plan use, amount raised.",
               "parameters": {"type": "object", "properties": {}}}, t_tasks),
    "health": ({"name": "health", "description": "The health checks done by code: required fixes, recommended fixes and notes.",
                "parameters": {"type": "object", "properties": {}}}, t_health),
    "compliance": ({"name": "compliance", "description": "409A status and age, ISOs over the $100,000 yearly limit, Rule 701 totals and Form 3921 data.",
                    "parameters": {"type": "object", "properties": {}}}, t_compliance),
    "model_round": ({"name": "model_round", "description": "Model a priced round: price per share, new shares, pool top-up, SAFE and note conversions, each holder's % before and after; with exit_value, who gets what in an exit after the round. Saves nothing.",
                     "parameters": {"type": "object", "properties": {
                         "investment": {"type": "number", "description": "new money in dollars, e.g. 5000000"},
                         "pre_money": {"type": "number", "description": "pre-money valuation in dollars, e.g. 25000000"},
                         "pool_percent": {"type": "number", "description": "option pool after the round, % of post-money, e.g. 12"},
                         "exit_value": {"type": "number", "description": "optional exit value in dollars"}},
                         "required": ["investment", "pre_money"]}}, t_model_round),
    "exit": ({"name": "exit", "description": "Who gets what if the company is sold today for exit_value dollars (preferences, conversions, options net of exercise price).",
              "parameters": {"type": "object", "properties": {"exit_value": {"type": "number"}}, "required": ["exit_value"]}}, t_exit),
    "recent_changes": ({"name": "recent_changes", "description": "The latest changes to the cap table and where each came from (web app, command line, AI client).",
                        "parameters": {"type": "object", "properties": {"limit": {"type": "integer"}}}}, t_recent_changes),
    "propose_grants": ({"name": "propose_grants", "description": "Propose new equity grants: they are checked (errors, warnings, effect on the pool and fully diluted shares) and shown to the person to apply. Saves nothing. The class, plan, exercise price (the 409A on the grant date) and 4-year vesting with a 1-year cliff are filled in when not given.",
                        "parameters": {"type": "object", "properties": {
                            "grants": {"type": "array", "items": {"type": "object", "properties": {
                                "name": {"type": "string"}, "quantity": {"type": "integer"},
                                "grant_type": {"type": "string", "enum": ["iso", "nso", "rsu"]},
                                "exercise_price": {"type": "number"}, "grant_date": {"type": "string"}},
                                "required": ["name", "quantity"]}},
                            "draft_name": {"type": "string"}}, "required": ["grants"]}}, t_propose_grants),
}


def _step(name: str, args: dict, result: dict | None, ctx: Context) -> dict:
    """What the assistant looked at, in words, with the page that shows the same thing."""
    money = lambda v: f"${float(v or 0):,.0f}"
    on = date.fromisoformat(_date_arg(args, ctx))
    labels = {
        "cap_table": (f"Read the cap table on {on.day} {on:%b %Y}", "#/captable"),
        "holder": (f"Read {(result or {}).get('name') or args.get('name', '')}'s grants and vesting",
                   f"#/stakeholders/{(result or {}).get('_stakeholder_id', '')}" if result else "#/stakeholders"),
        "tasks": ("Read what needs doing", "#/dashboard"),
        "health": ("Ran the health checks", "#/health"),
        "compliance": ("Read the compliance trackers", "#/compliance"),
        "model_round": (f"Modelled {money(args.get('investment'))} at {money(args.get('pre_money'))} pre-money", "#/scenarios"),
        "exit": (f"Worked out an exit at {money(args.get('exit_value'))}", "#/scenarios/waterfall"),
        "recent_changes": ("Read the activity log", "#/activity"),
        "propose_grants": ("Checked the grants (nothing saved)", "#/issue"),
    }
    label, href = labels.get(name, (name, ""))
    if result is None:
        # A call that failed (a name that matched no one, a bad value) is shown as such, not as something it read.
        what = args.get("name") or args.get("exit_value") or args.get("investment") or ""
        return {"tool": name, "label": f"Could not use {name.replace('_', ' ')}" + (f" for {what}" if what else ""), "href": "", "ok": False}
    return {"tool": name, "label": label, "href": href, "ok": True}


def _readable(value: Any) -> Any:
    """Large numbers written as people read them (10,855,552 and 2,350,850.00), so a model copies them instead of
    putting the commas in itself; small models get that wrong ("10,855,62")."""
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and abs(value) >= 1000:
        return f"{value:,}"
    if isinstance(value, float) and abs(value) >= 1000:
        return f"{value:,.2f}"
    if isinstance(value, dict):
        return {k: _readable(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_readable(v) for v in value]
    return value


# ---- Checking the numbers --------------------------------------------------------------------------------------

NUMBER = re.compile(r"(?<![\w.-])\$?(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?\s*(%|[kKmMbB](?:n|illion)?\b)?")


def _numbers_in(value: Any, out: set[float]) -> None:
    if isinstance(value, bool):
        return
    if isinstance(value, (int, float)):
        out.add(round(float(value), 2))
        return
    if isinstance(value, dict):
        for v in value.values():
            _numbers_in(v, out)
    elif isinstance(value, list):
        for v in value:
            _numbers_in(v, out)
    elif isinstance(value, str):
        for whole, frac, unit in NUMBER.findall(value):
            out.add(round(float(whole.replace(",", "") + ("." + frac if frac else "")), 2))


def unchecked_numbers(answer: str, results: list[Any], extra: set[float] | None = None) -> list[str]:
    """Numbers and full dates in the answer that are not in what the tools returned (years on their own and small
    counts are skipped)."""
    known: set[float] = set(extra or set())
    for r in results:
        _numbers_in(r, known)
    missing = []
    # Full dates are checked too: "November 24, 2027", "24 Nov 2027" or 2027-11-24 must be a date in the data.
    dates = set(re.findall(r"\d{4}-\d{2}-\d{2}", json.dumps(results, default=str)))
    month = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?"
    full = re.compile(rf"\b(?P<m1>{month})\s+(?P<d1>\d{{1,2}})(?:st|nd|rd|th)?,?\s+(?P<y1>\d{{4}})\b"
                      rf"|\b(?P<d2>\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?(?P<m2>{month}),?\s+(?P<y2>\d{{4}})\b|\b(?P<iso>\d{{4}}-\d{{2}}-\d{{2}})\b")
    names = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
    for match in full.finditer(answer):
        g = match.groupdict()
        if g["iso"]:
            iso = g["iso"]
        else:
            name, day, year = (g["m1"], g["d1"], g["y1"]) if g["m1"] else (g["m2"], g["d2"], g["y2"])
            iso = f"{year}-{names.index(name[:3].lower()) + 1:02d}-{int(day):02d}"
        if iso not in dates:
            missing.append(match.group(0).strip())
    text = full.sub(" ", answer)
    text = re.sub(rf"\b{month}\s+\d{{1,2}}(?:st|nd|rd|th)?\b|\b\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?{month}", " ", text)   # 24 Nov, November 24
    text = re.sub(r"\b(?:19|20)\d{2}\b", " ", text)
    for match in NUMBER.finditer(text):
        whole, frac, unit = match.groups()
        value = float(whole.replace(",", "") + ("." + frac if frac else ""))
        if value < 13 and not unit and not frac:
            continue                                     # "3 grants", "12 months": counts and terms, not data
        scale = {"k": 1e3, "m": 1e6, "b": 1e9}.get((unit or " ")[0].lower(), 1)
        # A number matches a value it is a rounding of, at the precision it is written with: "46%" is 46.06,
        # "$5M" is 5,000,000 and "$1.96" is 1.963723.
        half = 0.5 * 10 ** -len(frac or "") * scale + 1e-9
        if not any(abs(value * scale - k) <= half for k in known):
            missing.append(match.group(0).strip())
    return missing


# ---- The conversation ----------------------------------------------------------------------------------------

def _labels(ctx: Context) -> dict[str, str]:
    people = sorted(p.name for p in ctx.records.stakeholders)
    return {f"Stakeholder {i}": name for i, name in enumerate(people, start=1)}


def _deep(value: Any, fn: Callable[[str], str]) -> Any:
    if isinstance(value, str):
        return fn(value)
    if isinstance(value, dict):
        return {k: _deep(v, fn) for k, v in value.items()}
    if isinstance(value, list):
        return [_deep(v, fn) for v in value]
    return value


def ask(store: CapTableStore, company_id: str, messages: list[dict], as_of: str = "", chat=None) -> dict[str, Any]:
    """Answer the last user message. ``messages`` is the conversation so far as [{role: user|assistant, content}]."""
    model = describe_model()
    chat = chat or get_chat_call()
    if chat is None:
        return {"answer": None, "error": NO_MODEL, "steps": [], "model": model}
    company = service.get_company(store, company_id)
    ctx = Context(store, company_id, as_of)
    names = {} if model.get("local", True) else _labels(ctx)
    out = (lambda text: hide(text, names)) if names else (lambda text: text)
    back = (lambda text: restore(text, names)) if names else (lambda text: text)

    history = [{"role": "system", "content": SYSTEM.format(company=company.name, today=ctx.as_of)}]
    for m in messages[-12:]:
        if m.get("role") in ("user", "assistant") and str(m.get("content", "")).strip():
            history.append({"role": m["role"], "content": out(str(m["content"]))})
    if len(history) == 1 or history[-1]["role"] != "user":
        raise service.CapTableError("ask a question")

    specs = [spec for spec, _ in TOOLS.values()]
    steps, results = [], []
    answer = ""
    for round_number in range(MAX_ROUNDS + 1):
        try:
            reply = chat(history, specs if round_number < MAX_ROUNDS else [])
        except Exception as error:   # the model's failure is reported, never turned into an answer
            return {"answer": None, "error": f"The AI model failed: {error}", "steps": steps, "model": model}
        if not reply["tool_calls"]:
            answer = reply["content"]
            if not results and round_number == 0:
                # A model that answers without looking is asked once more, to use the tools.
                history.append({"role": "assistant", "content": answer})
                history.append({"role": "user", "content": "Use the tools to answer from the cap table's own numbers."})
                continue
            break
        history.append({"role": "assistant", "content": reply["content"], "tool_calls": reply["tool_calls"]})
        for call in reply["tool_calls"]:
            spec_fn = TOOLS.get(call["name"])
            args = _deep(call.get("arguments") or {}, back)
            result = None
            if spec_fn is None:
                content = json.dumps({"error": f"there is no tool called {call['name']!r}"})
            else:
                try:
                    result = spec_fn[1](ctx, args)
                    content = json.dumps(_readable({k: v for k, v in result.items() if not k.startswith("_")}), default=str)
                except (service.CapTableError, ValueError, TypeError, KeyError) as error:
                    content = json.dumps({"error": str(error)})
            if result is not None:
                results.append(result)
            steps.append(_step(call["name"], args, result, ctx))
            history.append({"role": "tool", "tool_call_id": call["id"], "name": call["name"], "content": out(content)})
    answer = back(re.sub(r"<think>.*?</think>", "", answer or "", flags=re.S).strip())
    if not answer:
        return {"answer": None, "error": "The AI model did not answer.", "steps": steps, "model": model}
    return {"answer": answer, "steps": steps, "proposal": ctx.proposal, "model": model,
            "unchecked": unchecked_numbers(answer, results), "error": None}
