"""Model a priced round on the live cap table, and the exit waterfall before or after it.

The round price is circular: the pre-money shares include the SAFEs and notes converting at a price that depends on
the round price, and the pool top-up needed for the pool to be ``pool_percent`` of the post-money shares. The model
iterates to the fixed point:

    pre-money shares = fully diluted today (options, units, preferred as converted) + the available pool
                       + the pool top-up + SAFEs and notes converted at this price
    price            = pre-money valuation / pre-money shares
    new money shares = investment / price (rounded down)
    pool top-up      = pool_percent x post-money shares - the available pool (never below 0)

SAFEs and notes convert at the lower of their cap price and the round price less their discount (``ownership.convert``).

Every holder dilutes equally, pro rata to what they hold, unless their terms protect them (``models.HolderTerms``,
``apply_terms``). The round price is set as above; then, in this order:

* **pro rata**: the holder buys their fully diluted percentage of the new money shares at the round price, out of
  the round (the new investor gets that many fewer shares and puts in that much less);
* **anti-dilution**, series by series (issue by issue, as charters write it): each preferred series with a
  provision is tested against its own original issue price, and only a round priced below it adjusts that series.
  Full ratchet reprices it to the round price; weighted average to CP1 x (A + B) / (A + C), where A is the fully
  diluted shares before the round (broad-based) or the preferred outstanding (narrow-based), B the shares the new
  money would buy at CP1 and C the shares it buys (the pool top-up and SAFE and note conversions are exempt and
  are not in C). Every holder of the series gets the extra common their shares now convert into. A holder's own
  terms (a side letter) replace the series' provision for that holder's shares of each series they hold;
* **fixed percentage**: top-up shares keep the holder at that percentage of the post-round fully diluted shares,
  while the company has raised no more than ``fixed_until_raised`` (0: always).

Shares from anti-dilution and top-ups are issued on top of the round, so they dilute everyone else, the new
investor included.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from .dilution import Shareholder, waterfall_analysis
from .models import ANTI_DILUTION, ShareClassType
from .ownership import convert, dec, exit_holders, positions
from .records import CompanyRecords, ownership_of


def _preferred_by_series(records: CompanyRecords, as_of: str) -> dict[str, dict[str, Any]]:
    """Each preferred series on ``as_of``: the class, its original issue price (the class's, else the price its
    shares were issued at) and the shares each stakeholder holds."""
    classes = {c.id: c for c in records.share_classes}
    _, holdings = positions(records.grants, records.issuances, records.transactions, date.fromisoformat(as_of))
    series: dict[str, dict[str, Any]] = {}
    for issuance in records.issuances:
        cls = classes.get(issuance.share_class_id)
        if cls is None or cls.type != ShareClassType.PREFERRED:
            continue
        entry = series.setdefault(cls.id, {"class": cls, "price": dec(cls.issue_price or 0), "holders": {}})
        if not entry["price"] and issuance.price_per_share:
            entry["price"] = dec(issuance.price_per_share)
        for stakeholder_id, quantity in holdings.get(issuance.id, {}).items():
            if quantity > 0:
                entry["holders"][stakeholder_id] = entry["holders"].get(stakeholder_id, 0) + quantity
    return {cid: s for cid, s in series.items() if s["holders"] and s["price"] > 0}


def _adjusted_price(provision: str, paid: Decimal, price: Decimal, *, investment: float, new_money: int, existing: int,
                    preferred_outstanding: int) -> Decimal:
    """A series' conversion price after a round at ``price`` below ``paid`` (CP1), under ``provision``."""
    if provision == "full_ratchet":
        return price
    a = dec(existing if provision == "broad_weighted_average" else preferred_outstanding)
    return paid * (a + dec(investment) / paid) / (a + dec(new_money))


