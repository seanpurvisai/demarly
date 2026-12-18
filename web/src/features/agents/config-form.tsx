"use client";
// Adapter config form generated from a `config_schema`. Secrets are write-only: the form shows
// which are already set (names only) and lets you replace or clear them.
import { Check } from "lucide-react";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";

import type { ConfigValues } from "./contract";
import type { ConfigField } from "./types";

export function ConfigFields({
  schema,
  config,
  onChange,
  secretNames = [],
  disabled,
}: {
  schema: ConfigField[];
  config: ConfigValues;
  onChange: (next: ConfigValues) => void;
  /** Names of secrets already stored for this agent. */
  secretNames?: string[];
  disabled?: boolean;
}) {
  if (!schema.length) {
    return <p className="text-small text-muted-foreground">This kind of agent needs no extra settings.</p>;
  }
  const setValue = (key: string, v: unknown) => onChange({ ...config, values: { ...config.values, [key]: v } });
  const setSecret = (key: string, v: string | null | undefined) => {
    const next = { ...config.secrets };
    if (v === undefined) delete next[key];
    else next[key] = v;
    onChange({ ...config, secrets: next });
  };

  return (
    <div className="flex flex-col gap-4">
      {schema.map((f) => {
        if (f.type === "secret") {
          return (
            <SecretField
              key={f.key}
              field={f}
              isSet={secretNames.includes(f.key)}
              typed={config.secrets[f.key]}
              onChange={(v) => setSecret(f.key, v)}
              disabled={disabled}
            />
          );
        }
        const v = config.values[f.key] ?? f.default;
        if (f.type === "boolean") {
          return (
            <div key={f.key} className="flex flex-col gap-1">
              <label className="flex min-h-9 items-center gap-3 text-small font-semibold">
                <Switch checked={!!v} onCheckedChange={(c) => setValue(f.key, c)} disabled={disabled} />
                {f.label}
              </label>
              {f.hint ? <p className="text-caption text-muted-foreground">{f.hint}</p> : null}
            </div>
          );
        }
        if (f.type === "select") {
          const items = Object.fromEntries((f.options ?? []).map((o) => [o.value, o.label]));
          return (
            <FormField key={f.key} label={f.label} hint={f.hint} optional={!f.required}>
              {(field) => (
                <Select items={items} value={typeof v === "string" && v ? v : null} onValueChange={(nv) => setValue(f.key, nv)} disabled={disabled}>
                  <SelectTrigger {...field}>
                    <SelectValue placeholder="Choose one" />
                  </SelectTrigger>
                  <SelectContent>
                    {(f.options ?? []).map((o) => (
                      <SelectItem key={o.value} value={o.value}>
                        {o.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              )}
            </FormField>
          );
        }
        return (
          <FormField key={f.key} label={f.label} hint={f.hint} optional={!f.required}>
            <Input
              type={f.type === "url" ? "url" : f.type === "number" ? "number" : "text"}
              value={v === undefined || v === null ? "" : String(v)}
              onChange={(e) => setValue(f.key, e.target.value)}
              placeholder={f.type === "url" ? "https://" : undefined}
              disabled={disabled}
              autoComplete="off"
            />
          </FormField>
        );
      })}
    </div>
  );
}

function SecretField({
  field,
  isSet,
  typed,
  onChange,
  disabled,
}: {
  field: ConfigField;
  isSet: boolean;
  /** undefined = untouched, null = clear on save, string = replacement */
  typed: string | null | undefined;
  onChange: (v: string | null | undefined) => void;
  disabled?: boolean;
}) {
  const [replacing, setReplacing] = useState(false);

  if (typed === null) {
    return (
      <FormField label={field.label} hint="Will be removed when you save.">
        {(f) => (
          <div className="flex items-center gap-2">
            <Input {...f} value="" readOnly placeholder="Cleared" />
            <Button variant="ghost" size="sm" onClick={() => onChange(undefined)}>
              Keep it
            </Button>
          </div>
        )}
      </FormField>
    );
  }

  if (isSet && !replacing && typed === undefined) {
    return (
      <div className="flex flex-col gap-1.5">
        <p className="text-small font-semibold">{field.label}</p>
        <div className="flex flex-wrap items-center gap-2">
          <span className="inline-flex items-center gap-1.5 text-small text-foreground">
            <Check className="size-4" aria-hidden="true" /> Set. The value is never shown.
          </span>
          <Button variant="secondary" size="sm" onClick={() => setReplacing(true)} disabled={disabled}>
            Replace
          </Button>
          <Button variant="danger-ghost" size="sm" onClick={() => onChange(null)} disabled={disabled}>
            Clear
          </Button>
        </div>
        {field.hint ? <p className="text-caption text-muted-foreground">{field.hint}</p> : null}
      </div>
    );
  }

  return (
    <FormField label={field.label} hint={field.hint ?? (isSet ? "Leave empty to keep the current value." : undefined)} optional={!field.required}>
      {(f) => (
        <div className="flex items-center gap-2">
          <Input
            {...f}
            type="password"
            autoComplete="new-password"
            value={typeof typed === "string" ? typed : ""}
            onChange={(e) => onChange(e.target.value)}
            placeholder={isSet ? "Enter a new value" : "Not set"}
            disabled={disabled}
          />
          {isSet ? (
            <Button
              variant="ghost"
              size="sm"
              onClick={() => {
                setReplacing(false);
                onChange(undefined);
              }}
            >
              Cancel
            </Button>
          ) : null}
        </div>
      )}
    </FormField>
  );
}
