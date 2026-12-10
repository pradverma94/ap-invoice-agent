import { expect, test } from "vitest";

import { day, elapsed, moment, money, utcMoment } from "./format";

test("money keeps two decimals and puts the currency first", () => {
  expect(money("19444.6", "EUR")).toBe("EUR 19,444.60");
  expect(money("-119.00", "EUR")).toBe("EUR -119.00");
  expect(money(1000)).toBe("1,000.00");
  expect(money(null, "EUR")).toBe("");
  expect(money("", "EUR")).toBe("");
});

test("a calendar date is shown as written; a time is shown in the reader's zone, with UTC available", () => {
  expect(day("2026-12-15")).toBe("15 Dec 2026");
  expect(day(null)).toBe("");
  expect(moment("2026-12-14T23:30:00+00:00", "Asia/Kolkata")).toBe("15 Dec 2026, 05:00");
  expect(utcMoment("2026-12-14T23:30:00+00:00")).toBe("14 Dec 2026, 23:30 UTC");
  expect(moment(null)).toBe("");
});

test("elapsed time in whole units", () => {
  const now = new Date("2026-12-10T12:00:00Z");
  expect(elapsed("2026-12-10T11:59:40Z", now)).toBe("just now");
  expect(elapsed("2026-12-10T11:15:00Z", now)).toBe("45 min");
  expect(elapsed("2026-12-10T06:30:00Z", now)).toBe("5 h");
  expect(elapsed("2026-12-09T11:00:00Z", now)).toBe("1 day");
  expect(elapsed("2026-12-07T11:00:00Z", now)).toBe("3 days");
});
