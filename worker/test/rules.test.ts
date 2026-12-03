import { describe, expect, it } from "vitest";

import {
  classifyZone,
  decide,
  firstTradingDayOfWeek,
  reminderDue,
  type StoredState,
  weekKey,
} from "../src/rules";
import { parsePayload, sha256Hex } from "../src/sync";

const ALB = { low: 113, high: 255 };

/** Run a sequence of (day, time, price) observations, threading state. */
function replay(
  steps: Array<[string, string, number]>,
  start: StoredState | null = null,
) {
  let state = start;
  return steps.map(([day, time, price]) => {
    const d = decide(state, price, ALB.low, ALB.high, day, time);
    state = d.next;
    return d.alert;
  });
}

describe("classifyZone", () => {
  it("bands and the re-arm buffer", () => {
    expect(classifyZone(100, 113, 255, "none")).toBe("low");
    expect(classifyZone(113, 113, 255, "none")).toBe("low");
    expect(classifyZone(113.05, 113, 255, "low")).toBe("low"); // inside buffer
    expect(classifyZone(115.3, 113, 255, "low")).toBe("none"); // past 2%
    expect(classifyZone(150, null, null, "none")).toBe("none");
  });
});

describe("calendar", () => {
  it("ISO week keys", () => {
    expect(weekKey("2026-12-07")).toBe("2026-W50");
    expect(weekKey("2026-12-13")).toBe("2026-W50");
    expect(weekKey("2027-01-01")).toBe("2026-W53");
  });

  it("first trading day skips a Monday holiday", () => {
    expect(firstTradingDayOfWeek("2026-12-09")).toBe("2026-12-07");
    expect(firstTradingDayOfWeek("2027-01-20")).toBe("2027-01-19"); // MLK Day
  });

  it("reminder is due from 09:35 on the first trading day", () => {
    expect(reminderDue("2026-12-07", "09:30")).toBe(false);
    expect(reminderDue("2026-12-07", "09:35")).toBe(true);
    expect(reminderDue("2026-12-08", "09:30")).toBe(true);
    expect(reminderDue("2027-01-19", "09:34")).toBe(false);
    expect(reminderDue("2027-01-19", "09:35")).toBe(true);
  });
});

describe("decide", () => {
  it("baselines silently, alerts once per crossing, reminds weekly", () => {
    const alerts = replay([
      ["2026-12-03", "09:30", 120], // baseline inside the band
      ["2026-12-03", "11:30", 83], // crossing
      ["2026-12-03", "11:35", 82], // parked: silent
      ["2026-12-04", "13:30", 113.4], // inside buffer: silent, no re-arm
      ["2026-12-04", "13:35", 112], // still held: silent
      ["2026-12-07", "09:30", 81], // Monday before 09:35
      ["2026-12-07", "09:35", 81.5], // reminder
      ["2026-12-07", "09:40", 81], // once per week
      ["2026-12-09", "10:00", 80],
    ]);
    expect(alerts).toEqual([
      null,
      { zone: "low", reminder: false },
      null,
      null,
      null,
      null,
      { zone: "low", reminder: true },
      null,
      null,
    ]);
  });

  it("hovering on the line fires once (ALB 2026-09-15)", () => {
    const alerts = replay([
      ["2026-09-15", "09:30", 113.5],
      ["2026-09-15", "09:45", 113.0],
      ["2026-09-15", "10:00", 113.1],
      ["2026-09-15", "10:05", 112.97],
      ["2026-09-15", "10:50", 113.2],
      ["2026-09-15", "10:55", 112.87],
    ]);
    expect(alerts.filter(Boolean)).toHaveLength(1);
  });

  it("re-arms after a real move back", () => {
    const alerts = replay([
      ["2026-12-03", "09:30", 120],
      ["2026-12-03", "10:00", 110],
      ["2026-12-03", "11:00", 116],
      ["2026-12-03", "12:00", 110],
    ]);
    expect(alerts.filter(Boolean)).toHaveLength(2);
  });

  it("a crossing this week replaces the reminder", () => {
    const alerts = replay([
      ["2026-12-07", "09:35", 120],
      ["2026-12-08", "11:30", 100],
      ["2026-12-09", "11:30", 99],
    ]);
    expect(alerts).toEqual([null, { zone: "low", reminder: false }, null]);
  });

  it("no false 'still below' inside the re-arm buffer", () => {
    const alerts = replay([
      ["2026-12-03", "09:30", 120],
      ["2026-12-03", "10:00", 100],
      ["2026-12-07", "09:35", 113.5],
    ]);
    expect(alerts[2]).toBeNull();
  });

  it("a threshold edit re-baselines silently", () => {
    const parked: StoredState = {
      zone: "none",
      low: 90,
      high: 255,
      reminderWeek: "2026-W49",
    };
    // Low moved from 90 to 113 while the price is 100: no alert.
    expect(
      decide(parked, 100, 113, 255, "2026-12-03", "10:00").alert,
    ).toBeNull();
  });

  it("rows migrated without thresholds re-baseline (no surprise alert)", () => {
    const legacy: StoredState = {
      zone: "low",
      low: null,
      high: null,
      reminderWeek: null,
    };
    const d = decide(legacy, 83, 113, 255, "2026-12-03", "09:30");
    expect(d.alert).toBeNull();
    expect(d.next).toEqual({
      zone: "low",
      low: 113,
      high: 255,
      reminderWeek: "2026-W49",
    });
  });
});

describe("sync payload", () => {
  const good = {
    whatsapp_enabled: true,
    watches: [
      {
        symbol: "alb",
        name: "Albemarle",
        low_threshold: 113,
        high_threshold: 255,
        enabled: true,
      },
      {
        symbol: "RTX",
        name: "",
        low_threshold: 188,
        high_threshold: 300,
        enabled: false,
      },
    ],
  };

  it("normalizes a valid payload", () => {
    const parsed = parsePayload(good);
    expect(typeof parsed).toBe("object");
    if (typeof parsed === "string") return;
    expect(parsed.watches[0].symbol).toBe("ALB");
    expect(parsed.watches[1].name).toBeNull();
    expect(parsed.watches[1].enabled).toBe(false);
  });

  it("rejects bad input", () => {
    expect(parsePayload(null)).toBeTypeOf("string");
    expect(parsePayload({ ...good, whatsapp_enabled: "yes" })).toBeTypeOf(
      "string",
    );
    expect(
      parsePayload({
        ...good,
        watches: [{ ...good.watches[0], symbol: "DROP TABLE" }],
      }),
    ).toBeTypeOf("string");
    expect(
      parsePayload({
        ...good,
        watches: [{ ...good.watches[0], low_threshold: 300 }],
      }),
    ).toBeTypeOf("string");
    expect(
      parsePayload({
        ...good,
        watches: [{ ...good.watches[0], high_threshold: Number.NaN }],
      }),
    ).toBeTypeOf("string");
    expect(
      parsePayload({ ...good, watches: [good.watches[0], good.watches[0]] }),
    ).toBeTypeOf("string");
  });

  it("hashes tokens with SHA-256", async () => {
    expect(await sha256Hex("abc")).toBe(
      "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
    );
  });
});
