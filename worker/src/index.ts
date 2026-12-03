/**
 * StockAlert cloud monitor - Cloudflare Worker.
 *
 * Runs on a cron trigger every 5 minutes. During US market hours it fetches a
 * quote for every enabled watch and applies the rules in ./rules.ts: one
 * WhatsApp alert per crossing into the high or low band, re-armed only after
 * the price moves back past a 2% buffer, plus one "still below" reminder at
 * 09:35 New York on the first trading day of the week.
 *
 * This is the only WhatsApp sender. The desktop app is where thresholds are
 * set; it pushes its watchlist to POST /sync (./sync.ts) and stops sending
 * WhatsApp itself once a sync succeeds.
 */

import { getQuote } from "./finnhub";
import { marketStatus } from "./market-hours";
import { decide, type StoredState } from "./rules";
import { handleSync } from "./sync";
import type { Env, RunSummary, User, Watch, Zone } from "./types";
import { type AlertDirection, sendPriceAlert } from "./whatsapp";

interface StateRow {
  symbol: string;
  zone: Zone;
  low_threshold: number | null;
  high_threshold: number | null;
  reminder_week: string | null;
}

/** Persist the per-symbol state, creating the row when absent. */
async function upsertState(
  env: Env,
  userId: string,
  symbol: string,
  state: StoredState,
  price: number,
  alerted: boolean,
): Promise<void> {
  await env.DB.prepare(
    `INSERT INTO alert_state
       (user_id, symbol, zone, low_threshold, high_threshold, reminder_week,
        last_price, last_alert_at, updated_at)
     VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, datetime('now'))
     ON CONFLICT(user_id, symbol) DO UPDATE SET
       zone = excluded.zone,
       low_threshold = excluded.low_threshold,
       high_threshold = excluded.high_threshold,
       reminder_week = excluded.reminder_week,
       last_price = excluded.last_price,
       last_alert_at = COALESCE(excluded.last_alert_at, alert_state.last_alert_at),
       updated_at = datetime('now')`,
  )
    .bind(
      userId,
      symbol,
      state.zone,
      state.low,
      state.high,
      state.reminderWeek,
      price,
      alerted ? new Date().toISOString() : null,
    )
    .run();
}

/**
 * Execute one monitoring pass.
 *
 * @param force Run even when the market is closed (manual admin trigger).
 */
export async function runCheck(env: Env, force = false): Promise<RunSummary> {
  const startedAt = Date.now();
  const status = marketStatus(new Date(), env.MARKET_TZ);

  if (!status.open && !force) {
    const summary: RunSummary = {
      marketOpen: false,
      reason: status.reason,
      checked: 0,
      alertsSent: 0,
      errors: 0,
      durationMs: Date.now() - startedAt,
    };
    await recordRun(env, summary);
    return summary;
  }

  const users = await env.DB.prepare(
    "SELECT id, whatsapp_phone, locale FROM users WHERE enabled = 1",
  ).all<User>();

  let checked = 0;
  let alertsSent = 0;
  let errors = 0;

  for (const user of users.results) {
    const watches = await env.DB.prepare(
      `SELECT symbol, name, low_threshold, high_threshold
       FROM watches WHERE user_id = ?1 AND enabled = 1`,
    )
      .bind(user.id)
      .all<Watch>();

    if (watches.results.length === 0) continue;

    const states = await env.DB.prepare(
      `SELECT symbol, zone, low_threshold, high_threshold, reminder_week
       FROM alert_state WHERE user_id = ?1`,
    )
      .bind(user.id)
      .all<StateRow>();

    const storedState = new Map<string, StoredState>(
      states.results.map((row) => [
        row.symbol,
        {
          zone: row.zone,
          low: row.low_threshold,
          high: row.high_threshold,
          reminderWeek: row.reminder_week,
        },
      ]),
    );

    // 8 symbols per user is comfortably inside Finnhub's 60 calls/minute.
    const quotes = await Promise.all(
      watches.results.map(async (watch) => ({
        watch,
        quote: await getQuote(watch.symbol, env.FINNHUB_API_KEY),
      })),
    );

    for (const { watch, quote } of quotes) {
      if (quote === null) {
        errors += 1;
        continue;
      }
      checked += 1;

      const decision = decide(
        storedState.get(watch.symbol) ?? null,
        quote.current,
        watch.low_threshold,
        watch.high_threshold,
        status.date,
        status.time,
      );

      if (decision.alert === null) {
        await upsertState(
          env,
          user.id,
          watch.symbol,
          decision.next,
          quote.current,
          false,
        );
        continue;
      }

      const { zone, reminder } = decision.alert;
      const threshold =
        zone === "high"
          ? (watch.high_threshold ?? 0)
          : (watch.low_threshold ?? 0);
      const side = zone === "high" ? "above" : "below";
      const direction: AlertDirection = reminder ? `still ${side}` : side;

      const result = await sendPriceAlert(
        env,
        user.whatsapp_phone,
        watch.symbol,
        quote.current,
        direction,
        threshold,
      );

      await env.DB.prepare(
        `INSERT INTO alert_log
           (user_id, symbol, price, threshold, direction, status, wamid, error_code)
         VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8)`,
      )
        .bind(
          user.id,
          watch.symbol,
          quote.current,
          threshold,
          direction,
          result.ok ? "sent" : "failed",
          result.wamid ?? null,
          result.errorCode ?? null,
        )
        .run();

      if (result.ok) {
        alertsSent += 1;
        await upsertState(
          env,
          user.id,
          watch.symbol,
          decision.next,
          quote.current,
          true,
        );
      } else {
        // Leave the stored state untouched so the next pass decides the same
        // way and retries the send, instead of recording a crossing nobody
        // was told about.
        errors += 1;
      }
    }
  }

  const summary: RunSummary = {
    marketOpen: status.open,
    reason: force && !status.open ? `forced (${status.reason})` : status.reason,
    checked,
    alertsSent,
    errors,
    durationMs: Date.now() - startedAt,
  };
  await recordRun(env, summary);
  return summary;
}

