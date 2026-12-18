// Wire types for routines (api/demarly/features/routines). Weekday numbers follow cron: 0 is Sunday.

export type Schedule =
  | { kind: "hourly"; minute: number }
  | { kind: "daily"; time: string }
  | { kind: "weekdays"; time: string }
  | { kind: "weekly"; time: string; days: number[] }
  | { kind: "cron"; expr: string };

export type ScheduleKind = Schedule["kind"];

export type RunStatus = "queued" | "running" | "done" | "failed" | "cancelled" | "skipped";

export type RoutineLastRun = {
  id: string;
  status: RunStatus;
  summary: string | null;
  error: string | null;
  handoff_id: string | null;
  finished_at: string | null;
};

export type Routine = {
  id: string;
  agent_id: string;
  agent_name: string;
  name: string;
  instructions: string;
  schedule: Schedule;
  timezone: string;
  enabled: boolean;
  next_run_at: string | null;
  last_run_at: string | null;
  last_status: RunStatus | null;
  last_run: RoutineLastRun | null;
  created_at: string;
  updated_at: string;
};

export type RoutineInput = {
  name: string;
  instructions: string;
  schedule: Schedule;
  timezone: string;
};
