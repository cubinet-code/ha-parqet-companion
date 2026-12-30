"""Tests for Parqet diagnostics."""

from __future__ import annotations

import json

from homeassistant.components.diagnostics import REDACTED
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry

from custom_components.parqet import ParqetCombinedRuntime
from custom_components.parqet.const import (
    COMBINED_UNIQUE_ID,
    CONF_CURRENCY,
    CONF_ENTRY_TYPE,
    CONF_SOURCE_ENTRY_IDS,
    DOMAIN,
    ENTRY_TYPE_COMBINED,
)
from custom_components.parqet.diagnostics import async_get_config_entry_diagnostics

from .conftest import MOCK_PORTFOLIO_ID, MOCK_PORTFOLIO_NAME, MOCK_USER_ID


async def test_diagnostics_structure(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
) -> None:
    """Diagnostics has account-level metadata plus per-portfolio breakdown."""
    diag = await async_get_config_entry_diagnostics(hass, init_integration)

    assert "config_entry_data" in diag
    assert "config_entry_options" in diag
    assert "portfolios" in diag

    assert len(diag["portfolios"]) == 1
    portfolio = diag["portfolios"][0]
    assert "data" in portfolio
    assert "last_update_success" in portfolio
    assert "update_interval" in portfolio


async def test_diagnostics_redacts_token(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
) -> None:
    """Diagnostics redacts the OAuth token from the account-level data."""
    diag = await async_get_config_entry_diagnostics(hass, init_integration)

    assert diag["config_entry_data"]["token"] == REDACTED


async def test_diagnostics_reveal_no_portfolio_details(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
) -> None:
    """Names, IDs and amounts stay out of a file people post in public issues."""
    data = init_integration.runtime_data.coordinators[MOCK_PORTFOLIO_ID].data
    data = {**data, "newApiField": {"owner": "Jane Doe", "missing": None}}
    init_integration.runtime_data.coordinators[MOCK_PORTFOLIO_ID].data = data

    diag = await async_get_config_entry_diagnostics(hass, init_integration)

    dump = json.dumps(diag)
    for private in (
        MOCK_PORTFOLIO_ID,
        MOCK_PORTFOLIO_NAME,
        MOCK_USER_ID,
        "Test Stock",
        "holding_1",
        "Jane Doe",
        str(data["performance"]["valuation"]["atIntervalEnd"]),
        str(data["holdings"][0]["position"]["currentValue"]),
    ):
        assert private not in dump


async def test_diagnostics_keep_what_debugging_needs(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
) -> None:
    """Structure, nulls, flags, asset types and the currency remain visible."""
    diag = await async_get_config_entry_diagnostics(hass, init_integration)

    portfolio = diag["portfolios"][0]
    assert portfolio["currency"] == "EUR"
    holding = portfolio["data"]["holdings"][0]
    assert holding["asset"] == {"name": REDACTED, "type": "stock"}
    assert holding["logo"] is None
    assert holding["position"]["isSold"] is False
    assert portfolio["data"]["netAllocations"]["positive"]["holdings"] == "2 holdings"
    assert portfolio["data"]["performance"]["kpis"]["inInterval"]["xirr"] == REDACTED


async def test_diagnostics_of_unmigrated_entry_reveal_no_portfolio(
    hass: HomeAssistant,
) -> None:
    """A stuck v0.3 entry is a likely thing to report, so it must be safe too."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=1,
        data={"token": {}, "portfolio_id": "secret_id", "portfolio_name": "Savings"},
    )
    entry.add_to_hass(hass)

    dump = json.dumps(await async_get_config_entry_diagnostics(hass, entry))

    assert "secret_id" not in dump
    assert "Savings" not in dump


async def test_diagnostics_coordinator_success(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
) -> None:
    """Diagnostics reports each portfolio's coordinator update interval/success."""
    diag = await async_get_config_entry_diagnostics(hass, init_integration)

    portfolio = diag["portfolios"][0]
    assert portfolio["last_update_success"] is True
    assert "0:15:00" in portfolio["update_interval"]


async def test_diagnostics_for_combined_entry(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
) -> None:
    """The Combined entry owns no coordinators, so diagnostics must not raise."""
    combined = MockConfigEntry(
        domain=DOMAIN,
        title="Parqet Combined",
        unique_id=COMBINED_UNIQUE_ID,
        version=2,
        minor_version=1,
        data={
            CONF_ENTRY_TYPE: ENTRY_TYPE_COMBINED,
            CONF_SOURCE_ENTRY_IDS: [init_integration.entry_id, "second_entry"],
            CONF_CURRENCY: "EUR",
        },
    )
    combined.add_to_hass(hass)
    combined.runtime_data = ParqetCombinedRuntime()

    diag = await async_get_config_entry_diagnostics(hass, combined)

    assert diag["portfolios"] == []
    assert diag["config_entry_data"][CONF_ENTRY_TYPE] == ENTRY_TYPE_COMBINED
