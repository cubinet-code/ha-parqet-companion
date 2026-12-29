"""Sensor platform for Parqet."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import ParqetConfigEntry
from .const import CONF_PORTFOLIO_META
from .coordinator import ParqetDataUpdateCoordinator
from .entity import ParqetEntity
from .metrics import sanitize_token_slug

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class ParqetSensorEntityDescription(SensorEntityDescription):
    """Describe a Parqet sensor with an extraction path."""

    # Dot-separated path into the coordinator data, e.g.
    # "performance.valuation.atIntervalEnd"
    value_path: str = ""
    # Whether this is a percentage (already in %) or monetary value.
    is_percentage: bool = False
    # Whether this sensor is enabled by default.
    entity_registry_enabled_default: bool = True
    # Optional callable for derived values from coordinator.data.
    custom_value_fn: Callable[[dict[str, Any]], float | None] | None = field(
        default=None, repr=False
    )
    # Optional callable reading coordinator.ext_data (ex-filter & cashflow).
    ext_value_fn: Callable[[dict[str, Any]], float | int | None] | None = field(
        default=None, repr=False
    )
    # Optional callable returning extra_state_attributes from coordinator.ext_data.
    ext_attrs_fn: (
        Callable[[dict[str, Any], ParqetDataUpdateCoordinator], dict[str, Any] | None]
        | None
    ) = field(default=None, repr=False)

    def __post_init__(self) -> None:
        """Set state_class based on device_class if not explicitly provided."""
        # HA requires MONETARY sensors to use TOTAL, not MEASUREMENT.
        if (
            self.device_class == SensorDeviceClass.MONETARY
            and self.state_class == SensorStateClass.MEASUREMENT
        ):
            object.__setattr__(self, "state_class", SensorStateClass.TOTAL)


def _chart_points(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Return chart points list from coordinator.data."""
    charts = data.get("charts")
    return charts if isinstance(charts, list) else []


def _latest_chart_values(data: dict[str, Any]) -> dict[str, Any]:
    """Return the values dict of the most recent chart point."""
    points = _chart_points(data)
    if not points or not isinstance(points[-1], dict):
        return {}
    vals = points[-1].get("values")
    return vals if isinstance(vals, dict) else {}


def _drawdown_value(data: dict[str, Any]) -> float | None:
    """Return current drawdown percentage from the latest chart point."""
    val = _latest_chart_values(data).get("drawdown")
    return round(float(val), 2) if isinstance(val, (int, float)) else None


def _drawdown_attrs(data: dict[str, Any]) -> dict[str, Any]:
    """Return summary attributes derived from charts time series."""
    points = _chart_points(data)
    latest = _latest_chart_values(data)
    max_dd = None
    max_dd_date = None
    for p in points:
        if not isinstance(p, dict):
            continue
        vals = p.get("values")
        if not isinstance(vals, dict):
            continue
        dd = vals.get("drawdown")
        if isinstance(dd, (int, float)) and (max_dd is None or dd < max_dd):
            max_dd = dd
            max_dd_date = p.get("date")
    return {
        "chart_points_count": len(points),
        "max_drawdown": round(float(max_dd), 2) if max_dd is not None else None,
        "max_drawdown_date": max_dd_date,
        "history_latest": round(float(latest["history"]), 2)
        if isinstance(latest.get("history"), (int, float))
        else None,
        "capital_history_latest": round(float(latest["capitalHistory"]), 2)
        if isinstance(latest.get("capitalHistory"), (int, float))
        else None,
        "perf_history_latest": round(float(latest["perfHistory"]), 2)
        if isinstance(latest.get("perfHistory"), (int, float))
        else None,
        "perf_history_unrealized_latest": round(
            float(latest["perfHistoryUnrealized"]), 2
        )
        if isinstance(latest.get("perfHistoryUnrealized"), (int, float))
        else None,
    }


def _resolve_path(data: dict[str, Any], path: str) -> Any:
    """Resolve a dot-separated path into a nested dict, returning None on miss."""
    current: Any = data
    for key in path.split("."):
        if not isinstance(current, dict):
            return None
        current = current.get(key)
        if current is None:
            return None
    return current


