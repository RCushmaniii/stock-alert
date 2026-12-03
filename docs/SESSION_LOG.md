# Session Log — ai-stock-alert

Entries are newest-first. Each entry documents one Claude Code working session.

---

<!-- New entries go above this line -->

## Open Items

> Standing register. An item leaves this list only when it has been verified end to end.

### The cloud's weekly reminder has never run for real

**Medium** · opened 2026-12-02 · blocks: trust that the cloud-only WhatsApp design works

The first live reminder is due Monday 2026-12-07 08:35 Guadalajara (09:35 New York) for ALB and
RTPPF if they are still below their lines. The rules are unit tested and the D1 query was run by
hand, but no reminder has been sent by the deployed Worker yet.

**Next:** after 09:40 New York on 2026-12-07, query D1 `alert_log` for rows on that date and
confirm one reminder per symbol, no duplicates from the desktop app.

### Tray icon blank on first launch at login: fix unconfirmed

**Low** · opened 2026-12-02 · blocks: nothing; cosmetic

`tray_icon.py` now loads the `.ico` first and re-applies it at 3s and 15s. The log shows "Loaded
ICO tray icon", but the blank-at-login case only reproduces on a real Windows login.

**Next:** after the next reboot, check the tray overflow (^) for the StockAlert icon.

### WhatsApp number is not synced to the cloud

**Low** · opened 2026-12-02 · blocks: a second user, or Robert changing numbers

`POST /sync` sends thresholds and the WhatsApp on/off flag only; D1 `users.phone` keeps whatever
was inserted by hand.

**Next:** when a second user or a number change comes up, add `phone` to the sync payload with
E.164 validation in `worker/src/sync.ts`.

### Market holiday list ends in 2027

**Low** · opened 2026-12-02 · blocks: correct reminders and market-closed checks from 2028-01-01

`worker/src/market-hours.ts` is hardcoded through 2027.

**Next:** during December 2027, append the 2028 NYSE holidays and half days.

### Resolved

- 2026-12-02 · Installed app lacked the once-per-day fix: superseded by PRs #30 and #31, rebuilt
  and reinstalled; service log shows "Cloud sync OK: 9 of 9 watches enabled".

---

## Session: 2026-12-02

### Accomplished

