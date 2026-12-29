"""DataUpdateCoordinator for Parqet."""

from __future__ import annotations

import json
import logging
import time
from datetime import UTC, datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    ParqetAccessDeniedError,
    ParqetApiClient,
    ParqetApiError,
    ParqetAuthError,
    ParqetConnectionError,
    ParqetRateLimitError,
)
from .const import (
    DEFAULT_ACTIVITIES_INTERVAL_MIN,
    DEFAULT_EXCLUDE_ISINS,
    DEFAULT_FETCH_ACTIVITIES,
    DEFAULT_INCLUDE_SOLD_UNREALIZED,
    DEFAULT_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
)
from .metrics import build_extended_data, parse_exclude_tokens

_LOGGER = logging.getLogger(__name__)


def _ext_signature(ext: dict[str, Any]) -> str:
    """Stable content signature excluding volatile timestamps."""
    comparable = {k: v for k, v in ext.items() if k != "activities_fetched_at"}
    return json.dumps(comparable, sort_keys=True, ensure_ascii=False)


class ParqetDataUpdateCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Coordinator to fetch Parqet portfolio data."""

    def __init__(
        self,
        hass: HomeAssistant,
        api: ParqetApiClient,
        portfolio_id: str,
        portfolio_name: str,
        interval: str = DEFAULT_INTERVAL,
        scan_interval_min: int | None = None,
        config_entry: ConfigEntry | None = None,
        *,
        exclude_isins: str = DEFAULT_EXCLUDE_ISINS,
        fetch_activities: bool = DEFAULT_FETCH_ACTIVITIES,
        activities_interval_min: int = DEFAULT_ACTIVITIES_INTERVAL_MIN,
        include_sold_unrealized: bool = DEFAULT_INCLUDE_SOLD_UNREALIZED,
    ) -> None:
        """Initialize the coordinator."""
        update_interval = (
            timedelta(minutes=scan_interval_min)
            if scan_interval_min
            else DEFAULT_SCAN_INTERVAL
        )
        super().__init__(
            hass,
            _LOGGER,
            config_entry=config_entry,
            name=f"Parqet {portfolio_name}",
            update_interval=update_interval,
            always_update=False,
        )
        self.api = api
        self.portfolio_id = portfolio_id
        self.interval = interval
        self.exclude_tokens: tuple[str, ...] = parse_exclude_tokens(exclude_isins)
        self.fetch_activities = fetch_activities
        self.activities_interval_min = max(1, int(activities_interval_min))
        self.include_sold_unrealized = include_sold_unrealized

        self._activities_cache: list[dict[str, Any]] | None = None
        self._activities_fetched_at: str | None = None
        self._next_activities_mono: float = 0.0
        self.ext_data: dict[str, Any] = {}
        self._ext_sig: str | None = None

    async def _async_maybe_refresh_activities(self) -> None:
        if not self.fetch_activities:
            return
        now_mono = time.monotonic()
        if now_mono < self._next_activities_mono:
            return

        try:
            items = await self.api.async_get_all_activities(self.portfolio_id)
        except ParqetAuthError:
            raise
        except ParqetRateLimitError as err:
            self._next_activities_mono = now_mono + max(err.retry_after, 300)
            _LOGGER.warning(
                "Rate limited refreshing activities for portfolio %s (%s); keeping cached data",
                self.portfolio_id,
                err,
            )
            return
        except ParqetApiError as err:
            self._next_activities_mono = now_mono + 300
            _LOGGER.warning(
                "Could not refresh activities for portfolio %s (%s); keeping cached data",
                self.portfolio_id,
                err,
            )
            return

        self._activities_cache = items
        self._activities_fetched_at = datetime.now(UTC).isoformat(timespec="seconds")
        self._next_activities_mono = now_mono + self.activities_interval_min * 60

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch performance data (and throttled activities) from Parqet API."""
        try:
            perf_data = await self.api.async_get_performance(
                [self.portfolio_id], self.interval
            )
            await self._async_maybe_refresh_activities()
        except ParqetAuthError as err:
            raise ConfigEntryAuthFailed(
                f"Authentication failed for Parqet: {err}"
            ) from err
        except ParqetAccessDeniedError as err:
            # The next entry reload runs portfolio_sync which prunes this ID.
            raise UpdateFailed(
                f"Portfolio {self.portfolio_id} is no longer accessible on "
                f"Parqet (it may have been deleted). Reconfigure this "
                f"integration to update the tracked portfolios."
            ) from err
        except ParqetConnectionError as err:
            raise UpdateFailed(
                f"Error communicating with Parqet API: {err}"
            ) from err
        except ParqetApiError as err:
            raise UpdateFailed(
                f"Parqet API error: {err}"
            ) from err

        new_ext = build_extended_data(
            perf_data,
            exclude_tokens=self.exclude_tokens,
            include_sold_unrealized=self.include_sold_unrealized,
            activities=self._activities_cache,
            activities_loaded=self._activities_cache is not None,
            activities_fetched_at=self._activities_fetched_at,
        )
        new_sig = _ext_signature(new_ext)
        ext_changed = self._ext_sig is not None and new_sig != self._ext_sig
        self.ext_data = new_ext
        self._ext_sig = new_sig

        if (
            ext_changed
            and self.last_update_success
            and self.data is not None
            and self.data == perf_data
        ):
            self.async_update_listeners()

        return perf_data
