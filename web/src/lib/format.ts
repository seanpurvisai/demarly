// Formatting helpers. Render their output inside `tabular` (or <IdTag>) so digits line up.
// Times are shown in the viewer's local time zone with a 24-hour clock, as in the kit.

const LOCALE = "en-GB";

type DateInput = Date | string | number;

export function toDate(value: DateInput): Date {
  return value instanceof Date ? value : new Date(value);
}

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

function sameDay(a: Date, b: Date): boolean {
  return a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate();
}

/** "14:02" */
export function formatTime(value: DateInput): string {
  return toDate(value).toLocaleTimeString(LOCALE, { hour: "2-digit", minute: "2-digit", hour12: false });
}

/** "12 Nov" this year, "12 Nov 2025" otherwise. */
export function formatDate(value: DateInput, now: Date = new Date()): string {
  const d = toDate(value);
  const opts: Intl.DateTimeFormatOptions =
    d.getFullYear() === now.getFullYear()
      ? { day: "numeric", month: "short" }
      : { day: "numeric", month: "short", year: "numeric" };
  return d.toLocaleDateString(LOCALE, opts);
}

/** "12 Nov 2026, 14:02" (use in tooltips / title attributes next to relative times). */
export function formatDateTime(value: DateInput): string {
  const d = toDate(value);
  return `${d.toLocaleDateString(LOCALE, { day: "numeric", month: "short", year: "numeric" })}, ${formatTime(d)}`;
}

/**
 * Short relative time: "just now", "4 min ago", "3 h ago", "yesterday 14:02", "3 days ago",
 * then a date. Future times read "in 4 min". Invalid input returns "".
 */
export function formatRelative(value: DateInput, now: Date = new Date()): string {
  const d = toDate(value);
  if (Number.isNaN(d.getTime())) return "";
  const diff = now.getTime() - d.getTime();
  const abs = Math.abs(diff);
  const future = diff < 0;
  const wrap = (s: string) => (future ? `in ${s}` : `${s} ago`);

  if (abs < 45_000) return future ? "in a moment" : "just now";
  if (abs < HOUR) return wrap(`${Math.max(1, Math.round(abs / MINUTE))} min`);
  if (abs < DAY && (future || sameDay(d, now) || abs < 6 * HOUR)) return wrap(`${Math.round(abs / HOUR)} h`);
  if (!future) {
    const yesterday = new Date(now);
    yesterday.setDate(now.getDate() - 1);
    if (sameDay(d, yesterday)) return `yesterday ${formatTime(d)}`;
  }
  if (abs < 7 * DAY) {
    const days = Math.max(1, Math.round(abs / DAY));
    return wrap(`${days} ${days === 1 ? "day" : "days"}`);
  }
  return formatDate(d, now);
}

/** Durations: "850 ms", "4.2 s", "3 min 05 s", "2 h 14 min", "3 d 4 h". */
export function formatDuration(ms: number): string {
  if (!Number.isFinite(ms) || ms < 0) return "";
  if (ms < 1000) return `${Math.round(ms)} ms`;
  const s = ms / 1000;
  if (s < 10) return `${s.toFixed(1)} s`;
  if (s < 60) return `${Math.round(s)} s`;
  const totalSec = Math.round(s);
  const m = Math.floor(totalSec / 60);
  const sec = totalSec % 60;
  if (m < 60) return `${m} min ${String(sec).padStart(2, "0")} s`;
  const h = Math.floor(m / 60);
  const min = m % 60;
  if (h < 24) return `${h} h ${String(min).padStart(2, "0")} min`;
  const days = Math.floor(h / 24);
  return `${days} d ${h % 24} h`;
}

/** Elapsed time between two instants (end defaults to now). */
export function formatElapsed(start: DateInput, end: DateInput = new Date()): string {
  return formatDuration(toDate(end).getTime() - toDate(start).getTime());
}

const numberFmt = new Intl.NumberFormat(LOCALE);

/** "1,204". */
export function formatNumber(n: number): string {
  return Number.isFinite(n) ? numberFmt.format(n) : "";
}

/** "3 agents", "1 agent". */
export function formatCount(n: number, singular: string, plural = `${singular}s`): string {
  return `${formatNumber(n)} ${n === 1 ? singular : plural}`;
}

/** "$0.0042" under a cent, "$1.20" otherwise. */
export function formatUsd(n: number | null | undefined): string {
  if (n === null || n === undefined || !Number.isFinite(n)) return "";
  if (n !== 0 && Math.abs(n) < 0.01) return `$${n.toFixed(4)}`;
  return `$${n.toFixed(2)}`;
}

/** "12 KB", "3.4 MB". */
export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return "";
  if (bytes < 1024) return `${bytes} B`;
  const units = ["KB", "MB", "GB", "TB"];
  let v = bytes / 1024;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i++;
  }
  return `${v < 10 ? v.toFixed(1) : Math.round(v)} ${units[i]}`;
}

/**
 * Display form of a public id: `ho_0042` -> `HO-0042`, `src_01_p01` -> `SRC-01-P01`.
 * Already-formatted ids pass through. Copy the raw id, not this, when the value is used again
 * (the API's ids are case-sensitive until SPEC says otherwise).
 */
export function formatPublicId(id: string | null | undefined): string {
  if (!id) return "";
  return id.trim().replace(/_/g, "-").toUpperCase();
}
