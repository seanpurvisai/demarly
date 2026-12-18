"use client";
// The part of the shared agent detail that belongs to a Demarly-run agent: its computer's state,
// model and colour, and the runtime actions. Name, reporting line and handoffs stay in AgentForm.
import { useState } from "react";
import useSWR from "swr";

import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { FormField } from "@/components/ui/form-field";
import { Notice } from "@/components/ui/notice";
import { SectionSlug } from "@/components/ui/section-slug";
import { StatusPill } from "@/components/ui/status-pill";
import { useToast } from "@/components/ui/toast";

import { agentsApi } from "./api";
import { actionMessage } from "./error-notice";
import { useManagedOptions, useRefreshAgents } from "./hooks";
import { ManagedColorPicker } from "./managed-color-picker";
import { ManagedModelPicker } from "./managed-model-picker";
import {
  ACTION_DONE,
  ACTION_LABEL,
  ACTION_NOTE,
  canDelete,
  canEditManaged,
  managedActions,
  managedErrorLine,
  managedPill,
  managedStateLine,
} from "./managed-model";
import type { Agent, ManagedAction, ManagedInfo } from "./types";

type Busy = ManagedAction | "delete" | null;

export function ManagedRuntime({
  agent,
  managed,
  modelId,
  colorId,
  onModelChange,
  onColorChange,
}: {
  agent: Pick<Agent, "id" | "name">;
  managed: ManagedInfo;
  modelId: string;
  colorId: string;
  onModelChange: (id: string) => void;
  onColorChange: (id: string) => void;
}) {
  const { toast } = useToast();
  const refresh = useRefreshAgents();
  const { data: options } = useManagedOptions();
  const failedOperationId = managed.state === "failed" ? managed.operation_id : null;
  const { data: failedOperation } = useSWR(
    failedOperationId ? ["managed-operation", failedOperationId] as const : null,
    ([, id]) => agentsApi.managedOperation(id),
  );
  const [busy, setBusy] = useState<Busy>(null);
  const [problem, setProblem] = useState<{ title: string; detail: string } | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);

  const pill = managedPill(managed);
  const failure = managedErrorLine(managed);
  const editable = canEditManaged(managed.state);
  const boundProvider = managed.provider ?? "fake";
  const runtimeAvailable = options?.provider === boundProvider;
  const providerName = boundProvider === "boat" ? "Boat" : "the demo provider";
  const actions = managedActions(managed.state).filter((action) => action !== "retry" || failedOperation?.retryable);
  const models = runtimeAvailable ? options?.models ?? [] : [];
  const modelUnavailable = models.length > 0 && !models.some((model) => model.id === modelId);
  const modelHint = runtimeAvailable && models.length === 0
    ? "No model choices are available right now."
    : modelUnavailable
      ? "This model is no longer listed. Choose an available model to change it."
      : "A change applies to the next piece of work it takes, not to work already under way.";
  const colors = options?.colors?.length ? options.colors : [{ id: colorId, label: colorId.charAt(0).toUpperCase() + colorId.slice(1) }];

  const run = async (action: ManagedAction) => {
    setBusy(action);
    setProblem(null);
    try {
      await agentsApi.managedAction(agent.id, action);
      toast({ title: `${ACTION_DONE[action]} ${agent.name}`, tone: "success" });
    } catch (err) {
      setProblem({ title: `Could not ${ACTION_LABEL[action].toLowerCase()}`, detail: actionMessage(err) });
    } finally {
      // Success or not, the screen may be out of date (another window, a conflicting action), so ask again.
      await refresh();
      setBusy(null);
    }
  };

  return (
    <section className="flex flex-col gap-4" aria-label="Its computer">
      <SectionSlug>Its computer</SectionSlug>

      <div className="flex flex-col gap-2" aria-live="polite">
        <div className="flex flex-wrap items-center gap-3">
          {pill ? <StatusPill status={pill.status} label={pill.label} /> : <StatusPill status="ready" label="Running" />}
        </div>
        <p className="text-small text-muted-foreground">{managedStateLine(managed)}</p>
      </div>

      {failure ? (
        <Notice tone="danger" live title={failure.text}>
          {failure.code ? <>Support code <code className="font-mono">{failure.code}</code>. </> : null}
          {failedOperation?.retryable ? "Retry setup keeps this agent and its place on the map." : null}
        </Notice>
      ) : null}
      {options && !runtimeAvailable ? <p className="text-caption text-muted-foreground">Enable {providerName} to change the model or manage this computer.</p> : null}
      {problem ? <Notice tone="danger" live title={problem.title}>{problem.detail}</Notice> : null}

      <FormField label="Model" hint={modelHint}>
        {(f) => (
          <ManagedModelPicker {...f} models={models} value={modelId} onChange={onModelChange} disabled={!editable || !runtimeAvailable} />
        )}
      </FormField>

      <ManagedColorPicker colors={colors} value={colorId} onChange={onColorChange} disabled={!editable} />

      {runtimeAvailable && (actions.length > 0 || canDelete(managed.state)) ? (
        <div className="flex flex-col gap-3 border-t border-rule pt-4">
          <div className="flex flex-wrap items-center gap-3">
            {actions.map((action) => (
              <Button key={action} onClick={() => void run(action)} pending={busy === action} disabled={busy !== null}>
                {ACTION_LABEL[action]}
              </Button>
            ))}
            {canDelete(managed.state) ? (
              <Button variant="danger-ghost" onClick={() => setConfirmDelete(true)} disabled={busy !== null}>
                Delete agent
              </Button>
            ) : null}
          </div>
          {actions.length > 0 ? (
            <ul className="flex flex-col gap-1 text-caption text-muted-foreground">
              {actions.map((action) => (
                <li key={action}><span className="font-semibold text-foreground">{ACTION_LABEL[action]}.</span> {ACTION_NOTE[action]}</li>
              ))}
            </ul>
          ) : null}
        </div>
      ) : null}

      <ConfirmDialog
        open={confirmDelete}
        onOpenChange={setConfirmDelete}
        title={`Delete ${agent.name}?`}
        description="Its dedicated computer and everything stored on it are deleted for good. Its handoff history stays. The agent stays on the map as Deleting until the provider confirms."
        confirmLabel="Delete agent"
        destructive
        onConfirm={async () => {
          await agentsApi.deleteManaged(agent.id);
          await refresh();
          toast({ title: `Deleting ${agent.name}`, tone: "success" });
        }}
      />
    </section>
  );
}
