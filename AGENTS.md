# StockAlert — agent instructions

> **IMPORTANT: DO NOT ASSIGN DEVELOPER WORK TO THE USER!**
> The user is the project manager, NOT a developer. If you need to:
>
> - Update code (frontend, backend, Vercel, etc.) → DO IT YOURSELF
> - Push to git → DO IT YOURSELF
> - Deploy to Vercel → Push to git, it auto-deploys from `backend/` folder
> - Install a package or tool → ASK the user to install it
>
> NEVER say "copy this code and paste it" or "update this in Vercel dashboard".
> Just make the changes and push them.

> **IMPORTANT: Be a PROACTIVE Product Advisor!**
> Don't just implement what's asked - think like a product designer:
>
> - **Simplify UX**: If a feature adds complexity users don't need, suggest removing it
> - **"It Just Works"**: Modern apps don't ask users to configure things that should be automatic
> - **Fewer Choices = Better**: Don't expose settings users shouldn't need to think about
> - **Challenge Requirements**: If something seems over-engineered, say so and propose simpler alternatives
> - **Think Like a User**: Would your mom understand this UI? If not, simplify it
>
> Examples of good advice:
>
> - "Do users really need a Start/Stop button, or should the service just always run?"
> - "This setting adds complexity - can we just pick a sensible default?"
> - "Instead of 3 options, what if we just did the right thing automatically?"

> **IMPORTANT: Read [`docs/LESSONS_LEARNED.md`](docs/LESSONS_LEARNED.md) before making changes!**
> It contains critical information about build processes, common pitfalls, and solutions to problems encountered during development.

## Quick Reference (from Lessons Learned)

### Build Commands

```bash
# Kill running app first (use // for Windows flags in Git Bash)
taskkill //F //IM StockAlert.exe

# Build (use setup_msi.py, NOT cx_Freeze directly)
python setup_msi.py build_exe

# Launch for testing
"./build/exe.win-amd64-3.12/StockAlert.exe" &
```

### Inno Setup Location (for creating installers)

```
%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe
```

**NOT** in Program Files - it's in the user's AppData folder!

### Key Gotchas

- **Config Location**: Stored in `%APPDATA%\StockAlert\config.json` (persists across rebuilds!)
- **Rate Limiter**: Must be a singleton shared across all FinnhubProvider instances
- **Startup Dialogs**: Must show AFTER UI is created, via QTimer.singleShot()
- **API Key Storage**: Keyring fails in frozen exe; uses config.json fallback
- **Translations**: Always update BOTH en.json AND es.json
- **Currency Display**: All prices stored in USD internally; `CurrencyFormatter` handles display conversion
- **Exchange Rate API**: Key embedded in app (`exchange_rate.py`), cached 1 hour

---

## WhatsApp/SMS Backend (Vercel)

> **MIGRATION COMPLETE (2026-07-14).** WhatsApp sending runs on Meta's
> WhatsApp Cloud API (Graph API) directly — PR #18, production-verified on
> the "CushLabs Notifications" WABA. **There is no Twilio code left in the
> send path.** Twilio's only remaining role is hosting the underlying phone
> number (+13072842785); it carries no messages and bills no per-message
> WhatsApp fees. See `operating-system/cushlabs/whatsapp-infrastructure.md`
> for the cross-project picture. `docs/WHATSAPP_MIGRATION_PROMPT.md` is the
> historical spec, kept for context only — it is not a live plan.

### Vercel Project

- **Project URL**: https://vercel.com/rcushmaniii-projects/stockalert-api
- **API Endpoint**: `https://stockalert-api.vercel.app/api/send_whatsapp` (UNDERSCORE, not hyphen!)
- **Source Code**: `backend/api/send_whatsapp.py` (deployed via CLI — see below, NOT on git push)

### Vercel Deployment (CLI Required)

- The `backend/` folder is NOT auto-deployed via Git
- **To deploy**: `cd backend && vercel --prod`
- Vercel CLI must be installed and authenticated
- Project: `rcushmaniii-projects/stockalert-api`
- Production URL: `https://stockalert-api.vercel.app`

### Meta WhatsApp Cloud API Configuration

