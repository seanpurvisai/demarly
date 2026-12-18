import { describe, expect, it } from "vitest";

import {
  clock12,
  describeSchedule,
  draftFromRoutine,
  emptyDraft,
  isOpen,
  pillStatus,
  scheduleFromDraft,
  validateDraft,
} from "./schedule";
import type { Routine, Schedule } from "./types";

describe("describeSchedule", () => {
  it("says presets in plain words", () => {
    expect(describeSchedule({ kind: "hourly", minute: 0 })).toBe("Every hour, on the hour");
    expect(describeSchedule({ kind: "hourly", minute: 15 })).toBe("Every hour, 15 min past");
    expect(describeSchedule({ kind: "daily", time: "09:00" })).toBe("Every day at 9:00 am");
    expect(describeSchedule({ kind: "weekdays", time: "17:30" })).toBe("Weekdays at 5:30 pm");
    expect(describeSchedule({ kind: "weekly", time: "08:05", days: [1] })).toBe("Every Monday at 8:05 am");
    expect(describeSchedule({ kind: "weekly", time: "10:00", days: [5, 1, 3] })).toBe("Mondays, Wednesdays and Fridays at 10:00 am");
    expect(describeSchedule({ kind: "cron", expr: "*/30 * * * *" })).toBe("Custom schedule (*/30 * * * *)");
  });

  it("reads midnight and noon correctly", () => {
    expect(clock12("00:30")).toBe("12:30 am");
    expect(clock12("12:00")).toBe("12:00 pm");
  });
});

describe("drafts", () => {
  const routine = (schedule: Routine["schedule"]): Routine => ({
    id: "r1",
    agent_id: "a1",
    agent_name: "Scout",
    name: "Morning brief",
    instructions: "Summarise.",
    schedule,
    timezone: "Europe/London",
    enabled: true,
    next_run_at: null,
    last_run_at: null,
    last_status: null,
    last_run: null,
    created_at: "",
    updated_at: "",
  });

  it("round-trips every preset", () => {
    const schedules: Schedule[] = [
      { kind: "hourly", minute: 20 },
      { kind: "daily", time: "09:30" },
      { kind: "weekdays", time: "08:00" },
      { kind: "weekly", time: "17:05", days: [1, 5] },
      { kind: "cron", expr: "0 9 * * 1-5" },
    ];
    for (const schedule of schedules) {
      expect(scheduleFromDraft(draftFromRoutine(routine(schedule)))).toEqual(schedule);
    }
    expect(draftFromRoutine(routine({ kind: "daily", time: "09:30" })).timezone).toBe("Europe/London");
  });

  it("tidies a cron line and sorts days", () => {
    expect(scheduleFromDraft({ ...emptyDraft("UTC"), kind: "cron", expr: "  0   9 * *  1-5 " })).toEqual({ kind: "cron", expr: "0 9 * * 1-5" });
    expect(scheduleFromDraft({ ...emptyDraft("UTC"), kind: "weekly", days: [5, 1] })).toMatchObject({ days: [1, 5] });
  });
});

describe("validateDraft", () => {
  const ok = { ...emptyDraft("UTC"), name: "Brief", instructions: "Do it" };

  it("accepts a complete draft", () => {
    expect(validateDraft(ok)).toEqual({});
  });

  it("names what is missing", () => {
    expect(Object.keys(validateDraft({ ...ok, name: " ", instructions: "" }))).toEqual(["name", "instructions"]);
    expect(validateDraft({ ...ok, kind: "hourly", minute: "75" }).minute).toBeTruthy();
    expect(validateDraft({ ...ok, kind: "hourly", minute: "" }).minute).toBeTruthy();
    expect(validateDraft({ ...ok, kind: "weekly", days: [] }).days).toBeTruthy();
    expect(validateDraft({ ...ok, kind: "daily", time: "" }).time).toBeTruthy();
    expect(validateDraft({ ...ok, kind: "cron", expr: "* * *" }).expr).toBeTruthy();
    expect(validateDraft({ ...ok, timezone: " " }).timezone).toBeTruthy();
  });
});

describe("run status words", () => {
  it("maps running to the working pill and knows open states", () => {
    expect(pillStatus("running")).toBe("working");
    expect(pillStatus("done")).toBe("done");
    expect(isOpen("queued")).toBe(true);
    expect(isOpen("running")).toBe(true);
    expect(isOpen("done")).toBe(false);
    expect(isOpen(null)).toBe(false);
  });
});
