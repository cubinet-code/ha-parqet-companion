"""Tests for the sensors that leave out holdings picked in the options."""

from __future__ import annotations

import json
from copy import deepcopy
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.parqet.const import (
    CONF_EXCLUDED_HOLDINGS,
    CONF_INTERVAL,
    CONF_SCAN_INTERVAL,
    DOMAIN,
)
from custom_components.parqet.diagnostics import async_get_config_entry_diagnostics
from custom_components.parqet.sensor import (
    AGGREGATE_SENSORS,
    ALL_SENSORS,
    EXCLUSION_SENSORS,
    _value_without_excluded,
)

from .conftest import MOCK_PERFORMANCE, MOCK_PORTFOLIO_ID

BASE_OPTIONS = {CONF_INTERVAL: "max", CONF_SCAN_INTERVAL: 15}


def _holding(
    holding_id: str,
    value: float,
    *,
    asset_type: str = "security",
    unrealized: float = 0,
    realized: float = 0,
    dividends: float | None = 0,
    fees: float = 0,
    taxes: float = 0,
    leftover: float = 0,
    locked: bool = False,
) -> dict[str, Any]:
    asset = {"type": asset_type}
    if asset_type != "cash":
        asset |= {"name": f"Name {holding_id}", "isin": f"ISIN-{holding_id}"}
    return {
        "id": holding_id,
        "nickname": None,
        "isLocked": locked,
        "asset": asset,
        "position": {"currentValue": value, "isSold": value == 0},
        "performance": {
            "valuation": {"atIntervalStart": 0, "atIntervalEnd": value},
            "unrealizedGains": {
                "inInterval": {
                    "gainGross": unrealized,
                    "gainNet": unrealized - fees + leftover,
                }
            },
            "realizedGains": {
                "inInterval": {"gainGross": realized, "gainNet": realized - taxes}
            },
            "fees": {"inInterval": {"fees": fees}},
            "taxes": {"inInterval": {"taxes": taxes}},
            "dividends": None
            if dividends is None
            else {"inInterval": {"gainGross": dividends}},
        },
    }


# The cash account repeats the figures of the securities and adds an account fee
# of 5. Parqet reports a meaningless net unrealized gain for the sold holding.
HOLDINGS = [
    _holding("etf", 1100, unrealized=100, dividends=20, fees=2),
    _holding("etp", 500, unrealized=100, realized=50, fees=3, taxes=4),
    _holding("sold", 0, realized=30, dividends=None, taxes=1, leftover=-20000),
    _holding("cash", 600, asset_type="cash", realized=80, dividends=20, fees=10, taxes=5),
    _holding("locked", 1, unrealized=-1, realized=-1, dividends=-1, fees=-1, locked=True),
]
PAYLOAD = {
    "holdings": HOLDINGS,
    "performance": {
        "fees": {"inInterval": {"fees": 10}},
        "taxes": {"inInterval": {"taxes": 5}},
    },
}


def _values(data: dict[str, Any], excluded: set[str]) -> dict[str, float | None]:
    return {
        description.key.removesuffix("_without_excluded"): _value_without_excluded(
            data, excluded, description.value_path
        )
        for description in EXCLUSION_SENSORS
    }


def test_cash_locked_and_excluded_holdings_are_left_out() -> None:
    """An excluded holding must not come back through the cash account."""
    assert _values(PAYLOAD, {"etp"}) == {
        "total_value": 1100,
        "unrealized_gain": 100,
        "unrealized_gain_net": 98,
        "realized_gain": 30,
        "realized_gain_net": 29,
        "dividends": 20,
        "fees": 7,
        "taxes": 1,
    }


def test_costs_start_from_the_portfolio_total() -> None:
    """Account fees stay in; the share of a locked holding is not known."""
    assert _values(PAYLOAD, {"locked"})["fees"] is None
    assert _values(PAYLOAD, {"locked"})["total_value"] == 1600
    assert _values(PAYLOAD, {"deleted"})["fees"] == 10
    assert _values({"holdings": HOLDINGS}, {"etp"})["fees"] is None


def test_values_without_usable_holdings() -> None:
    """Missing data is unknown; no dividends or nothing left means zero."""
    assert set(_values({}, {"etp"}).values()) == {None}
    assert set(_values({"holdings": [{"id": "x"}]}, {"etp"}).values()) == {None}
    nothing_left = {"holdings": HOLDINGS[1:2], "performance": HOLDINGS[1]["performance"]}
    assert set(_values(nothing_left, {"etp"}).values()) == {0}
    assert _values({"holdings": HOLDINGS[1:3]}, {"etp"})["dividends"] == 0


