[![GitHub Release](https://img.shields.io/github/v/release/cubinet-code/ha-parqet-companion?style=flat-square)](https://github.com/cubinet-code/ha-parqet-companion/releases)
[![Home Assistant](https://img.shields.io/badge/Home%20Assistant-2026.8%2B-blue.svg?style=flat-square)](https://www.home-assistant.io/)
[![License: MIT](https://img.shields.io/github/license/cubinet-code/ha-parqet-companion?style=flat-square)](https://github.com/cubinet-code/ha-parqet-companion/blob/main/LICENSE)
[![CI](https://img.shields.io/github/actions/workflow/status/cubinet-code/ha-parqet-companion/ci.yml?style=flat-square&label=CI)](https://github.com/cubinet-code/ha-parqet-companion/actions)

# <img src="https://raw.githubusercontent.com/cubinet-code/ha-parqet-companion/main/brand/logo.png" alt="Parqet Companion" width="48" valign="middle"> Parqet Companion for Home Assistant

A Home Assistant integration for [Parqet](https://www.parqet.com) — the portfolio tracking platform. Track your investment portfolios with real-time sensors, a rich Lovelace card, and calendar-based activity history.

<p align="center">
  <img src="https://raw.githubusercontent.com/cubinet-code/ha-parqet-companion/main/docs/screenshots/performance.png" alt="Performance View" width="700">
</p>

## Features

- **OAuth2 + PKCE authentication** — secure, one-click setup via Parqet Connect
- **23 sensors per portfolio** — total value, XIRR, TTWROR, unrealized/realized gains, dividends, fees, taxes, allocations, and more
- **Combined Parqet sensors** — additive totals across explicitly selected same-currency Parqet accounts/portfolios
- **Sensors without excluded holdings** — optional extra sensors that leave out the holdings you pick
- **Multi-portfolio support** — track multiple portfolios from a single Parqet account, with total sensors across all of them
- **Multi-account support** — add additional Parqet accounts as separate integration entries
- **Lovelace companion card** with three views:
  - **Performance** — KPI grid, interval selector (1D to Max), stacked breakdown chart
  - **Holdings** — donut allocation chart, sortable table with logos, expandable detail rows, interval-aware P&L
  - **Activities** — filtered transaction list with pagination
- **Daily Snapshot card** — per-holding daily P&L based on a custom snapshot time, independent of Parqet's 1D interval
- **Calendar entity** — portfolio activities (buy/sell/dividend) as calendar events
- **Visual card editor** — configure everything through the HA UI
- **On-demand data** — switch intervals and fetch fresh data via WebSocket API
- **Actions** — get all holdings or activities for your own scripts and template sensors
- **English and German** — integration and cards follow your Home Assistant language
- **Diagnostics** — downloadable debug data with automatic token redaction

> **Note:** The initial setup must be completed on a **desktop browser**. Mobile authorisation is not supported yet due to an API limitation in the OAuth redirect flow.

## Prerequisites

- **Home Assistant** 2026.8 or newer
- A **[Parqet](https://www.parqet.com) account** with at least one portfolio
- Parqet Connect OAuth access (included with all Parqet accounts)

## Installation

<!-- ha-marketplace:exclude-start -->
### Marketplace (Home Assistant 2026.11 or newer)

[![Open your Home Assistant instance and open this repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=cubinet-code&repository=ha-parqet-companion&category=integration)

Download **Parqet Companion** and restart Home Assistant.

### HACS (Home Assistant 2026.8 to 2026.10)

The Marketplace replaced HACS in Home Assistant 2026.11. On older versions, [open this repository in HACS](https://my.home-assistant.io/redirect/hacs_repository/?owner=cubinet-code&repository=ha-parqet-companion&category=integration), download it and restart Home Assistant.

### Manual Installation

<details>
<summary>Manual installation steps</summary>

1. Download the latest release from [GitHub Releases](https://github.com/cubinet-code/ha-parqet-companion/releases)
2. Extract and copy the `custom_components/parqet` directory to your Home Assistant `config/custom_components/` directory
3. Restart Home Assistant

</details>
<!-- ha-marketplace:exclude-end -->

### Configuration

[![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=parqet)

Or manually:

1. Go to **Settings** > **Devices & Services** > **Add Integration**
2. Search for **Parqet Companion**
3. Sign in with your Parqet account (OAuth2 — no credentials stored in HA)
4. Select which portfolios to track (all are selected by default)
5. The Parqet account is added as a single integration entry. Each selected portfolio becomes its own device with sensors and a calendar entity.

### Multiple Parqet accounts

You can add more than one Parqet account. Repeat the setup flow for each account:

1. Go to **Settings** > **Devices & Services** > **Add Integration**
2. Search for **Parqet Companion**
3. Sign in with the next Parqet account
4. Select the portfolios to track for that account

Each Parqet account becomes its own integration entry, and each selected portfolio becomes a device under that entry. If you add a second account with similar portfolio names, the new entry title includes a short account label so the entries are easier to tell apart.

After adding at least two account entries, add Parqet Companion once more and choose **Parqet Combined**. Select the source accounts to aggregate. The selected portfolios must use the same currency; otherwise no Combined entry is created. The Combined entry owns its own device and sensors, while account entries continue to own only their portfolio devices.

The Combined sensors aggregate additive values from the selected accounts, such as total value, gains, dividends, fees, taxes, allocations, and active holdings count. Percentage KPIs such as XIRR and TTWROR are intentionally not combined because they cannot be mathematically summed across separate OAuth accounts without full cash-flow data. If a selected account is unloaded, unavailable, or later reports a different currency, Combined fails closed instead of publishing a partial or mislabeled total.

When upgrading from an earlier multi-account test build, creating the Combined entry migrates existing `combined_accounts_*` entity-registry records and the Combined device to the new owner. Existing entity IDs are retained so dashboards, automations, and history references continue to work.

### Upgrading from v0.3.x

v0.4 changes the integration's internal layout to **one ConfigEntry per Parqet account**, with each portfolio appearing as a device under that entry. Previously every portfolio was its own ConfigEntry, which caused a token-refresh race when multiple portfolios shared a single Parqet account (see [#6](https://github.com/cubinet-code/ha-parqet-companion/issues/6)).

**Migration is automatic.** When you upgrade and restart Home Assistant the v1 entries are folded into one v2 entry per account.

| What you'll notice | Why |
|---|---|
| **N integration entries collapse into 1 per Parqet account** | Settings → Devices & Services will show one "Parqet Companion" entry with all your portfolios as devices underneath, instead of one entry per portfolio. |
| **Dashboards, automations, sensor history all keep working** | Entity unique IDs (`{portfolio_id}_{sensor}`) and device identifiers are preserved across migration — nothing needs to be rewired. |
| **Daily snapshot history is preserved** | The snapshot store is renamed from per-entry to per-portfolio keys as part of the migration; your 7-day rolling history survives. |
| **No re-authentication in most cases** | The freshest valid OAuth token across your old entries is kept. If no sibling token is still valid, a reauth flow starts automatically and you'll see a "Reconfigure required" banner. |
| **New: "Reconfigure" action on the integration entry** | Lets you change which portfolios you track without removing/re-adding the integration. Also used to recover from portfolios deleted on Parqet's side. |

### Options

After setup, click the gear icon on the Parqet account entry to configure:

| Option | Default | Description |
|--------|---------|-------------|
| Performance interval | `max` | Time period for performance calculations (1D, 1W, MTD, 1M, 3M, 6M, 1Y, YTD, 3Y, 5Y, 10Y, Max) |
| Update frequency | 15 min | How often to poll the Parqet API (minimum 5 minutes) |
| Holdings to exclude | none | Adds sensors that leave out the holdings you pick, see [Sensors without excluded holdings](#sensors-without-excluded-holdings) |

## Sensors

Each portfolio creates **23 sensors** and **1 calendar entity**. Core sensors are enabled by default; detailed and allocation sensors are disabled by default and can be enabled in the entity settings.

### Core Sensors (enabled by default)

| Sensor | Description | Unit | Icon |
|--------|-------------|------|------|
| Total value | Portfolio valuation at interval end | Currency | `mdi:cash-multiple` |
| XIRR | Extended Internal Rate of Return | % | `mdi:chart-line` |
| TTWROR | Time-Weighted Rate of Return | % | `mdi:chart-timeline-variant` |
| Unrealized gain | Unrealized gains (gross) | Currency | `mdi:trending-up` |
| Realized gain | Realized gains (gross) | Currency | `mdi:cash-check` |
| Dividends | Dividend income (gross) | Currency | `mdi:cash-refund` |
| Fees | Trading fees | Currency | `mdi:credit-card-outline` |
| Taxes | Taxes paid | Currency | `mdi:receipt-text` |

### Detailed Sensors (disabled by default)

| Sensor | Description | Unit |
|--------|-------------|------|
| Valuation at interval start | Portfolio value at start of period | Currency |
| Unrealized gain (net) | After fees and taxes | Currency |
| Unrealized return (gross) | Percentage return before costs | % |
| Unrealized return (net) | Percentage return after costs | % |
| Realized gain (net) | After fees and taxes | Currency |
| Realized return (gross) | Percentage return before costs | % |
| Realized return (net) | Percentage return after costs | % |
| Dividends (net) | After taxes and fees | Currency |
| Dividend taxes | Tax on dividends | Currency |
| Dividend fees | Fees on dividends | Currency |
| Holdings count | Number of active holdings | Count |
| Net allocation | Net total (long minus short) | Currency |
| Positive allocation | Total long positions | Currency |
| Negative allocation | Total short/debt positions | Currency |
| Drawdown | Current loss from the highest point within the performance interval (0 = at the peak) | % |

### Account Total Sensors

If you track two or more portfolios of one Parqet account, the integration also creates a **Parqet Account** device that totals them. It has the same sensors as a portfolio except the percentages, because XIRR, TTWROR and returns cannot be added up. For a small dashboard tile with everything you own, use `sensor.parqet_account_total_value`.

- Portfolios that share a currency are added up from data that is already there, without extra Parqet requests.
- If the currencies differ, Parqet converts the total into the currency most of your portfolios use (EUR if it's a tie) and keeps using it, so the history stays intact. This takes one extra request per update, or one per 25 portfolios.
- If one portfolio can't be updated, the total becomes unavailable instead of showing a sum that is too low.

To total several Parqet accounts, see [Multiple Parqet accounts](#multiple-parqet-accounts).

### Sensors without excluded holdings

Some holdings can distort your figures, for example a transferred position whose purchase price Parqet doesn't know. Pick them under **Holdings to exclude** in the options, and each portfolio you picked one from gets eight more sensors, each "(without excluded holdings)":

- Total value, fees and taxes
- Unrealized gain, realized gain and dividends, all gross like the sensors they are based on
- Unrealized gain net and realized gain net, which are disabled by default

Good to know:

- Nothing changes for the other sensors, the account total, Parqet Combined or the cards. They still include every holding.
- Cash accounts are always left out, because Parqet books gains and dividends on the security and again on the cash account. The total value is therefore lower than in Parqet, even apart from the holdings you exclude.
- Fees and taxes start from the portfolio total and only leave out the holdings you excluded, so costs booked directly on the cash account, such as account fees, stay in.
- Holdings that are locked in your Parqet plan are left out too, because Parqet sends no real numbers for them. If you exclude a locked holding, fees and taxes show as unknown, because its share of the total isn't known.
- Holdings you buy later are included until you exclude them.
- If you clear the selection, these sensors are removed.

### Currencies

Every portfolio is reported in its own Parqet currency. Before v0.5.0, amounts were always in EUR, even for portfolios labelled with another currency. If you have such a portfolio, its sensor history jumps once when you update, and the Daily Snapshot card starts over with the next snapshot.

### Calendar Entity

Each portfolio creates a calendar entity (`calendar.<portfolio>_activities`) that exposes transactions as calendar events. View them in HA's built-in Calendar view or use them in automations.

<p align="center">
  <img src="https://raw.githubusercontent.com/cubinet-code/ha-parqet-companion/main/docs/screenshots/calendar.png" alt="Calendar View" width="700">
</p>

### Extra Attributes

The `total_value` sensor includes additional attributes:

| Attribute | Description |
|-----------|-------------|
| `entry_id` | Config entry ID (used by the Lovelace card for WebSocket calls) |
| `portfolio_id` | Parqet portfolio identifier |
| `holdings_count` | Number of active holdings |
| `top_holdings` | Top 5 holdings by value (name, value, weight%) |
| `interval` | Current performance interval |

The `drawdown` sensor includes:

| Attribute | Description |
|-----------|-------------|
| `max_drawdown`, `max_drawdown_date` | Largest drawdown within the interval (%) and its date |
| `history_latest` | Latest portfolio value |
| `capital_history_latest` | Net invested capital |
| `perf_history_latest` | Performance in the interval, including realized gains and dividends (%) |
| `perf_history_unrealized_latest` | Unrealized performance in the interval (%) |
| `chart_points_count` | Number of data points used |

## Actions

Two actions return data for your own scripts, automations and template sensors. Nothing runs until you call them. If a user starts the script, they need to be an administrator.

| Action | Returns | Parqet requests |
|--------|---------|-----------------|
| `parqet.get_holdings` | Every holding of a portfolio with position and performance, plus `currency` and `interval` | None, it uses the last update |
| `parqet.get_activities` | All activities of a portfolio, or only the types in `activity_type` | One per 500 activities |

For example, a template sensor with the largest position. Pick the portfolio under **Developer tools** > **Actions** and switch to YAML to see its `device_id`:

```yaml
template:
  - triggers:
      - trigger: state
        entity_id: sensor.my_portfolio_total_value
        not_to: ["unavailable", "unknown"]
    actions:
      - action: parqet.get_holdings
        data:
          device_id: YOUR_DEVICE_ID
        response_variable: result
    sensor:
      - name: Largest position
        unit_of_measurement: EUR  # your portfolio's currency
        state: "{{ result.holdings | rejectattr('asset.type', 'eq', 'cash') | map(attribute='position.currentValue') | max }}"
```

Keep long lists out of attributes, because Home Assistant doesn't store attributes above 16 KB in its history. Run `parqet.get_activities` only as often as you need, for example once a day: Parqet limits the number of requests, and the regular updates count too.

If a cash account is linked to your securities, `parqet.get_activities` returns buys, sells and dividends twice: once for the security and once for the cash account. To add them up, skip the entries of these types where `holdingAssetType` is `cash`.

## Lovelace Card

The integration bundles a Lovelace companion card that is automatically registered.

### Adding the Card

1. Edit any dashboard
2. Click **Add Card** and search for **Parqet Companion**
3. Configure via the visual editor or YAML:

```yaml
type: custom:parqet-companion-card
default_view: performance
default_interval: 1y
currency_symbol: "US$"  # optional, defaults to the portfolio currency
# Performance
show_interval_selector: true
show_performance_chart: true
# Holdings
show_allocation_chart: true
show_logo: true
holdings_limit: 50
# Activities
activities_limit: 25
# Layout
compact: false
```

### Card Options

| Option | Type | Default | Description |
|--------|------|---------|-------------|
| `device_id` | string | — | Lock card to a specific portfolio device (leave empty for auto-detect) |
| `default_view` | string | `performance` | Initial tab: `performance`, `holdings`, or `activities` |
| `default_interval` | string | `1y` | Default performance interval |
| `currency_symbol` | string | portfolio currency | Overrides the symbol shown next to amounts. `€` is treated as not set, because older versions saved it in every card. |
| `holdings_limit` | number | `50` | Maximum holdings shown in table |
| `activities_limit` | number | `25` | Activities loaded per page |
| `default_activity_type` | string | — | Pre-filter activities by type (e.g. `dividend`, `buy`) |
| `show_interval_selector` | boolean | `true` | Show interval picker (Performance & Holdings) |
| `show_performance_chart` | boolean | `true` | Show stacked breakdown chart (Performance) |
| `show_allocation_chart` | boolean | `true` | Show donut allocation chart (Holdings) |
| `show_logo` | boolean | `true` | Show holding logos (Holdings) |
| `compact` | boolean | `false` | Compact KPI grid layout |
| `hide_header` | boolean | `false` | Hide portfolio name header |

### Visual Editor

All options are configurable through the HA visual editor — no YAML required.

<p align="center">
  <img src="https://raw.githubusercontent.com/cubinet-code/ha-parqet-companion/main/docs/screenshots/editor.png" alt="Visual Editor" width="700">
</p>

### Views

**Performance** — KPI grid with all key metrics, time interval selector, and a stacked breakdown chart.

<p align="center">
  <img src="https://raw.githubusercontent.com/cubinet-code/ha-parqet-companion/main/docs/screenshots/performance.png" alt="Performance View" width="700">
</p>

**Holdings** — Donut allocation chart (top 20 + "Other" bucket) and a sortable table with logos, P&L, and weights.

<p align="center">
  <img src="https://raw.githubusercontent.com/cubinet-code/ha-parqet-companion/main/docs/screenshots/holdings.png" alt="Holdings View" width="700">
</p>

**Activities** — Filtered transaction list with type badges, asset names, and pagination.

<p align="center">
  <img src="https://raw.githubusercontent.com/cubinet-code/ha-parqet-companion/main/docs/screenshots/activities.png" alt="Activities View" width="700">
</p>

## Daily Snapshot Card

A standalone card that captures per-holding closing prices at a user-configured time and computes daily P&L independently of Parqet's built-in 1D interval.

**Why?** Parqet's 1D interval uses the XETRA close (17:00) as the reference price, even for US stocks trading until 22:00. The snapshot card lets you set your own closing time (e.g., 22:00 after US market close) for accurate daily performance.

### Setup

1. Go to **Settings** > **Devices & Services** > **Parqet Companion** and click the gear icon on the account entry
2. Enable **Daily snapshots** and set your preferred snapshot time
3. Add the **Parqet Daily Snapshot** card to any dashboard

Daily P&L is shown starting the day after the first snapshot is taken.

<p align="center">
  <img src="https://raw.githubusercontent.com/cubinet-code/ha-parqet-companion/main/docs/screenshots/snapshot.png" alt="Daily Snapshot Card" width="700">
</p>

### Snapshot Card Options

| Option | Type | Default | Description |
|--------|------|---------|-------------|
| `device_id` | string | — | Lock card to a specific portfolio device |
| `currency_symbol` | string | portfolio currency | Overrides the symbol shown next to amounts. `€` is treated as not set, because older versions saved it in every card. |
| `holdings_limit` | number | `50` | Maximum holdings shown in table |
| `show_logo` | boolean | `true` | Show holding logos |
| `compact` | boolean | `false` | Compact layout |

### Integration Options (Snapshots)

| Option | Type | Default | Description |
|--------|------|---------|-------------|
| `snapshot_enabled` | boolean | `false` | Enable daily snapshots |
| `snapshot_hour` | number | `22` | Snapshot hour (0-23) |
| `snapshot_minute` | number | `0` | Snapshot minute (0-59) |
| `snapshot_weekdays_only` | boolean | `true` | Skip weekends; Monday compares with Friday |

## WebSocket API

Seven WebSocket commands are available for advanced use cases and custom cards.

> Every command takes `entry_id` (the Parqet account integration entry) plus a `portfolio_id` selector. `portfolio_id` may be omitted when the account has exactly one portfolio.

### `parqet/get_performance`

Fetch performance data with a specific interval. Supports single or multi-portfolio aggregation.

```json
{
  "type": "parqet/get_performance",
  "entry_id": "<config_entry_id>",
  "portfolio_id": "<portfolio_id>",
  "interval": "ytd"
}
```

To aggregate multiple portfolios within the same account, pass `portfolio_ids`:

```json
{
  "type": "parqet/get_performance",
  "entry_id": "<config_entry_id>",
  "portfolio_ids": ["<portfolio_id_1>", "<portfolio_id_2>"],
  "interval": "ytd"
}
```

The response includes the `currency` of all amounts. Portfolios with different currencies are converted by Parqet into the one most of them use.

### `parqet/get_holdings`

Returns cached holdings data for a portfolio.

```json
{
  "type": "parqet/get_holdings",
  "entry_id": "<config_entry_id>",
  "portfolio_id": "<portfolio_id>"
}
```

### `parqet/get_activities`

Fetch activities with optional filtering and pagination.

```json
{
  "type": "parqet/get_activities",
  "entry_id": "<config_entry_id>",
  "portfolio_id": "<portfolio_id>",
  "activity_type": ["buy", "sell"],
  "limit": 50,
  "cursor": null
}
```

### `parqet/get_snapshot`

Returns daily P&L data computed from stored snapshots.

```json
{
  "type": "parqet/get_snapshot",
  "entry_id": "<config_entry_id>",
  "portfolio_id": "<portfolio_id>"
}
```

### `parqet/take_snapshot`

Manually trigger a snapshot capture.

```json
{
  "type": "parqet/take_snapshot",
  "entry_id": "<config_entry_id>",
  "portfolio_id": "<portfolio_id>"
}
```

### `parqet/purge_snapshots`

Clear all stored snapshot data.

```json
{
  "type": "parqet/purge_snapshots",
  "entry_id": "<config_entry_id>",
  "portfolio_id": "<portfolio_id>"
}
```

### `parqet/frontend_diagnostics`

Returns frontend registration diagnostics for debugging card loading issues.

```json
{
  "type": "parqet/frontend_diagnostics"
}
```

## Device Page

Each portfolio appears as a device with all sensors, calendar entity, diagnostics, and automation support.

<p align="center">
  <img src="https://raw.githubusercontent.com/cubinet-code/ha-parqet-companion/main/docs/screenshots/sensors.png" alt="Device Page" width="700">
</p>

## Troubleshooting

### Enable Debug Logging

```yaml
logger:
  default: warning
  logs:
    custom_components.parqet: debug
```

Logs can contain portfolio names and IDs. Remove them before posting a log in a public issue.

### Common Issues

| Issue | Solution |
|-------|----------|
| "Missing configuration" during setup | Ensure you've restarted HA after installing the integration — OAuth registers on first load |
| Sensors show "unavailable" | Check that your Parqet OAuth token hasn't expired; re-authenticate in integration settings |
| Card shows "No Parqet portfolios found" | Ensure the integration is set up with at least one portfolio |
| Repair issue "Portfolio X removed from Parqet" | The portfolio was deleted on Parqet's side and has been pruned from the entry. Use **Reconfigure** on the integration entry to pick a different set of portfolios. |
| Log: `Migration handler not found for entry … for parqet` | The integration code on disk is older than your stored ConfigEntry schema (typically after a downgrade). Re-install the latest release and restart HA. |
| "Reconfigure required for Parqet" banner appears repeatedly | Parqet rejected the stored refresh token (HTTP 4xx on `/oauth2/token`). Click the banner, complete the OAuth flow again, and the integration will resume normally. |

### Diagnostics

Download diagnostic data from the device page (**Download diagnostics**). Tokens, names, IDs and amounts are redacted automatically; only the structure, asset types and currencies stay visible.

For card-loading issues ("custom element doesn't exist: parqet-companion-card", "Configuration error"), call the **Parqet: Dump diagnostics** action from **Developer tools** > **Actions**. It posts a snapshot of the frontend registration, Lovelace resources, and coordinator state as a persistent notification you can screenshot for support.

## Removal

1. Go to **Settings** > **Devices & Services** > **Parqet Companion** and delete every Parqet entry
2. Remove Parqet Companion from the Marketplace or HACS, or delete `config/custom_components/parqet` if you installed it manually
3. Restart Home Assistant

## Contributing

Contributions are welcome!

```bash
# Clone
git clone https://github.com/cubinet-code/ha-parqet-companion.git
cd ha-parqet-companion

# Frontend
npm install && npm run build

# Python tests
pip install pytest-homeassistant  # needs Python 3.14
pytest tests/

# Lint
ruff check custom_components/parqet/
```

### Architecture

```
custom_components/parqet/
├── __init__.py          # Entry point, platform setup
├── api.py               # Async Parqet Connect API client
├── rate_limit.py        # Shared rate-limit handling
├── oauth.py             # OAuth2 + PKCE client
├── config_flow.py       # Account setup, portfolio selection, options
├── migration.py         # Upgrade from the v0.3.x entry layout
├── portfolio_sync.py    # Removes portfolios deleted on Parqet
├── coordinator.py       # DataUpdateCoordinator (polls every 15 min)
├── entity.py            # Shared base entity class
├── sensor.py            # 23 sensors per portfolio, plus account total and Combined sensors
├── calendar.py          # Calendar entity (activities as events)
├── snapshot.py          # Daily snapshot store
├── snapshot_ws.py       # WebSocket commands for snapshots
├── websocket_api.py     # WebSocket commands for the Lovelace cards
├── services.py          # Actions: get holdings, get activities, dump diagnostics
├── diagnostics.py       # Debug data export with token redaction
├── translations/        # English and German
└── frontend/
    └── parqet-card.js   # Built Lovelace card bundle

src/                     # TypeScript source for the Lovelace cards
├── parqet-card.ts       # Main card (tabs, editor)
├── parqet-snapshot-card.ts  # Daily snapshot card
├── discovery.ts         # Finds portfolios in the entity registry
├── localize.ts          # English and German card texts
├── views/               # Performance, Holdings, Activities
└── components/          # Donut chart, stacked bar, selectors
```

## License

MIT License — see [LICENSE](https://github.com/cubinet-code/ha-parqet-companion/blob/main/LICENSE) for details.

## Acknowledgments

- [Parqet](https://www.parqet.com) for the Connect API
- [Home Assistant](https://www.home-assistant.io) community
