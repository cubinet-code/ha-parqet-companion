"""The Parqet integration.

One ConfigEntry per Parqet account; portfolios are devices under that entry.
All portfolios share a single OAuth2Session so token refresh is atomic
(see Issue #6).
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any

import aiohttp
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    ConfigEntryError,
    ConfigEntryNotReady,
)
from homeassistant.helpers import aiohttp_client, config_entry_oauth2_flow
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send

from .api import (
    ParqetApiClient,
    ParqetApiError,
    ParqetAuthError,
    ParqetConnectionError,
    is_token_endpoint_reauth_error,
)
from .const import (
    ACCOUNT_TOTAL_PREFIX,
    COMBINED_UNIQUE_ID,
    CONF_ENTRY_TYPE,
    CONF_INTERVAL,
    CONF_PORTFOLIO_META,
    CONF_SCAN_INTERVAL,
    CONF_SNAPSHOT_ENABLED,
    CONF_SNAPSHOT_HOUR,
    CONF_SNAPSHOT_MINUTE,
    CONF_SNAPSHOT_WEEKDAYS_ONLY,
    CONF_TOTAL_CURRENCY,
    DEFAULT_CURRENCY,
    DEFAULT_INTERVAL,
    DEFAULT_SNAPSHOT_HOUR,
    DEFAULT_SNAPSHOT_MINUTE,
    DEFAULT_SNAPSHOT_WEEKDAYS_ONLY,
    DOMAIN,
    ENTRY_TYPE_COMBINED,
    MAX_PORTFOLIOS_PER_REQUEST,
    SIGNAL_ACCOUNTS_UPDATED,
)
from .coordinator import ParqetDataUpdateCoordinator, common_currency
from .frontend import async_register_frontend
from .migration import async_migrate_entry as async_migrate_entry
from .oauth import create_parqet_oauth_implementation
from .portfolio_sync import async_reconcile_portfolios
from .rate_limit import async_get_rate_limit_state
from .services import async_register_services
from .snapshot import SnapshotManager
from .snapshot_ws import async_register_snapshot_ws
from .websocket_api import async_register_websocket_api

_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

PLATFORMS: list[Platform] = [Platform.SENSOR, Platform.CALENDAR]
COMBINED_PLATFORMS: list[Platform] = [Platform.SENSOR]


@dataclass
class ParqetAccountRuntime:
    """Per-account runtime state shared across every portfolio.

    The single `api` instance wraps one OAuth2Session, so all coordinators
    serialize token refresh through one `_token_lock` — that is what fixes
    the multi-portfolio token-refresh race (Issue #6).
    """

    api: ParqetApiClient
    coordinators: dict[str, ParqetDataUpdateCoordinator] = field(default_factory=dict)
    snapshot_managers: dict[str, SnapshotManager] = field(default_factory=dict)
    # What the account total adds up; empty for an account with one portfolio.
    total_sources: list[ParqetDataUpdateCoordinator] = field(default_factory=list)
    # On-demand `/performance` responses keyed by (portfolio ids, interval).
    # Lives on the runtime so HA's own lifecycle invalidates it: the runtime is
    # discarded on unload and reload, and a Combined request reuses each
    # source's entry here rather than needing a second, global cache.
    performance_cache: dict[
        tuple[tuple[str, ...], str], tuple[float, dict[str, Any]]
    ] = field(default_factory=dict)
    # Cache misses for the same key share one task. Kept separate from completed
    # responses so failures are never retained as cache entries.
    performance_inflight: dict[
        tuple[tuple[str, ...], str], asyncio.Task[dict[str, Any]]
    ] = field(default_factory=dict)


@dataclass
class ParqetCombinedRuntime:
    """Runtime marker for the HA-owned Combined config entry."""


type ParqetRuntime = ParqetAccountRuntime | ParqetCombinedRuntime
type ParqetConfigEntry = ConfigEntry[ParqetRuntime]


def _migrate_combined_registry_ownership(
    hass: HomeAssistant,
    entry: ParqetConfigEntry,
) -> None:
    """Move legacy aggregate registry records to the explicit Combined entry."""
    device_registry = dr.async_get(hass)
    entity_registry = er.async_get(hass)
    identifier = (DOMAIN, COMBINED_UNIQUE_ID)
    unique_id_prefix = f"{COMBINED_UNIQUE_ID}_"

    # HA gives every config entry its own device, so a legacy aggregate device
    # that was shared between accounts shows up here once per account.
    for device in device_registry.async_get_devices(identifiers={identifier}):
        if device.config_entry_id == entry.entry_id:
            continue
        owned = device_registry.async_get_device_by_identifier(
            identifier, entry.entry_id
        )
        # Entities must change owner first: HA deletes those still belonging to
        # the old entry when their device moves or goes away.
        for registry_entry in er.async_entries_for_device(
            entity_registry, device.id, include_disabled_entities=True
        ):
            if (
                registry_entry.platform == DOMAIN
                and registry_entry.unique_id.startswith(unique_id_prefix)
            ):
                entity_registry.async_update_entity(
                    registry_entry.entity_id,
                    config_entry_id=entry.entry_id,
                    device_id=owned.id if owned else device.id,
                )
        if owned is None:
            device_registry.async_update_device(
                device.id, new_config_entry_id=entry.entry_id
            )
        else:
            device_registry.async_remove_device(device.id)


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Set up the Parqet integration."""
    config_entry_oauth2_flow.async_register_implementation(
        hass,
        DOMAIN,
        create_parqet_oauth_implementation(hass),
    )

    # Register the frontend card static path + Lovelace resource.
    await async_register_frontend(hass)

    # Register WebSocket API commands (once, not per entry).
    async_register_websocket_api(hass)
    async_register_snapshot_ws(hass)

    # Register HA services (parqet.dump_diagnostics for user-driven debugging).
    async_register_services(hass)

    return True


async def _async_account_total_sources(
    hass: HomeAssistant,
    entry: ParqetConfigEntry,
    runtime: ParqetAccountRuntime,
    interval: str,
    scan_interval_min: int | None,
) -> list[ParqetDataUpdateCoordinator]:
    """Return the coordinators whose data adds up to the account total.

    Portfolios in one currency are already polled, so summing them is free.
    Mixed currencies cannot be summed; there Parqet has to convert them, which
    costs one extra request per poll (for up to 25 portfolios).
    """
    portfolios = list(runtime.coordinators.values())
    currencies = [c.currency for c in portfolios]

    # Keep the currency for as long as a portfolio uses it: a new unit would stop
    # the long-term statistics of the total sensors.
    total_currency = entry.data.get(CONF_TOTAL_CURRENCY)
    if total_currency not in currencies:
        total_currency = common_currency(currencies)
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_TOTAL_CURRENCY: total_currency}
        )

    if set(currencies) == {total_currency}:
        return portfolios

    portfolio_ids = list(runtime.coordinators)
    totals = [
        ParqetDataUpdateCoordinator(
            hass,
            runtime.api,
            f"{ACCOUNT_TOTAL_PREFIX}{entry.entry_id}",
            "account total",
            interval,
            scan_interval_min,
            config_entry=entry,
            currency=total_currency,
            portfolio_ids=portfolio_ids[start : start + MAX_PORTFOLIOS_PER_REQUEST],
        )
        for start in range(0, len(portfolio_ids), MAX_PORTFOLIOS_PER_REQUEST)
    ]
    # Not a first refresh: a failing total must not block the portfolios.
    await asyncio.gather(*(total.async_refresh() for total in totals))
    return totals