def _cf_attrs(ext: dict[str, Any], bucket_key: str) -> dict[str, Any] | None:
    bucket = ext.get(bucket_key)
    if not bucket:
        return None
    return {
        "activities_fetched_at": ext.get("activities_fetched_at"),
        "activities_count": bucket.get("count"),
        "buy_count": bucket.get("buy_count"),
        "sell_count": bucket.get("sell_count"),
        "transfer_in_count": bucket.get("transfer_in_count"),
        "transfer_out_count": bucket.get("transfer_out_count"),
        "other_count": bucket.get("other_count"),
        "buy_gross": bucket.get("buy_gross"),
        "buy_net": bucket.get("buy_net"),
        "sell_gross": bucket.get("sell_gross"),
        "sell_net": bucket.get("sell_net"),
        "transfer_in_gross": bucket.get("transfer_in_gross"),
        "transfer_in_net": bucket.get("transfer_in_net"),
        "transfer_out_gross": bucket.get("transfer_out_gross"),
        "transfer_out_net": bucket.get("transfer_out_net"),
        "net_cashflow_gross": bucket.get("net_cashflow_gross"),
        "net_cashflow_net": bucket.get("net_cashflow_net"),
        "fees_buy": bucket.get("fees_buy"),
        "fees_sell": bucket.get("fees_sell"),
        "fees_other": bucket.get("fees_other"),
        "taxes_total": bucket.get("taxes_total"),
    }


def _ex_total_attrs(
    ext: dict[str, Any], coordinator: ParqetDataUpdateCoordinator
) -> dict[str, Any]:
    ex = ext.get("ex") or {}
    return {
        "exclude_isins": ext.get("exclude_tokens", []),
        "excluded_active_count": ext.get("excluded_active_count", 0),
        "include_sold_unrealized": ext.get("include_sold_unrealized", True),
        "holdings_count": ex.get("active_holdings_count", 0),
        "sold_holdings_count": ex.get("sold_holdings_count", 0),
        "sold_cost_basis": ex.get("sold_cost_basis", 0.0),
        "top_holdings": ex.get("top_holdings", []),
        "interval": coordinator.interval,
        "activities_loaded": ext.get("activities_loaded", False),
        "activities_fetched_at": ext.get("activities_fetched_at"),
    }


def _holdings_details_attrs(
    ext: dict[str, Any], coordinator: ParqetDataUpdateCoordinator
) -> dict[str, Any]:
    return {
        "interval": coordinator.interval,
        "exclude_isins": ext.get("exclude_tokens", []),
        "active_total_count": ext.get("active_total_count", 0),
        "sold_total_count": ext.get("sold_total_count", 0),
        "activities_loaded": ext.get("activities_loaded", False),
        "activities_returned_total": ext.get("activities_returned_total"),
        "activities_fetched_at": ext.get("activities_fetched_at"),
        "holdings_truncated_sold": ext.get("holdings_truncated_sold", False),
        "holdings_truncated": ext.get("holdings_truncated", False),
        "holdings": ext.get("holdings_records", []),
    }


# ─── Core KPIs (enabled by default) ──────────────────────────────────────────

