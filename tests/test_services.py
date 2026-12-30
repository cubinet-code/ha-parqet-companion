"""Tests for the Parqet actions."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, call, patch

import pytest
import voluptuous as vol
import yaml
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import (
    HomeAssistantError,
    ServiceValidationError,
    Unauthorized,
)
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant.common import MockConfigEntry

from custom_components.parqet.api import ParqetConnectionError, ParqetRateLimitError
from custom_components.parqet.const import DOMAIN
from custom_components.parqet.frontend import CARD_JS_PATH
from custom_components.parqet.services import (
    ACTIVITY_TYPES,
    SERVICE_DUMP_DIAGNOSTICS,
    async_register_services,
)

from .conftest import MOCK_PERFORMANCE, MOCK_PORTFOLIO_ID


async def test_async_register_services_registers_dump_diagnostics(
    hass: HomeAssistant,
) -> None:
    """Calling async_register_services must expose parqet.dump_diagnostics."""
    async_register_services(hass)
    assert hass.services.has_service(DOMAIN, SERVICE_DUMP_DIAGNOSTICS)


async def test_async_register_services_is_idempotent(hass: HomeAssistant) -> None:
    """Calling twice must not raise — guards against repeated async_setup runs."""
    async_register_services(hass)
    async_register_services(hass)
    assert hass.services.has_service(DOMAIN, SERVICE_DUMP_DIAGNOSTICS)


async def test_dump_diagnostics_creates_persistent_notification(
    hass: HomeAssistant,
) -> None:
    """Calling the service must post a notification with diagnostics JSON."""
    async_register_services(hass)

    with patch(
        "custom_components.parqet.services.persistent_notification.async_create"
    ) as create:
        await hass.services.async_call(
            DOMAIN, SERVICE_DUMP_DIAGNOSTICS, {}, blocking=True
        )

    create.assert_called_once()
    kwargs = create.call_args.kwargs
    assert kwargs["title"] == "Parqet diagnostics"
    assert kwargs["notification_id"] == f"{DOMAIN}_diagnostics"
    message = kwargs["message"]
    assert '"version"' in message
    assert '"js_url"' in message
    assert '"config_entries"' in message


async def test_dump_diagnostics_reveals_no_account_details(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
) -> None:
    """The notification is meant for screenshots, so it must not name anyone."""
    hass.config_entries.async_update_entry(
        init_integration, title="Savings (jane@example.com)"
    )
    async_register_services(hass)

    with patch(
        "custom_components.parqet.services.persistent_notification.async_create"
    ) as create:
        await hass.services.async_call(
            DOMAIN, SERVICE_DUMP_DIAGNOSTICS, {}, blocking=True
        )

    message = create.call_args.kwargs["message"]
    assert init_integration.entry_id in message
    assert '"last_update_success": true' in message
    assert "jane@example.com" not in message
    assert MOCK_PORTFOLIO_ID not in message


async def _call(
    hass: HomeAssistant, action: str, context: Context | None = None, **data: Any
) -> Any:
    """Call an action for the test portfolio and return its response."""
    async_register_services(hass)
    if "device_id" not in data:
        entry = hass.config_entries.async_entries(DOMAIN)[0]
        [device] = dr.async_entries_for_config_entry(
            dr.async_get(hass), entry.entry_id
        )
        data["device_id"] = device.id
    return await hass.services.async_call(
        DOMAIN, action, data, blocking=True, return_response=True, context=context
    )


async def test_get_holdings_uses_the_last_update(
    hass: HomeAssistant, init_integration: MockConfigEntry, mock_parqet_api: AsyncMock
) -> None:
    """Asking for holdings must not cost a Parqet request."""
    mock_parqet_api.async_get_performance.reset_mock()
    assert await _call(hass, "get_holdings") == {
        "currency": "EUR",
        "interval": "max",
        "holdings": MOCK_PERFORMANCE["holdings"],
    }
    mock_parqet_api.async_get_performance.assert_not_called()


async def test_get_holdings_fails_after_a_failed_update(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """Outdated holdings must not pass as current ones."""
    coordinator = init_integration.runtime_data.coordinators[MOCK_PORTFOLIO_ID]
    coordinator.last_update_success = False
    with pytest.raises(HomeAssistantError) as err:
        await _call(hass, "get_holdings")
    assert err.value.translation_key == "holdings_unavailable"


async def test_get_holdings_works_as_soon_as_the_sensors_do(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """Sensors trigger automations shortly before the entry counts as loaded."""
    init_integration.mock_state(hass, ConfigEntryState.SETUP_IN_PROGRESS)
    assert (await _call(hass, "get_holdings"))["holdings"]
    init_integration.mock_state(hass, ConfigEntryState.LOADED)


async def test_get_activities_follows_every_page(
    hass: HomeAssistant, init_integration: MockConfigEntry, mock_parqet_api: AsyncMock
) -> None:
    """A long history must not be cut off without notice."""
    mock_parqet_api.async_get_activities.reset_mock()
    mock_parqet_api.async_get_activities.side_effect = [
        {"activities": [{"id": "a"}], "cursor": "next"},
        {"activities": [{"id": "b"}], "cursor": None},
    ]
    assert await _call(hass, "get_activities", activity_type="deposit") == {
        "activities": [{"id": "a"}, {"id": "b"}]
    }
    assert mock_parqet_api.async_get_activities.call_args_list == [
        call(MOCK_PORTFOLIO_ID, activity_type=["deposit"], limit=500, cursor=cursor)
        for cursor in (None, "next")
    ]


@pytest.mark.parametrize(
    ("error", "key"),
    [
        (ParqetRateLimitError(42), "rate_limited"),
        (ParqetConnectionError("down"), "activities_failed"),
    ],
)
async def test_get_activities_never_returns_a_partial_history(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    mock_parqet_api: AsyncMock,
    error: Exception,
    key: str,
) -> None:
    """An error on a later page fails the whole call."""
    mock_parqet_api.async_get_activities.side_effect = [
        {"activities": [{"id": "a"}], "cursor": "next"},
        error,
    ]
    with pytest.raises(HomeAssistantError) as err:
        await _call(hass, "get_activities")
    assert err.value.translation_key == key


async def test_data_actions_reject_wrong_input(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """Unknown devices, unloaded entries and unknown types are refused."""
    with pytest.raises(ServiceValidationError):
        await _call(hass, "get_holdings", device_id="unknown")
    with pytest.raises(vol.Invalid):
        await _call(hass, "get_activities", activity_type="gift")
    assert await hass.config_entries.async_unload(init_integration.entry_id)
    with pytest.raises(ServiceValidationError):
        await _call(hass, "get_holdings")


@pytest.mark.parametrize("action", ["get_holdings", "get_activities"])
async def test_data_actions_need_an_admin(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    hass_read_only_user: Any,
    action: str,
) -> None:
    """The same data needs an admin over the WebSocket API."""
    with pytest.raises(Unauthorized):
        await _call(hass, action, Context(user_id=hass_read_only_user.id))


def test_activity_types_match_the_action_form() -> None:
    """The form must offer exactly the types the action accepts."""
    path = CARD_JS_PATH.parents[1] / "services.yaml"
    fields = yaml.safe_load(path.read_text())["get_activities"]["fields"]
    assert fields["activity_type"]["selector"]["select"]["options"] == ACTIVITY_TYPES
