"""Fixtures for Parqet integration tests."""

from __future__ import annotations

from collections.abc import Generator
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry
from yarl import URL

from custom_components.parqet.const import DOMAIN


def token_endpoint_response_error(status: int) -> aiohttp.ClientResponseError:
    """Build a real ClientResponseError as if it came from /oauth2/token.

    Mirrors the shape HA's `OAuth2Session.async_ensure_token_valid()` produces
    when Parqet rejects a refresh (including the newer
    `OAuth2TokenRequestReauthError` subclass).
    """
    request_info = MagicMock()
    request_info.url = URL("https://connect.parqet.com/oauth2/token")
    return aiohttp.ClientResponseError(
        request_info=request_info,
        history=(),
        status=status,
        message=f"HTTP {status}",
    )

MOCK_PORTFOLIO_ID = "test_portfolio_123"
MOCK_PORTFOLIO_NAME = "Test Portfolio"
MOCK_USER_ID = "test_user_456"
MOCK_CURRENCY = "EUR"

MOCK_CONFIG_DATA = {
    "auth_implementation": "parqet",
    "token": {
        "access_token": "mock_access_token",
        "refresh_token": "mock_refresh_token",
        "token_type": "Bearer",
        "expires_in": 3600,
    },
    "user_id": MOCK_USER_ID,
    "portfolio_ids": [MOCK_PORTFOLIO_ID],
    "portfolio_meta": {
        MOCK_PORTFOLIO_ID: {
            "name": MOCK_PORTFOLIO_NAME,
            "currency": MOCK_CURRENCY,
        },
    },
}

MOCK_USER_INFO = {
    "userId": MOCK_USER_ID,
    "installationId": "test_install_789",
    "state": "active",
    "permissions": [
        {"action": "read", "resourceType": "portfolio", "resourceId": MOCK_PORTFOLIO_ID}
    ],
}

MOCK_PORTFOLIOS = [
    {
        "id": MOCK_PORTFOLIO_ID,
        "name": MOCK_PORTFOLIO_NAME,
        "currency": MOCK_CURRENCY,
        "createdAt": "2024-01-01T00:00:00Z",
        "distinctBrokers": ["trade_republic"],
    },
]

MOCK_PERFORMANCE = {
    "performance": {
        "kpis": {
            "inInterval": {
                "xirr": 5.05,
                "ttwror": 20.40,
            }
        },
        "fees": {"inInterval": {"fees": 100.50}},
        "taxes": {"inInterval": {"taxes": 200.50}},
        "unrealizedGains": {
            "inInterval": {
                "gainGross": 1500.25,
                "gainNet": 1200.00,
                "returnGross": 0.12,
                "returnNet": 0.10,
            }
        },
        "realizedGains": {
            "inInterval": {
                "gainGross": 2500.75,
                "gainNet": 2000.00,
                "returnGross": 0.15,
                "returnNet": 0.13,
            }
        },
        "dividends": {
            "inInterval": {
                "gainGross": 300.25,
                "gainNet": 250.00,
                "taxes": 40.00,
                "fees": 10.00,
            }
        },
        "valuation": {
            "atIntervalStart": 9500.00,
            "atIntervalEnd": 11000.50,
        },
    },
    "holdings": [
        {
            "id": "holding_1",
            "activityCount": 5,
            "logo": None,
            "earliestActivityDate": "2024-01-15T00:00:00Z",
            "asset": {"name": "Test Stock", "type": "stock"},
            "position": {
                "shares": 100,
                "purchasePrice": 50.0,
                "purchaseValue": 5000.0,
                "currentPrice": 55.0,
                "currentValue": 5500.0,
                "isSold": False,
            },
        },
        {
            "id": "holding_2",
            "activityCount": 3,
            "logo": None,
            "earliestActivityDate": "2024-03-01T00:00:00Z",
            "asset": {"name": "Test ETF", "type": "etf"},
            "position": {
                "shares": 50,
                "purchasePrice": 100.0,
                "purchaseValue": 5000.0,
                "currentPrice": 110.0,
                "currentValue": 5500.0,
                "isSold": False,
            },
        },
    ],
    "netAllocations": {
        "net": 11000.0,
        "positive": {
            "total": 11000.0,
            "holdings": {"holding_1": 5500.0, "holding_2": 5500.0},
        },
        "negative": {"total": 0.0, "holdings": {}},
    },
}

