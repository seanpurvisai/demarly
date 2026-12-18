"use client";
// Create or edit one routine: name, instructions, and a schedule as a preset or a custom cron line.
// Mount it only while open (`{open ? <RoutineFormSheet … /> : null}`) so each opening starts from its routine.
import { useId, useState, type FormEvent } from "react";

import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Notice } from "@/components/ui/notice";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { Sheet, SheetBody, SheetContent, SheetDescription, SheetFooter, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { Textarea } from "@/components/ui/textarea";
import { ToggleGroup } from "@/components/ui/toggle-group";

import { routinesApi } from "./api";
import {
  DAYS,
  PRESETS,
  describeSchedule,
  draftFromRoutine,
  emptyDraft,
  scheduleFromDraft,
  validateDraft,
  type Draft,
} from "./schedule";
import type { Routine, ScheduleKind } from "./types";

export const NAME_MAX = 120;
export const INSTRUCTIONS_MAX = 20_000;

let zoneNames: string[] | null = null;
function timezoneNames(): string[] {
  if (zoneNames) return zoneNames;
  try {
    zoneNames = (Intl as unknown as { supportedValuesOf?: (key: string) => string[] }).supportedValuesOf?.("timeZone") ?? [];
  } catch {
    zoneNames = [];
  }
  return zoneNames;
}

export function RoutineFormSheet({
  agentId,
  routine,
  open,
  onOpenChange,
  onSaved,
}: {
  agentId: string;
  /** Present to edit; absent to create. */
  routine?: Routine;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onSaved: (saved: Routine) => void | Promise<void>;
}) {
  const zoneListId = useId();
  const [draft, setDraft] = useState<Draft>(() => (routine ? draftFromRoutine(routine) : emptyDraft()));
  const [touched, setTouched] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const set = <K extends keyof Draft>(key: K, value: Draft[K]) => setDraft((d) => ({ ...d, [key]: value }));
  const errors = touched ? validateDraft(draft) : {};
  const editing = !!routine;
  const timeKinds: ScheduleKind[] = ["daily", "weekdays", "weekly"];

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (pending) return;
    setTouched(true);
    if (Object.keys(validateDraft(draft)).length) return;
    setPending(true);
    setError(null);
    const input = {
      name: draft.name.trim(),
      instructions: draft.instructions.trim(),
      schedule: scheduleFromDraft(draft),
      timezone: draft.timezone.trim(),
    };
    try {
      const saved = routine ? await routinesApi.update(routine.id, input) : await routinesApi.create(agentId, input);
      onOpenChange(false);
      try {
        await onSaved(saved);
      } catch {
        // Saved. The next refresh shows it.
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "That did not save. Try again.");
    } finally {
      setPending(false);
    }
  };

  return (
    <Sheet open={open} onOpenChange={(next) => (pending ? undefined : onOpenChange(next))}>
      <SheetContent side="right" className="w-[min(30rem,100%)]">
        <SheetHeader>
          <SheetTitle>{editing ? "Edit routine" : "Add a routine"}</SheetTitle>
          <SheetDescription>
            The agent gets these instructions as a handoff each time the routine runs. Results appear with its other handoffs.
          </SheetDescription>
        </SheetHeader>
        <form onSubmit={submit} noValidate className="flex min-h-0 flex-1 flex-col">
          <SheetBody className="flex flex-col gap-6">
            <FormField label="Name" error={errors.name} required>
              <Input value={draft.name} onChange={(e) => set("name", e.target.value)} maxLength={NAME_MAX} autoComplete="off" />
            </FormField>

            <FormField label="Instructions" error={errors.instructions} hint="Written as you would brief the agent once." required>
              <Textarea
                value={draft.instructions}
                onChange={(e) => set("instructions", e.target.value)}
                maxLength={INSTRUCTIONS_MAX}
                rows={5}
              />
            </FormField>

            <div className="flex flex-col gap-3">
              <span className="text-small font-medium text-foreground">Schedule</span>
              <SegmentedControl
                aria-label="Schedule"
                size="sm"
                options={PRESETS.map((p) => ({ value: p.value, label: p.label }))}
                value={draft.kind}
                onChange={(kind) => set("kind", kind)}
              />

              {draft.kind === "hourly" ? (
                <FormField label="Minute past the hour" error={errors.minute}>
                  <Input type="number" min={0} max={59} inputMode="numeric" value={draft.minute} onChange={(e) => set("minute", e.target.value)} />
                </FormField>
              ) : null}

              {timeKinds.includes(draft.kind) ? (
                <FormField label="Time" error={errors.time}>
                  <Input type="time" value={draft.time} onChange={(e) => set("time", e.target.value)} />
                </FormField>
              ) : null}

              {draft.kind === "weekly" ? (
                <div className="flex flex-col gap-1.5">
                  <span className="text-small font-medium text-foreground">Days</span>
                  <ToggleGroup
                    aria-label="Days of the week"
                    size="sm"
                    items={DAYS.map((d) => ({ value: String(d.value), label: d.short, ariaLabel: d.long }))}
                    value={draft.days.map(String)}
                    onChange={(values) => set("days", values.map(Number))}
                  />
                  {errors.days ? <p className="text-small text-danger">{errors.days}</p> : null}
                </div>
              ) : null}

              {draft.kind === "cron" ? (
                <FormField
                  label="Cron expression"
                  error={errors.expr}
                  hint="Five fields: minute hour day month weekday. For example 0 9 * * 1-5. At most once every five minutes."
                >
                  <Input className="font-mono" value={draft.expr} onChange={(e) => set("expr", e.target.value)} autoComplete="off" spellCheck={false} />
                </FormField>
              ) : null}

              <FormField label="Timezone" error={errors.timezone} hint="Times above are in this timezone.">
                <Input value={draft.timezone} onChange={(e) => set("timezone", e.target.value)} list={zoneListId} autoComplete="off" spellCheck={false} />
              </FormField>
              <datalist id={zoneListId}>
                {timezoneNames().map((zone) => (
                  <option key={zone} value={zone} />
                ))}
              </datalist>

              {!Object.keys(validateDraft(draft)).length ? (
                <p className="text-small text-muted-foreground" aria-live="polite">
                  {describeSchedule(scheduleFromDraft(draft))}, {draft.timezone.trim()}.
                </p>
              ) : null}
            </div>

            {error ? <Notice tone="danger" live title="Could not save the routine">{error}</Notice> : null}
          </SheetBody>
          <SheetFooter>
            <Button type="button" variant="secondary" onClick={() => onOpenChange(false)} disabled={pending}>
              Cancel
            </Button>
            <Button type="submit" variant="primary" pending={pending}>
              {editing ? "Save routine" : "Add routine"}
            </Button>
          </SheetFooter>
        </form>
      </SheetContent>
    </Sheet>
  );
}