CORE_SENSORS: list[ParqetSensorEntityDescription] = [
    ParqetSensorEntityDescription(
        key="total_value",
        translation_key="total_value",
        icon="mdi:cash-multiple",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_path="performance.valuation.atIntervalEnd",
    ),
    ParqetSensorEntityDescription(
        key="xirr",
        translation_key="xirr",
        icon="mdi:chart-line",
        native_unit_of_measurement="%",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_path="performance.kpis.inInterval.xirr",
        is_percentage=True,
    ),
    ParqetSensorEntityDescription(
        key="ttwror",
        translation_key="ttwror",
        icon="mdi:chart-timeline-variant",
        native_unit_of_measurement="%",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_path="performance.kpis.inInterval.ttwror",
        is_percentage=True,
    ),
    ParqetSensorEntityDescription(
        key="unrealized_gain",
        translation_key="unrealized_gain",
        icon="mdi:trending-up",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_path="performance.unrealizedGains.inInterval.gainGross",
    ),
    ParqetSensorEntityDescription(
        key="realized_gain",
        translation_key="realized_gain",
        icon="mdi:cash-check",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_path="performance.realizedGains.inInterval.gainGross",
    ),
    ParqetSensorEntityDescription(
        key="dividends",
        translation_key="dividends",
        icon="mdi:cash-refund",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_path="performance.dividends.inInterval.gainGross",
    ),
    ParqetSensorEntityDescription(
        key="fees",
        translation_key="fees",
        icon="mdi:credit-card-outline",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_path="performance.fees.inInterval.fees",
    ),
    ParqetSensorEntityDescription(
        key="taxes",
        translation_key="taxes",
        icon="mdi:receipt-text",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_path="performance.taxes.inInterval.taxes",
    ),
]

# ─── Detailed metrics ─────────────────────────────────────────────────────────

DETAILED_SENSORS: list[ParqetSensorEntityDescription] = [
    ParqetSensorEntityDescription(
        key="valuation_start",
        translation_key="valuation_start",
        icon="mdi:cash-clock",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_path="performance.valuation.atIntervalStart",
        entity_registry_enabled_default=False,
    ),
    ParqetSensorEntityDescription(
        key="unrealized_gain_net",
        translation_key="unrealized_gain_net",
        icon="mdi:trending-up",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_path="performance.unrealizedGains.inInterval.gainNet",
        entity_registry_enabled_default=False,
    ),
    ParqetSensorEntityDescription(
        key="unrealized_return_gross",
        translation_key="unrealized_return_gross",
        icon="mdi:percent-outline",
        native_unit_of_measurement="%",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_path="performance.unrealizedGains.inInterval.returnGross",
        is_percentage=True,
        entity_registry_enabled_default=False,
    ),
    ParqetSensorEntityDescription(
        key="unrealized_return_net",
        translation_key="unrealized_return_net",
        icon="mdi:percent-outline",
        native_unit_of_measurement="%",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_path="performance.unrealizedGains.inInterval.returnNet",
        is_percentage=True,
        entity_registry_enabled_default=False,
    ),
    ParqetSensorEntityDescription(
        key="realized_gain_net",
        translation_key="realized_gain_net",
        icon="mdi:cash-check",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_path="performance.realizedGains.inInterval.gainNet",
        entity_registry_enabled_default=False,
    ),
    ParqetSensorEntityDescription(
        key="realized_return_gross",
        translation_key="realized_return_gross",
        icon="mdi:percent-outline",
        native_unit_of_measurement="%",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_path="performance.realizedGains.inInterval.returnGross",
        is_percentage=True,
        entity_registry_enabled_default=False,
    ),
    ParqetSensorEntityDescription(
        key="realized_return_net",
        translation_key="realized_return_net",
        icon="mdi:percent-outline",
        native_unit_of_measurement="%",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_path="performance.realizedGains.inInterval.returnNet",
        is_percentage=True,
        entity_registry_enabled_default=False,
    ),
    ParqetSensorEntityDescription(
        key="dividends_net",
        translation_key="dividends_net",
        icon="mdi:cash-refund",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_path="performance.dividends.inInterval.gainNet",
        entity_registry_enabled_default=False,
    ),
    ParqetSensorEntityDescription(
        key="dividends_taxes",
        translation_key="dividends_taxes",
        icon="mdi:receipt-text",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_path="performance.dividends.inInterval.taxes",
        entity_registry_enabled_default=False,
    ),
    ParqetSensorEntityDescription(
        key="dividends_fees",
        translation_key="dividends_fees",
        icon="mdi:credit-card-outline",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_path="performance.dividends.inInterval.fees",
        entity_registry_enabled_default=False,
    ),
    ParqetSensorEntityDescription(
        key="holdings_count",
        translation_key="holdings_count",
        icon="mdi:format-list-numbered",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value_path="",
        custom_value_fn=lambda data: len(data.get("holdings") or []),
        entity_registry_enabled_default=False,
    ),
    ParqetSensorEntityDescription(
        key="net_allocation",
        translation_key="net_allocation",
        icon="mdi:scale-balance",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_path="netAllocations.net",
        entity_registry_enabled_default=False,
    ),
    ParqetSensorEntityDescription(
        key="positive_allocation",
        translation_key="positive_allocation",
        icon="mdi:arrow-up-bold-circle-outline",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_path="netAllocations.positive.total",
        entity_registry_enabled_default=False,
    ),
    ParqetSensorEntityDescription(
        key="negative_allocation",
        translation_key="negative_allocation",
        icon="mdi:arrow-down-bold-circle-outline",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_path="netAllocations.negative.total",
        entity_registry_enabled_default=False,
    ),
]

