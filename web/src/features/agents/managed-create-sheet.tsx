"use client";
// "Create an agent": one short sheet with Name, Model and Color and a live preview of the mark.
// Entries are kept until the server accepts the request. An unanswered request is retried under the
// same Idempotency-Key, so a retry can never make a second agent or a second computer.
import { useRef, useState, type FormEvent } from "react";

import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Notice } from "@/components/ui/notice";
import { Sheet, SheetBody, SheetContent, SheetDescription, SheetFooter, SheetHeader, SheetTitle } from "@/components/ui/sheet";

import { agentsApi } from "./api";
import { ManagedMark } from "./managed-mark";
import { ManagedColorPicker } from "./managed-color-picker";
import { ManagedModelPicker } from "./managed-model-picker";
import {
  attemptKey,
  choiceLabel,
  createFailureMessage,
  createSignature,
  formatMonthly,
  managedColor,
  memoryAfter,
  normaliseCreate,
  type KeyMemory,
} from "./managed-model";
import { products } from "./products";
import type { ManagedOperationRef, ManagedOptions } from "./types";

export const NAME_MAX = 120;

/** The sentence under the title: dedicated always-on compute, then what it costs when the server says. */
export function computeSentence(options: Pick<ManagedOptions, "provider" | "size" | "estimate_monthly_usd">): string {
  if (options.provider === "fake") {
    return "Simulator: no real computer is created, so there is no charge.";
  }
  const size = options.size ? ` ${options.size}` : "";
  if (options.provider === "boat") {
    const compute = `Each agent gets its own dedicated${size} Boat computer that stays on.`;
    return options.estimate_monthly_usd == null
      ? compute
      : `${compute} Estimated compute is ${formatMonthly(options.estimate_monthly_usd)} for 730 hours. Your Boat plan minimum and model usage also affect the bill.`;
  }
  const base = `Each agent gets its own dedicated${size} computer that stays on.`;
  return options.estimate_monthly_usd == null
    ? base
    : `${base} About ${formatMonthly(options.estimate_monthly_usd)} a month for the computer, billed by your compute account.`;
}

export function ManagedCreateSheet({
  open,
  onOpenChange,
  options,
  onCreated,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  options: ManagedOptions;
  /** Called once the server has accepted the create (HTTP 202). The sheet has already reset itself. */
  onCreated: (created: ManagedOperationRef) => void | Promise<void>;
}) {
  const [name, setName] = useState("");
  const [modelId, setModelId] = useState<string | null>(null);
  const [colorId, setColorId] = useState<string | null>(null);
  const [touched, setTouched] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const memory = useRef<KeyMemory>(null);
  const inFlight = useRef(false);

  const model = modelId ?? options.models[0]?.id ?? "";
  const modelAvailable = options.models.some((choice) => choice.id === model);
  const color = colorId && options.colors.some((c) => c.id === colorId) ? colorId : (options.colors[0]?.id ?? "");
  const trimmed = name.trim();
  const nameError = touched && !trimmed ? "Give this agent a name." : undefined;
  const noChoices = options.models.length === 0 || options.colors.length === 0;

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (inFlight.current) return; // a double click or a held Enter key is still the same attempt
    setTouched(true);
    if (!trimmed || !modelAvailable || !color) return;
    inFlight.current = true;
    setPending(true);
    setError(null);
    const input = normaliseCreate({ name, model_id: model, color });
    const signature = createSignature(input);
    const key = attemptKey(memory.current, signature);
    try {
      const created = await agentsApi.createManaged(input, key);
      memory.current = memoryAfter(signature, key, "accepted");
      setName("");
      setModelId(null);
      setColorId(null);
      setTouched(false);
      onOpenChange(false);
      try {
        await onCreated(created);
      } catch {
        // The agent exists. If the follow-up refresh failed, the next refresh or event shows it.
      }
    } catch (err) {
      memory.current = memoryAfter(signature, key, err);
      setError(createFailureMessage(err));
    } finally {
      inFlight.current = false;
      setPending(false);
    }
  };

  return (
    <Sheet open={open} onOpenChange={(next) => (pending ? undefined : onOpenChange(next))}>
      <SheetContent side="right" className="w-[min(30rem,100%)]">
        <SheetHeader>
          <SheetTitle>Create an agent</SheetTitle>
          <SheetDescription>{computeSentence(options)}</SheetDescription>
        </SheetHeader>
        <form onSubmit={submit} noValidate className="flex min-h-0 flex-1 flex-col">
          <SheetBody className="flex flex-col gap-6">
            <div className="flex items-center gap-3" aria-live="polite">
              <ManagedMark size={64} color={color} label={`${products.managed.label}, ${managedColor({ color })}`} className="m-2" />
              <p className="min-w-0 text-small text-muted-foreground">
                <span className="block truncate font-semibold text-foreground">{trimmed || "New agent"}</span>
                <span className="block">{choiceLabel(options.colors, color)} emblem</span>
                <span className="block">{choiceLabel(options.models, model)}</span>
              </p>
            </div>

            <FormField label="Name" error={nameError} required>
              <Input value={name} onChange={(e) => setName(e.target.value)} maxLength={NAME_MAX} autoComplete="off" />
            </FormField>

            <FormField
              label="Model"
              hint="New work uses this model. You can change it later."
              error={modelId && !modelAvailable ? "This model is no longer available. Choose another model." : undefined}
            >
              {(f) => (
                <ManagedModelPicker {...f} models={options.models} value={model} onChange={setModelId} disabled={pending} />
              )}
            </FormField>

            <ManagedColorPicker colors={options.colors} value={color} onChange={setColorId} disabled={pending} />

            {noChoices ? (
              <Notice tone="attention" live title="Nothing to choose from yet">
                This workspace has no models or colors set up for new agents. Ask whoever runs the API to finish the setup.
              </Notice>
            ) : null}
            {error ? <Notice tone="danger" live title="Could not create the agent">{error}</Notice> : null}
          </SheetBody>
          <SheetFooter>
            <Button type="button" variant="secondary" onClick={() => onOpenChange(false)} disabled={pending}>Cancel</Button>
            <Button type="submit" variant="primary" pending={pending} disabled={noChoices || !modelAvailable}>Create agent</Button>
          </SheetFooter>
        </form>
      </SheetContent>
    </Sheet>
  );
}