- Alerts fire once per crossing, re-arm only after a 2% move back, plus one "still below" reminder
  at 09:35 New York on the first trading day of the week (PR #30, desktop `core/alert_state.py`).
- Cloud monitor made the only WhatsApp sender: desktop pushes its watchlist to Worker `POST /sync`
  (per-install credential, SHA-256 in D1), falls back to sending itself if sync fails (PR #31).
  Worker rules in `worker/src/rules.ts`, D1 migration `0001_sync_and_reminders.sql` applied after
  a full export backup. Worker deployed, credential provisioned for user `robert`, app reinstalled.
- Tray icon prefers the `.ico` and re-applies after startup (fix for blank icon at login).
- Cleared all 24 Dependabot alerts (2 critical, all dev-only under `worker/`): vitest 5,
  wrangler 4.170, `ws` override (PR #32). `pnpm audit` clean.

### Decisions Made

- Cloud is the single WhatsApp sender: the desktop app only runs while the PC is awake, and two
  senders produced duplicate and flapping alerts (ALB/RTPPF every 2 hours on Dec 1-2).
- Fallback favors duplicates over silence: the desktop resumes WhatsApp while sync is failing.
- Reminder reuses the approved `stock_price_alert` template ("still below" in `{{3}}`); no new
  Meta template review.

### Immediate Next Steps

- [ ] 2026-12-07 after 09:40 New York: verify the first live reminder in D1 `alert_log` (don't
      break what works: this is the first run of the code path Robert now depends on).
- [ ] After the next reboot: confirm the tray icon shows.

### Technical Debt

- mypy has 61 pre-existing errors in `src/` (unchanged by this session); AGENTS.md says zero.
- `tests/unit/test_ipc_pipe.py` flakes about 1 run in 4 while the installed service holds the pipe.

### Open Questions / Blockers

- None

---

## Session: 2026-09-24

### Accomplished

- At most one price alert per symbol per US/Eastern trading day (#29). New
  `src/stockalert/core/alert_history.py` (`DailyAlertLedger`) persists the last alert day per symbol
  to `%APPDATA%/StockAlert/alert_history.json`; wired into `StockMonitor` and `service.py`. 106 tests pass.
- Cause found from the live config: `check_interval` 7200 with `cooldown` 300, so ALB below $113
  re-alerted on every check; the cooldown was in memory only and reset on restart.

### Decisions Made

- Persisted ledger instead of raising `cooldown` to 86400: the settings dialog clamps cooldown to
  60–7200 and would overwrite it, and an in-memory value still resets on reboot.
- Trading day uses US/Eastern, the market calendar, not UTC or Guadalajara local time.

### Immediate Next Steps

- [ ] Rebuild and reinstall the desktop app (see Open Items), when Robert wants it.

### Technical Debt

- `settings.cooldown` is now mostly redundant with the daily ledger; left in place.

### Open Questions / Blockers

- None

---

## Session: 2026-07-25

### Accomplished

- Built and deployed the cloud monitor (PR #21): Cloudflare Worker + D1 + 5-min cron at `https://stockalert-monitor.rcushmaniii.workers.dev`, `worker/`. Moves the polling loop off the desktop app so alerts fire with the PC off.
- Verified end-to-end in production: 8 watches seeded from the live desktop config, forced run sent a real WhatsApp (CRWD $183.28 above a temporary $180 threshold), second run correctly sent zero (de-dupe), real $270 threshold restored.
- Added retry-with-backoff to `worker/src/finnhub.ts` after one run returned 6/8 failures; never reproduced across ~40 further calls.
- Resolved a WhatsApp "possible compromise" alert: `stockalert-monitor` and `cushlabs-camila-demo` were both verified legitimate and allowlisted in `cushlabs-messenger-bot/scripts/security-audit.mjs` (PRs #144, #145). Audit now reports CLEAN — 8/8 Workers.
- Cleared doc debt (PR #22): PORTFOLIO.md still credited Twilio and flagged `rate_limiting: "N"`; CLAUDE.md still said "MIGRATION IN PROGRESS" and contradicted itself on backend auto-deploy; `backend/scripts/test_real_number.py` hardcoded the retired Rank It Better phone-number id.
- Removed the merged `whatsapp-token-fix` git worktree after verifying its commits were the pre-squash originals of #18/#19.

### Decisions Made

- Cloudflare Workers over the VPS: native cron, no process supervision, matches the CushLabs standard stack.
- Alert on zone _transitions_, not levels — one message per crossing instead of one every cycle.
- Multi-user schema from day one (`user_id` everywhere, recipient in `users`, not an env var) so a second user is an INSERT, not a refactor.
- StockAlert is NOT a Tech Provider case — its future users are consumers, not businesses, so Embedded Signup / `cushlabs-connect` is not its path.
- Did not build a mobile or browser app: WhatsApp is the delivery client.

### Immediate Next Steps

- [ ] Monday 2026-07-27 after 09:30 ET: check `/runs` and `/state` to confirm the unattended cron fired correctly — the last unproven link.
- [ ] Replace the in-memory `new Map()` rate limiter in `cushlabs/workers/camila-demo.js` (line 29) guarding a public `ANTHROPIC_API_KEY` endpoint — P0 per the CushLabs rate-limiting rule.
- [ ] Wire Sentry into `worker/` — currently `run_log` + `wrangler tail` only.

### Technical Debt

- No Sentry on the cloud monitor (`health_status.sentry` now honestly marked "N").
- Market holidays hardcoded through 2027 in `worker/src/market-hours.ts`.
- Desktop app and cloud monitor now hold duplicate ticker/threshold state with no sync.

### Open Questions / Blockers

- Business model for third-party users is deliberately deferred; going cloud inverts PORTFOLIO.md's "local-first / BYO key / one-time purchase" positioning.

---

## Session: 2026-07-15

### Accomplished

- Found and fixed a ~13h production outage: PR #18's merge resolution had shipped the old Twilio `send_whatsapp.py` back to prod (import crash, HTTP 500 on every request). Restored the Meta implementation + kept `KV_REST_API_*` env naming (PR #19); verified live.
- Rotated the Meta System User token after transcript exposure: revoke-all → fresh never-expiry token → Vercel prod env → redeploy → verified end-to-end (Meta's "Revoke tokens" is all-or-nothing per System User; revoke FIRST, then generate).
- Security sweep: git history clean (no secrets ever committed); confirmed the three externally-rolled tokens are all Cloudflare — zero impact on this repo's stack.
- Display name "CushLabs" APPROVED (`name_status: APPROVED` via API); desktop-app alerts confirmed arriving organically.
- Closed the Development-vs-Live question empirically: dev-mode app delivered an approved template to a no-role recipient (+521 33 2938 1425, invite still pending). Live mode only needed for future inbound webhooks.
- Corrected `cushlabs-whatsapp/docs/WHATSAPP_SETUP.md` §8 + troubleshooting (unpublished-app delivery claim disproven; "accepted but not delivered" = free-form outside 24h window).
- Added 12-lesson "WhatsApp Twilio→Meta Migration (July 2026)" section to `docs/LESSONS_LEARNED.md`.

### Decisions Made

- App stays in Development mode permanently for own-WABA outbound use: the Live toggle gates public OAuth/webhooks, not server-to-server sending.
- Future CushLabs products: reuse number + WABA + app, but one System User per product (blast-radius isolation for token rotation).
- Token values must never touch watched files during a session — paste into Vercel dashboard / edit `.env.local` only outside active sessions.

### Immediate Next Steps

- [ ] Retry "Rank It Better" WABA deletion after Twilio's billing cycle settles the BSP-era balance (early August).
- [ ] Check WhatsApp Manager → number → Automations tab for a no-code away-message ("replies not monitored") before real users onboard.
- [ ] Add a "replies aren't monitored" line to `whatsapp_optin` next time templates are revised (edit triggers re-review).

### Technical Debt

- No inbound webhook: replies/button-taps (incl. opt-in buttons) go unheard; delivery-failure callbacks invisible. Required before real users.
- Old expired Quickstart token still sits on line 1 of `backend/.env.local` (`WHATSAPP_TOKEN`) — harmless, delete anytime.

### Open Questions / Blockers

- cushlabs-investment-model auth failure + Cloudflare token re-wiring — with the parallel agent (not this repo's stack).

---

## Session: 2026-07-14

### Accomplished

- Completed the Twilio→Meta WhatsApp migration end-to-end: production template send verified via `https://stockalert-api.vercel.app/api/send_whatsapp` (HTTP 200, delivered to real phone). PR #18 squash-merged.
- Root-caused the persistent `#200` send-permission error: the BSP-era "Rank It Better" WABA was unusable for direct Cloud API sends. Created fresh WABA **CushLabs Notifications** (`1669695934130784`), moved +1 307-284-2785 in (new Phone Number ID `1203172156219078`), voice-verified, registered, subscribed the app — all via Graph API.
- Both templates APPROVED on the new WABA: `stock_price_alert` (UTILITY), `whatsapp_optin` (MARKETING, auto-recategorized).
- Vercel prod env swapped (`WHATSAPP_*` in, `TWILIO_*` removed) and redeployed twice (second deploy picked up `KV_REST_API_*` rate-limit naming from main).
- Deleted the Twilio WhatsApp Sender; archived 4 dead Meta apps; renamed "NY English Page Assistant" → "CushLabs Page Assistant"; updated `operating-system` registry docs (meta-apps-map, whatsapp-infrastructure).

### Decisions Made

- Fresh WABA over Meta Support ticket: identical token sent instantly via non-BSP WABAs but always failed on the BSP-era one — self-serve fix beat an unbounded support queue.
- Display name "CushLabs" (not per-product): shared-number strategy; templates self-identify ("StockAlert Price Alert: ...").
- App stays in Development mode: own-WABA sending needs only Standard Access — no App Review, no publish.

### Immediate Next Steps

- [ ] Delete the retired "Rank It Better" WABA (`1532215101406482`) in Business Settings → WhatsApp accounts (Robert, ~1 min — safe now).
- [ ] Verify display name "CushLabs" cleared review (WhatsApp Manager → Phone numbers → status next to +1 307-284-2785).
- [ ] Desktop-app smoke test: toggle "Enable WhatsApp" in StockAlert and confirm the opt-in + a live alert arrive (contract unchanged; not re-tested post-migration).

### Technical Debt

- `whatsapp_optin` runs as MARKETING (pricier per conversation, stricter pacing) — consider rewording and resubmitting as UTILITY someday.
- No webhook endpoint: async delivery failures (e.g. free-form outside 24h window) are invisible; fine for solo use, needed before real users.

### Open Questions / Blockers

- None.

---