# ─── Extended ex-filter & activity cashflow sensors (opt-in) ─────────────────

EXTENDED_SENSORS: list[ParqetSensorEntityDescription] = [
    ParqetSensorEntityDescription(
        key="ex_total_value",
        translation_key="ex_total_value",
        icon="mdi:filter-remove-outline",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        ext_value_fn=lambda ext: _resolve_path(ext, "ex.total_value"),
        ext_attrs_fn=_ex_total_attrs,
        entity_registry_enabled_default=False,
    ),
    ParqetSensorEntityDescription(
        key="ex_purchase_value",
        translation_key="ex_purchase_value",
        icon="mdi:basket-outline",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        ext_value_fn=lambda ext: _resolve_path(ext, "ex.purchase_value"),
        entity_registry_enabled_default=False,
    ),
    ParqetSensorEntityDescription(
        key="ex_valuation_start",
        translation_key="ex_valuation_start",
        icon="mdi:cash-clock",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        ext_value_fn=lambda ext: _resolve_path(ext, "ex.valuation_start"),
        entity_registry_enabled_default=False,
    ),
    ParqetSensorEntityDescription(
        key="ex_holdings_count",
        translation_key="ex_holdings_count",
        icon="mdi:format-list-numbered",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        ext_value_fn=lambda ext: _resolve_path(ext, "ex.active_holdings_count"),
        entity_registry_enabled_default=False,
    ),
    ParqetSensorEntityDescription(
        key="ex_realized_gain",
        translation_key="ex_realized_gain",
        icon="mdi:cash-check",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        ext_value_fn=lambda ext: _resolve_path(ext, "ex.realized_gain_gross"),
        entity_registry_enabled_default=False,
    ),
    ParqetSensorEntityDescription(
        key="ex_realized_gain_net",
        translation_key="ex_realized_gain_net",
        icon="mdi:cash-check",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        ext_value_fn=lambda ext: _resolve_path(ext, "ex.realized_gain_net"),
        entity_registry_enabled_default=False,
    ),
    ParqetSensorEntityDescription(
        key="ex_realized_return_gross",
        translation_key="ex_realized_return_gross",
        icon="mdi:percent-outline",
        native_unit_of_measurement="%",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        is_percentage=True,
        ext_value_fn=lambda ext: _resolve_path(ext, "ex.realized_return_gross"),
        entity_registry_enabled_default=False,
    ),
    ParqetSensorEntityDescription(
        key="ex_realized_return_net",
        translation_key="ex_realized_return_net",
        icon="mdi:percent-outline",
        native_unit_of_measurement="%",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        is_percentage=True,
        ext_value_fn=lambda ext: _resolve_path(ext, "ex.realized_return_net"),
        entity_registry_enabled_default=False,
    ),
    ParqetSensorEntityDescription(
        key="ex_unrealized_gain",
        translation_key="ex_unrealized_gain",
        icon="mdi:trending-up",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        ext_value_fn=lambda ext: _resolve_path(ext, "ex.unrealized_gain_gross"),
        entity_registry_enabled_default=False,
    ),
    ParqetSensorEntityDescription(
        key="ex_unrealized_gain_net",
        translation_key="ex_unrealized_gain_net",
        icon="mdi:trending-up",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        ext_value_fn=lambda ext: _resolve_path(ext, "ex.unrealized_gain_net"),
        entity_registry_enabled_default=False,
    ),
    ParqetSensorEntityDescription(
        key="ex_unrealized_return_gross",
        translation_key="ex_unrealized_return_gross",
        icon="mdi:percent-outline",
        native_unit_of_measurement="%",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        is_percentage=True,
        ext_value_fn=lambda ext: _resolve_path(ext, "ex.unrealized_return_gross"),
        entity_registry_enabled_default=False,
    ),
    ParqetSensorEntityDescription(
        key="ex_unrealized_return_net",
        translation_key="ex_unrealized_return_net",
        icon="mdi:percent-outline",
        native_unit_of_measurement="%",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        is_percentage=True,
        ext_value_fn=lambda ext: _resolve_path(ext, "ex.unrealized_return_net"),
        entity_registry_enabled_default=False,
    ),
    ParqetSensorEntityDescription(
        key="ex_total_gain_net",
        translation_key="ex_total_gain_net",
        icon="mdi:sigma",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        ext_value_fn=lambda ext: _resolve_path(ext, "ex.total_gain_net"),
        entity_registry_enabled_default=False,
    ),
    ParqetSensorEntityDescription(
        key="ex_dividends",
        translation_key="ex_dividends",
        icon="mdi:cash-refund",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        ext_value_fn=lambda ext: _resolve_path(ext, "ex.dividends_gross"),
        entity_registry_enabled_default=False,
    ),
    ParqetSensorEntityDescription(
        key="ex_dividends_net",
        translation_key="ex_dividends_net",
        icon="mdi:cash-refund",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        ext_value_fn=lambda ext: _resolve_path(ext, "ex.dividends_net"),
        ext_attrs_fn=lambda ext, _c: {
            "dividends_fees": _resolve_path(ext, "ex.dividends_fees"),
            "dividends_taxes": _resolve_path(ext, "ex.dividends_taxes"),
        },
        entity_registry_enabled_default=False,
    ),
    ParqetSensorEntityDescription(
        key="ex_fees",
        translation_key="ex_fees",
        icon="mdi:credit-card-outline",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        ext_value_fn=lambda ext: _resolve_path(ext, "ex.fees"),
        entity_registry_enabled_default=False,
    ),
    ParqetSensorEntityDescription(
        key="ex_taxes",
        translation_key="ex_taxes",
        icon="mdi:receipt-text",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        ext_value_fn=lambda ext: _resolve_path(ext, "ex.taxes"),
        entity_registry_enabled_default=False,
    ),
    ParqetSensorEntityDescription(
        key="cf_net_gross",
        translation_key="cf_net_gross",
        icon="mdi:swap-horizontal",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        ext_value_fn=lambda ext: _resolve_path(ext, "cashflow_all.net_cashflow_gross"),
        ext_attrs_fn=lambda ext, _c: _cf_attrs(ext, "cashflow_all"),
        entity_registry_enabled_default=False,
    ),
    ParqetSensorEntityDescription(
        key="cf_net_net",
        translation_key="cf_net_net",
        icon="mdi:swap-horizontal-bold",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        ext_value_fn=lambda ext: _resolve_path(ext, "cashflow_all.net_cashflow_net"),
        ext_attrs_fn=lambda ext, _c: _cf_attrs(ext, "cashflow_all"),
        entity_registry_enabled_default=False,
    ),
    ParqetSensorEntityDescription(
        key="cf_ex_net_gross",
        translation_key="cf_ex_net_gross",
        icon="mdi:swap-horizontal",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        ext_value_fn=lambda ext: _resolve_path(ext, "cashflow_ex.net_cashflow_gross"),
        ext_attrs_fn=lambda ext, _c: _cf_attrs(ext, "cashflow_ex"),
        entity_registry_enabled_default=False,
    ),
    ParqetSensorEntityDescription(
        key="cf_ex_net_net",
        translation_key="cf_ex_net_net",
        icon="mdi:swap-horizontal-bold",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        ext_value_fn=lambda ext: _resolve_path(ext, "cashflow_ex.net_cashflow_net"),
        ext_attrs_fn=lambda ext, _c: _cf_attrs(ext, "cashflow_ex"),
        entity_registry_enabled_default=False,
    ),
    ParqetSensorEntityDescription(
        key="cf_all_fees",
        translation_key="cf_all_fees",
        icon="mdi:cash-minus",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        ext_value_fn=lambda ext: _resolve_path(ext, "cashflow_all.fees_total"),
        ext_attrs_fn=lambda ext, _c: _cf_attrs(ext, "cashflow_all"),
        entity_registry_enabled_default=False,
    ),
    ParqetSensorEntityDescription(
        key="cf_ex_fees",
        translation_key="cf_ex_fees",
        icon="mdi:cash-minus",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        ext_value_fn=lambda ext: _resolve_path(ext, "cashflow_ex.fees_total"),
        ext_attrs_fn=lambda ext, _c: _cf_attrs(ext, "cashflow_ex"),
        entity_registry_enabled_default=False,
    ),
    ParqetSensorEntityDescription(
        key="holdings_details",
        translation_key="holdings_details",
        icon="mdi:table-large",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        ext_value_fn=lambda ext: _resolve_path(ext, "active_total_count"),
        ext_attrs_fn=_holdings_details_attrs,
        entity_registry_enabled_default=False,
    ),
    ParqetSensorEntityDescription(
        key="drawdown",
        name="Drawdown",
        icon="mdi:trending-down",
        native_unit_of_measurement="%",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        is_percentage=True,
        custom_value_fn=_drawdown_value,
    ),
]