def test_new_sensors_cannot_be_mistaken_for_existing_ones() -> None:
    """The cards match sensors by the end of the unique ID; totals use the lists."""
    for description in EXCLUSION_SENSORS:
        assert description not in ALL_SENSORS
        assert description not in AGGREGATE_SENSORS
        assert not any(
            description.key.endswith(existing.key) for existing in ALL_SENSORS
        )


@pytest.fixture
def excluded_holdings() -> dict[str, list[str]]:
    """Holdings excluded before the integration is set up."""
    return {MOCK_PORTFOLIO_ID: ["etp"]}


@pytest.fixture
def mock_config_entry(
    mock_config_entry: MockConfigEntry,
    hass: HomeAssistant,
    mock_parqet_api: AsyncMock,
    excluded_holdings: dict[str, list[str]],
) -> MockConfigEntry:
    """Use the holdings above and preset the option."""
    payload = deepcopy(MOCK_PERFORMANCE)
    payload["holdings"] = deepcopy(HOLDINGS)
    mock_parqet_api.async_get_performance.return_value = payload
    if excluded_holdings:
        hass.config_entries.async_update_entry(
            mock_config_entry,
            options={**BASE_OPTIONS, CONF_EXCLUDED_HOLDINGS: excluded_holdings},
        )
    return mock_config_entry


def _sensor_keys(hass: HomeAssistant, entry: MockConfigEntry) -> set[str]:
    return {
        entity.unique_id.removeprefix(f"{MOCK_PORTFOLIO_ID}_")
        for entity in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
        if entity.domain == "sensor"
    }


EXISTING_KEYS = {description.key for description in ALL_SENSORS}
EXTRA_KEYS = {description.key for description in EXCLUSION_SENSORS}