MOCK_ACTIVITIES = {
    "activities": [
        {
            "id": "act_1",
            "type": "buy",
            "holdingId": "holding_1",
            "holdingAssetType": "stock",
            "asset": {"name": "Test Stock", "type": "stock"},
            "shares": 10,
            "price": 50.0,
            "amount": 500.0,
            "currency": "EUR",
            "datetime": "2026-03-15T10:00:00Z",
            "tax": None,
            "fee": 1.50,
            "broker": "Trade Republic",
        },
        {
            "id": "act_2",
            "type": "dividend",
            "holdingId": "holding_1",
            "holdingAssetType": "stock",
            "asset": {"name": "Test Stock", "type": "stock"},
            "shares": None,
            "price": None,
            "amount": 25.0,
            "currency": "EUR",
            "datetime": "2026-03-10T10:00:00Z",
            "tax": 6.25,
            "fee": None,
            "broker": None,
        },
    ],
    "cursor": None,
}


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(
    enable_custom_integrations: None,
) -> None:
    """Enable custom integrations for all tests."""


@pytest.fixture
def mock_config_entry(hass: HomeAssistant) -> MockConfigEntry:
    """Create a mock Parqet config entry (v2 account-scoped schema)."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=MOCK_PORTFOLIO_NAME,
        data=MOCK_CONFIG_DATA,
        unique_id=MOCK_USER_ID,
        version=2,
        minor_version=1,
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
def mock_setup_entry() -> Generator[AsyncMock]:
    """Prevent actual setup during config flow tests."""
    with patch(
        "custom_components.parqet.async_setup_entry",
        return_value=True,
    ) as mock:
        yield mock


@pytest.fixture
def mock_parqet_api() -> Generator[AsyncMock]:
    """Create a mock ParqetApiClient with default responses."""
    with patch(
        "custom_components.parqet.ParqetApiClient", autospec=True
    ) as mock_cls:
        client = mock_cls.return_value
        client.async_get_user.return_value = MOCK_USER_INFO
        client.async_list_portfolios.return_value = MOCK_PORTFOLIOS
        client.async_get_performance.return_value = MOCK_PERFORMANCE
        client.async_get_activities.return_value = MOCK_ACTIVITIES
        yield client


@pytest.fixture
async def init_integration(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_parqet_api: AsyncMock,
) -> MockConfigEntry:
    """Set up the Parqet integration for testing."""
    with (
        patch(
            "custom_components.parqet.async_setup",
            return_value=True,
        ),
        patch(
            "custom_components.parqet.config_entry_oauth2_flow"
            ".async_get_config_entry_implementation",
        ),
        patch(
            "custom_components.parqet.config_entry_oauth2_flow.OAuth2Session",
            return_value=AsyncMock(token={"access_token": "mock_token"}),
        ),
        patch(
            "homeassistant.components.http.async_setup",
            return_value=True,
        ),
        patch(
            "custom_components.parqet.aiohttp_client.async_get_clientsession",
        ),
    ):
        # Provide a mock HTTP server so the core calendar component's
        # register_view() calls succeed without starting real threads.
        hass.http = MagicMock()

        # Patch manifest dependencies at the JSON level before HA loads it,
        # to avoid frontend/http (which need hass_frontend module).
        import json
        from pathlib import Path

        from homeassistant.setup import async_setup_component

        manifest_path = Path("custom_components/parqet/manifest.json")
        original = manifest_path.read_text()
        manifest_data = json.loads(original)
        manifest_data["dependencies"] = []
        manifest_path.write_text(json.dumps(manifest_data))
        try:
            assert await async_setup_component(hass, DOMAIN, {})
            await hass.async_block_till_done()
        finally:
            manifest_path.write_text(original)
    return mock_config_entry