ALL_SENSORS = CORE_SENSORS + DETAILED_SENSORS + EXTENDED_SENSORS


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ParqetConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Parqet sensor entities for every portfolio under the account."""
    runtime = entry.runtime_data
    portfolio_meta: dict[str, dict[str, str]] = entry.data.get(
        CONF_PORTFOLIO_META, {}
    )

    entities: list[SensorEntity] = []
    for portfolio_id, coordinator in runtime.coordinators.items():
        meta = portfolio_meta.get(portfolio_id, {})
        portfolio_name = meta.get("name", portfolio_id)
        currency = meta.get("currency", "EUR")
        entities.extend(
            ParqetSensor(
                coordinator,
                entry,
                description,
                portfolio_id=portfolio_id,
                portfolio_name=portfolio_name,
                currency=currency,
            )
            for description in ALL_SENSORS
        )
        for token in coordinator.exclude_tokens:
            entities.append(
                ParqetExcludedHoldingSensor(
                    coordinator,
                    entry,
                    token=token,
                    portfolio_id=portfolio_id,
                    portfolio_name=portfolio_name,
                    currency=currency,
                )
            )

    async_add_entities(entities)


class ParqetSensor(ParqetEntity, SensorEntity):
    """A Parqet portfolio sensor."""

    entity_description: ParqetSensorEntityDescription

    def __init__(
        self,
        coordinator: ParqetDataUpdateCoordinator,
        entry: ParqetConfigEntry,
        description: ParqetSensorEntityDescription,
        *,
        portfolio_id: str,
        portfolio_name: str,
        currency: str,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, entry, portfolio_id, portfolio_name)
        self.entity_description = description

        self._entry_id = entry.entry_id
        self._attr_unique_id = f"{portfolio_id}_{description.key}"
        self._attr_entity_registry_enabled_default = (
            description.entity_registry_enabled_default
        )

        if description.device_class == SensorDeviceClass.MONETARY:
            self._attr_native_unit_of_measurement = currency

    @property
    def native_value(self) -> float | int | None:
        """Return the sensor value."""
        if self.coordinator.data is None:
            return None

        desc = self.entity_description

        if desc.ext_value_fn is not None:
            if not self.coordinator.ext_data:
                return None
            return desc.ext_value_fn(self.coordinator.ext_data)

        if desc.custom_value_fn is not None:
            return desc.custom_value_fn(self.coordinator.data)

        return _resolve_path(self.coordinator.data, desc.value_path)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return extra attributes for configured sensors."""
        desc = self.entity_description
        if desc.ext_attrs_fn is not None:
            if not self.coordinator.ext_data:
                return None
            return desc.ext_attrs_fn(self.coordinator.ext_data, self.coordinator)

        if self.coordinator.data is None:
            return None
        if desc.key == "drawdown":
            return _drawdown_attrs(self.coordinator.data)
        if desc.key != "total_value":
            return None

        holdings = self.coordinator.data.get("holdings", [])
        # Top 5 holdings by current value.
        sorted_holdings = sorted(
            (h for h in holdings if not h.get("position", {}).get("isSold", False)),
            key=lambda h: h.get("position", {}).get("currentValue", 0),
            reverse=True,
        )
        total = sum(
            h.get("position", {}).get("currentValue", 0) for h in sorted_holdings
        )
        top = [
            {
                "name": h.get("asset", {}).get("name", h.get("nickname", "Unknown")),
                "value": round(h.get("position", {}).get("currentValue", 0), 2),
                "weight": round(
                    h.get("position", {}).get("currentValue", 0) / total * 100, 1
                )
                if total > 0
                else 0,
            }
            for h in sorted_holdings[:5]
        ]

        latest_chart = _latest_chart_values(self.coordinator.data)
        meta = (
            (self.coordinator.config_entry.data.get("portfolio_meta") or {}).get(
                self._portfolio_id, {}
            )
            if getattr(self.coordinator, "config_entry", None)
            else {}
        )
        return {
            "entry_id": self._entry_id,
            "portfolio_id": self._portfolio_id,
            "holdings_count": len(sorted_holdings),
            "top_holdings": top,
            "interval": self.coordinator.interval,
            "calculation_method": meta.get("calculation_method"),
            "distinct_brokers": meta.get("distinct_brokers"),
            "chart_points_count": len(_chart_points(self.coordinator.data)),
            "capital_history_latest": round(float(latest_chart["capitalHistory"]), 2)
            if isinstance(latest_chart.get("capitalHistory"), (int, float))
            else None,
            "drawdown_latest": round(float(latest_chart["drawdown"]), 2)
            if isinstance(latest_chart.get("drawdown"), (int, float))
            else None,
        }


