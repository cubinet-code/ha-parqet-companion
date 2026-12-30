"""Constants for the Parqet integration."""

from __future__ import annotations

from datetime import timedelta

DOMAIN = "parqet"

# Parqet Connect API (direct — no CORS proxy needed for backend calls)
API_BASE_URL = "https://connect.parqet.com"
AUTHORIZE_URL = f"{API_BASE_URL}/oauth2/authorize"
TOKEN_URL = f"{API_BASE_URL}/oauth2/token"

# OAuth
CLIENT_ID = "019cf96b-44f0-73c4-81f2-e8827d5c1e65"
SCOPES = "portfolio:read"

# Polling (minutes)
DEFAULT_SCAN_INTERVAL = timedelta(minutes=15)
DEFAULT_SCAN_INTERVAL_MIN = int(DEFAULT_SCAN_INTERVAL.total_seconds() // 60)
MIN_SCAN_INTERVAL_MIN = 5

# Performance interval options
INTERVALS = [
    "1d", "1w", "mtd", "1m", "3m", "6m",
    "1y", "ytd", "3y", "5y", "10y", "max",
]
DEFAULT_INTERVAL = "max"
# What Parqet itself falls back to when a request names no currency.
DEFAULT_CURRENCY = "EUR"

# Config entry data keys (v1, retained for migration)
CONF_PORTFOLIO_ID = "portfolio_id"
CONF_PORTFOLIO_NAME = "portfolio_name"
CONF_CURRENCY = "currency"

# v2 config entry data keys
CONF_USER_ID = "user_id"
CONF_PORTFOLIO_IDS = "portfolio_ids"
CONF_PORTFOLIO_META = "portfolio_meta"
CONF_ENTRY_TYPE = "entry_type"
CONF_SOURCE_ENTRY_IDS = "source_entry_ids"
ENTRY_TYPE_ACCOUNT = "account"
ENTRY_TYPE_COMBINED = "combined"
COMBINED_UNIQUE_ID = "combined_accounts"
# Prefix of the per-account total device; the cards rely on it too (const.ts).
ACCOUNT_TOTAL_PREFIX = "account_total_"
CONF_TOTAL_CURRENCY = "total_currency"
# Parqet rejects /performance requests with more portfolios than this.
MAX_PORTFOLIOS_PER_REQUEST = 25
SIGNAL_ACCOUNTS_UPDATED = f"{DOMAIN}_accounts_updated"

# Options
CONF_INTERVAL = "interval"
CONF_SCAN_INTERVAL = "scan_interval"

# Snapshot options
CONF_SNAPSHOT_ENABLED = "snapshot_enabled"
CONF_SNAPSHOT_HOUR = "snapshot_hour"
CONF_SNAPSHOT_MINUTE = "snapshot_minute"
CONF_SNAPSHOT_WEEKDAYS_ONLY = "snapshot_weekdays_only"
DEFAULT_SNAPSHOT_HOUR = 22
DEFAULT_SNAPSHOT_MINUTE = 0
DEFAULT_SNAPSHOT_WEEKDAYS_ONLY = True
SNAPSHOT_RETENTION_DAYS = 7

# Holding exclusion options (0 extra API calls — filters existing /performance data)
CONF_EXCLUDE_ISINS = "exclude_isins"
CONF_INCLUDE_SOLD_UNREALIZED = "include_sold_unrealized"
DEFAULT_EXCLUDE_ISINS = ""
# Sold holdings can retain tiny FX/rounding residuals in the API payload; keep
# them out of open unrealized totals unless explicitly opted in.
DEFAULT_INCLUDE_SOLD_UNREALIZED = False
