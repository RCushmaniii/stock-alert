/**
 * POST /sync - the desktop app pushes its watchlist here.
 *
 * The desktop app is where a user sets thresholds; the cloud monitor is the
 * only WhatsApp sender. Whenever the desktop config changes, the app sends
 * the full watchlist, and this handler makes D1 match it.
 *
 * Auth: `Authorization: Bearer <token>`. Each install has its own random
 * token; only its SHA-256 is stored (users.sync_token_hash), so a leaked
 * database row does not grant access. The token identifies the user - the
 * request body never names one.
 */

import type { Env } from "./types";

const MAX_BODY_BYTES = 64 * 1024;
const MAX_WATCHES = 50;
const SYMBOL_RE = /^[A-Z0-9][A-Z0-9.\-]{0,11}$/;

interface SyncWatch {
  symbol: string;
  name: string | null;
  low_threshold: number | null;
  high_threshold: number | null;
  enabled: boolean;
}

interface SyncPayload {
  whatsapp_enabled: boolean;
  watches: SyncWatch[];
}

function json(
  data: unknown,
  status = 200,
  headers: HeadersInit = {},
): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });
}

/** Hex SHA-256 of a string. */
export async function sha256Hex(value: string): Promise<string> {
  const digest = await crypto.subtle.digest(
    "SHA-256",
    new TextEncoder().encode(value),
  );
  return [...new Uint8Array(digest)]
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

function optionalPrice(value: unknown): number | null | undefined {
  if (value === null || value === undefined) return null;
  if (typeof value !== "number" || !Number.isFinite(value) || value <= 0) {
    return undefined; // invalid
  }
  return value;
}

/** Validate and normalize the request body; returns an error string on failure. */
export function parsePayload(body: unknown): SyncPayload | string {
  if (typeof body !== "object" || body === null)
    return "body must be an object";
  const raw = body as Record<string, unknown>;
  if (typeof raw.whatsapp_enabled !== "boolean") {
    return "whatsapp_enabled must be a boolean";
  }
  if (!Array.isArray(raw.watches)) return "watches must be an array";
  if (raw.watches.length > MAX_WATCHES) return `at most ${MAX_WATCHES} watches`;

  const watches: SyncWatch[] = [];
  const seen = new Set<string>();
  for (const item of raw.watches) {
    if (typeof item !== "object" || item === null)
      return "watch must be an object";
    const w = item as Record<string, unknown>;
    const symbol =
      typeof w.symbol === "string" ? w.symbol.trim().toUpperCase() : "";
    if (!SYMBOL_RE.test(symbol))
      return `invalid symbol: ${String(w.symbol).slice(0, 16)}`;
    if (seen.has(symbol)) return `duplicate symbol: ${symbol}`;
    seen.add(symbol);
    const low = optionalPrice(w.low_threshold);
    const high = optionalPrice(w.high_threshold);
    if (low === undefined || high === undefined)
      return `invalid threshold for ${symbol}`;
    if (low !== null && high !== null && low >= high) {
      return `low threshold must be below high for ${symbol}`;
    }
    const name =
      typeof w.name === "string" && w.name.trim()
        ? w.name.trim().slice(0, 120)
        : null;
    watches.push({
      symbol,
      name,
      low_threshold: low,
      high_threshold: high,
      enabled: w.enabled !== false,
    });
  }
  return { whatsapp_enabled: raw.whatsapp_enabled, watches };
}

export async function handleSync(
  request: Request,
  env: Env,
): Promise<Response> {
  const ip = request.headers.get("CF-Connecting-IP") ?? "unknown";
  const { success } = await env.SYNC_LIMITER.limit({ key: `sync:${ip}` });
  if (!success)
    return json({ error: "rate limited" }, 429, { "Retry-After": "60" });

  const auth = request.headers.get("Authorization") ?? "";
  const token = auth.startsWith("Bearer ") ? auth.slice(7).trim() : "";
  if (token.length < 32) return json({ error: "unauthorized" }, 401);

  const user = await env.DB.prepare(
    "SELECT id FROM users WHERE sync_token_hash = ?1",
  )
    .bind(await sha256Hex(token))
    .first<{ id: string }>();
  if (!user) return json({ error: "unauthorized" }, 401);

  const length = Number(request.headers.get("Content-Length") ?? "0");
  if (length > MAX_BODY_BYTES) return json({ error: "body too large" }, 413);
  const text = await request.text();
  if (text.length > MAX_BODY_BYTES)
    return json({ error: "body too large" }, 413);

  let body: unknown;
  try {
    body = JSON.parse(text);
  } catch {
    return json({ error: "invalid JSON" }, 400);
  }
  const payload = parsePayload(body);
  if (typeof payload === "string") return json({ error: payload }, 400);

  // One transactional batch: disable everything, then re-enable exactly what
  // the desktop sent. A symbol removed in the desktop app stops alerting.
  const statements = [
    env.DB.prepare("UPDATE users SET enabled = ?2 WHERE id = ?1").bind(
      user.id,
      payload.whatsapp_enabled ? 1 : 0,
    ),
    env.DB.prepare("UPDATE watches SET enabled = 0 WHERE user_id = ?1").bind(
      user.id,
    ),
    ...payload.watches.map((w) =>
      env.DB.prepare(
        `INSERT INTO watches (user_id, symbol, name, low_threshold, high_threshold, enabled)
         VALUES (?1, ?2, ?3, ?4, ?5, ?6)
         ON CONFLICT(user_id, symbol) DO UPDATE SET
           name = excluded.name,
           low_threshold = excluded.low_threshold,
           high_threshold = excluded.high_threshold,
           enabled = excluded.enabled`,
      ).bind(
        user.id,
        w.symbol,
        w.name,
        w.low_threshold,
        w.high_threshold,
        w.enabled ? 1 : 0,
      ),
    ),
  ];
  await env.DB.batch(statements);

  const enabled = payload.watches.filter((w) => w.enabled).length;
  console.log(
    `sync: user=${user.id} watches=${payload.watches.length} enabled=${enabled} ` +
      `whatsapp=${payload.whatsapp_enabled}`,
  );
  return json({
    ok: true,
    watches: payload.watches.length,
    enabled,
    whatsapp_enabled: payload.whatsapp_enabled,
  });
}