class ParqetExcludedHoldingSensor(ParqetEntity, SensorEntity):
    """Per-position sensor for each ISIN or holding ID listed in exclude_isins."""

    _attr_icon = "mdi:filter-minus-outline"
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_suggested_display_precision = 2
    _attr_entity_registry_enabled_default = False
    _attr_translation_key = "excluded_holding"

    def __init__(
        self,
        coordinator: ParqetDataUpdateCoordinator,
        entry: ParqetConfigEntry,
        *,
        token: str,
        portfolio_id: str,
        portfolio_name: str,
        currency: str,
    ) -> None:
        """Initialize an excluded holding detail sensor."""
        super().__init__(coordinator, entry, portfolio_id, portfolio_name)
        self._token = token
        slug = sanitize_token_slug(token)
        self._attr_unique_id = f"{portfolio_id}_excl_{slug}"
        self._attr_translation_placeholders = {"token": token}
        self._attr_native_unit_of_measurement = currency

    def _record(self) -> dict[str, Any] | None:
        ext = self.coordinator.ext_data or {}
        by_tok = ext.get("excluded_by_token") or {}
        return by_tok.get(self._token)

    @property
    def native_value(self) -> float | None:
        """Return the current market value of the excluded holding."""
        rec = self._record()
        if rec is None:
            return None
        return rec.get("current_value")

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return full position and activity details for the excluded holding."""
        rec = self._record()
        if rec is None:
            return {"token": self._token, "found": False}
        ext = self.coordinator.ext_data or {}
        attrs = dict(rec)
        attrs["token"] = self._token
        attrs["found"] = True
        attrs["activities_fetched_at"] = ext.get("activities_fetched_at")
        return attrs
