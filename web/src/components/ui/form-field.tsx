"use client";
// Label + control + hint + error, wired for screen readers.
//
//   <FormField label="Name" hint="Shown to agents." error={errors.name}>
//     <Input value={name} onChange={...} />
//   </FormField>
//
// The single child gets `id`, `aria-describedby` and `aria-invalid`. For controls that need
// the props somewhere else, pass a function: {(field) => <Select ...><SelectTrigger {...field} /></Select>}
import { CircleAlert } from "lucide-react";
import { cloneElement, isValidElement, useId, type ReactElement, type ReactNode } from "react";

import { Label } from "@/components/ui/label";
import { cn } from "@/lib/utils";

export type FieldControlProps = {
  id: string;
  "aria-describedby"?: string;
  "aria-invalid"?: boolean;
  "aria-required"?: boolean;
};

export function FormField({
  label,
  hint,
  error,
  required = false,
  optional = false,
  className,
  id: idProp,
  children,
}: {
  label: ReactNode;
  hint?: ReactNode;
  error?: ReactNode;
  required?: boolean;
  /** Adds "(optional)" after the label. Prefer marking the few optional fields over starring required ones. */
  optional?: boolean;
  className?: string;
  id?: string;
  children: ReactElement<Partial<FieldControlProps>> | ((field: FieldControlProps) => ReactNode);
}) {
  const auto = useId();
  const id = idProp ?? `field-${auto}`;
  const hintId = hint ? `${id}-hint` : undefined;
  const errorId = error ? `${id}-error` : undefined;
  const describedBy = [hintId, errorId].filter(Boolean).join(" ") || undefined;
  const field: FieldControlProps = {
    id,
    "aria-describedby": describedBy,
    "aria-invalid": error ? true : undefined,
    "aria-required": required || undefined,
  };

  let control: ReactNode;
  if (typeof children === "function") control = children(field);
  else if (isValidElement(children)) control = cloneElement(children, field);
  else control = children;

  return (
    <div data-slot="form-field" className={cn("flex flex-col gap-1.5", className)}>
      <Label htmlFor={id}>
        {label}
        {optional ? <span className="ml-1 font-normal text-subtle-foreground">(optional)</span> : null}
      </Label>
      {control}
      {hint ? (
        <p id={hintId} className="text-caption text-subtle-foreground">
          {hint}
        </p>
      ) : null}
      {error ? (
        <p id={errorId} className="flex items-start gap-1 text-caption font-medium text-danger">
          <CircleAlert className="mt-0.5 size-3 shrink-0" aria-hidden="true" />
          {error}
        </p>
      ) : null}
    </div>
  );
}
