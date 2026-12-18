"use client";

import { Combobox } from "@base-ui/react/combobox";
import { Check, ChevronsUpDown } from "lucide-react";

import type { FieldControlProps } from "@/components/ui/form-field";
import { Input, controlClass } from "@/components/ui/input";
import { cn } from "@/lib/utils";

import type { ManagedChoice } from "./types";

const RESULT_LIMIT = 60;

function matchesModel(model: ManagedChoice, query: string) {
  const terms = query.toLowerCase().split(/\s+/);
  const text = `${model.label} ${model.id}`.toLowerCase();
  return terms.every((term) => text.includes(term));
}

/** Display a saved model even if it has left the catalogue, while offering only current models. */
export function ManagedModelPicker({
  models,
  value,
  onChange,
  disabled,
  ...field
}: FieldControlProps & {
  models: ManagedChoice[];
  value: string;
  onChange: (id: string) => void;
  disabled?: boolean;
}) {
  const selected = models.find((model) => model.id === value);
  return (
    <Combobox.Root
      items={models}
      filter={matchesModel}
      limit={RESULT_LIMIT}
      itemToStringLabel={(model) => model.label}
      itemToStringValue={(model) => model.id}
      isItemEqualToValue={(model, choice) => model.id === choice.id}
      value={selected ?? null}
      onValueChange={(model) => { if (model) onChange(model.id); }}
      disabled={disabled || models.length === 0}
    >
      <Combobox.Trigger
        {...field}
        className={cn(controlClass, "flex h-8 items-center justify-between gap-2 px-2.5 text-left data-popup-open:border-ring pointer-coarse:h-11")}
      >
        <span className="truncate">{selected?.label ?? (value || "Choose a model")}</span>
        <ChevronsUpDown className="size-3.5 shrink-0 text-subtle-foreground" aria-hidden="true" />
      </Combobox.Trigger>
      <Combobox.Portal>
        <Combobox.Positioner sideOffset={6} align="start" className="z-50 outline-none">
          <Combobox.Popup className="popup-motion flex max-h-(--available-height) w-(--anchor-width) max-w-[calc(100vw-2rem)] flex-col overflow-hidden rounded-[2px] border border-rule-strong bg-overlay p-1 text-small text-foreground outline-none">
            <div className="p-1">
              <Combobox.Input render={<Input aria-label="Search models" placeholder="Search by name or model ID" autoComplete="off" />} />
            </div>
            <Combobox.Empty className="px-2 py-3 text-muted-foreground empty:hidden">No matching models.</Combobox.Empty>
            <Combobox.List className="max-h-64 min-h-0 overflow-y-auto overscroll-contain">
              {(model: ManagedChoice) => (
                <Combobox.Item
                  key={model.id}
                  value={model}
                  className="relative flex min-h-10 cursor-default select-none flex-col justify-center rounded-sm py-1.5 pr-8 pl-2 outline-none data-highlighted:bg-hover data-selected:font-medium"
                >
                  <span className="truncate">{model.label}</span>
                  {model.id !== model.label ? (
                    <span className="truncate text-caption font-normal text-subtle-foreground">{model.id}</span>
                  ) : null}
                  <Combobox.ItemIndicator className="absolute right-2 flex text-accent">
                    <Check className="size-4" aria-hidden="true" />
                  </Combobox.ItemIndicator>
                </Combobox.Item>
              )}
            </Combobox.List>
            {models.length > RESULT_LIMIT ? <SearchStatus /> : null}
          </Combobox.Popup>
        </Combobox.Positioner>
      </Combobox.Portal>
    </Combobox.Root>
  );
}

function SearchStatus() {
  const results = Combobox.useFilteredItems<ManagedChoice>();
  return (
    <Combobox.Status className="border-t border-rule px-2 py-1 text-caption text-subtle-foreground empty:hidden">
      {results.length === RESULT_LIMIT ? "Search to narrow these results." : null}
    </Combobox.Status>
  );
}