@pytest.mark.parametrize("excluded_holdings", [{}])
async def test_nothing_changes_without_a_selection(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """Users who exclude nothing get exactly the sensors they had."""
    assert _sensor_keys(hass, init_integration) == EXISTING_KEYS


@pytest.fixture
def leftover_sensors(hass: HomeAssistant, mock_config_entry: MockConfigEntry) -> None:
    """Register the extra sensors as if holdings had been excluded before."""
    for key in EXTRA_KEYS:
        er.async_get(hass).async_get_or_create(
            "sensor",
            DOMAIN,
            f"{MOCK_PORTFOLIO_ID}_{key}",
            config_entry=mock_config_entry,
        )


@pytest.mark.parametrize("excluded_holdings", [{}])
async def test_sensors_disappear_once_nothing_is_excluded(
    hass: HomeAssistant, leftover_sensors: None, init_integration: MockConfigEntry
) -> None:
    """Clearing the selection must not leave unavailable sensors behind."""
    assert _sensor_keys(hass, init_integration) == EXISTING_KEYS


@pytest.mark.parametrize("excluded_holdings", [{"other_portfolio": ["etp"]}])
async def test_other_portfolios_get_no_sensors(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """Only portfolios that contain an excluded holding are affected."""
    assert _sensor_keys(hass, init_integration) == EXISTING_KEYS


async def test_selection_adds_sensors_and_keeps_the_existing_ones(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """The extra sensors appear next to unchanged figures."""
    assert _sensor_keys(hass, init_integration) == EXISTING_KEYS | EXTRA_KEYS

    def state(key: str) -> Any:
        entity_id = er.async_get(hass).async_get_entity_id(
            "sensor", DOMAIN, f"{MOCK_PORTFOLIO_ID}_{key}"
        )
        return hass.states.get(entity_id)

    assert float(state("total_value").state) == 11000.50
    assert float(state("realized_gain").state) == 2500.75
    extra = state("total_value_without_excluded")
    assert float(extra.state) == 1100
    assert extra.attributes["unit_of_measurement"] == "EUR"
    assert "portfolio_id" not in extra.attributes
    assert float(state("realized_gain_without_excluded").state) == 30


def _field(result: dict[str, Any]) -> tuple[Any, Any] | None:
    for marker, selector in result["data_schema"].schema.items():
        if marker == CONF_EXCLUDED_HOLDINGS:
            return marker, selector
    return None


async def test_options_offer_holdings_by_name_and_can_be_cleared(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """An emptied field must not bring the old selection back."""
    entry = init_integration
    result = await hass.config_entries.options.async_init(entry.entry_id)
    marker, selector = _field(result)
    assert marker.description == {"suggested_value": ["etp"]}
    assert selector.config["options"] == [
        {"value": "etf", "label": "Name etf (ISIN-etf)"},
        {"value": "etp", "label": "Name etp (ISIN-etp)"},
        {"value": "locked", "label": "Name locked (ISIN-locked)"},
        {"value": "sold", "label": "Name sold (ISIN-sold)"},
    ]

    # The frontend leaves an emptied optional field out of the submitted data.
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], user_input=dict(BASE_OPTIONS)
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert CONF_EXCLUDED_HOLDINGS not in entry.options


@pytest.mark.parametrize("submitted", [["etp", "deleted"], ["etp"]])
@pytest.mark.parametrize(
    "excluded_holdings",
    [{MOCK_PORTFOLIO_ID: ["etp", "deleted"], "untracked": ["other"]}],
)
async def test_options_keep_missing_holdings_until_deselected(
    hass: HomeAssistant, init_integration: MockConfigEntry, submitted: list[str]
) -> None:
    """Only the user removes a holding, also when Parqet stopped sending it."""
    result = await hass.config_entries.options.async_init(init_integration.entry_id)
    marker, _selector = _field(result)
    suggested = marker.description["suggested_value"]
    assert set(suggested) == {"etp", "deleted"}

    await hass.config_entries.options.async_configure(
        result["flow_id"],
        user_input={**BASE_OPTIONS, CONF_EXCLUDED_HOLDINGS: submitted},
    )
    await hass.async_block_till_done()
    assert init_integration.options[CONF_EXCLUDED_HOLDINGS] == {
        MOCK_PORTFOLIO_ID: submitted,
        "untracked": ["other"],
    }


@pytest.mark.parametrize("excluded_holdings", [{MOCK_PORTFOLIO_ID: ["deleted"]}])
async def test_sensors_survive_a_holding_missing_from_the_response(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """Only the user's choice removes sensors that dashboards may rely on."""
    assert _sensor_keys(hass, init_integration) == EXISTING_KEYS | EXTRA_KEYS


@pytest.mark.parametrize("excluded_holdings", [{}])
async def test_options_tell_similar_holdings_apart(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """The same security twice, and assets that have no name of their own."""
    coordinator = init_integration.runtime_data.coordinators[MOCK_PORTFOLIO_ID]
    twin = {**_holding("twin", 200), "asset": HOLDINGS[0]["asset"]}
    first = {**HOLDINGS[0], "earliestActivityDate": "2024-01-15T00:00:00Z"}
    twin["earliestActivityDate"] = "2025-02-01"
    house = {**_holding("house", 9), "asset": {"type": "real_estate"}}
    unnamed = _holding("unnamed", 7)
    unnamed["asset"]["name"] = unnamed["asset"]["isin"]
    coordinator.data = {**coordinator.data, "holdings": [first, twin, house, unnamed]}

    result = await hass.config_entries.options.async_init(init_integration.entry_id)
    _marker, selector = _field(result)
    assert [option["label"] for option in selector.config["options"]] == [
        "ISIN-unnamed",
        "Name etf (ISIN-etf), 1100.00 EUR, 2024-01-15",
        "Name etf (ISIN-etf), 200.00 EUR, 2025-02-01",
        "Real estate",
    ]


async def test_options_keep_the_selection_while_parqet_is_unreachable(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """Without data the field is hidden, which must not clear the selection."""
    assert await hass.config_entries.async_unload(init_integration.entry_id)
    assert init_integration.state is ConfigEntryState.NOT_LOADED

    result = await hass.config_entries.options.async_init(init_integration.entry_id)
    assert _field(result) is None
    await hass.config_entries.options.async_configure(
        result["flow_id"], user_input={**BASE_OPTIONS, CONF_SCAN_INTERVAL: 30}
    )
    await hass.async_block_till_done()
    assert init_integration.options[CONF_SCAN_INTERVAL] == 30
    assert init_integration.options[CONF_EXCLUDED_HOLDINGS] == {
        MOCK_PORTFOLIO_ID: ["etp"]
    }


async def test_diagnostics_hide_the_excluded_holdings(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """Holding IDs are private, the other options are needed for debugging."""
    diag = await async_get_config_entry_diagnostics(hass, init_integration)
    assert diag["config_entry_options"][CONF_INTERVAL] == "max"
    assert '"etp"' not in json.dumps(diag)
