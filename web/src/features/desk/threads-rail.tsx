"use client";
// The threads rail: most recent first, new thread, rename, archive and restore.
import { Ellipsis, Plus, TriangleAlert } from "lucide-react";
import Link from "@/lib/workspace";
import { useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogClose, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Checkbox } from "@/components/ui/checkbox";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { useToast } from "@/components/ui/toast";
import { LoadError, errorText } from "@/features/handoffs/load-error";
import { formatRelative } from "@/lib/format";
import { cn } from "@/lib/utils";

import { useDeskClient, useThreads } from "./hooks";
import { NEW_THREAD_HREF, threadHref } from "./routes";
import type { Thread } from "./types";

function threadTitle(t: Thread): string {
  return t.title.trim() || "New thread";
}

export function ThreadsRail({ selectedId, onNavigate, onArchived }: { selectedId: string | null; onNavigate?: () => void; onArchived?: (id: string) => void }) {
  const { deskApi, refreshDesk } = useDeskClient();
  const [showArchived, setShowArchived] = useState(false);
  const { data, error, isLoading, mutate } = useThreads(showArchived ? "all" : "false");
  const { toast } = useToast();
  const [renaming, setRenaming] = useState<Thread | null>(null);
  const [title, setTitle] = useState("");
  const [renameError, setRenameError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const archive = async (t: Thread, archived: boolean) => {
    try {
      await deskApi.updateThread(t.id, { archived });
      await refreshDesk();
      toast({ title: archived ? "Thread archived" : "Thread restored", tone: "success" });
      if (archived) onArchived?.(t.id);
    } catch (err) {
      toast({ title: "Could not change the thread", description: errorText(err), tone: "danger" });
    }
  };

  const saveRename = async () => {
    if (!renaming || !title.trim()) return;
    setSaving(true);
    setRenameError(null);
    try {
      await deskApi.updateThread(renaming.id, { title: title.trim() });
      await refreshDesk();
      setRenaming(null);
    } catch (err) {
      setRenameError(errorText(err));
    } finally {
      setSaving(false);
    }
  };

  return (
    <nav aria-label="Threads" className="flex h-full min-h-0 flex-col">
      <div className="flex items-center justify-between gap-2 px-3 pt-4 pb-2">
        <h2 className="pl-1 font-display text-section">Threads</h2>
        <Button variant="secondary" size="sm" render={<Link href={NEW_THREAD_HREF} onClick={onNavigate} />} nativeButton={false}>
          <Plus aria-hidden="true" /> New
        </Button>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto">
        {error && !data ? (
          <div className="p-3">
            <LoadError error={error} what="threads" onRetry={() => void mutate()} />
          </div>
        ) : isLoading || !data ? (
          <div className="flex flex-col gap-3 p-3" aria-busy="true">
            <Skeleton className="h-4 w-2/3" />
            <Skeleton className="h-4 w-1/2" />
            <Skeleton className="h-4 w-3/4" />
          </div>
        ) : data.length === 0 ? (
          <p className="p-3 text-small text-muted-foreground">No threads yet. Your first message starts one.</p>
        ) : (
          <ul className="flex flex-col gap-0.5 px-2 py-1">
            {data.map((t) => {
              const selected = t.id === selectedId;
              const archived = !!t.archived_at;
              return (
                <li key={t.id} className="group relative">
                  <Link
                    href={threadHref(t.id)}
                    onClick={onNavigate}
                    aria-current={selected ? "true" : undefined}
                    className={cn(
                      "flex min-h-14 flex-col justify-center gap-0.5 rounded-md py-2 pr-10 pl-3 transition-colors hover:bg-hover focus-visible:outline-offset-[-2px]",
                      selected && "bg-selected hover:bg-selected",
                    )}
                  >
                    <span title={threadTitle(t)} className={cn("line-clamp-2 text-small leading-snug [overflow-wrap:anywhere]", selected ? "font-semibold" : "font-medium", archived && "text-muted-foreground")}>{threadTitle(t)}</span>
                    <span className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-caption text-muted-foreground">
                      <span className="tabular">{formatRelative(t.last_message_at ?? t.created_at)}</span>
                      {archived ? <Badge>Archived</Badge> : null}
                      {t.waiting_on_you > 0 ? (
                        <span className="inline-flex items-center gap-1 font-semibold text-attention">
                          <TriangleAlert className="size-3" aria-hidden="true" /> Needs you
                        </span>
                      ) : t.open_handoffs > 0 ? (
                        <span className="inline-flex items-center gap-1.5 text-accent">
                          <span className="working-dot size-1.5 rounded-full bg-accent" aria-hidden="true" />
                          {t.open_handoffs} in flight
                        </span>
                      ) : null}
                    </span>
                  </Link>
                  <DropdownMenu>
                    <DropdownMenuTrigger render={<Button variant="ghost" size="icon-sm" className="absolute top-1/2 right-1 -translate-y-1/2 opacity-70 group-hover:opacity-100" aria-label={`Actions for ${threadTitle(t)}`} />}>
                      <Ellipsis aria-hidden="true" />
                    </DropdownMenuTrigger>
                    <DropdownMenuContent align="end">
                      <DropdownMenuItem
                        onClick={() => {
                          setTitle(t.title);
                          setRenameError(null);
                          setRenaming(t);
                        }}
                      >
                        Rename
                      </DropdownMenuItem>
                      <DropdownMenuItem onClick={() => void archive(t, !archived)}>{archived ? "Restore" : "Archive"}</DropdownMenuItem>
                    </DropdownMenuContent>
                  </DropdownMenu>
                </li>
              );
            })}
          </ul>
        )}
      </div>

      <label className="flex min-h-11 items-center gap-2 border-t border-rule px-4 text-small text-muted-foreground">
        <Checkbox checked={showArchived} onCheckedChange={(v) => setShowArchived(v === true)} /> Show archived
      </label>

      <Dialog open={!!renaming} onOpenChange={(o) => !o && setRenaming(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Rename thread</DialogTitle>
            <DialogDescription>The title shows in this list. Nothing else changes.</DialogDescription>
          </DialogHeader>
          <form
            id="rename-thread"
            onSubmit={(e) => {
              e.preventDefault();
              void saveRename();
            }}
          >
            <FormField label="Title" error={renameError ?? undefined}>
              <Input value={title} maxLength={200} onChange={(e) => setTitle(e.target.value)} autoFocus />
            </FormField>
          </form>
          <DialogFooter>
            <DialogClose render={<Button variant="secondary" />}>Cancel</DialogClose>
            <Button type="submit" form="rename-thread" variant="secondary" pending={saving} disabled={!title.trim()}>
              Save title
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </nav>
  );
}
