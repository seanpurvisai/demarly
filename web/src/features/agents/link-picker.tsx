"use client";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";

import { kindInfo } from "./contract";
import { useLinks } from "./hooks";
import type { Link } from "./types";

const NONE = "__none__";

/**
 * Choose a link (a credentialed connection). Revoked links are hidden. Pass `allowNone` to let the
 * caller clear the choice. Controlled by link id.
 */
export function LinkPicker({
  value,
  onChange,
  allowNone = false,
  filter,
  disabled,
  "aria-label": ariaLabel = "Link",
  id,
}: {
  value: string | null;
  onChange: (linkId: string | null, link: Link | null) => void;
  allowNone?: boolean;
  filter?: (link: Link) => boolean;
  disabled?: boolean;
  "aria-label"?: string;
  id?: string;
}) {
  const { data, isLoading, error } = useLinks();
  const links = (data ?? []).filter((l) => l.status !== "revoked" && (!filter || filter(l)));
  const items: Record<string, string> = Object.fromEntries(links.map((l) => [l.id, `${l.label} (${kindInfo(l.kind).name})`]));
  if (allowNone) items[NONE] = "No link";
  const placeholder = error ? "Links did not load" : isLoading ? "Loading links" : "Choose a link";
  return (
    <Select
      items={items}
      value={value ?? (allowNone ? NONE : null)}
      onValueChange={(v) => {
        const id = v === NONE || v == null ? null : String(v);
        onChange(id, links.find((l) => l.id === id) ?? null);
      }}
      disabled={disabled || (!!error && !links.length)}
    >
      <SelectTrigger id={id} aria-label={ariaLabel}>
        <SelectValue placeholder={placeholder} />
      </SelectTrigger>
      <SelectContent>
        {allowNone ? <SelectItem value={NONE}>No link</SelectItem> : null}
        {links.map((l) => (
          <SelectItem key={l.id} value={l.id}>
            {l.label} ({kindInfo(l.kind).name})
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}
