"use client";
// Markdown editor with a preview toggle. Saves with `expected_hash`; a 409 `hash_mismatch` is a
// calm notice that offers to reload the page or to save over the other change on purpose.
import { useEffect, useState } from "react";
import { useSWRConfig } from "swr";

import { Button } from "@/components/ui/button";
import { Notice } from "@/components/ui/notice";
import { Textarea } from "@/components/ui/textarea";
import { useToast } from "@/components/ui/toast";
import { isApiError } from "@/lib/api";
import { formatRelative } from "@/lib/format";
import { cn } from "@/lib/utils";

import { KB_PATHS } from "./api";
import { useKnowledgeApi } from "./client";
import { useRefreshKnowledge, useTree } from "./hooks";
import { Markdown } from "./markdown";
import { currentHashFrom } from "./page-actions";
import type { Page } from "./types";
import { useWorkspace } from "./workspace-state";

export function EditTab({ page, onDirtyChange }: { page: Page; onDirtyChange?: (dirty: boolean) => void }) {
  const knowledgeApi = useKnowledgeApi();
  const { toast } = useToast();
  const { mutate } = useSWRConfig();
  const refresh = useRefreshKnowledge();
  const { data: pages } = useTree();

  // Unsaved text lives in the workspace, so it survives switching pages. The shell warns before unload.
  const { drafts, storeDraft } = useWorkspace();
  const cached = drafts.get(page.id);
  const [draft, setDraft] = useState(cached?.body ?? page.body_md);
  const [baseBody, setBaseBody] = useState(cached?.baseBody ?? page.body_md); // the text the draft started from
  const [base, setBase] = useState(cached?.base ?? page.content_hash); // its hash: what `expected_hash` carries
  const [mode, setMode] = useState<"write" | "preview">("write");
  const [saving, setSaving] = useState(false);
  const [conflictHash, setConflictHash] = useState<string | null | undefined>(undefined); // undefined = no 409 seen
  const [error, setError] = useState<string | null>(null);

  const dirty = draft !== baseBody;
  const remoteChanged = page.content_hash !== base;

  // The page changed underneath a clean editor (an agent edit, an accepted proposal): follow it.
  if (remoteChanged && !dirty) {
    setDraft(page.body_md);
    setBaseBody(page.body_md);
    setBase(page.content_hash);
  }

  useEffect(() => {
    onDirtyChange?.(dirty);
    return () => onDirtyChange?.(false);
  }, [dirty, onDirtyChange]);

  const conflict = conflictHash !== undefined || (remoteChanged && dirty);

  const save = async (expected: string) => {
    setSaving(true);
    setError(null);
    try {
      const next = await knowledgeApi.updatePage(page.id, { body_md: draft, expected_hash: expected });
      void mutate(KB_PATHS.page(page.id), next, { revalidate: false });
      refresh({ pageId: page.id, sources: false });
      setBase(next.content_hash);
      setBaseBody(next.body_md);
      setDraft(next.body_md);
      storeDraft(page.id);
      setConflictHash(undefined);
      toast({ title: "Page saved", tone: "success" });
    } catch (err) {
      if (isApiError(err, "hash_mismatch")) {
        setConflictHash(currentHashFrom(err));
        void mutate(KB_PATHS.page(page.id));
      } else {
        setError(err instanceof Error ? err.message : "The page was not saved.");
      }
    } finally {
      setSaving(false);
    }
  };

  const reload = async () => {
    setError(null);
    try {
      const fresh = await knowledgeApi.getPage(page.id);
      void mutate(KB_PATHS.page(page.id), fresh, { revalidate: false });
      setDraft(fresh.body_md);
      setBaseBody(fresh.body_md);
      setBase(fresh.content_hash);
      storeDraft(page.id);
      setConflictHash(undefined);
    } catch (err) {
      setError(err instanceof Error ? err.message : "The page could not be reloaded.");
    }
  };

  const overwrite = async () => {
    let hash = conflictHash ?? page.content_hash;
    if (!conflictHash || hash === base) {
      try {
        hash = (await knowledgeApi.getPage(page.id)).content_hash;
      } catch {
        // fall through with what we have
      }
    }
    await save(hash);
  };

  return (
    <div className="flex flex-col gap-4">
      {conflict ? (
        <Notice
          tone="attention"
          title="This page changed while you were editing"
          live
          action={
            <div className="flex flex-wrap gap-2">
              <Button size="sm" onClick={() => void reload()}>
                Reload the page
              </Button>
              <Button size="sm" pending={saving} onClick={() => void overwrite()}>
                Save over it
              </Button>
            </div>
          }
        >
          {page.updated_by.label} saved a newer version {formatRelative(page.updated_at)}. Reload to take it and drop your edits, or save over it on purpose.
        </Notice>
      ) : null}
      {error ? <Notice tone="danger" title={error} live /> : null}

      <div className="flex flex-wrap items-center justify-between gap-3">
        <div role="group" aria-label="Editor view" className="inline-flex rounded-sm border border-rule-strong">
          {(["write", "preview"] as const).map((m) => (
            <button
              key={m}
              type="button"
              aria-pressed={mode === m}
              onClick={() => setMode(m)}
              className={cn(
                "h-8 px-3 text-small font-semibold first:rounded-l-sm last:rounded-r-sm",
                mode === m ? "bg-selected text-accent" : "text-foreground hover:bg-hover",
              )}
            >
              {m === "write" ? "Write" : "Preview"}
            </button>
          ))}
        </div>
        <div className="flex items-center gap-3">
          <span className="text-caption text-muted-foreground" role="status">
            {dirty ? "Unsaved changes" : "Saved"}
          </span>
          <Button variant="primary" disabled={!dirty || conflict} pending={saving && !conflict} onClick={() => void save(base)}>
            Save page
          </Button>
        </div>
      </div>

      {mode === "write" ? (
        <Textarea
          aria-label="Page markdown"
          value={draft}
          onChange={(e) => {
            const body = e.target.value;
            setDraft(body);
            storeDraft(page.id, body === baseBody ? undefined : { body, base, baseBody });
          }}
          readOnly={saving}
          autoGrow
          maxRows={30}
          rows={14}
          spellCheck
          className="font-mono"
          placeholder="Write in markdown. Link another page with [[Page title]]."
        />
      ) : draft.trim() ? (
        <div className="min-h-40 rounded-sm border border-rule px-4 py-3">
          <Markdown source={draft} pages={pages} />
        </div>
      ) : (
        <p className="text-small text-muted-foreground">Nothing to preview yet.</p>
      )}
      <p className="text-caption text-muted-foreground">
        Plain markdown. Each paragraph becomes a record with its own citation id when you save.
      </p>
    </div>
  );
}
