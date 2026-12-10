// How values are shown. Times are shown in the reader's own time zone; the UTC time is one hover away.

/** ("19444.60", "EUR") -> "EUR 19,444.60". Amounts arrive as text so no cent is lost on the way. */
export function money(amount: string | number | null | undefined, currency?: string | null): string {
  if (amount === null || amount === undefined || amount === "") return "";
  const formatted = Number(amount).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  return currency ? `${currency} ${formatted}` : formatted;
}

/** A calendar date as written on the invoice: "2026-12-15" -> "15 Dec 2026". No time zone applies. */
export const day = (iso: string | null | undefined) =>
  iso ? new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" }) : "";

/** A point in time: "2026-12-14T09:00:00+00:00" -> "14 Dec 2026, 14:30" in `timeZone` (the reader's own by default). */
export const moment = (iso: string | null | undefined, timeZone?: string) =>
  iso
    ? new Date(iso).toLocaleString("en-GB", {
        day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", timeZone,
      })
    : "";

/** The same point in time in UTC, as the agent stores it: "14 Dec 2026, 09:00 UTC". */
export const utcMoment = (iso: string | null | undefined) => (iso ? `${moment(iso, "UTC")} UTC` : "");

/** How long ago, in whole units: "just now", "45 min", "5 h", "3 days". */
export function elapsed(sinceIso: string, now: Date = new Date()): string {
  const minutes = Math.floor((now.getTime() - new Date(sinceIso).getTime()) / 60_000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min`;
  if (minutes < 60 * 24) return `${Math.floor(minutes / 60)} h`;
  const days = Math.floor(minutes / (60 * 24));
  return days === 1 ? "1 day" : `${days} days`;
}
