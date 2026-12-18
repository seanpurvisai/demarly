"use client";
// "Routines" on a Demarly-managed agent's page: saved instructions the agent runs on a schedule.
// Every run is a handoff, so results also appear under Recent handoffs and in Handoffs.
import { Pencil, Play, Plus, Trash2 } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { Notice } from "@/components/ui/notice";
import { SectionSlug } from "@/components/ui/section-slug";
import { Skeleton } from "@/components/ui/skeleton";
import { StatusPill } from "@/components/ui/status-pill";
import { Switch } from "@/components/ui/switch";
import { useToast } from "@/components/ui/toast";
import { formatDateTime, formatRelative } from "@/lib/format";

import { routinesApi } from "./api";
import { useRoutines } from "./hooks";
import { RoutineFormSheet } from "./routine-form-sheet";
import { describeSchedule, isOpen, pillStatus, runWord } from "./schedule";
import type { Routine } from "./types";

function failure(err: unknown): string {
  return err instanceof Error ? err.message : "That did not work. Try again.";
}

export function RoutinesSection({ agentId }: { agentId: string }) {
  const { data: routines, error, isLoading, mutate } = useRoutines(agentId);
  const { toast } = useToast();
  const [form, setForm] = useState<{ routine?: Routine } | null>(null);
  const [deleting, setDeleting] = useState<Routine | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const act = async (routine: Routine, label: string, run: () => Promise<unknown>) => {
    setBusy(routine.id);
    try {
      await run();
      await mutate();
    } catch (err) {
      toast({ title: label, description: failure(err), tone: "danger" });
    } finally {
      setBusy(null);
    }
  };

  return (
    <section className="flex flex-col gap-3 border-t border-rule pt-6" aria-label="Routines">
      <SectionSlug>Routines</SectionSlug>
      <p className="text-small text-muted-foreground">
        Instructions this agent carries out on a schedule, such as a morning brief. Each run is handed off like any other task.
      </p>

      {error && !routines ? (
        <Notice tone="attention" live title="Could not load routines">{failure(error)}</Notice>
      ) : isLoading && !routines ? (
        <Skeleton className="h-16 w-full" />
      ) : routines && routines.length ? (
        <ul className="border-t border-rule">
          {routines.map((routine) => (
            <RoutineRow
              key={routine.id}
              routine={routine}
              busy={busy === routine.id}
              onToggle={(enabled) =>
                act(routine, enabled ? "Could not turn the routine on" : "Could not pause the routine", () =>
                  routinesApi.setEnabled(routine.id, enabled),
                )
              }
              onRun={() =>
                act(routine, "Could not run the routine", async () => {
                  await routinesApi.runNow(routine.id);
                  toast({ title: "Run started", description: routine.name, tone: "success" });
                })
              }
              onEdit={() => setForm({ routine })}
              onDelete={() => setDeleting(routine)}
            />
          ))}
        </ul>
      ) : routines ? (
        <p className="text-small text-muted-foreground">No routines yet. Add one to have this agent work on its own.</p>
      ) : null}

      <div>
        <Button onClick={() => setForm({})} disabled={!routines && !error}>
          <Plus className="size-4" aria-hidden="true" />
          Add a routine
        </Button>
      </div>

      {form ? (
        <RoutineFormSheet
          key={form.routine?.id ?? "new"}
          agentId={agentId}
          routine={form.routine}
          open
          onOpenChange={(open) => !open && setForm(null)}
          onSaved={async () => {
            await mutate();
          }}
        />
      ) : null}

      <ConfirmDialog
        open={deleting !== null}
        onOpenChange={(open) => !open && setDeleting(null)}
        title="Delete this routine?"
        description={
          deleting
            ? `"${deleting.name}" stops running and its run history is removed. Handoffs it already made stay.`
            : undefined
        }
        confirmLabel="Delete routine"
        destructive
        onConfirm={async () => {
          if (!deleting) return;
          await routinesApi.remove(deleting.id);
          await mutate();
        }}
      />
    </section>
  );
}

function RoutineRow({
  routine,
  busy,
  onToggle,
  onRun,
  onEdit,
  onDelete,
}: {
  routine: Routine;
  busy: boolean;
  onToggle: (enabled: boolean) => void;
  onRun: () => void;
  onEdit: () => void;
  onDelete: () => void;
}) {
  const running = isOpen(routine.last_status);
  const last = routine.last_run;
  const detail = last?.status === "failed" || last?.status === "skipped" ? last.error : last?.summary;
  return (
    <li className="flex flex-col gap-2 border-b border-rule py-3" data-routine={routine.id}>
      <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
        <div className="min-w-0 flex-1">
          <p className="truncate font-semibold">{routine.name}</p>
          <p className="text-small text-muted-foreground">
            {describeSchedule(routine.schedule)} · {routine.timezone}
          </p>
        </div>
        <label className="flex items-center gap-2 text-small">
          <Switch
            checked={routine.enabled}
            onCheckedChange={(checked) => onToggle(checked)}
            disabled={busy}
            aria-label={`${routine.name}: ${routine.enabled ? "enabled" : "paused"}`}
          />
          <span aria-hidden="true">{routine.enabled ? "On" : "Paused"}</span>
        </label>
      </div>

      <dl className="grid gap-x-6 gap-y-1 text-small sm:grid-cols-2">
        <div className="flex gap-2">
          <dt className="text-muted-foreground">Next run</dt>
          <dd title={routine.next_run_at ? formatDateTime(routine.next_run_at) : undefined}>
            {routine.enabled && routine.next_run_at ? formatRelative(routine.next_run_at) : "Not scheduled"}
          </dd>
        </div>
        <div className="flex items-center gap-2">
          <dt className="text-muted-foreground">Last result</dt>
          <dd className="flex items-center gap-2">
            {routine.last_status ? (
              <>
                <StatusPill status={pillStatus(routine.last_status)} label={runWord(routine.last_status)} variant="plain" />
                {routine.last_run_at ? (
                  <span className="text-muted-foreground" title={formatDateTime(routine.last_run_at)}>
                    {formatRelative(routine.last_run_at)}
                  </span>
                ) : null}
              </>
            ) : (
              <span className="text-muted-foreground">Not run yet</span>
            )}
          </dd>
        </div>
      </dl>

      {detail ? <p className="line-clamp-2 text-small text-muted-foreground">{detail}</p> : null}

      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" onClick={onRun} disabled={busy || running} aria-label={`Run ${routine.name} now`}>
          <Play className="size-3.5" aria-hidden="true" />
          {running ? "Running" : "Run now"}
        </Button>
        <Button size="sm" variant="ghost" onClick={onEdit} disabled={busy} aria-label={`Edit ${routine.name}`}>
          <Pencil className="size-3.5" aria-hidden="true" />
          Edit
        </Button>
        <Button size="sm" variant="ghost" onClick={onDelete} disabled={busy} aria-label={`Delete ${routine.name}`}>
          <Trash2 className="size-3.5" aria-hidden="true" />
          Delete
        </Button>
        {last?.handoff_id ? (
          <Link href={`/handoffs/${last.handoff_id}`} className="ml-auto text-small underline underline-offset-2">
            View last handoff
          </Link>
        ) : null}
      </div>
    </li>
  );
}