def _apply_terms(records: CompanyRecords, rows: list[dict], *, price: Decimal, investment: float, new_money: int,
                 post: int, existing: int, raised_before: float, as_of: str) -> tuple[list[dict], dict[str, int], int]:
    """Pro rata, anti-dilution and fixed percentages on the equal-dilution result. Returns the holder rows with
    ``protection`` notes, the shares each kind added or moved, and the post-round total."""
    added = {"pro_rata": 0, "anti_dilution": 0, "top_up": 0}
    terms = {sid: t for sid, t in records.terms.items() if t.protected}
    series = _preferred_by_series(records, as_of)
    adjustments: list[dict[str, Any]] = []
    if not terms and not any(s["class"].anti_dilution not in ("", "none") for s in series.values()):
        return rows, added, post, adjustments
    by_id = {row["id"]: row for row in rows}
    pre_round = sum(row["shares_after"] for row in rows)  # holders, pool and conversions before the new money
    # Pro rata: their percentage before the new money, of the new money shares, bought at the round price.
    for sid, t in terms.items():
        row = by_id.get(sid)
        if row is None or not t.pro_rata:
            continue
        buys = int(dec(row["shares_after"]) / dec(pre_round) * new_money) if pre_round else 0
        if buys:
            row["shares_after"] += buys
            row["pro_rata_shares"] = buys
            row["invests"] = float(round(buys * price, 2))
            row["protection"].append(f"Pro rata: buys {buys:,} shares of the round for ${row['invests']:,.2f}")
            added["pro_rata"] += buys
    # Anti-dilution, series by series: each series against its own original issue price, under its own provision,
    # or under a holder's own terms (a side letter) for that holder's shares of it.
    preferred_outstanding = sum(sum(s["holders"].values()) for s in series.values())
    for sid, t in terms.items():
        if t.anti_dilution != "none" and sid in by_id and not any(sid in s["holders"] for s in series.values()):
            by_id[sid]["protection"].append(f"{ANTI_DILUTION[t.anti_dilution]} anti-dilution: holds no preferred, so nothing to adjust")
    for s in series.values():
        cls, paid = s["class"], s["price"]
        ratio = dec(cls.conversion_ratio or 1)
        provisions = {sid: (t.anti_dilution, "their terms") for sid, t in terms.items()
                      if t.anti_dilution != "none" and sid in s["holders"]}
        if cls.anti_dilution not in ("", "none"):
            for sid in s["holders"]:
                provisions.setdefault(sid, (cls.anti_dilution, "the series' terms"))
        if not provisions:
            continue
        down = price < paid
        prices = {}
        for provision in {p for p, _ in provisions.values()}:
            prices[provision] = _adjusted_price(provision, paid, price, investment=investment, new_money=new_money,
                                                existing=existing, preferred_outstanding=preferred_outstanding) if down else paid
        series_extra = 0
        for sid, (provision, source) in provisions.items():
            row = by_id.get(sid)
            if row is None:
                continue
            label = f"{cls.name}, {ANTI_DILUTION[provision].lower()} ({source})"
            if not down:
                row["protection"].append(f"{label}: not a down round for this series (round ${price:.4f} a share, "
                                         f"issued at ${paid:.4f})")
                continue
            held = s["holders"][sid]
            extra = int(dec(held) * ratio * paid / prices[provision]) - int(dec(held) * ratio)
            if extra > 0:
                row["shares_after"] += extra
                row["anti_dilution_shares"] = row.get("anti_dilution_shares", 0) + extra
                row["protected"] = True
                post += extra
                added["anti_dilution"] += extra
                series_extra += extra
                row["protection"].append(f"{label}: conversion price ${paid:.4f} to ${prices[provision]:.4f}, "
                                         f"{extra:,} more shares")
        if down:
            series_provision = cls.anti_dilution if cls.anti_dilution not in ("", "none") else None
            adjustments.append({"share_class_id": cls.id, "share_class": cls.name, "provision": series_provision or "none",
                                "original_issue_price": float(paid), "round_price": float(round(price, 6)),
                                "conversion_price_after": float(round(prices[series_provision], 6)) if series_provision else float(paid),
                                "shares_outstanding": sum(s["holders"].values()), "extra_shares": series_extra,
                                "holder_terms": sorted(by_id[sid]["name"] for sid, (_, src) in provisions.items()
                                                       if src == "their terms" and sid in by_id)})
    # Fixed percentages, solved together: each protected holder at their percentage of the final total.
    fixed = {sid: t for sid, t in terms.items() if t.fixed_percentage > 0 and sid in by_id}
    for sid, t in fixed.items():
        if t.fixed_until_raised and raised_before + investment > t.fixed_until_raised:
            by_id[sid]["protection"].append(f"Fixed {t.fixed_percentage:g}%: ended, the company will have raised more than "
                                            f"${t.fixed_until_raised:,.0f}")
    active = {sid: t for sid, t in fixed.items() if not (t.fixed_until_raised and raised_before + investment > t.fixed_until_raised)}
    for _ in range(len(active) + 1):
        below = {sid: t for sid, t in active.items()
                 if by_id[sid]["shares_after"] < dec(t.fixed_percentage) / 100 * post}
        if not below:
            break
        share = sum(dec(t.fixed_percentage) / 100 for t in below.values())
        if share >= 1:
            raise ValueError("the fixed percentages add up to 100% or more")
        others = post - sum(by_id[sid]["shares_after"] for sid in below)
        total = int(dec(others) / (1 - share)) + 1
        for sid, t in below.items():
            top_up = int(dec(t.fixed_percentage) / 100 * total) + 1 - by_id[sid]["shares_after"]
            if top_up > 0:
                by_id[sid]["shares_after"] += top_up
                by_id[sid]["top_up_shares"] = by_id[sid].get("top_up_shares", 0) + top_up
                post += top_up
                added["top_up"] += top_up
    for sid, t in active.items():
        if by_id[sid].get("top_up_shares"):
            by_id[sid]["protection"].append(f"Fixed {t.fixed_percentage:g}%: {by_id[sid]['top_up_shares']:,} top-up shares")
        elif t.fixed_percentage:
            by_id[sid]["protection"].append(f"Fixed {t.fixed_percentage:g}%: already at or above it")
    return rows, added, post, adjustments


