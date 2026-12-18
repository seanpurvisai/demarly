"use client";
// One choice out of a few, on Base UI's radio group (arrow keys move and select).
//
// Plain radios:
//   <RadioGroup aria-label="Approval" defaultValue="ask">
//     <RadioItem value="ask" label="Ask me first" description="Writes wait for your yes." />
//     <RadioItem value="auto" label="Run without asking" />
//   </RadioGroup>
//
// Choice cards (a bigger hit area, an icon or logo, a second line):
//   <RadioGroup aria-label="Where it runs" defaultValue="mailbox" variant="cards" className="sm:grid-cols-2">
//     <ChoiceCard value="mailbox" icon={<Inbox />} label="Mailbox" description="The agent polls Demarly." />
//     <ChoiceCard value="http" icon={<Globe />} label="Runs HTTP" description="Demarly calls the agent." />
//   </RadioGroup>
import { Radio } from "@base-ui/react/radio";
import { RadioGroup as RadioGroupPrimitive } from "@base-ui/react/radio-group";
import type { ReactNode } from "react";

import { cn } from "@/lib/utils";

export function RadioGroup({
  className,
  variant = "list",
  ...props
}: RadioGroupPrimitive.Props & { variant?: "list" | "cards" }) {
  return (
    <RadioGroupPrimitive
      data-slot="radio-group"
      className={cn(variant === "cards" ? "grid gap-2" : "flex flex-col gap-1", className)}
      {...props}
    />
  );
}

function Dot({ className }: { className?: string }) {
  return (
    <Radio.Indicator
      className={cn("flex items-center justify-center data-unchecked:hidden before:size-1.5 before:rounded-full before:bg-current", className)}
    />
  );
}

const radioClass = cn(
  "flex size-4 shrink-0 items-center justify-center rounded-full border border-control bg-surface p-0 text-primary-foreground shadow-xs",
  "transition-[background-color,border-color] duration-[var(--duration-fast)]",
  "data-checked:border-primary data-checked:bg-primary data-disabled:cursor-not-allowed data-disabled:opacity-50",
);

export function RadioItem({
  value,
  label,
  description,
  disabled,
  className,
}: {
  value: string;
  label: ReactNode;
  description?: ReactNode;
  disabled?: boolean;
  className?: string;
}) {
  return (
    <label
      className={cn(
        "flex min-h-8 cursor-pointer items-start gap-2.5 rounded-sm py-1.5 text-small pointer-coarse:min-h-11",
        disabled && "cursor-not-allowed opacity-60",
        className,
      )}
    >
      <Radio.Root value={value} disabled={disabled} className={cn(radioClass, "mt-0.5 focus-visible:outline-offset-2")}>
        <Dot />
      </Radio.Root>
      <span className="flex min-w-0 flex-col">
        <span className="font-medium text-foreground">{label}</span>
        {description ? <span className="text-caption text-muted-foreground">{description}</span> : null}
      </span>
    </label>
  );
}

/** A radio as a selectable card. Put it in <RadioGroup variant="cards">. */
export function ChoiceCard({
  value,
  label,
  description,
  icon,
  meta,
  disabled,
  className,
}: {
  value: string;
  label: ReactNode;
  description?: ReactNode;
  /** A lucide icon or a product logo, shown in a small tile. */
  icon?: ReactNode;
  /** Right-aligned extra (a badge, a price). */
  meta?: ReactNode;
  disabled?: boolean;
  className?: string;
}) {
  return (
    <Radio.Root
      value={value}
      disabled={disabled}
      nativeButton
      render={<button type="button" />}
      className={cn(
        "group press flex w-full items-start gap-3 rounded-lg border border-rule bg-surface p-3 text-left shadow-sm",
        "hover:border-rule-strong hover:bg-raised focus-visible:outline-offset-2",
        "data-checked:border-primary/70 data-checked:bg-selected data-checked:hover:bg-selected",
        "data-disabled:cursor-not-allowed data-disabled:opacity-50",
        className,
      )}
    >
      {icon ? (
        <span
          aria-hidden="true"
          className="flex size-8 shrink-0 items-center justify-center rounded-md border border-rule-strong bg-raised text-muted-foreground group-data-checked:text-accent [&_svg]:size-4"
        >
          {icon}
        </span>
      ) : null}
      <span className="flex min-w-0 flex-1 flex-col gap-0.5">
        <span className="text-small font-medium text-foreground">{label}</span>
        {description ? <span className="text-caption text-muted-foreground">{description}</span> : null}
      </span>
      {meta ? <span className="shrink-0">{meta}</span> : null}
      <span aria-hidden="true" className={cn(radioClass, "mt-0.5 group-data-checked:border-primary group-data-checked:bg-primary")}>
        <span className="hidden size-1.5 rounded-full bg-current group-data-checked:block" />
      </span>
    </Radio.Root>
  );
}
