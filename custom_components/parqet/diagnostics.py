"""Diagnostics support for Parqet."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import REDACTED, async_redact_data
from homeassistant.core import HomeAssistant

from . import ParqetAccountRuntime, ParqetConfigEntry
from .const import (
    CONF_EXCLUDED_HOLDINGS,
    CONF_PORTFOLIO_ID,
    CONF_PORTFOLIO_IDS,
    CONF_PORTFOLIO_META,
    CONF_PORTFOLIO_NAME,
    CONF_USER_ID,
)
from .rate_limit import async_get_rate_limit_state

TO_REDACT_CONFIG = {
    "token",
    CONF_USER_ID,
    CONF_PORTFOLIO_IDS,
    CONF_PORTFOLIO_META,
    # v1 entries whose migration has not finished
    CONF_PORTFOLIO_ID,
    CONF_PORTFOLIO_NAME,
}

# People attach diagnostics to public issues, so Parqet data is hidden unless its
# field is listed here. New API fields therefore stay private by default.
SAFE_DATA_KEYS = {"type", "assetIdentifierType", "currency"}


def _redact_values(value: Any, key: str | None = None) -> Any:
    """Keep the shape of a Parqet response but hide names, IDs and amounts.

    Nulls and booleans stay visible: missing values are what usually break a
    sensor, and they reveal nothing about the portfolio.
    """
    if key == "holdings" and isinstance(value, dict):
        # netAllocations maps holding IDs to amounts, so the keys are private too.
        return f"{len(value)} holdings"
    if isinstance(value, dict):
        return {k: _redact_values(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact_values(item) for item in value]
    if value is None or isinstance(value, bool) or key in SAFE_DATA_KEYS:
        return value
    return REDACTED


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ParqetConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for the config entry, broken down per portfolio.

    The Combined entry owns no coordinators of its own, so it only contributes
    its config entry data here. Diagnostics can also be downloaded for an entry
    that failed to set up or was unloaded — HA drops `runtime_data` in that
    case, so it must not be accessed directly.
    """
    runtime = getattr(entry, "runtime_data", None)

    portfolio_meta = entry.data.get(CONF_PORTFOLIO_META, {})
    portfolios: list[dict[str, Any]] = []
    if isinstance(runtime, ParqetAccountRuntime):
        for portfolio_id, coordinator in runtime.coordinators.items():
            portfolios.append(
                {
                    "currency": portfolio_meta.get(portfolio_id, {}).get("currency"),
                    "data": _redact_values(coordinator.data or {}),
                    "last_update_success": coordinator.last_update_success,
                    "update_interval": str(coordinator.update_interval),
                }
            )

    return {
        "config_entry_data": async_redact_data(dict(entry.data), TO_REDACT_CONFIG),
        "config_entry_options": async_redact_data(
            dict(entry.options), {CONF_EXCLUDED_HOLDINGS}
        ),
        # A self-imposed pause makes every sensor look stale for minutes with
        # nothing in the UI to explain it, so surface it where users look.
        "rate_limited_for_seconds": async_get_rate_limit_state(hass).remaining(),
        "portfolios": portfolios,
    }
