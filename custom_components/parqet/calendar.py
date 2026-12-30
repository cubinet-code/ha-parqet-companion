"""Calendar platform for Parqet — exposes portfolio activities as events."""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import UTC, datetime, timedelta
from typing import Any

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from . import ParqetConfigEntry
from .api import ParqetApiError
from .const import CONF_PORTFOLIO_META
from .coordinator import ParqetDataUpdateCoordinator
from .entity import ParqetEntity

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 0
CALENDAR_ACTIVITY_CACHE_TTL = 60 * 60

ACTIVITY_LABELS: dict[str, str] = {
    "buy": "Buy",
    "sell": "Sell",
    "dividend": "Dividend",
    "interest": "Interest",
    "transfer_in": "Transfer In",
    "transfer_out": "Transfer Out",
    "fees_taxes": "Fees/Taxes",
    "deposit": "Deposit",
    "withdrawal": "Withdrawal",
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ParqetConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up a Parqet calendar entity for every portfolio in the account."""
    runtime = entry.runtime_data
    portfolio_meta: dict[str, dict[str, str]] = entry.data.get(
        CONF_PORTFOLIO_META, {}
    )

    async_add_entities(
        ParqetActivityCalendar(
            coordinator,
            entry,
            portfolio_id=portfolio_id,
            portfolio_name=portfolio_meta.get(portfolio_id, {}).get(
                "name", portfolio_id
            ),
        )
        for portfolio_id, coordinator in runtime.coordinators.items()
    )


def _resolve_asset_name(
    asset: dict[str, Any], holdings_map: dict[str, str], holding_id: str | None
) -> str:
    """Resolve the best display name for an activity's asset."""
    # Try holdings lookup first (has the full name).
    if holding_id and holding_id in holdings_map:
        return holdings_map[holding_id]

    if not asset:
        return "Unknown"

    # Fall back to identifier from the asset discriminated union.
    id_type = asset.get("assetIdentifierType", "")
    if id_type == "isin":
        return asset.get("isin", "Unknown")
    if id_type == "crypto_symbol":
        return asset.get("symbol", "Unknown")
    if id_type == "custom_asset":
        return asset.get("name", "Custom Asset")
    if id_type == "real_estate":
        return asset.get("name", "Real Estate")
    if id_type == "commodity":
        return asset.get("name", "Commodity")
    if id_type == "cash":
        return asset.get("name", "Cash")

    # Last resort: any name-like field.
    return asset.get("name", asset.get("symbol", asset.get("isin", "Unknown")))


def _activity_to_event(
    activity: dict[str, Any], holdings_map: dict[str, str]
) -> CalendarEvent:
    """Convert a Parqet activity dict to a CalendarEvent."""
    act_type = activity.get("type", "unknown")
    label = ACTIVITY_LABELS.get(act_type, act_type.replace("_", " ").title())
    asset_name = _resolve_asset_name(
        activity.get("asset", {}), holdings_map, activity.get("holdingId")
    )
    amount = activity.get("amount")
    currency = activity.get("currency", "EUR")
    shares = activity.get("shares")
    price = activity.get("price")
    tax = activity.get("tax")
    fee = activity.get("fee")
    broker = activity.get("broker")

    summary = f"{label}: {asset_name}"

    # Build description with details.
    lines: list[str] = []
    if amount is not None:
        lines.append(f"Amount: {amount:.2f} {currency}")
    if shares is not None and price is not None:
        lines.append(f"Shares: {shares} @ {price:.2f} {currency}")
    if tax:
        lines.append(f"Tax: {tax:.2f} {currency}")
    if fee:
        lines.append(f"Fee: {fee:.2f} {currency}")
    if broker:
        lines.append(f"Broker: {broker}")
    description = "\n".join(lines)

    dt_str = activity.get("datetime", "")
    dt = dt_util.parse_datetime(dt_str) if dt_str else None
    if dt is None:
        dt = datetime.now(tz=UTC)

    # Calendar all-day events: end date is exclusive per iCalendar spec.
    event_date = dt.date()

    return CalendarEvent(
        summary=summary,
        start=event_date,
        end=event_date + timedelta(days=1),
        description=description,
    )


class ParqetActivityCalendar(ParqetEntity, CalendarEntity):
    """Calendar entity that exposes Parqet portfolio activities as events."""

    _attr_translation_key = "activities"

    def __init__(
        self,
        coordinator: ParqetDataUpdateCoordinator,
        entry: ParqetConfigEntry,
        *,
        portfolio_id: str,
        portfolio_name: str,
    ) -> None:
        """Initialize the calendar entity."""
        super().__init__(coordinator, entry, portfolio_id, portfolio_name)
        self._attr_unique_id = f"{portfolio_id}_activities"
        self._cached_events: list[CalendarEvent] = []
        self._activity_cache: tuple[float, list[dict[str, Any]]] | None = None
        self._activity_inflight: asyncio.Task[list[dict[str, Any]]] | None = None

    @property
    def event(self) -> CalendarEvent | None:
        """Return the next upcoming or most recent activity as the current event."""
        if not self._cached_events:
            return None

        today = dt_util.now().date()
        # Find the next upcoming event (on or after today).
        for evt in self._cached_events:
            if evt.start >= today:
                return evt

        # No upcoming event — return the most recent past event.
        return self._cached_events[-1]

    async def async_will_remove_from_hass(self) -> None:
        """Cancel API work owned by this calendar entity."""
        task = self._activity_inflight
        self._activity_inflight = None
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await super().async_will_remove_from_hass()

    @callback
    def async_entity_id_changed(self, old_entity_id: str) -> None:
        """Opt in to in-place renames; nothing here is keyed on the entity_id."""
        super().async_entity_id_changed(old_entity_id)

    def _build_holdings_map(self) -> dict[str, str]:
        """Build a holding_id → display_name map from coordinator data."""
        holdings = (self.coordinator.data or {}).get("holdings", [])
        result: dict[str, str] = {}
        for h in holdings:
            hid = h.get("id")
            if hid:
                name = h.get("nickname") or h.get("asset", {}).get("name", "Unknown")
                result[hid] = name
        return result

    async def _async_get_activities(self) -> list[dict[str, Any]]:
        """Return recent raw activities, refreshing at most once per hour."""
        now = time.monotonic()
        if self._activity_cache is not None:
            stored_at, activities = self._activity_cache
            if now - stored_at <= CALENDAR_ACTIVITY_CACHE_TTL:
                return activities

        task = self._activity_inflight
        if task is None:

            async def _fetch_and_cache() -> list[dict[str, Any]]:
                data = await self.coordinator.api.async_get_activities(
                    self._portfolio_id,
                    limit=500,
                )
                activities = data.get("activities") or []
                self._activity_cache = (time.monotonic(), activities)
                return activities

            task = asyncio.create_task(_fetch_and_cache())
            self._activity_inflight = task

            def _clear_inflight(done: asyncio.Task[list[dict[str, Any]]]) -> None:
                if self._activity_inflight is done:
                    self._activity_inflight = None

            task.add_done_callback(_clear_inflight)

        # HA cancelling one calendar request must not cancel shared work.
        return await asyncio.shield(task)

    async def async_get_events(
        self,
        hass: HomeAssistant,
        start_date: datetime,
        end_date: datetime,
    ) -> list[CalendarEvent]:
        """Fetch activities from the API for a date range."""
        try:
            activities = await self._async_get_activities()
        except ParqetApiError:
            _LOGGER.exception("Failed to fetch activities for calendar")
            return []

        holdings_map = self._build_holdings_map()
        events: list[CalendarEvent] = []

        for activity in activities:
            dt_str = activity.get("datetime", "")
            dt = dt_util.parse_datetime(dt_str) if dt_str else None
            if dt is None:
                continue

            # Filter to requested date range (start inclusive, end exclusive).
            if dt.date() < start_date.date() or dt.date() >= end_date.date():
                continue

            events.append(_activity_to_event(activity, holdings_map))

        # Cache for the event property.
        self._cached_events = events

        return events