def model_round(records: CompanyRecords, investment: float, pre_money: float, pool_percent: float = 0.0,
                as_of: str = "", investor: str = "New investor", apply_terms: bool = True) -> dict[str, Any]:
    if investment <= 0 or pre_money <= 0:
        raise ValueError("investment and pre-money valuation must be more than zero")
    if not 0 <= pool_percent < 100:
        raise ValueError("the pool is a percentage of the post-money shares, from 0 to under 100")
    as_of = as_of or date.today().isoformat()
    today = ownership_of(records, "", as_of, True, None, False)
    convertibles_today = sum(row["as_converted"] for row in today["stakeholders"])
    existing = today["total_fully_diluted"] - convertibles_today            # without SAFEs and notes
    available = sum(max(p["available"], 0) for p in today["pools"])
    pool = dec(pool_percent) / 100
    top_up = 0
    if existing + available <= 0:
        # A new company with no stock yet has no price per share: say what is missing instead of failing.
        raise ValueError("there are no shares on the cap table yet; issue the founders' stock first, then model a round")
    price = dec(pre_money) / (existing + available)
    for _ in range(200):
        converted = convert(records.safes, records.notes, existing + available + top_up, date.fromisoformat(as_of), float(price))
        conversion_shares = sum(e["shares"] for e in converted)
        pre_shares = existing + available + top_up + conversion_shares
        new_price = dec(pre_money) / pre_shares
        new_money = int(dec(investment) / new_price)
        post_shares = pre_shares + new_money
        new_top_up = max(0, int(pool * post_shares) - available)
        if new_top_up == top_up and abs(new_price - price) < Decimal("1e-12"):
            price = new_price
            break
        price, top_up = new_price, new_top_up
    else:
        raise ValueError("the round did not settle; check the pool percentage and the SAFE caps")
    converted = convert(records.safes, records.notes, existing + available + top_up, date.fromisoformat(as_of), float(price))
    names = {s.id: s.name for s in records.stakeholders}
    conversion_by_holder: dict[str, int] = {}
    for entry in converted:
        conversion_by_holder[entry["investor_id"]] = conversion_by_holder.get(entry["investor_id"], 0) + entry["shares"]
    pre_shares = existing + available + top_up + sum(conversion_by_holder.values())
    new_money = int(dec(investment) / price)
    post = pre_shares + new_money

    rows = []
    for row in today["stakeholders"]:
        before = row["shares"]
        after = before - row["as_converted"] + conversion_by_holder.get(row["id"], 0)
        terms = records.terms.get(row["id"])
        rows.append({"id": row["id"], "name": row["name"], "type": row["type"], "shares_today": before,
                     "percentage_today": row["percentage"], "shares_after": after,
                     "converted": conversion_by_holder.get(row["id"], 0), "protection": [],
                     "protected": bool(terms and terms.protected and apply_terms)})
    rows.append({"id": "pool", "name": "Option pool (available)", "type": "pool", "shares_today": available,
                 "percentage_today": round(available / (today["total_fully_diluted"] + available) * 100, 2) if available else 0.0,
                 "shares_after": available + top_up, "converted": 0, "protection": [], "protected": False})
    added = {"pro_rata": 0, "anti_dilution": 0, "top_up": 0}
    adjustments: list[dict[str, Any]] = []
    if apply_terms:
        raised_before = sum(row["raised"] for row in today["classes"])
        rows, added, post, adjustments = _apply_terms(records, rows, price=price, investment=investment, new_money=new_money, post=post,
                                         existing=existing, raised_before=raised_before, as_of=as_of)
    investor_shares = new_money - added["pro_rata"]
    rows.append({"id": "investor", "name": investor, "type": "investor", "shares_today": 0, "percentage_today": 0.0,
                 "shares_after": investor_shares, "converted": 0, "protection": [], "protected": False,
                 "invests": float(round(investment - sum(r.get("invests", 0) for r in rows), 2))})
    for row in rows:
        row["percentage_after"] = round(row["shares_after"] / post * 100, 2)
    rows.sort(key=lambda r: -r["shares_after"])
    return {
        "as_of_date": as_of, "investment": investment, "pre_money": pre_money, "post_money": pre_money + investment,
        "pool_percent": pool_percent, "price_per_share": float(round(price, 6)), "new_money_shares": new_money,
        "pool_top_up": top_up, "pool_after": available + top_up, "pre_money_shares": pre_shares, "post_money_shares": post,
        "fully_diluted_today": today["total_fully_diluted"],
        "terms_applied": apply_terms, "new_investor_shares": investor_shares,
        "pro_rata_shares": added["pro_rata"], "anti_dilution_shares": added["anti_dilution"], "top_up_shares": added["top_up"],
        "series_adjustments": adjustments,
        "conversions": [{"kind": e["kind"], "id": e["id"], "investor": names.get(e["investor_id"], e["investor_id"]),
                         "amount": e["amount"], "conversion_price": e.get("conversion_price"), "shares": e["shares"]} for e in converted],
        "holders": rows,
    }