- **Sender number**: +13072842785 (hosted by Twilio, registered into CushLabs' own WABA — not a Twilio-managed WhatsApp Sender)
- **WABA**: CushLabs Notifications — `1669695934130784` (fresh WABA created 2026-07-14 after the legacy "Rank It Better" WABA proved unusable for direct Cloud API sends — persistent #200 errors with fully correct config; see `operating-system/cushlabs/whatsapp-infrastructure.md`)
- **Phone Number ID**: `1203172156219078` (changed when the number moved WABAs)
- **Credentials** (Vercel env vars): `WHATSAPP_TOKEN` (System User, never-expiry), `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_WABA_ID`, `GRAPH_API_VERSION` (pin `v25.0`)
- Send path calls `POST https://graph.facebook.com/{GRAPH_API_VERSION}/{WHATSAPP_PHONE_NUMBER_ID}/messages` directly via stdlib `urllib` — no SDK dependency

**Templates:**

| Template    | Meta template name  | Variables                                                           | Purpose                                    |
| ----------- | ------------------- | ------------------------------------------------------------------- | ------------------------------------------ |
| Price Alert | `stock_price_alert` | `{{1}}`=symbol, `{{2}}`=price, `{{3}}`=direction, `{{4}}`=threshold | Alert when price crosses threshold         |
| Opt-In      | `whatsapp_optin`    | `{{1}}`=stock_count                                                 | Request consent when user enables WhatsApp |

Definitions live in `backend/scripts/whatsapp_templates.py`; submit via
`backend/scripts/submit_templates.py`, check approval via
`backend/scripts/template_status.py`. Both must be **APPROVED** in Meta's
WhatsApp Manager before they'll send — this replaces the old Twilio Content
Template SIDs (`HX138b713346901520a4a6d48e21ec3e68`, `HX777abe17f68d1daf042e9771c7c96451`), which are now retired.

**Opt-In Flow:**

- Sent automatically when user first enables WhatsApp alerts
- Shows "Yes, enable alerts" / "No thanks" buttons
- Tracked via `whatsapp_optin_sent` config flag (won't re-send)

### IMPORTANT: Templates Required!

WhatsApp Business numbers CANNOT send freeform messages. You MUST use `template_data`, not `message`. Freeform only works if user messaged you in last 24 hours.

### API Request Format

```json
POST /api/send_whatsapp
{
  "phone": "+5213315590572",
  "template_data": {"1": "AAPL", "2": "182.50", "3": "above", "4": "180.00"}
}
```

**Note**: Endpoint is `send_whatsapp` (underscore), NOT `send-whatsapp` (hyphen)! Request/response contract is unchanged by the Twilio→Meta migration — only the backend implementation changed.

### Desktop App Integration

- `src/stockalert/core/whatsapp_service.py` calls the Vercel API. Renamed from `twilio_service.py` on 2026-08-27; it never called the Twilio SDK, and the stale name had already caused one wrong conclusion in a spend audit
- Phone numbers are validated via `phone_utils.py` using `phonenumbers` library

### API Key Authentication (Internal)

The WhatsApp backend requires an API key for authentication. This is **completely invisible to users**:

- The API key is **embedded in the app** (XOR-obfuscated in `api_key_manager.py`)
- On startup, `provision_stockalert_api_key()` auto-stores it in Windows Credential Manager
- Users just toggle "Enable WhatsApp" - no key entry required
- The key is set in Vercel as `API_KEY` environment variable
- **DO NOT** expose this key to users or ask them to configure it

### Rate Limiting

The WhatsApp send endpoint (`backend/api/send_whatsapp.py`) enforces rate
limits via Upstash Redis (REST API, no SDK - same no-dependency approach as
the Graph API calls):

- Per-recipient: 10/minute, 60/hour (env: `RATE_LIMIT_PER_NUMBER_PER_MINUTE`,
  `RATE_LIMIT_PER_NUMBER_PER_HOUR`)
- Global (all traffic on the endpoint): 100/minute, 2000/hour (env:
  `RATE_LIMIT_GLOBAL_PER_MINUTE`, `RATE_LIMIT_GLOBAL_PER_HOUR`)
- `KV_REST_API_URL` / `KV_REST_API_TOKEN` are auto-injected by the Vercel
  Upstash marketplace integration once a database is linked to the
  `stockalert-api` Vercel project (Vercel uses the legacy "Vercel KV"
  naming, not the raw `UPSTASH_REDIS_REST_*` names - code checks both,
  preferring `KV_REST_API_*`)
- **Fails open**: if Upstash isn't configured or unreachable, requests are
  allowed through rather than blocked - a Redis outage should never stop a
  legitimate stock alert
- Exceeding a window returns `429` with a `Retry-After` header

### Mexican Phone Numbers

Mexican mobile numbers are special:

- Standard format: `+52` + 10 digits (e.g., `+523315590572`)
- WhatsApp format: `+521` + 10 digits (e.g., `+5213315590572`) - needs the "1" prefix
- The `phonenumbers` library may reject +521 as "too long" - we handle this specially in `phone_utils.py`

---

## Cloud Monitor (Cloudflare Worker)

> **The cloud monitor is the only WhatsApp sender (since 2026-12-02).** The
> desktop app is where thresholds are set; it pushes its watchlist to the
> Worker's `POST /sync` on start, on every config change, and every 30
> minutes. While the last sync succeeded the desktop sends Windows
> notifications only; if the cloud is unreachable it sends WhatsApp itself
> until sync recovers (duplicates at worst, never silence). Code:
> `src/stockalert/core/cloud_sync.py`, `worker/src/sync.ts`.
>
> **Sync credential per install.** `python scripts/provision_cloud_sync.py --user REPLACE_WITH_CLOUD_USER_ID`
> stores a random credential in Windows Credential Manager plus
> `%APPDATA%\StockAlert\cloud_sync.json`, and only its SHA-256 in D1
> `users.sync_token_hash`. An install without one keeps sending WhatsApp
> itself, exactly as before.

- **Live**: `https://stockalert-monitor.rcushmaniii.workers.dev`
- **Source**: `worker/` (TypeScript, Cloudflare Workers + D1 + cron triggers)
- **Cron**: every 5 minutes; exits immediately with **zero** Finnhub calls
  outside 09:30–16:00 ET Mon–Fri (holidays and half days in `src/market-hours.ts`)
- **Deploy**: `cd worker && pnpm run deploy` — this is NOT deployed by git push.
  Use `pnpm run deploy`, not `pnpm deploy`: the bare form is pnpm's own
  built-in workspace `deploy` command, not this package's script
- **Tests**: `cd worker && pnpm test` (rules and sync validation); also run in CI
- **Schema changes**: add a file under `worker/migrations/`, apply it with
  `npx wrangler d1 execute stockalert --remote --file=migrations/FILE.sql`
  (after `npx wrangler d1 export stockalert --remote --output=REPLACE_WITH_BACKUP_PATH.sql`),
  and mirror it in `schema.sql`
- **Secrets**: `wrangler secret bulk .dev.vars` (never per-key `secret put` in
  a loop — stdin piping fails silently in non-TTY contexts)

**Why it exists:** the desktop app's polling loop only runs while the PC is
awake, so alerts silently stopped exactly when they mattered most. WhatsApp
is the delivery surface, so no mobile app is needed.

**Alerting rule — transitions, not levels.** Rules live in `worker/src/rules.ts`
(mirrored for desktop toasts in `src/stockalert/core/alert_state.py`). An alert
fires when a price _crosses into_ its high/low band. A stock sitting above its
threshold all afternoon sends **one** message, not one every 5 minutes. It
re-arms only after the price moves back across the line by 2% — without that
buffer ALB alerted 4 times on 2026-09-15 hovering at $112.87–$113.00 against a
$113 line. One "still below" reminder goes out at 09:35 New York on the first
trading day of the week (Tuesday after a Monday holiday) for anything still
past its line, reusing the `stock_price_alert` template with "still below" in
`{{3}}`. A new watch or an edited threshold is baselined silently. State lives
in D1 `alert_state`. **Holidays are a hardcoded list in
`worker/src/market-hours.ts` that ends with 2027** — extend it before 2028.

**Multi-user by construction.** Every table carries `user_id` and the WhatsApp
recipient lives in the `users` table, never an env var — per the CushLabs rule
that no global may hold a tenant-specific value. Adding a user is an `INSERT`.

**IMPORTANT — deploying a new Worker trips the security tripwire.** Any new
Cloudflare Worker on the account must be added to `ALLOWLIST` in
`cushlabs-messenger-bot/scripts/security-audit.mjs`, or the 6-hourly audit
sends Robert a WhatsApp "possible compromise" alert. This happened on
2026-07-25 with `stockalert-monitor`.

---

## Project Overview

StockAlert is a commercial-grade Windows desktop application for real-time stock price monitoring with customizable alerts. It runs in the system tray, monitors stock prices during market hours, and sends Windows toast notifications when price thresholds are breached.

## Architecture

```
src/stockalert/
├── __init__.py           # Package version and exports
├── __main__.py           # Entry point (python -m stockalert)
├── app.py                # Main application orchestrator
├── core/                 # Business logic
│   ├── monitor.py        # Stock price monitoring
│   ├── alert_manager.py  # Notification handling
│   ├── config.py         # Configuration management
│   └── paths.py          # Persistent path management (AppData)
├── api/                  # External API integration
│   ├── base.py           # Abstract provider interface
│   ├── finnhub.py        # Finnhub API client
│   └── rate_limiter.py   # Token bucket rate limiting
├── ui/                   # PyQt6 user interface
│   ├── main_window.py    # Main application window
│   ├── tray_icon.py      # System tray integration
│   ├── dialogs/          # Modal dialogs
│   └── widgets/          # Reusable widgets
├── i18n/                 # Internationalization
│   ├── translator.py     # Translation manager
│   └── locales/          # Language files (en.json, es.json)
└── utils/                # Utilities
    ├── market_hours.py   # Market hours detection
    └── logging_config.py # Logging setup
```

## Code Standards

### Type Hints

- All functions must have complete type annotations
- Use `from __future__ import annotations` in all modules
- Run `mypy src/` to verify - must pass with zero errors

### Docstrings

- All public classes and functions need docstrings
- Use Google-style docstrings:

```python
def fetch_price(symbol: str, timeout: float = 5.0) -> float | None:
    """Fetch current stock price from Finnhub API.

    Args:
        symbol: Stock ticker symbol (e.g., "AAPL")
        timeout: Request timeout in seconds

    Returns:
        Current stock price, or None if unavailable

    Raises:
        RateLimitError: If API rate limit exceeded
    """
```

### Naming Conventions

- Classes: `PascalCase`
- Functions/methods: `snake_case`
- Constants: `UPPER_SNAKE_CASE`
- Private members: `_leading_underscore`
- Translation keys: `category.subcategory.name` (e.g., `alerts.high.title`)

### Error Handling

- Never use bare `except:`
- Log exceptions with `logger.exception()` for stack traces
- Use custom exceptions for domain-specific errors
- Always clean up resources (use context managers)

## Key Components

### Rate Limiter (`api/rate_limiter.py`)

Token bucket algorithm for Finnhub's 60 calls/minute limit:

- Allows bursts up to 10 calls
- Refills at 1 token/second
- Use `await limiter.acquire()` before each API call

### Translator (`i18n/translator.py`)

Simple JSON-based translation system:

- Load with `translator.set_language("es")`
- Get strings with `_("alerts.high.title")` shorthand
- Supports runtime language switching

### Config Manager (`core/config.py`)

JSON configuration with validation:

- Schema validation on load
- Migration support for older configs
- Thread-safe read/write operations

## Common Tasks

### Adding a New Translation String

1. Add to `src/stockalert/i18n/locales/en.json`:
   ```json
   { "category": { "new_key": "English text" } }
   ```
2. Add to `src/stockalert/i18n/locales/es.json`:
   ```json
   { "category": { "new_key": "Spanish text" } }
   ```
3. Use in code: `_("category.new_key")`

### Adding a New Setting

1. Update schema in `core/config.py`
2. Add default value in `DEFAULT_CONFIG`
3. Add UI controls in `ui/dialogs/settings_dialog.py`
4. Add translation keys for labels

### Adding a New API Provider

1. Create `api/new_provider.py` implementing `BaseProvider`
2. Implement required methods: `get_price()`, `validate_symbol()`
3. Add provider option in config schema
4. Register in provider factory

## Testing

### Run Tests

```bash
# All tests
pytest

# With coverage
pytest --cov=src/stockalert --cov-report=html

# Only unit tests
pytest tests/unit/

# Only GUI tests
pytest tests/gui/ -m gui

# Skip slow tests
pytest -m "not slow"
```

### Test Fixtures

Common fixtures in `conftest.py`:

- `mock_finnhub`: Mocked Finnhub client
- `sample_config`: Valid test configuration
- `qtbot`: PyQt6 test helper (from pytest-qt)

### GUI Testing

Use `pytest-qt` for widget testing:

```python
def test_add_ticker(qtbot, main_window):
    qtbot.addWidget(main_window)
    qtbot.mouseClick(main_window.add_button, Qt.LeftButton)
    assert main_window.ticker_dialog.isVisible()
```

## Build & Package

### Development Install

```bash
pip install -e ".[dev]"
pre-commit install
```

### Build Executable

```bash
# Kill any running instance first
taskkill //F //IM StockAlert.exe

# Build with cx_Freeze (via setup_msi.py)
python setup_msi.py build_exe

# Output: build/exe.win-amd64-3.12/StockAlert.exe
```

### Create Installer (Inno Setup)

```bash
# Inno Setup is in AppData, NOT Program Files!
"%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" installer.iss

# Output: dist/StockAlert_Setup.exe
```

### Linting

```bash
# Check
ruff check src/

# Fix auto-fixable issues
ruff check src/ --fix

# Format
ruff format src/
```

## Environment Variables

| Variable          | Required | Description                                    |
| ----------------- | -------- | ---------------------------------------------- |
| `FINNHUB_API_KEY` | Yes      | Finnhub API key for stock data (user-provided) |
| `LOG_LEVEL`       | No       | Logging level (default: INFO)                  |
| `DEBUG_MODE`      | No       | Enable debug features                          |

**Note**: The Finnhub API key is stored in `%APPDATA%\StockAlert\config.json` after user enters it in Settings. No `.env` file is needed for production builds.

## Dependencies

### Runtime

- PyQt6: GUI framework
- finnhub-python: Stock data API
- python-dotenv: Environment variables
- winotify: Windows notifications
- pytz: Timezone handling
- Pillow: Image processing

### Development

- pytest, pytest-qt, pytest-cov: Testing
- ruff: Linting and formatting
- mypy: Type checking
- pre-commit: Git hooks

## Important Notes

1. **Market Hours**: The app only actively monitors during US market hours (9:30 AM - 4:00 PM ET, Mon-Fri, excluding holidays)

2. **Rate Limiting**: Finnhub free tier allows 60 calls/minute. The rate limiter MUST be a singleton shared across all FinnhubProvider instances (see `api/finnhub.py`).

3. **Thread Safety**: UI updates must happen on the main thread. Use Qt signals for cross-thread communication.

4. **Windows Only**: This app uses Windows-specific features (winotify, system tray). It will not run on Linux/macOS.

5. **Bilingual**: All user-facing text must have entries in both `en.json` and `es.json`.

6. **Startup Order**: Never show dialogs before UI is created. Use `QTimer.singleShot()` to delay startup dialogs.

7. **API Key Storage**: Keyring may fail in frozen exe; `api_key_manager.py` has config.json fallback.

8. **See Also**: [`docs/LESSONS_LEARNED.md`](docs/LESSONS_LEARNED.md) for detailed troubleshooting and patterns.

9. **WhatsApp via Vercel**: The desktop app calls the Vercel backend API, which sends on Meta's WhatsApp Cloud API. Nothing in this repo calls Twilio. See "WhatsApp/SMS Backend" above.

10. **Phone Validation**: Uses `phonenumbers` library in `core/phone_utils.py`. Mexican numbers with +521 prefix need special handling.

11. **WhatsApp API Key**: The backend authentication key is embedded in the app and auto-provisioned. Users never see or manage this key - they just enable WhatsApp alerts and it works.

12. **Vercel Deployment Protection**: If WhatsApp returns 401, check that Vercel Deployment Protection is disabled for the API project, or verify the embedded API key matches the Vercel `API_KEY` environment variable.
