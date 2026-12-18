"use client";
import { Eye, Pencil, Trash2 } from "lucide-react";
import type { ReactNode } from "react";

import { Checkbox } from "@/components/ui/checkbox";
import { Switch } from "@/components/ui/switch";
import { cn } from "@/lib/utils";

import { groupToolsByRisk, type ToolGroup } from "./logic";
import type { Tool, ToolRisk } from "./types";

const RISK_GLYPH: Record<ToolRisk, ReactNode> = {
  read: <Eye className="size-4" aria-hidden="true" />,
  write: <Pencil className="size-4" aria-hidden="true" />,
  destructive: <Trash2 className="size-4" aria-hidden="true" />,
};

/**
 * Tools grouped by risk with a switch each. `editable` turns the switches on (custom mode);
 * otherwise they show what the mode switches on. Tools in `locked` cannot be turned on
 * (switched off at the connector level). Destructive tools carry a word and a glyph, not just colour.
 */
export function ToolPicker({
  tools,
  on,
  editable,
  locked,
  onChange,
}: {
  tools: Tool[];
  on: ReadonlySet<string>;
  editable: boolean;
  locked?: ReadonlySet<string>;
  onChange?: (next: Set<string>) => void;
}) {
  const groups = groupToolsByRisk(tools);
  const set = (slugs: string[], value: boolean) => {
    const next = new Set(on);
    for (const s of slugs) {
      if (value) next.add(s);
      else next.delete(s);
    }
    onChange?.(next);
  };

  if (groups.length === 0) return <p className="text-small text-muted-foreground">This connector lists no tools.</p>;

  return (
    <div className="flex flex-col gap-5">
      {groups.map((g) => (
        <Group key={g.risk} group={g} on={on} editable={editable} locked={locked} set={set} />
      ))}
    </div>
  );
}

function Group({
  group,
  on,
  editable,
  locked,
  set,
}: {
  group: ToolGroup;
  on: ReadonlySet<string>;
  editable: boolean;
  locked?: ReadonlySet<string>;
  set: (slugs: string[], value: boolean) => void;
}) {
  const destructive = group.risk === "destructive";
  const usable = group.tools.filter((t) => !locked?.has(t.slug));
  const onCount = usable.filter((t) => on.has(t.slug)).length;
  const all = usable.length > 0 && onCount === usable.length;
  const some = onCount > 0 && !all;
  return (
    <section aria-label={`${group.label} tools`}>
      <div className={cn("flex flex-wrap items-center gap-x-3 gap-y-1 border-b pb-2", destructive ? "border-danger" : "border-rule")}>
        <h3 className={cn("flex items-center gap-1.5 text-small font-semibold", destructive && "text-danger")}>
          {RISK_GLYPH[group.risk]}
          {group.label}
          <span className="tabular font-normal text-muted-foreground">
            {onCount} of {usable.length} on
          </span>
        </h3>
        <p className="text-caption text-muted-foreground">{group.hint}</p>
        {editable && usable.length > 0 ? (
          <label className="ml-auto flex items-center gap-2 text-caption font-semibold">
            <Checkbox
              checked={all}
              indeterminate={some}
              onCheckedChange={(v) => set(usable.map((t) => t.slug), !!v)}
              aria-label={`All ${group.label.toLowerCase()} tools`}
            />
            All
          </label>
        ) : null}
      </div>
      <ul>
        {group.tools.map((t) => {
          const isLocked = !!locked?.has(t.slug);
          return (
            <li key={t.slug} className="border-b border-rule last:border-b-0">
              <label className={cn("flex items-start gap-3 py-2", editable && !isLocked ? "cursor-pointer" : "cursor-default")}>
                <Switch
                  className="mt-0.5"
                  checked={!isLocked && on.has(t.slug)}
                  disabled={!editable || isLocked}
                  onCheckedChange={(v) => set([t.slug], !!v)}
                  aria-label={t.name}
                />
                <span className="min-w-0 flex-1">
                  <span className="flex flex-wrap items-center gap-2 text-small font-semibold">
                    {t.name}
                    {destructive ? <span className="text-caption font-semibold text-danger">Destructive</span> : null}
                    {isLocked ? <span className="text-caption font-normal text-muted-foreground">Off for this connector</span> : null}
                  </span>
                  {t.description ? <span className="block text-caption text-muted-foreground">{t.description}</span> : null}
                </span>
              </label>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
