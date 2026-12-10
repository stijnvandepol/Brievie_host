import { dateFormat } from "./format";

/* The days of a grant to someone's post: an end is a moment, shown as its day in the
 * Netherlands and picked as a day (review M10). */

const ZONE = "Europe/Amsterdam";
// "12 januari": an end and an opening are shown as their day in the Netherlands (M10).
export const dayText = dateFormat({ day: "numeric", month: "long", timeZone: ZONE });

/** The day of `moment` in the Netherlands, as a date field wants it ("2027-01-12"). */
export function amsterdamDay(moment: string): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: ZONE }).format(new Date(moment));
}

// The wall clock in the Netherlands, to find the offset of a moment there.
const WALL_CLOCK = new Intl.DateTimeFormat("en-GB", {
  timeZone: ZONE,
  hourCycle: "h23",
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
});

/** The last moment of `day` ("2027-01-12") in the Netherlands, as the server takes an end:
 * access ends after that whole day (review M10). */
export function lastMomentOf(day: string): string {
  const [year = 0, month = 1, date = 1] = day.split("-").map(Number);
  const guess = Date.UTC(year, month - 1, date, 23, 59, 59);
  const parts = WALL_CLOCK.formatToParts(new Date(guess));
  function part(type: Intl.DateTimeFormatPartTypes): number {
    return Number(parts.find((p) => p.type === type)?.value ?? 0);
  }
  const wall = Date.UTC(
    part("year"),
    part("month") - 1,
    part("day"),
    part("hour"),
    part("minute"),
    part("second"),
  );
  return new Date(guess - (wall - guess)).toISOString();
}

/** The day `days` from now in the Netherlands ("2027-01-12"). */
export function dayFromNow(days: number): string {
  return amsterdamDay(new Date(Date.now() + days * 86_400_000).toISOString());
}
