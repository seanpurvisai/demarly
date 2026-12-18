"use client";
import { useMemo, useState } from "react";

import { Button } from "@/components/ui/button";
import { Dialog, DialogClose, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Notice } from "@/components/ui/notice";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { useToast } from "@/components/ui/toast";

import { useTree } from "./hooks";
import { usePageMetaUpdate } from "./page-actions";
import { buildTree, pathOptions, subtreeIds } from "./tree";
import type { Page } from "./types";

export function RenamePageDialog({ page, open, onOpenChange }: { page: Page; open: boolean; onOpenChange: (o: boolean) => void }) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent size="sm">{open ? <RenameForm page={page} onDone={() => onOpenChange(false)} /> : null}</DialogContent>
    </Dialog>
  );
}

function RenameForm({ page, onDone }: { page: Page; onDone: () => void }) {
  const update = usePageMetaUpdate();
  const { toast } = useToast();
  const [title, setTitle] = useState(page.title);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async () => {
    const next = title.trim();
    if (!next) return setError("A page needs a title.");
    if (next === page.title) return onDone();
    setPending(true);
    setError(null);
    try {
      await update(page, { title: next });
      toast({ title: "Page renamed", tone: "success" });
      onDone();
    } catch (err) {
      setError(err instanceof Error ? err.message : "The page was not renamed.");
    } finally {
      setPending(false);
    }
  };

  return (
    <form
      className="flex flex-col gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        void submit();
      }}
    >
      <DialogHeader>
        <DialogTitle>Rename page</DialogTitle>
        <DialogDescription>Links written as [[{page.title}]] keep working only if you update them too.</DialogDescription>
      </DialogHeader>
      <FormField label="Title" error={error}>
        <Input value={title} onChange={(e) => setTitle(e.target.value)} autoFocus maxLength={240} />
      </FormField>
      <DialogFooter>
        <DialogClose render={<Button variant="secondary" />}>Cancel</DialogClose>
        <Button type="submit" variant="primary" pending={pending}>
          Rename
        </Button>
      </DialogFooter>
    </form>
  );
}

const TOP = "__top__";

export function MovePageDialog({ page, open, onOpenChange }: { page: Page; open: boolean; onOpenChange: (o: boolean) => void }) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent size="md">{open ? <MoveForm page={page} onDone={() => onOpenChange(false)} /> : null}</DialogContent>
    </Dialog>
  );
}

function MoveForm({ page, onDone }: { page: Page; onDone: () => void }) {
  const update = usePageMetaUpdate();
  const { toast } = useToast();
  const { data: pages } = useTree();
  const options = useMemo(() => {
    const all = pages ?? [];
    return pathOptions(buildTree(all), subtreeIds(all, page.id));
  }, [pages, page.id]);
  const [parent, setParent] = useState<string>(page.parent_id ?? TOP);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const items = useMemo(() => ({ [TOP]: "Top level", ...Object.fromEntries(options.map((o) => [o.id, o.label])) }), [options]);

  const submit = async () => {
    const next = parent === TOP ? null : parent;
    if (next === page.parent_id) return onDone();
    setPending(true);
    setError(null);
    try {
      await update(page, { parent_id: next });
      toast({ title: "Page moved", tone: "success" });
      onDone();
    } catch (err) {
      setError(err instanceof Error ? err.message : "The page was not moved.");
    } finally {
      setPending(false);
    }
  };

  return (
    <form
      className="flex flex-col gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        void submit();
      }}
    >
      <DialogHeader>
        <DialogTitle>Move page</DialogTitle>
        <DialogDescription>Choose the page this one sits under. Its own subpages move with it.</DialogDescription>
      </DialogHeader>
      <FormField label="Under">
        {(field) => (
          <Select items={items} value={parent} onValueChange={(v) => setParent(v as string)}>
            <SelectTrigger {...field}>
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={TOP}>Top level</SelectItem>
              {options.map((o) => (
                <SelectItem key={o.id} value={o.id}>
                  {o.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        )}
      </FormField>
      {error ? <Notice tone="danger" title={error} live /> : null}
      <DialogFooter>
        <DialogClose render={<Button variant="secondary" />}>Cancel</DialogClose>
        <Button type="submit" variant="primary" pending={pending}>
          Move page
        </Button>
      </DialogFooter>
    </form>
  );
}
