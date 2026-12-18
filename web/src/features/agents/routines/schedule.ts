// Plain-words schedules and the form's draft state. Pure functions, no React.
import type { Routine, RunStatus, Schedule, ScheduleKind } from "./types";

export const PRESETS: { value: ScheduleKind; label: string }[] = [
  { value: "hourly", label: "Hourly" },
  { value: "daily", label: "Daily" },
  { value: "weekdays", label: "Weekdays" },
  { value: "weekly", label: "Weekly" },
  { value: "cron", label: "Custom" },
];

/** Sunday first, like cron. */
export const DAYS = [
  { value: 0, short: "Sun", long: "Sunday" },
  { value: 1, short: "Mon", long: "Monday" },
  { value: 2, short: "Tue", long: "Tuesday" },
  { value: 3, short: "Wed", long: "Wednesday" },
  { value: 4, short: "Thu", long: "Thursday" },
  { value: 5, short: "Fri", long: "Friday" },
  { value: 6, short: "Sat", long: "Saturday" },
] as const;

/** "09:00" -> "9:00 am", "00:30" -> "12:30 am". */
export function clock12(time: string): string {
  const [h, m] = time.split(":").map(Number);
  if (!Number.isFinite(h) || !Number.isFinite(m)) return time;
  const suffix = h >= 12 ? "pm" : "am";
  return `${h % 12 === 0 ? 12 : h % 12}:${String(m).padStart(2, "0")} ${suffix}`;
}

function joinWords(items: string[]): string {
  if (items.length <= 1) return items.join("");
  return `${items.slice(0, -1).join(", ")} and ${items[items.length - 1]}`;
}

/** "Every day at 9:00 am", "Mondays and Fridays at 5:05 pm", "Every hour at 15 past". Timezone is shown apart. */
export function describeSchedule(schedule: Schedule): string {
  switch (schedule.kind) {
    case "hourly":
      return schedule.minute === 0 ? "Every hour, on the hour" : `Every hour, ${schedule.minute} min past`;
    case "daily":
      return `Every day at ${clock12(schedule.time)}`;
    case "weekdays":
      return `Weekdays at ${clock12(schedule.time)}`;
    case "weekly": {
      const days = [...schedule.days].sort((a, b) => a - b);
      const names = days.map((d) => DAYS.find((x) => x.value === d)?.long ?? String(d));
      const label = names.length === 1 ? `Every ${names[0]}` : `${joinWords(names.map((n) => `${n}s`))}`;
      return `${label} at ${clock12(schedule.time)}`;
    }
    case "cron":
      return `Custom schedule (${schedule.expr})`;
  }
}

/** The draft the form edits. Fields for other presets are kept so switching back loses nothing. */
export type Draft = {
  name: string;
  instructions: string;
  kind: ScheduleKind;
  minute: string;
  time: string;
  days: number[];
  expr: string;
  timezone: string;
};

export function browserTimezone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch {
    return "UTC";
  }
}

export function emptyDraft(timezone: string = browserTimezone()): Draft {
  return { name: "", instructions: "", kind: "daily", minute: "0", time: "09:00", days: [1], expr: "0 9 * * 1-5", timezone };
}

export function draftFromRoutine(routine: Routine): Draft {
  const draft = emptyDraft(routine.timezone);
  draft.name = routine.name;
  draft.instructions = routine.instructions;
  const s = routine.schedule;
  draft.kind = s.kind;
  if (s.kind === "hourly") draft.minute = String(s.minute);
  if (s.kind === "daily" || s.kind === "weekdays" || s.kind === "weekly") draft.time = s.time;
  if (s.kind === "weekly") draft.days = [...s.days];
  if (s.kind === "cron") draft.expr = s.expr;
  return draft;
}

export function scheduleFromDraft(draft: Draft): Schedule {
  switch (draft.kind) {
    case "hourly":
      return { kind: "hourly", minute: Number(draft.minute) };
    case "daily":
      return { kind: "daily", time: draft.time };
    case "weekdays":
      return { kind: "weekdays", time: draft.time };
    case "weekly":
      return { kind: "weekly", time: draft.time, days: [...draft.days].sort((a, b) => a - b) };
    case "cron":
      return { kind: "cron", expr: draft.expr.trim().replace(/\s+/g, " ") };
  }
}

export type DraftErrors = Partial<Record<"name" | "instructions" | "minute" | "time" | "days" | "expr" | "timezone", string>>;

/** Client checks that spare a round trip. The server is the judge of cron and timezone validity. */
export function validateDraft(draft: Draft): DraftErrors {
  const errors: DraftErrors = {};
  if (!draft.name.trim()) errors.name = "Give this routine a name.";
  if (!draft.instructions.trim()) errors.instructions = "Say what the agent should do each time.";
  if (draft.kind === "hourly") {
    const minute = Number(draft.minute);
    if (draft.minute.trim() === "" || !Number.isInteger(minute) || minute < 0 || minute > 59) {
      errors.minute = "Enter a minute from 0 to 59.";
    }
  }
  if (draft.kind === "daily" || draft.kind === "weekdays" || draft.kind === "weekly") {
    if (!/^([01]\d|2[0-3]):[0-5]\d$/.test(draft.time)) errors.time = "Pick a time of day.";
  }
  if (draft.kind === "weekly" && draft.days.length === 0) errors.days = "Pick at least one day.";
  if (draft.kind === "cron" && draft.expr.trim().split(/\s+/).length !== 5) {
    errors.expr = "Use five fields: minute hour day month weekday.";
  }
  if (!draft.timezone.trim()) errors.timezone = "Enter a timezone, such as America/New_York.";
  return errors;
}

const RUN_WORDS: Record<RunStatus, string> = {
  queued: "Queued",
  running: "Running",
  done: "Done",
  failed: "Failed",
  cancelled: "Cancelled",
  skipped: "Skipped",
};

export function runWord(status: RunStatus): string {
  return RUN_WORDS[status] ?? status;
}

/** StatusPill vocabulary: "running" is the handoff word "working". Unknown words render muted. */
export function pillStatus(status: RunStatus): string {
  return status === "running" ? "working" : status;
}

export function isOpen(status: RunStatus | null | undefined): boolean {
  return status === "queued" || status === "running";
}