/** Append a row to run_log for observability. */
async function recordRun(env: Env, summary: RunSummary): Promise<void> {
  await env.DB.prepare(
    `INSERT INTO run_log (market_open, reason, checked, alerts_sent, errors, duration_ms)
     VALUES (?1, ?2, ?3, ?4, ?5, ?6)`,
  )
    .bind(
      summary.marketOpen ? 1 : 0,
      summary.reason,
      summary.checked,
      summary.alertsSent,
      summary.errors,
      summary.durationMs,
    )
    .run();
}

function json(data: unknown, statusCode = 200): Response {
  return new Response(JSON.stringify(data, null, 2), {
    status: statusCode,
    headers: { "Content-Type": "application/json" },
  });
}

function isAdmin(request: Request, env: Env): boolean {
  const provided = request.headers.get("X-Admin-Key");
  return Boolean(env.ADMIN_KEY) && provided === env.ADMIN_KEY;
}

export default {
  /** Cron entry point. */
  async scheduled(
    _event: ScheduledController,
    env: Env,
    ctx: ExecutionContext,
  ): Promise<void> {
    ctx.waitUntil(
      runCheck(env).then((summary) => {
        console.log(
          `run: open=${summary.marketOpen} reason=${summary.reason} ` +
            `checked=${summary.checked} sent=${summary.alertsSent} ` +
            `errors=${summary.errors} ${summary.durationMs}ms`,
        );
      }),
    );
  },

  /** HTTP entry point - health check plus admin endpoints. */
  async fetch(request: Request, env: Env): Promise<Response> {
    const url = new URL(request.url);

    if (url.pathname === "/health" || url.pathname === "/") {
      const status = marketStatus(new Date(), env.MARKET_TZ);
      const counts = await env.DB.prepare(
        `SELECT
           (SELECT COUNT(*) FROM users WHERE enabled = 1)   AS users,
           (SELECT COUNT(*) FROM watches WHERE enabled = 1) AS watches,
           (SELECT COUNT(*) FROM alert_log)                 AS alerts`,
      ).first<{ users: number; watches: number; alerts: number }>();

      const lastRun = await env.DB.prepare(
        "SELECT created_at, reason, checked, alerts_sent, errors FROM run_log ORDER BY id DESC LIMIT 1",
      ).first();

      return json({
        service: "stockalert-monitor",
        ok: true,
        market: status,
        counts,
        lastRun,
      });
    }

    if (url.pathname === "/sync" && request.method === "POST") {
      return handleSync(request, env);
    }

    if (url.pathname === "/check" && request.method === "POST") {
      if (!isAdmin(request, env)) return json({ error: "unauthorized" }, 401);
      const force = url.searchParams.get("force") === "1";
      return json(await runCheck(env, force));
    }

    if (url.pathname === "/alerts") {
      if (!isAdmin(request, env)) return json({ error: "unauthorized" }, 401);
      const rows = await env.DB.prepare(
        `SELECT symbol, price, threshold, direction, status, error_code, created_at
         FROM alert_log ORDER BY id DESC LIMIT 25`,
      ).all();
      return json(rows.results);
    }

    if (url.pathname === "/runs") {
      if (!isAdmin(request, env)) return json({ error: "unauthorized" }, 401);
      const rows = await env.DB.prepare(
        `SELECT market_open, reason, checked, alerts_sent, errors, duration_ms, created_at
         FROM run_log ORDER BY id DESC LIMIT 25`,
      ).all();
      return json(rows.results);
    }

    if (url.pathname === "/state") {
      if (!isAdmin(request, env)) return json({ error: "unauthorized" }, 401);
      const rows = await env.DB.prepare(
        `SELECT w.symbol, w.low_threshold, w.high_threshold,
                s.zone, s.reminder_week, s.last_price, s.last_alert_at, s.updated_at
         FROM watches w
         LEFT JOIN alert_state s ON s.user_id = w.user_id AND s.symbol = w.symbol
         WHERE w.enabled = 1
         ORDER BY w.symbol`,
      ).all();
      return json(rows.results);
    }

    return json({ error: "not found" }, 404);
  },
};
