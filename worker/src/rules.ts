/**
 * Alerting rules - pure functions, no I/O, so they can be unit tested.
 *
 * Mirrors the desktop app's src/stockalert/core/alert_state.py. The desktop
 * app no longer sends WhatsApp when cloud sync is active, so these rules are
 * the ones a user actually experiences.
 *
 * - Crossing: alert once when the price crosses INTO the high or low band.
 *   Sitting past the line is silent.
 * - Re-arm buffer: the alert re-arms only after the price moves back across
 *   the line by REARM_FRACTION. alert_log shows ALB alerting 4 times on
 *   2026-09-15 at $112.87-$113.00 against a $113.00 line without it.
 * - Weekly reminder: anything still past its line at 09:35 New York on the
 *   first trading day of the week (Tuesday when Monday is a holiday) gets one
 *   "still below" reminder. A crossing earlier that week counts as the notice.
 * - Baseline: a watch seen for the first time, or whose thresholds changed,
 *   is recorded silently. Already past the line is not a crossing.
 */

import { isMarketHoliday } from "./market-hours";
import type { Zone } from "./types";

export const REARM_FRACTION = 0.02;

/** Reminder time on the first trading day of the week, exchange-local HH:MM. */
export const REMINDER_TIME = "09:35";

export interface StoredState {
  zone: Zone;
  low: number | null;
  high: number | null;
  reminderWeek: string | null;
}

export interface Decision {
  /** Alert to send, or null. */
  alert: { zone: "high" | "low"; reminder: boolean } | null;
  /** State to persist once the alert (if any) has been sent successfully. */
  next: StoredState;
}

/**
 * Band the price falls in, holding the previous band until the price has
 * moved back past the re-arm buffer.
 */
export function classifyZone(
  price: number,
  low: number | null,
  high: number | null,
  previous: Zone,
): Zone {
  if (high !== null && price >= high) return "high";
  if (low !== null && price <= low) return "low";
  if (
    previous === "high" &&
    high !== null &&
    price > high * (1 - REARM_FRACTION)
  ) {
    return "high";
  }
  if (
    previous === "low" &&
    low !== null &&
    price < low * (1 + REARM_FRACTION)
  ) {
    return "low";
  }
  return "none";
}

/** Parse YYYY-MM-DD as a UTC midnight Date (calendar arithmetic only). */
function parseDay(day: string): Date {
  const [y, m, d] = day.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d));
}

function formatDay(date: Date): string {
  return date.toISOString().slice(0, 10);
}

/** ISO week key, e.g. "2026-W50", for an exchange-local YYYY-MM-DD. */
export function weekKey(day: string): string {
  const date = parseDay(day);
  // ISO week: the week containing the year's first Thursday is week 1.
  const weekday = date.getUTCDay() || 7; // Mon=1 .. Sun=7
  const thursday = new Date(date);
  thursday.setUTCDate(date.getUTCDate() + 4 - weekday);
  const yearStart = new Date(Date.UTC(thursday.getUTCFullYear(), 0, 1));
  const week = Math.ceil(
    ((thursday.getTime() - yearStart.getTime()) / 86_400_000 + 1) / 7,
  );
  return `${thursday.getUTCFullYear()}-W${String(week).padStart(2, "0")}`;
}

/** First non-holiday weekday of the Monday-Sunday week containing `day`. */
export function firstTradingDayOfWeek(day: string): string | null {
  const date = parseDay(day);
  const weekday = date.getUTCDay() || 7;
  const monday = new Date(date);
  monday.setUTCDate(date.getUTCDate() - (weekday - 1));
  for (let offset = 0; offset < 5; offset += 1) {
    const candidate = new Date(monday);
    candidate.setUTCDate(monday.getUTCDate() + offset);
    const formatted = formatDay(candidate);
    if (!isMarketHoliday(formatted)) return formatted;
  }
  return null;
}

/** True once this week's reminder moment (09:35 on the first trading day) has passed. */
export function reminderDue(day: string, time: string): boolean {
  const first = firstTradingDayOfWeek(day);
  if (first === null) return false;
  if (day > first) return true;
  return day === first && time >= REMINDER_TIME;
}

/**
 * Decide what one observation produces.
 *
 * @param stored State from the last check, or null if none.
 * @param day Exchange-local date YYYY-MM-DD.
 * @param time Exchange-local time HH:MM.
 */
export function decide(
  stored: StoredState | null,
  price: number,
  low: number | null,
  high: number | null,
  day: string,
  time: string,
): Decision {
  const week = weekKey(day);

  if (stored === null || stored.low !== low || stored.high !== high) {
    // Baseline: record silently, and count this week as notified so the first
    // reminder comes next week rather than minutes after the line was set.
    return {
      alert: null,
      next: {
        zone: classifyZone(price, low, high, "none"),
        low,
        high,
        reminderWeek: week,
      },
    };
  }

  const zone = classifyZone(price, low, high, stored.zone);

  if (zone !== "none" && zone !== stored.zone) {
    return {
      alert: { zone, reminder: false },
      next: { zone, low, high, reminderWeek: week },
    };
  }

  // Only remind while actually past the line; inside the re-arm buffer
  // "still above $200" at $199 would be false.
  const actuallyPast =
    zone === "high"
      ? high !== null && price >= high
      : zone === "low"
        ? low !== null && price <= low
        : false;
  if (actuallyPast && stored.reminderWeek !== week && reminderDue(day, time)) {
    return {
      alert: { zone: zone as "high" | "low", reminder: true },
      next: { zone, low, high, reminderWeek: week },
    };
  }

  return {
    alert: null,
    next: { zone, low, high, reminderWeek: stored.reminderWeek },
  };
}