def _remove_account_total_device(
    hass: HomeAssistant, entry: ParqetConfigEntry
) -> None:
    """Remove the total left over from when the account had more portfolios."""
    registry = dr.async_get(hass)
    device = registry.async_get_device_by_identifier(
        (DOMAIN, f"{ACCOUNT_TOTAL_PREFIX}{entry.entry_id}"), entry.entry_id
    )
    if device is not None:
        registry.async_remove_device(device.id)


async def async_setup_entry(
    hass: HomeAssistant, entry: ParqetConfigEntry
) -> bool:
    """Set up Parqet from an account or Combined config entry."""
    if entry.version < 2:
        # Still v1 after migration: the account's primary entry merges this one
        # and then removes it. Should that merge fail, HA retries this entry.
        raise ConfigEntryNotReady("Waiting to be merged into the main account entry")

    if entry.data.get(CONF_ENTRY_TYPE) == ENTRY_TYPE_COMBINED:
        _migrate_combined_registry_ownership(hass, entry)
        entry.runtime_data = ParqetCombinedRuntime()
        await hass.config_entries.async_forward_entry_setups(entry, COMBINED_PLATFORMS)
        return True

    try:
        implementation = (
            await config_entry_oauth2_flow.async_get_config_entry_implementation(
                hass, entry
            )
        )
    except ValueError as err:
        raise ConfigEntryNotReady("OAuth2 implementation not available") from err

    oauth_session = config_entry_oauth2_flow.OAuth2Session(
        hass, entry, implementation
    )

    try:
        await oauth_session.async_ensure_token_valid()
    except aiohttp.ClientError as err:
        if is_token_endpoint_reauth_error(err):
            _LOGGER.info(
                "Parqet rejected token refresh during setup (status=%s); "
                "reauth required",
                err.status,
            )
            raise ConfigEntryAuthFailed(
                f"Token refresh rejected by Parqet "
                f"({err.status}); reauth required"
            ) from err
        raise ConfigEntryNotReady(f"Failed to refresh token: {err}") from err

    session = aiohttp_client.async_get_clientsession(hass)
    api = ParqetApiClient(
        session,
        oauth_session=oauth_session,
        rate_limit=async_get_rate_limit_state(hass),
    )

    # Must run before coordinator construction so we don't build coordinators
    # for portfolios that are about to be pruned.
    try:
        portfolio_ids = await async_reconcile_portfolios(hass, entry, api)
    except ParqetAuthError as err:
        raise ConfigEntryNotReady(f"Authentication failed: {err}") from err
    except ParqetConnectionError as err:
        raise ConfigEntryNotReady(f"Cannot reach Parqet: {err}") from err
    except ParqetApiError as err:
        raise ConfigEntryNotReady(f"Parqet API error: {err}") from err

    if not portfolio_ids:
        raise ConfigEntryError(
            "All configured portfolios have been removed from your Parqet "
            "account. Reconfigure this integration to pick new portfolios, or "
            "delete it if you no longer use Parqet."
        )

    portfolio_meta: dict[str, dict[str, str]] = entry.data.get(
        CONF_PORTFOLIO_META, {}
    )
    interval = entry.options.get(CONF_INTERVAL, DEFAULT_INTERVAL)
    scan_interval_min = entry.options.get(CONF_SCAN_INTERVAL)

    runtime = ParqetAccountRuntime(api=api)
    for portfolio_id in portfolio_ids:
        meta = portfolio_meta.get(portfolio_id, {})
        runtime.coordinators[portfolio_id] = ParqetDataUpdateCoordinator(
            hass,
            api,
            portfolio_id,
            meta.get("name", portfolio_id),
            interval,
            scan_interval_min,
            config_entry=entry,
            currency=meta.get("currency", DEFAULT_CURRENCY),
        )

    # All coordinators share one OAuth2Session; refresh races are serialised by
    # its `_token_lock`. Parallelising first refresh cuts setup latency from
    # N x API round-trip to ~1.
    await asyncio.gather(
        *(c.async_config_entry_first_refresh() for c in runtime.coordinators.values())
    )

    if len(portfolio_ids) > 1:
        runtime.total_sources = await _async_account_total_sources(
            hass, entry, runtime, interval, scan_interval_min
        )
    else:
        _remove_account_total_device(hass, entry)

    entry.runtime_data = runtime

    if entry.options.get(CONF_SNAPSHOT_ENABLED, False):
        snapshot_hour = entry.options.get(
            CONF_SNAPSHOT_HOUR, DEFAULT_SNAPSHOT_HOUR
        )
        snapshot_minute = entry.options.get(
            CONF_SNAPSHOT_MINUTE, DEFAULT_SNAPSHOT_MINUTE
        )
        weekdays_only = entry.options.get(
            CONF_SNAPSHOT_WEEKDAYS_ONLY, DEFAULT_SNAPSHOT_WEEKDAYS_ONLY
        )
        _LOGGER.debug(
            "Snapshot enabled (hour=%s, minute=%s, portfolios=%s)",
            snapshot_hour, snapshot_minute, portfolio_ids,
        )
        for portfolio_id, coordinator in runtime.coordinators.items():
            try:
                snapshot_mgr = SnapshotManager(
                    hass,
                    coordinator,
                    portfolio_id,
                    snapshot_hour,
                    snapshot_minute,
                    weekdays_only=weekdays_only,
                )
                await snapshot_mgr.async_setup()
                runtime.snapshot_managers[portfolio_id] = snapshot_mgr
            except Exception:
                _LOGGER.exception(
                    "Failed to set up snapshot manager for portfolio %s",
                    portfolio_id,
                )
    else:
        _LOGGER.debug("Snapshots not enabled for %s", entry.entry_id)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    @callback
    def _notify_combined_when_loaded() -> None:
        if entry.state is ConfigEntryState.LOADED:
            async_dispatcher_send(hass, SIGNAL_ACCOUNTS_UPDATED, None)

    entry.async_on_unload(entry.async_on_state_change(_notify_combined_when_loaded))

    return True


async def async_unload_entry(
    hass: HomeAssistant, entry: ParqetConfigEntry
) -> bool:
    """Unload a Parqet config entry."""
    is_combined = entry.data.get(CONF_ENTRY_TYPE) == ENTRY_TYPE_COMBINED
    runtime = entry.runtime_data
    if isinstance(runtime, ParqetAccountRuntime):
        inflight = set(runtime.performance_inflight.values())
        runtime.performance_inflight.clear()
        for task in inflight:
            task.cancel()
        if inflight:
            await asyncio.gather(*inflight, return_exceptions=True)

        for snapshot_mgr in runtime.snapshot_managers.values():
            await snapshot_mgr.async_teardown()

    platforms = COMBINED_PLATFORMS if is_combined else PLATFORMS
    unload_ok = await hass.config_entries.async_unload_platforms(entry, platforms)
    if unload_ok and not is_combined:
        # HA only flips this entry to NOT_LOADED (and drops `runtime_data`)
        # *after* this coroutine returns, so the Combined sensors would still
        # read it as a loaded source and publish a stale total. Name the entry
        # that is going away so they can exclude it right now.
        async_dispatcher_send(hass, SIGNAL_ACCOUNTS_UPDATED, entry.entry_id)

    return unload_ok