def waterfall(records: CompanyRecords, exit_value: float, as_of: str = "", round_model: dict | None = None) -> dict:
    """Proceeds of an exit today, or after a modelled round: the new investor holds preferred with a 1x preference of
    the investment, and SAFEs and notes hold the shares they convert into in that round, with a 1x preference of
    their amount."""
    if exit_value < 0:
        raise ValueError("the exit value cannot be negative")
    if round_model is None:
        holders = exit_holders(records.stakeholders, records.share_classes, records.grants, records.vesting_schedules,
                               records.safes, records.notes, as_of, issuances=records.issuances, transactions=records.transactions)
    else:
        holders = exit_holders(records.stakeholders, records.share_classes, records.grants, records.vesting_schedules,
                               [], [], as_of, issuances=records.issuances, transactions=records.transactions)
        for entry in round_model["conversions"]:
            if entry["shares"]:
                holders.append(Shareholder(f"{entry['investor']} ({entry['kind'].upper()})", entry["shares"], "preferred",
                                           preference=entry["amount"]))
        investor = next((h for h in round_model["holders"] if h["id"] == "investor"), None)
        holders.append(Shareholder("New investor", round_model.get("new_investor_shares", round_model["new_money_shares"]),
                                   "preferred", preference=investor["invests"] if investor and "invests" in investor
                                   else round_model["investment"]))
        # What holders' terms added in the round: pro-rata purchases are preferred bought at the round price; the
        # extra shares from anti-dilution and top-ups carry no preference of their own.
        for row in round_model["holders"]:
            if row.get("pro_rata_shares"):
                holders.append(Shareholder(f"{row['name']} (pro rata)", row["pro_rata_shares"], "preferred", preference=row["invests"]))
            extra = row.get("anti_dilution_shares", 0) + row.get("top_up_shares", 0)
            if extra:
                holders.append(Shareholder(f"{row['name']} (protection)", extra, "common"))
    result = waterfall_analysis(exit_value, holders)
    for row in result["distribution"]:
        row["per_share"] = round(row["proceeds"] / row["shares"], 4) if row["shares"] else 0.0
    return result
