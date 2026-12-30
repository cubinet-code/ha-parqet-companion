"""Tests for holding-level exclusions, extended sensors, and options."""

from __future__ import annotations

import json

from homeassistant.components.sensor import SensorStateClass

from custom_components.parqet.metrics import (
    MAX_ATTR_JSON_BYTES,
    build_holding_exclusions,
    parse_exclude_tokens,
)
from custom_components.parqet.sensor import (
    AGGREGATE_SENSORS,
    EXTENDED_SENSORS,
    _ExclusionsCache,
)


def _sample_payload() -> dict:
    return {
        "holdings": [
            {
                "id": "h_etf",
                "nickname": "World ETF",
                "asset": {"name": "MSCI World", "isin": "IE00B4L5Y983"},
                "position": {
                    "isSold": False,
                    "shares": 10.0,
                    "purchasePrice": 80.0,
                    "purchaseValue": 800.0,
                    "currentPrice": 100.0,
                    "currentValue": 1000.0,
                },
                "performance": {
                    "valuation": {"atIntervalStart": 900.0},
                    "unrealizedGains": {"inInterval": {"gainGross": 200.0, "gainNet": 180.0}},
                    "realizedGains": {"inInterval": {"gainGross": 0.0, "gainNet": 0.0}},
                    "dividends": {
                        "inInterval": {
                            "gainGross": 20.0,
                            "gainNet": 15.0,
                            "fees": 1.0,
                            "taxes": 4.0,
                        }
                    },
                    "fees": {"inInterval": {"fees": 3.0}},
                    "taxes": {"inInterval": {"taxes": 4.0}},
                },
            },
            {
                "id": "h_crypto",
                "asset": {"name": "Crypto ETP", "isin": "DE000A27Z304"},
                "position": {
                    "isSold": False,
                    "shares": 5.0,
                    "purchasePrice": 100.0,
                    "purchaseValue": 500.0,
                    "currentPrice": 140.0,
                    "currentValue": 700.0,
                },
                "performance": {
                    "valuation": {"atIntervalStart": 400.0},
                    "unrealizedGains": {"inInterval": {"gainGross": 200.0, "gainNet": 190.0}},
                    "fees": {"inInterval": {"fees": 5.0}},
                },
            },
            {
                "id": "h_sold",
                "asset": {"name": "Sold Stock", "isin": "US0000000001"},
                "position": {
                    "isSold": True,
                    "shares": 0.0,
                    "purchasePrice": 0.0,
                    "purchaseValue": 0.0,
                    "currentPrice": 50.0,
                    "currentValue": 0.0,
                },
                "performance": {
                    "valuation": {"atIntervalStart": 100.0},
                    "realizedGains": {
                        "inInterval": {
                            "gainGross": 50.0,
                            "gainNet": 40.0,
                            "returnGross": 25.0,
                            "returnNet": 20.0,
                        }
                    },
                    "unrealizedGains": {"inInterval": {"gainGross": 1.5, "gainNet": 1.2}},
                    "fees": {"inInterval": {"fees": 2.0}},
                    "taxes": {"inInterval": {"taxes": 10.0}},
                },
            },
        ]
    }


def test_parse_exclude_tokens_normalizes_and_deduplicates() -> None:
    """Separators, casing, whitespace, and duplicates collapse cleanly."""
    assert parse_exclude_tokens(None) == ()
    assert parse_exclude_tokens("  ") == ()
    assert parse_exclude_tokens("de000a27z304; h_etf, DE000A27Z304\nh_etf") == (
        "DE000A27Z304",
        "H_ETF",
    )


