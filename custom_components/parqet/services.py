"""HA services for the Parqet integration.

`parqet.get_holdings` and `parqet.get_activities` return data that is too big
for entity attributes, for use in scripts, automations and template sensors.

`parqet.dump_diagnostics` writes a snapshot of
frontend registration state + per-entry coordinator state to a persistent
notification. Users who hit "custom element doesn't exist: parqet-companion-card"
or similar loading issues can call this from Developer Tools → Services and
screenshot the notification for support, without needing to enable debug
logging or call the WebSocket API by hand.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import voluptuous as vol
from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_DEVICE_ID
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.service import async_register_admin_service

from .api import ParqetApiError, ParqetRateLimitError
from .const import DOMAIN
from .coordinator import ParqetDataUpdateCoordinator
from .frontend import CARD_JS_PATH, CARD_JS_URL, _read_manifest_version

_LOGGER = logging.getLogger(__name__)

SERVICE_DUMP_DIAGNOSTICS = "dump_diagnostics"
SERVICE_GET_HOLDINGS = "get_holdings"
SERVICE_GET_ACTIVITIES = "get_activities"

ATTR_ACTIVITY_TYPE = "activity_type"
ACTIVITY_TYPES = [
    "buy",
    "sell",
    "dividend",
    "interest",
    "transfer_in",
    "transfer_out",
    "fees_taxes",
    "deposit",
    "withdrawal",
]
# The most Parqet returns per request.
ACTIVITIES_PAGE_SIZE = 500

GET_HOLDINGS_SCHEMA = vol.Schema({vol.Required(ATTR_DEVICE_ID): cv.string})
GET_ACTIVITIES_SCHEMA = GET_HOLDINGS_SCHEMA.extend(
    {vol.Optional(ATTR_ACTIVITY_TYPE): vol.All(cv.ensure_list, [vol.In(ACTIVITY_TYPES)])}
)


def _collect_js_info(js_path: Path) -> dict[str, Any]:
    info: dict[str, Any] = {"path": str(js_path), "exists": js_path.exists()}
    if info["exists"]:
        stat = js_path.stat()
        info["size_bytes"] = stat.st_size
        info["mtime"] = stat.st_mtime
    return info


def _collect_lovelace_info(hass: HomeAssistant) -> dict[str, Any]:
    lovelace = hass.data.get("lovelace")
    if not lovelace:
        return {"available": False}

    if isinstance(lovelace, dict):
        mode = lovelace.get("mode")
        resources = lovelace.get("resources")
    else:
        mode = getattr(lovelace, "resource_mode", None) or getattr(lovelace, "mode", None)
        resources = getattr(lovelace, "resources", None)

    info: dict[str, Any] = {"available": True, "mode": mode}
    if resources is None or not hasattr(resources, "async_items"):
        info["resources_available"] = False
        return info

    try:
        items = list(resources.async_items())
    except Exception as exc:  # pragma: no cover - defensive
        info["resources_error"] = str(exc)
        return info

    info["total_resources"] = len(items)
    info["parqet_resources"] = [
        {"id": i.get("id"), "url": i.get("url"), "type": i.get("res_type")}
        for i in items
        if CARD_JS_URL in i.get("url", "")
    ]
    return info


def _collect_entries(hass: HomeAssistant) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for entry in hass.config_entries.async_entries(DOMAIN):
        row: dict[str, Any] = {
            "entry_id": entry.entry_id,
            "state": str(entry.state),
        }
        runtime = getattr(entry, "runtime_data", None)
        coordinators = getattr(runtime, "coordinators", None) if runtime else None
        if coordinators:
            row["coordinators"] = [
                {
                    "last_update_success": c.last_update_success,
                    "last_exception": (
                        type(c.last_exception).__name__
                        if c.last_exception is not None
                        else None
                    ),
                }
                for c in coordinators.values()
            ]
        entries.append(row)
    return entries


async def _async_dump_diagnostics(hass: HomeAssistant, _call: ServiceCall) -> None:
    """Build a diagnostics snapshot and post it as a persistent notification."""
    version = await hass.async_add_executor_job(_read_manifest_version)
    js_info = await hass.async_add_executor_job(_collect_js_info, CARD_JS_PATH)

    payload = {
        "version": version,
        "js_url": CARD_JS_URL,
        "js": js_info,
        "lovelace": _collect_lovelace_info(hass),
        "config_entries": _collect_entries(hass),
    }

    _LOGGER.info("parqet.dump_diagnostics: %s", payload)

    persistent_notification.async_create(
        hass,
        message=f"```json\n{json.dumps(payload, indent=2, default=str)}\n```",
        title="Parqet diagnostics",
        notification_id=f"{DOMAIN}_diagnostics",
    )


def _async_get_coordinator(call: ServiceCall) -> ParqetDataUpdateCoordinator:
    """Return the coordinator of the portfolio device named in the call."""
    device = dr.async_get(call.hass).async_get(call.data[ATTR_DEVICE_ID])
    portfolio_ids = {
        identifier[1]
        for identifier in (device.identifiers if device else ())
        if identifier[0] == DOMAIN
    }
    for entry in call.hass.config_entries.async_entries(DOMAIN):
        # The sensors write their first state just before the entry counts as
        # loaded, and automations triggered by that must already get an answer.
        if entry.state not in (
            ConfigEntryState.LOADED,
            ConfigEntryState.SETUP_IN_PROGRESS,
        ):
            continue
        # Combined entries have no coordinators of their own.
        runtime = getattr(entry, "runtime_data", None)
        coordinators = getattr(runtime, "coordinators", {})
        for portfolio_id in portfolio_ids & coordinators.keys():
            return coordinators[portfolio_id]
    raise ServiceValidationError(
        translation_domain=DOMAIN, translation_key="no_portfolio_device"
    )


async def _async_get_holdings(call: ServiceCall) -> ServiceResponse:
    """Return the holdings from the last update, without a Parqet request."""
    coordinator = _async_get_coordinator(call)
    if not coordinator.last_update_success:
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="holdings_unavailable"
        )
    return {
        "currency": coordinator.currency,
        "interval": coordinator.interval,
        "holdings": coordinator.data.get("holdings") or [],
    }


async def _async_get_activities(call: ServiceCall) -> ServiceResponse:
    """Return all activities, following Parqet's pages until the last one."""
    coordinator = _async_get_coordinator(call)
    activities: list[dict[str, Any]] = []
    cursor: str | None = None
    try:
        while True:
            page = await coordinator.api.async_get_activities(
                coordinator.portfolio_id,
                activity_type=call.data.get(ATTR_ACTIVITY_TYPE),
                limit=ACTIVITIES_PAGE_SIZE,
                cursor=cursor,
            )
            activities.extend(page.get("activities") or [])
            previous, cursor = cursor, page.get("cursor")
            if not cursor or cursor == previous:
                break
    except ParqetRateLimitError as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="rate_limited",
            translation_placeholders={"seconds": str(err.retry_after)},
        ) from err
    except ParqetApiError as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="activities_failed"
        ) from err
    return {"activities": activities}


@callback
def async_register_services(hass: HomeAssistant) -> None:
    """Register Parqet services. Safe to call multiple times."""
    if hass.services.has_service(DOMAIN, SERVICE_DUMP_DIAGNOSTICS):
        return

    async def _handler(call: ServiceCall) -> None:
        await _async_dump_diagnostics(hass, call)

    hass.services.async_register(DOMAIN, SERVICE_DUMP_DIAGNOSTICS, _handler)
    # Admin only, like the WebSocket commands that return the same data.
    async_register_admin_service(
        hass,
        DOMAIN,
        SERVICE_GET_HOLDINGS,
        _async_get_holdings,
        GET_HOLDINGS_SCHEMA,
        SupportsResponse.ONLY,
    )
    async_register_admin_service(
        hass,
        DOMAIN,
        SERVICE_GET_ACTIVITIES,
        _async_get_activities,
        GET_ACTIVITIES_SCHEMA,
        SupportsResponse.ONLY,
    )
