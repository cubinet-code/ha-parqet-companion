"""DataUpdateCoordinator for Parqet."""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Iterable
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    ParqetAccessDeniedError,
    ParqetApiClient,
    ParqetApiError,
    ParqetAuthError,
    ParqetConnectionError,
)
from .const import DEFAULT_CURRENCY, DEFAULT_INTERVAL, DEFAULT_SCAN_INTERVAL

_LOGGER = logging.getLogger(__name__)


def common_currency(currencies: Iterable[str]) -> str:
    """Return the currency to report several portfolios in.

    The most used one wins, and EUR wins a tie.
    """
    counts = Counter(currencies)
    return max(counts, key=lambda c: (counts[c], c == DEFAULT_CURRENCY, c))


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
        currency: str = DEFAULT_CURRENCY,
        portfolio_ids: list[str] | None = None,
    ) -> None:
        """Initialize the coordinator.

        `portfolio_ids` makes Parqet add up several portfolios in one request.
        """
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
        self.portfolio_ids = portfolio_ids or [portfolio_id]
        self.interval = interval
        self.currency = currency

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch performance data from Parqet API."""
        try:
            return await self.api.async_get_performance(
                self.portfolio_ids, self.interval, self.currency
            )
        except ParqetAuthError as err:
            raise ConfigEntryAuthFailed(
                f"Authentication failed for Parqet: {err}"
            ) from err
        except ParqetAccessDeniedError as err:
            await self._async_reload_if_deleted()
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

    async def _async_reload_if_deleted(self) -> None:
        """Reload the entry when this portfolio no longer exists on Parqet.

        The reload runs portfolio_sync, which prunes the portfolio and tells the
        user. A portfolio that is still listed keeps failing without a reload, so
        a lasting 403 cannot cause a reload loop.
        """
        entry = self.config_entry
        if entry is None or entry.state is not ConfigEntryState.LOADED:
            return
        try:
            live = await self.api.async_list_portfolios()
        except ParqetApiError as err:
            _LOGGER.debug("Could not check for deleted portfolios: %s", err)
            return
        if not {p.get("id") for p in live}.issuperset(self.portfolio_ids):
            self.hass.config_entries.async_schedule_reload(entry.entry_id)
