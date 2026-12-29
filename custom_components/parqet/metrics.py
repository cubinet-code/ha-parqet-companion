"""Extended aggregation helpers for Parqet holdings and activities."""

from __future__ import annotations

import json
import re
from typing import Any

MAX_ATTR_JSON_BYTES = 15000


def parse_exclude_tokens(raw: str | None) -> tuple[str, ...]:
    """Parse comma/semicolon/whitespace separated ISINs or holding IDs."""
    if not raw:
        return ()
    seen: set[str] = set()
    tokens: list[str] = []
    for part in re.split(r"[,;\s]+", raw.strip()):
        token = part.strip().upper()
        if token and token not in seen:
            seen.add(token)
            tokens.append(token)
    return tuple(tokens)


def sanitize_token_slug(token: str) -> str:
    """Convert an ISIN or holding ID into a safe unique_id fragment."""
    return re.sub(r"[^a-z0-9]+", "_", token.strip().lower()).strip("_")


def _json_size(obj: Any) -> int:
    return len(json.dumps(obj, ensure_ascii=False).encode("utf-8"))


def _num(mapping: dict[str, Any] | None, key: str, default: float = 0.0) -> float:
    if not isinstance(mapping, dict):
        return default
    val = mapping.get(key)
    if val is None:
        return default
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _opt_num(mapping: dict[str, Any] | None, key: str) -> float | None:
    if not isinstance(mapping, dict):
        return None
    val = mapping.get(key)
    if val is None:
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _r2(val: float | None) -> float | None:
    return round(val, 2) if val is not None else None


def _holding_display_name(holding: dict[str, Any]) -> str:
    asset = holding.get("asset") or {}
    return (
        holding.get("nickname")
        or asset.get("name")
        or asset.get("isin")
        or holding.get("id")
        or "Unknown"
    )


def _holding_isin(holding: dict[str, Any]) -> str:
    asset = holding.get("asset") or {}
    return str(asset.get("isin") or "").strip().upper()


def _holding_tokens(holding: dict[str, Any]) -> set[str]:
    tokens: set[str] = set()
    hid = str(holding.get("id") or "").strip().upper()
    if hid:
        tokens.add(hid)
    isin = _holding_isin(holding)
    if isin:
        tokens.add(isin)
    return tokens


def _implied_sold_cost(
    gain_gross: float,
    ret_gross: float | None,
    gain_net: float,
    ret_net: float | None,
) -> float:
    """Derive sold cost basis from realized gain and return percentages."""
    if ret_gross is not None and abs(ret_gross) > 1e-6 and abs(gain_gross) > 1e-6:
        cost = gain_gross / (ret_gross / 100.0)
        if cost > 0:
            return cost
    if ret_net is not None and abs(ret_net) > 1e-6 and abs(gain_net) > 1e-6:
        cost = gain_net / (ret_net / 100.0)
        if cost > 0:
            return cost
    return 0.0


def _empty_act_bucket() -> dict[str, Any]:
    return {
        "count": 0,
        "buy_count": 0,
        "sell_count": 0,
        "transfer_in_count": 0,
        "transfer_out_count": 0,
        "other_count": 0,
        "buy_gross": 0.0,
        "buy_net": 0.0,
        "sell_gross": 0.0,
        "sell_net": 0.0,
        "transfer_in_gross": 0.0,
        "transfer_in_net": 0.0,
        "transfer_out_gross": 0.0,
        "transfer_out_net": 0.0,
        "fees_total": 0.0,
        "fees_buy": 0.0,
        "fees_sell": 0.0,
        "fees_other": 0.0,
        "taxes_total": 0.0,
        "taxes_buy": 0.0,
        "taxes_sell": 0.0,
        "taxes_other": 0.0,
    }


