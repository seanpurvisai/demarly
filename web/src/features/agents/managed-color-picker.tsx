"use client";

import { Collapsible } from "@base-ui/react/collapsible";
import { Radio } from "@base-ui/react/radio";
import { Check, ChevronDown } from "lucide-react";
import { useId } from "react";

import { Button } from "@/components/ui/button";
import { RadioGroup } from "@/components/ui/radio-group";

import { ManagedSwatch } from "./managed-mark";
import { choiceLabel } from "./managed-model";
import type { ManagedOptions } from "./types";

export function ManagedColorPicker({
  colors,
  value,
  onChange,
  disabled,
}: {
  colors: ManagedOptions["colors"];
  value: string;
  onChange: (id: string) => void;
  disabled?: boolean;
}) {
  const labelId = useId();

  return (
    <Collapsible.Root className="min-w-0">
      <Collapsible.Trigger
        render={<Button type="button" variant="ghost" />}
        className="group h-auto min-h-11 w-full justify-start gap-3 border-rule px-3 py-2 text-foreground"
      >
        <span id={labelId} className="mr-auto text-left whitespace-normal">Emblem colour</span>
        {value ? (
          <span className="flex items-center gap-2 text-muted-foreground">
            <ManagedSwatch color={value} />
            {choiceLabel(colors, value)}
          </span>
        ) : null}
        <ChevronDown aria-hidden="true" className="text-muted-foreground group-data-panel-open:rotate-180" />
      </Collapsible.Trigger>
      <Collapsible.Panel>
        <RadioGroup
          aria-labelledby={labelId}
          variant="cards"
          className="grid-cols-[repeat(auto-fit,minmax(min(100%,4.75rem),1fr))] pt-2"
          value={value}
          onValueChange={(id) => onChange(String(id))}
          disabled={disabled}
        >
          {colors.map(({ id, label }) => (
            <Radio.Root
              key={id}
              value={id}
              nativeButton
              render={<button type="button" />}
              className="group relative flex min-h-14 min-w-0 flex-col items-center justify-center gap-1 rounded-sm border border-rule bg-surface px-1 text-caption text-foreground hover:bg-hover focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring data-checked:border-accent data-checked:bg-selected data-disabled:cursor-not-allowed data-disabled:opacity-60"
            >
              <ManagedSwatch color={id} />
              <span>{label}</span>
              <Radio.Indicator className="absolute top-1 right-1 text-accent">
                <Check className="size-3" aria-hidden="true" />
              </Radio.Indicator>
            </Radio.Root>
          ))}
        </RadioGroup>
      </Collapsible.Panel>
    </Collapsible.Root>
  );
}
