"""Tests for the per-account total sensors (#9)."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.parqet.api import ParqetApiClient, ParqetConnectionError
from custom_components.parqet.const import (
    CONF_PORTFOLIO_IDS,
    CONF_PORTFOLIO_META,
    DOMAIN,
)

TOTAL = "sensor.parqet_account_total_value"
# What one unit of each currency is worth in EUR for the fake API.
RATES = {"EUR": 1.0, "USD": 0.5}
VALUES_EUR = {"p1": 100.0, "p2": 200.0, "p3": 50.0}


def _performance(ids: list[str], _interval: str, currency: str) -> dict[str, Any]:
    """Answer like Parqet: add up the portfolios and convert the amounts."""
    values = [VALUES_EUR[pid] / RATES[currency] for pid in ids]
    return {
        "performance": {"valuation": {"atIntervalEnd": sum(values)}},
        "holdings": [
            {
                "id": f"h-{pid}",
                "asset": {"name": pid},
                "position": {"currentValue": value, "isSold": False},
            }
            for pid, value in zip(ids, values, strict=True)
        ],
    }


@pytest.fixture
def api() -> AsyncMock:
    """Return a fake API that supports several portfolios and currencies."""
    client = AsyncMock(spec=ParqetApiClient)
    client.async_get_performance.side_effect = _performance
    return client


async def _setup(
    hass: HomeAssistant,
    api: AsyncMock,
    currencies: dict[str, str],
    entry: MockConfigEntry | None = None,
) -> MockConfigEntry:
    """Set up (or reload) an account tracking one portfolio per given currency."""
    data = {
        **(entry.data if entry else {}),
        "auth_implementation": "parqet",
        "token": {"access_token": "x", "expires_at": 99999999999},
        "user_id": "user",
        CONF_PORTFOLIO_IDS: list(currencies),
        CONF_PORTFOLIO_META: {
            pid: {"name": f"Portfolio {pid}", "currency": currency}
            for pid, currency in currencies.items()
        },
    }
    api.async_list_portfolios.return_value = [{"id": pid} for pid in currencies]
    hass.http = MagicMock()
    with (
        patch("custom_components.parqet.async_setup", return_value=True),
        patch("homeassistant.components.http.async_setup", return_value=True),
        patch("homeassistant.setup.async_process_deps_reqs"),
        patch("homeassistant.setup._async_process_dependencies", return_value=[]),
        patch(
            "custom_components.parqet.config_entry_oauth2_flow"
            ".async_get_config_entry_implementation"
        ),
        patch(
            "custom_components.parqet.config_entry_oauth2_flow.OAuth2Session",
            return_value=AsyncMock(token={"access_token": "x"}),
        ),
        patch("custom_components.parqet.aiohttp_client.async_get_clientsession"),
        patch("custom_components.parqet.ParqetApiClient", return_value=api),
    ):
        if entry is None:
            entry = MockConfigEntry(
                domain=DOMAIN,
                title="My portfolios",
                data=data,
                unique_id="user",
                version=2,
                minor_version=1,
            )
            entry.add_to_hass(hass)
            await hass.config_entries.async_setup(entry.entry_id)
        else:
            hass.config_entries.async_update_entry(entry, data=data)
            await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    return entry


async def test_same_currency_is_summed_without_extra_requests(
    hass: HomeAssistant, api: AsyncMock
) -> None:
    """The portfolios are polled anyway, so their total must cost nothing."""
    entry = await _setup(hass, api, {"p1": "EUR", "p2": "EUR"})

    state = hass.states.get(TOTAL)
    assert state.state == "300.0"
    assert state.attributes["unit_of_measurement"] == "EUR"
    assert state.attributes["portfolio_count"] == 2
    assert state.attributes["entry_id"] == entry.entry_id
    assert [h["name"] for h in state.attributes["top_holdings"]] == ["p2", "p1"]
    assert api.async_get_performance.await_count == 2


async def test_mixed_currencies_are_converted_by_parqet(
    hass: HomeAssistant, api: AsyncMock
) -> None:
    """Adding USD to EUR amounts would be wrong, so Parqet has to convert."""
    await _setup(hass, api, {"p1": "EUR", "p2": "EUR", "p3": "USD"})

    usd = hass.states.get("sensor.portfolio_p3_total_value")
    assert (usd.state, usd.attributes["unit_of_measurement"]) == ("100.0", "USD")

    state = hass.states.get(TOTAL)
    assert (state.state, state.attributes["unit_of_measurement"]) == ("350.0", "EUR")
    assert state.attributes["portfolio_count"] == 3
    assert api.async_get_performance.await_count == 4
    api.async_get_performance.assert_awaited_with(["p1", "p2", "p3"], "max", "EUR")


async def test_total_keeps_its_currency_when_the_majority_changes(
    hass: HomeAssistant, api: AsyncMock
) -> None:
    """A new unit would stop the long-term statistics of the total."""
    entry = await _setup(hass, api, {"p1": "EUR", "p2": "USD"})
    assert hass.states.get(TOTAL).attributes["unit_of_measurement"] == "EUR"

    await _setup(hass, api, {"p1": "EUR", "p2": "USD", "p3": "USD"}, entry)
    assert hass.states.get(TOTAL).attributes["unit_of_measurement"] == "EUR"

    # Nothing is in EUR any more, so there is no reason to keep it.
    await _setup(hass, api, {"p2": "USD", "p3": "USD"}, entry)
    assert hass.states.get(TOTAL).attributes["unit_of_measurement"] == "USD"


async def test_large_mixed_accounts_respect_the_request_limit(
    hass: HomeAssistant, api: AsyncMock
) -> None:
    """Parqet accepts at most 25 portfolios per request."""
    currencies = {f"q{i}": "EUR" for i in range(25)} | {"p3": "USD"}
    with patch.dict(VALUES_EUR, {f"q{i}": 1.0 for i in range(25)}):
        await _setup(hass, api, currencies)

    assert max(len(c.args[0]) for c in api.async_get_performance.await_args_list) == 25
    state = hass.states.get(TOTAL)
    assert (state.state, state.attributes["portfolio_count"]) == ("75.0", 26)


async def test_total_follows_updates_and_is_never_partial(
    hass: HomeAssistant, api: AsyncMock
) -> None:
    """A portfolio that cannot be fetched must not shrink the total."""
    entry = await _setup(hass, api, {"p1": "EUR", "p2": "EUR"})
    coordinator = entry.runtime_data.coordinators["p1"]

    api.async_get_performance.side_effect = ParqetConnectionError("down")
    await coordinator.async_refresh()
    assert hass.states.get(TOTAL).state == "unavailable"

    api.async_get_performance.side_effect = lambda *_: {
        "performance": {"valuation": {"atIntervalEnd": 150.0}}
    }
    await coordinator.async_refresh()
    assert hass.states.get(TOTAL).state == "350.0"


async def test_failing_total_request_does_not_block_the_portfolios(
    hass: HomeAssistant, api: AsyncMock
) -> None:
    """The extra request for mixed currencies is optional during setup."""

    def fail_total(ids: list[str], interval: str, currency: str) -> dict[str, Any]:
        if len(ids) > 1:
            raise ParqetConnectionError("down")
        return _performance(ids, interval, currency)

    api.async_get_performance.side_effect = fail_total
    await _setup(hass, api, {"p1": "EUR", "p3": "USD"})

    assert hass.states.get("sensor.portfolio_p1_total_value").state == "100.0"
    assert hass.states.get(TOTAL).state == "unavailable"


async def test_total_is_removed_when_one_portfolio_is_left(
    hass: HomeAssistant, api: AsyncMock
) -> None:
    """A total of one portfolio is a duplicate and must not linger."""
    entry = await _setup(hass, api, {"p1": "EUR", "p2": "EUR"})
    assert er.async_get(hass).async_get(TOTAL) is not None

    await _setup(hass, api, {"p1": "EUR"}, entry)

    assert er.async_get(hass).async_get(TOTAL) is None
    assert hass.states.get(TOTAL) is None
    names = {
        d.name
        for d in dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    }
    assert "Parqet Account" not in names


async def test_total_skips_percentages(hass: HomeAssistant, api: AsyncMock) -> None:
    """XIRR and TTWROR cannot be added up."""
    entry = await _setup(hass, api, {"p1": "EUR", "p2": "EUR"})
    unique_ids = {
        e.unique_id
        for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    }
    prefix = f"account_total_{entry.entry_id}_"
    assert f"{prefix}total_value" in unique_ids
    assert not {f"{prefix}xirr", f"{prefix}ttwror"} & unique_ids