def _finalize_act_bucket(bucket: dict[str, Any]) -> dict[str, Any]:
    out = dict(bucket)
    for k in (
        "buy_gross",
        "buy_net",
        "sell_gross",
        "sell_net",
        "transfer_in_gross",
        "transfer_in_net",
        "transfer_out_gross",
        "transfer_out_net",
        "fees_total",
        "fees_buy",
        "fees_sell",
        "fees_other",
        "taxes_total",
        "taxes_buy",
        "taxes_sell",
        "taxes_other",
    ):
        out[k] = round(out[k], 2)
    out["net_cashflow_gross"] = round(bucket["buy_gross"] - bucket["sell_gross"], 2)
    out["net_cashflow_net"] = round(bucket["buy_net"] - bucket["sell_net"], 2)
    return out


def _add_activity_to_bucket(bucket: dict[str, Any], activity: dict[str, Any]) -> None:
    atype = str(activity.get("type") or "").strip().lower()
    amt = _num(activity, "amount")
    amt_net_raw = _opt_num(activity, "amountNet")
    amt_net = amt_net_raw if amt_net_raw is not None else amt
    fee = _num(activity, "fee")
    tax = _num(activity, "tax")

    bucket["count"] += 1
    bucket["fees_total"] += fee
    bucket["taxes_total"] += tax

    if atype == "buy":
        bucket["buy_count"] += 1
        bucket["buy_gross"] += amt
        bucket["buy_net"] += amt_net
        bucket["fees_buy"] += fee
        bucket["taxes_buy"] += tax
    elif atype == "sell":
        bucket["sell_count"] += 1
        bucket["sell_gross"] += amt
        bucket["sell_net"] += amt_net
        bucket["fees_sell"] += fee
        bucket["taxes_sell"] += tax
    elif atype == "transfer_in":
        bucket["transfer_in_count"] += 1
        bucket["transfer_in_gross"] += amt
        bucket["transfer_in_net"] += amt_net
        bucket["fees_other"] += fee
        bucket["taxes_other"] += tax
    elif atype == "transfer_out":
        bucket["transfer_out_count"] += 1
        bucket["transfer_out_gross"] += amt
        bucket["transfer_out_net"] += amt_net
        bucket["fees_other"] += fee
        bucket["taxes_other"] += tax
    else:
        bucket["other_count"] += 1
        bucket["fees_other"] += fee
        bucket["taxes_other"] += tax


def _summarize_activities(
    activities: list[dict[str, Any]],
    exclude_set: set[str],
    excluded_holding_ids: set[str],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, dict[str, Any]]]:
    all_b = _empty_act_bucket()
    ex_b = _empty_act_bucket()
    excl_b = _empty_act_bucket()
    by_holding: dict[str, dict[str, Any]] = {}

    for act in activities:
        hid = str(act.get("holdingId") or "").strip()
        hid_upper = hid.upper()
        isin = str((act.get("asset") or {}).get("isin") or "").strip().upper()
        is_excluded = (
            (hid_upper in excluded_holding_ids)
            or (hid_upper in exclude_set)
            or (bool(isin) and isin in exclude_set)
        )

        _add_activity_to_bucket(all_b, act)
        if is_excluded:
            _add_activity_to_bucket(excl_b, act)
        else:
            _add_activity_to_bucket(ex_b, act)

        if hid:
            if hid not in by_holding:
                by_holding[hid] = _empty_act_bucket()
            _add_activity_to_bucket(by_holding[hid], act)

    return (
        _finalize_act_bucket(all_b),
        _finalize_act_bucket(ex_b),
        _finalize_act_bucket(excl_b),
        {k: _finalize_act_bucket(v) for k, v in by_holding.items()},
    )


