"use client";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Dialog, DialogClose, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Notice } from "@/components/ui/notice";
import { SkeletonRows } from "@/components/ui/skeleton";
import { useToast } from "@/components/ui/toast";

import { connectorsApi } from "./api";
import { ConnectorLogo, errorMessage, LoadError } from "./common";
import { useConnectorsDemo } from "./demo-context";
import { refreshConnectors, useConnectionTools } from "./hooks";
import { TOOL_MODES, toolsOnForMode } from "./logic";
import { ToolPicker } from "./tool-picker";
import type { Connection, Tool, ToolMode } from "./types";

/** The tenant-level cap on what any agent can do with this connection. */
export function ToolsDialog({
  connection,
  open,
  onOpenChange,
}: {
  connection: Connection | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const { data: tools, error, isLoading, mutate } = useConnectionTools(open && connection ? connection.id : null);
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent size="lg">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-3 font-sans font-semibold">{connection && <ConnectorLogo name={connection.name} logoUrl={connection.logo_url} toolkit={connection.toolkit} />}{connection ? `${connection.name} tool access` : "Tool access"}</DialogTitle>
          <DialogDescription>
            This is the most any agent can do with {connection?.name ?? "this connector"}. Each account can be given less in Access.
          </DialogDescription>
        </DialogHeader>
        {error ? <LoadError error={error} what="Tools" onRetry={() => void mutate()} /> : null}
        {isLoading && !tools ? <SkeletonRows rows={5} /> : null}
        {connection && tools ? <ToolsEditor key={connection.id} connection={connection} tools={tools} onDone={() => onOpenChange(false)} /> : null}
      </DialogContent>
    </Dialog>
  );
}

function ToolsEditor({ connection, tools, onDone }: { connection: Connection; tools: Tool[]; onDone: () => void }) {
  const { toast } = useToast();
  const demo = useConnectorsDemo();
  const [mode, setMode] = useState<ToolMode>(connection.tool_mode);
  const [custom, setCustom] = useState<Set<string>>(
    () =>
      new Set(
        connection.tool_mode === "custom"
          ? (connection.tools ?? tools.filter((t) => t.enabled).map((t) => t.slug))
          : toolsOnForMode(tools, connection.tool_mode, new Set()),
      ),
  );
  const [touched, setTouched] = useState(connection.tool_mode === "custom");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const on = toolsOnForMode(tools, mode, custom);

  const pick = (next: ToolMode) => {
    if (next === "custom" && !touched) setCustom(toolsOnForMode(tools, mode, custom));
    setMode(next);
  };

  const save = async () => {
    if (demo) return demo.blocked();
    if (saving) return;
    setSaving(true);
    setError(null);
    try {
      await connectorsApi.setTools(connection.id, mode === "custom" ? { mode, tools: [...custom] } : { mode });
      await refreshConnectors();
      toast({ title: `${connection.name} tool access saved`, tone: "success" });
      onDone();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  };

  return (
    <>
      <fieldset className="flex flex-col gap-2" disabled={saving}>
        <legend className="mb-1 text-small font-semibold">Access level</legend>
        <div className="grid gap-2 sm:grid-cols-3">
          {TOOL_MODES.map((m) => (
            <label
              key={m.value}
              className="flex cursor-pointer items-start gap-2 rounded-[9px] border border-control bg-surface p-3 has-checked:border-primary has-checked:bg-selected"
            >
              <input
                type="radio"
                name="tool-mode"
                value={m.value}
                checked={mode === m.value}
                onChange={() => pick(m.value)}
                className="mt-1 accent-primary"
              />
              <span>
                <span className="block text-small font-semibold">{m.label}</span>
                <span className="block text-caption text-muted-foreground">{m.blurb}</span>
              </span>
            </label>
          ))}
        </div>
      </fieldset>

      <div className="max-h-[45vh] overflow-y-auto pr-1">
        <ToolPicker
          tools={tools}
          on={on}
          editable={mode === "custom"}
          onChange={(next) => {
            setTouched(true);
            setCustom(next);
          }}
        />
      </div>

      {error ? <Notice tone="danger" title="Could not save tool access." live>{error}</Notice> : null}

      <DialogFooter>
        <span className="tabular mr-auto text-caption text-muted-foreground">
          {on.size} of {tools.length} tools on
        </span>
        <DialogClose render={<Button variant="secondary" />} disabled={saving}>
          Cancel
        </DialogClose>
        <Button variant="primary" pending={saving} onClick={save}>
          Save access
        </Button>
      </DialogFooter>
    </>
  );
}