def test_build_exclusions_filters_by_isin_and_defaults_sold_residuals_off() -> None:
    """Excluded holdings drop from ex_* sums while staying marked in records."""
    res = build_holding_exclusions(
        _sample_payload(),
        exclude_tokens=("DE000A27Z304",),
    )

    assert res["active_total_count"] == 2
    assert res["sold_total_count"] == 1
    assert res["excluded_active_count"] == 1
    assert res["include_sold_unrealized"] is False

    ex = res["ex"]
    assert ex["total_value"] == 1000.0
    assert ex["purchase_value"] == 800.0
    assert ex["valuation_start"] == 1000.0
    assert ex["active_holdings_count"] == 1
    assert ex["sold_holdings_count"] == 1
    assert ex["sold_cost_basis"] == 200.0
    assert ex["realized_gain_gross"] == 50.0
    assert ex["realized_gain_net"] == 40.0
    assert ex["realized_return_gross"] == 25.0
    assert ex["realized_return_net"] == 20.0
    assert ex["unrealized_gain_gross"] == 200.0
    assert ex["unrealized_gain_net"] == 180.0
    assert ex["unrealized_return_gross"] == 25.0
    assert ex["unrealized_return_net"] == 22.5
    assert ex["dividends_gross"] == 20.0
    assert ex["dividends_net"] == 15.0
    assert ex["dividends_fees"] == 1.0
    assert ex["dividends_taxes"] == 4.0
    assert ex["fees"] == 5.0
    assert ex["taxes"] == 14.0
    assert ex["total_gain_net"] == 235.0
    assert ex["top_holdings"] == [{"name": "World ETF", "value": 1000.0, "weight": 100.0}]

    records = res["holdings_records"]
    assert [r["id"] for r in records] == ["h_etf", "h_crypto", "h_sold"]
    assert records[1]["excluded"] is True
    assert records[0]["excluded"] is False


def test_build_exclusions_by_id_and_sold_unrealized_opt_in() -> None:
    """Holding ID matching works and sold residuals apply only when opted in."""
    res = build_holding_exclusions(
        _sample_payload(),
        exclude_tokens=("H_CRYPTO",),
        include_sold_unrealized=True,
    )
    assert res["ex"]["unrealized_gain_gross"] == 201.5
    assert res["ex"]["unrealized_gain_net"] == 181.2


def test_build_exclusions_ignores_bool_values() -> None:
    """Malformed booleans must never coerce to 0 or 1."""
    payload = {
        "holdings": [
            {
                "id": "h1",
                "asset": {"name": "Test"},
                "position": {"isSold": False, "currentValue": True, "purchaseValue": 100.0},
                "performance": {
                    "realizedGains": {"inInterval": {"gainGross": True, "returnGross": True}}
                },
            }
        ]
    }
    res = build_holding_exclusions(payload, exclude_tokens=())
    assert res["ex"]["total_value"] == 0.0
    assert res["ex"]["realized_gain_gross"] == 0.0
    assert res["ex"]["sold_cost_basis"] == 0.0


def test_holdings_records_truncate_under_recorder_limit() -> None:
    """Large portfolios drop sold rows first, then tail rows, to fit under 15 KB."""
    payload = {
        "holdings": [
            {
                "id": f"h_{i}",
                "asset": {"name": f"Holding {i} " + ("X" * 120)},
                "position": {"isSold": i >= 60, "currentValue": float(1000 - i)},
                "performance": {},
            }
            for i in range(90)
        ]
    }
    res = build_holding_exclusions(payload, exclude_tokens=())
    assert res["holdings_truncated_sold"] is True
    assert res["holdings_truncated"] is True
    assert all(not r["sold"] for r in res["holdings_records"])
    assert len(json.dumps(res["holdings_records"], ensure_ascii=False).encode("utf-8")) <= MAX_ATTR_JSON_BYTES


def test_extended_sensors_follow_history_and_aggregate_rules() -> None:
    """Extended sensors stay off by default, out of aggregates, and #8-safe."""
    assert len(EXTENDED_SENSORS) == 18
    agg_keys = {d.key for d in AGGREGATE_SENSORS}
    for desc in EXTENDED_SENSORS:
        assert desc.entity_registry_enabled_default is False, desc.key
        assert desc.state_class is SensorStateClass.MEASUREMENT, desc.key
        assert desc.key not in agg_keys, desc.key
        if desc.is_monetary:
            assert desc.device_class is None, desc.key


def test_exclusions_cache_reuses_and_invalidates() -> None:
    """Cache returns the same object for identical inputs and refreshes on change."""
    cache = _ExclusionsCache()
    payload = _sample_payload()
    first = cache.get(payload, exclude_tokens=(), include_sold_unrealized=False)
    second = cache.get(payload, exclude_tokens=(), include_sold_unrealized=False)
    third = cache.get(payload, exclude_tokens=("H_CRYPTO",), include_sold_unrealized=False)
    fourth = cache.get(_sample_payload(), exclude_tokens=("H_CRYPTO",), include_sold_unrealized=False)
    assert first is second
    assert third is not first
    assert fourth is not third

