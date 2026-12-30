"""Holding-level exclusion helpers for Parqet performance payloads."""

from __future__ import annotations

import json
import re
from typing import Any

# Home Assistant's recorder rejects entity attribute payloads above 16 KB, so
# leave headroom for wrapper keys around the holdings list.
MAX_ATTR_JSON_BYTES = 15000


def parse_exclude_tokens(raw: str | None) -> tuple[str, ...]:
    """Parse comma, semicolon, or whitespace separated ISINs or holding IDs."""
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


def _json_size(obj: Any) -> int:
    return len(json.dumps(obj, ensure_ascii=False).encode("utf-8"))


def _num(mapping: dict[str, Any] | None, key: str, default: float = 0.0) -> float:
    if not isinstance(mapping, dict):
        return default
    val = mapping.get(key)
    # Reject bool explicitly so malformed API values never coerce to 0.0 or 1.0.
    if val is None or isinstance(val, bool):
        return default
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _opt_num(mapping: dict[str, Any] | None, key: str) -> float | None:
    if not isinstance(mapping, dict):
        return None
    val = mapping.get(key)
    if val is None or isinstance(val, bool):
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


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
    """Back-calculate sold cost basis from realized gain and return percentages.

    The /performance response omits original cost basis for sold positions, so
    we infer it here to weight filtered realized return percentages properly.
    """
    if ret_gross is not None and abs(ret_gross) > 1e-6 and abs(gain_gross) > 1e-6:
        cost = gain_gross / (ret_gross / 100.0)
        if cost > 0:
            return cost
    if ret_net is not None and abs(ret_net) > 1e-6 and abs(gain_net) > 1e-6:
        cost = gain_net / (ret_net / 100.0)
        if cost > 0:
            return cost
    return 0.0


def build_holding_exclusions(
    perf_data: dict[str, Any] | None,
    *,
    exclude_tokens: tuple[str, ...],
    include_sold_unrealized: bool = False,
) -> dict[str, Any]:
    """Compute exclusion-filtered KPIs and compact per-holding records."""
    holdings = (perf_data or {}).get("holdings") or []
    exclude_set = set(exclude_tokens)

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

        is_sold = bool(pos.get("isSold", False))
        shares = _num(pos, "shares")
        purchase_price = _num(pos, "purchasePrice")
        purchase_value = _num(pos, "purchaseValue")
        current_price = _num(pos, "currentPrice")
        current_value = _num(pos, "currentValue")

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

        div_g = _num(div, "gainGross")
        div_n = _num(div, "gainNet")
        div_f = _num(div, "fees")
        div_t = _num(div, "taxes")
        fees = _num(fees_obj, "fees")
        taxes = _num(taxes_obj, "taxes")
        val_start = _num(val_obj, "atIntervalStart")

        is_excluded = bool(_holding_tokens(h) & exclude_set)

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

        all_records.append(
            {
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
        )

    ex_active_items.sort(key=lambda x: x["value"], reverse=True)
    ex_top_holdings = [
        {
            "name": it["name"],
            "value": round(it["value"], 2),
            "weight": (
                round(it["value"] / ex_total_value * 100, 1)
                if ex_total_value > 0
                else 0.0
            ),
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
        "holdings_records": all_records,
        "holdings_truncated_sold": holdings_truncated_sold,
        "holdings_truncated": holdings_truncated,
    }