def build_extended_data(
    perf_data: dict[str, Any] | None,
    *,
    exclude_tokens: tuple[str, ...],
    include_sold_unrealized: bool,
    activities: list[dict[str, Any]] | None,
    activities_loaded: bool,
    activities_fetched_at: str | None,
) -> dict[str, Any]:
    """Build ex-filter KPIs, per-holding records, and activity cashflows."""
    holdings = (perf_data or {}).get("holdings") or []
    exclude_set = set(exclude_tokens)

    excluded_holding_ids: set[str] = set()
    for h in holdings:
        if _holding_tokens(h) & exclude_set:
            hid = str(h.get("id") or "").strip().upper()
            if hid:
                excluded_holding_ids.add(hid)

    cf_all: dict[str, Any] | None = None
    cf_ex: dict[str, Any] | None = None
    cf_excl: dict[str, Any] | None = None
    cf_by_holding: dict[str, dict[str, Any]] = {}

    if activities_loaded and activities is not None:
        cf_all, cf_ex, cf_excl, cf_by_holding = _summarize_activities(
            activities, exclude_set, excluded_holding_ids
        )

    ex_total_value = 0.0
    ex_purchase_value = 0.0
    ex_valuation_start = 0.0
    ex_realized_gross = 0.0
    ex_realized_net = 0.0
    ex_sold_cost_basis = 0.0
    ex_unrealized_gross = 0.0
    ex_unrealized_net = 0.0
    ex_dividends_gross = 0.0
    ex_dividends_net = 0.0
    ex_dividends_fees = 0.0
    ex_dividends_taxes = 0.0
    ex_fees = 0.0
    ex_taxes = 0.0

    ex_active_items: list[dict[str, Any]] = []
    all_records: list[dict[str, Any]] = []
    excluded_by_token: dict[str, dict[str, Any]] = {}

    active_total_count = 0
    sold_total_count = 0
    ex_active_count = 0
    ex_sold_count = 0
    excluded_active_count = 0

    for h in holdings:
        hid = str(h.get("id") or "").strip()
        isin = _holding_isin(h)
        name = _holding_display_name(h)
        pos = h.get("position") or {}
        perf = h.get("performance") or {}
        quote = h.get("quote") or {}

        is_sold = bool(pos.get("isSold", False))
        shares = _num(pos, "shares")
        purchase_price = _num(pos, "purchasePrice")
        purchase_value = _num(pos, "purchaseValue")
        current_price = _num(pos, "currentPrice")
        current_value = _num(pos, "currentValue")

        kpis = (perf.get("kpis") or {}).get("inInterval") or {}
        rg = (perf.get("realizedGains") or {}).get("inInterval") or {}
        ug = (perf.get("unrealizedGains") or {}).get("inInterval") or {}
        div = (perf.get("dividends") or {}).get("inInterval") or {}
        fees_obj = (perf.get("fees") or {}).get("inInterval") or {}
        taxes_obj = (perf.get("taxes") or {}).get("inInterval") or {}
        val_obj = perf.get("valuation") or {}

        gain_rg = _num(rg, "gainGross")
        gain_rn = _num(rg, "gainNet")
        ret_rg = _opt_num(rg, "returnGross")
        ret_rn = _opt_num(rg, "returnNet")
        sold_cost = _implied_sold_cost(gain_rg, ret_rg, gain_rn, ret_rn)

        gain_ug = _num(ug, "gainGross")
        gain_un = _num(ug, "gainNet")
        ret_ug = _opt_num(ug, "returnGross")
        ret_un = _opt_num(ug, "returnNet")

        div_g = _num(div, "gainGross")
        div_n = _num(div, "gainNet")
        div_f = _num(div, "fees")
        div_t = _num(div, "taxes")
        fees = _num(fees_obj, "fees")
        taxes = _num(taxes_obj, "taxes")
        val_start = _num(val_obj, "atIntervalStart")

        matched_tokens = _holding_tokens(h) & exclude_set
        is_excluded = bool(matched_tokens)

        if is_sold:
            sold_total_count += 1
        else:
            active_total_count += 1

        if is_excluded:
            if not is_sold:
                excluded_active_count += 1
        else:
            ex_valuation_start += val_start
            ex_realized_gross += gain_rg
            ex_realized_net += gain_rn
            ex_sold_cost_basis += sold_cost
            ex_dividends_gross += div_g
            ex_dividends_net += div_n
            ex_dividends_fees += div_f
            ex_dividends_taxes += div_t
            ex_fees += fees
            ex_taxes += taxes

            if is_sold:
                ex_sold_count += 1
                if include_sold_unrealized:
                    ex_unrealized_gross += gain_ug
                    ex_unrealized_net += gain_un
            else:
                ex_active_count += 1
                ex_total_value += current_value
                ex_purchase_value += purchase_value
                ex_unrealized_gross += gain_ug
                ex_unrealized_net += gain_un
                ex_active_items.append({"name": name, "value": current_value})

        act_bucket = cf_by_holding.get(hid)

        compact_rec: dict[str, Any] = {
            "id": hid,
            "name": name,
            "isin": isin or None,
            "sold": is_sold,
            "excluded": is_excluded,
            "shares": round(shares, 5),
            "cost_price": round(purchase_price, 4),
            "cost_value": round(purchase_value, 2),
            "price": round(current_price, 4),
            "value": round(current_value, 2),
            "rg": round(gain_rg, 2),
            "rn": round(gain_rn, 2),
            "ug": round(gain_ug, 2),
            "un": round(gain_un, 2),
            "fees": round(fees, 2),
            "taxes": round(taxes, 2),
            "div_n": round(div_n, 2),
        }
        if act_bucket is not None:
            compact_rec["cf_net"] = act_bucket["net_cashflow_net"]
        all_records.append(compact_rec)

        if matched_tokens:
            returned_cnt: int | None
            if act_bucket is not None:
                returned_cnt = act_bucket["count"]
            elif activities_loaded:
                returned_cnt = 0
            else:
                returned_cnt = None

            detail_rec: dict[str, Any] = {
                "holding_id": hid,
                "name": name,
                "isin": isin or None,
                "is_sold": is_sold,
                "shares": round(shares, 6),
                "purchase_price": round(purchase_price, 4),
                "purchase_value": round(purchase_value, 2),
                "current_price": round(current_price, 4),
                "current_value": round(current_value, 2),
                "quote_exchange": quote.get("exchange"),
                "quote_datetime": quote.get("datetime"),
                "valuation_start": round(val_start, 2),
                "realized_gain_gross": round(gain_rg, 2),
                "realized_gain_net": round(gain_rn, 2),
                "realized_return_gross": _r2(ret_rg),
                "realized_return_net": _r2(ret_rn),
                "sold_cost_basis": round(sold_cost, 2),
                "unrealized_gain_gross": round(gain_ug, 2),
                "unrealized_gain_net": round(gain_un, 2),
                "unrealized_return_gross": _r2(ret_ug),
                "unrealized_return_net": _r2(ret_un),
                "unrealized_corr": round(gain_ug - gain_un, 2),
                "total_gain_net": round(gain_rn + gain_un + div_n, 2),
                "fees": round(fees, 2),
                "taxes": round(taxes, 2),
                "dividends_gross": round(div_g, 2),
                "dividends_net": round(div_n, 2),
                "dividends_fees": round(div_f, 2),
                "dividends_taxes": round(div_t, 2),
                "xirr": _r2(_opt_num(kpis, "xirr")),
                "ttwror": _r2(_opt_num(kpis, "ttwror")),
                "activity_count_meta": h.get("activityCount"),
                "returned_activities": returned_cnt,
            }
            if act_bucket is not None:
                detail_rec.update(
                    {
                        "buy_count": act_bucket["buy_count"],
                        "sell_count": act_bucket["sell_count"],
                        "transfer_in_count": act_bucket["transfer_in_count"],
                        "buy_gross": act_bucket["buy_gross"],
                        "buy_net": act_bucket["buy_net"],
                        "sell_gross": act_bucket["sell_gross"],
                        "sell_net": act_bucket["sell_net"],
                        "net_cashflow_gross": act_bucket["net_cashflow_gross"],
                        "net_cashflow_net": act_bucket["net_cashflow_net"],
                        "buy_fees": act_bucket["fees_buy"],
                        "sell_fees": act_bucket["fees_sell"],
                        "activity_fees_total": act_bucket["fees_total"],
                        "activity_taxes_total": act_bucket["taxes_total"],
                    }
                )
            for tok in matched_tokens:
                excluded_by_token[tok] = detail_rec

    ex_active_items.sort(key=lambda x: x["value"], reverse=True)
    ex_top_holdings = [
        {
            "name": it["name"],
            "value": round(it["value"], 2),
            "weight": round(it["value"] / ex_total_value * 100, 1)
            if ex_total_value > 0
            else 0.0,
        }
        for it in ex_active_items[:5]
    ]

    all_records.sort(key=lambda x: (x["sold"], -x["value"], x["name"]))
    holdings_truncated_sold = False
    holdings_truncated = False
    if _json_size(all_records) > MAX_ATTR_JSON_BYTES:
        all_records = [r for r in all_records if not r["sold"]]
        holdings_truncated_sold = True
    while all_records and _json_size(all_records) > MAX_ATTR_JSON_BYTES:
        all_records.pop()
        holdings_truncated = True

    ex_realized_ret_gross = (
        round(ex_realized_gross / ex_sold_cost_basis * 100, 2)
        if ex_sold_cost_basis > 0
        else None
    )
    ex_realized_ret_net = (
        round(ex_realized_net / ex_sold_cost_basis * 100, 2)
        if ex_sold_cost_basis > 0
        else None
    )
    ex_unrealized_ret_gross = (
        round(ex_unrealized_gross / ex_purchase_value * 100, 2)
        if ex_purchase_value > 0
        else None
    )
    ex_unrealized_ret_net = (
        round(ex_unrealized_net / ex_purchase_value * 100, 2)
        if ex_purchase_value > 0
        else None
    )

    return {
        "exclude_tokens": list(exclude_tokens),
        "include_sold_unrealized": include_sold_unrealized,
        "activities_loaded": activities_loaded,
        "activities_fetched_at": activities_fetched_at,
        "activities_returned_total": cf_all["count"] if cf_all else None,
        "active_total_count": active_total_count,
        "sold_total_count": sold_total_count,
        "excluded_active_count": excluded_active_count,
        "ex": {
            "total_value": round(ex_total_value, 2),
            "purchase_value": round(ex_purchase_value, 2),
            "valuation_start": round(ex_valuation_start, 2),
            "active_holdings_count": ex_active_count,
            "sold_holdings_count": ex_sold_count,
            "top_holdings": ex_top_holdings,
            "realized_gain_gross": round(ex_realized_gross, 2),
            "realized_gain_net": round(ex_realized_net, 2),
            "sold_cost_basis": round(ex_sold_cost_basis, 2),
            "realized_return_gross": ex_realized_ret_gross,
            "realized_return_net": ex_realized_ret_net,
            "unrealized_gain_gross": round(ex_unrealized_gross, 2),
            "unrealized_gain_net": round(ex_unrealized_net, 2),
            "unrealized_return_gross": ex_unrealized_ret_gross,
            "unrealized_return_net": ex_unrealized_ret_net,
            "total_gain_net": round(
                ex_realized_net + ex_unrealized_net + ex_dividends_net, 2
            ),
            "dividends_gross": round(ex_dividends_gross, 2),
            "dividends_net": round(ex_dividends_net, 2),
            "dividends_fees": round(ex_dividends_fees, 2),
            "dividends_taxes": round(ex_dividends_taxes, 2),
            "fees": round(ex_fees, 2),
            "taxes": round(ex_taxes, 2),
        },
        "cashflow_all": cf_all,
        "cashflow_ex": cf_ex,
        "cashflow_excluded": cf_excl,
        "holdings_records": all_records,
        "holdings_truncated_sold": holdings_truncated_sold,
        "holdings_truncated": holdings_truncated,
        "excluded_by_token": excluded_by_token,
    }
