"use client";
import { useRouter } from "@/lib/workspace";
import { useMemo, useState } from "react";

import { Button } from "@/components/ui/button";
import { Dialog, DialogClose, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Notice } from "@/components/ui/notice";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { useToast } from "@/components/ui/toast";

import { pageHref } from "./api";
import { useKnowledgeApi } from "./client";
import { useRefreshKnowledge, useTree } from "./hooks";
import { buildTree, pathOptions } from "./tree";

const TOP = "__top__";

export function NewPageDialog({
  open,
  onOpenChange,
  defaultParentId = null,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  defaultParentId?: string | null;
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent size="md">
        {/* Remounted on every open so the form starts clean. */}
        {open ? <NewPageForm defaultParentId={defaultParentId} onDone={() => onOpenChange(false)} /> : null}
      </DialogContent>
    </Dialog>
  );
}

function NewPageForm({ defaultParentId, onDone }: { defaultParentId: string | null; onDone: () => void }) {
  const knowledgeApi = useKnowledgeApi();
  const router = useRouter();
  const { toast } = useToast();
  const refresh = useRefreshKnowledge();
  const { data: pages } = useTree();
  const options = useMemo(() => pathOptions(buildTree(pages ?? [])), [pages]);
  const [title, setTitle] = useState("");
  const [parent, setParent] = useState<string>(defaultParentId ?? TOP);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const items = useMemo(() => ({ [TOP]: "Top level", ...Object.fromEntries(options.map((o) => [o.id, o.label])) }), [options]);

  const submit = async () => {
    if (!title.trim()) {
      setError("Give the page a title.");
      return;
    }
    setPending(true);
    setError(null);
    try {
      const page = await knowledgeApi.createPage({ title: title.trim(), parent_id: parent === TOP ? null : parent, body_md: "" });
      refresh({ sources: false });
      toast({ title: "Page created", tone: "success" });
      onDone();
      router.push(pageHref(page.id, { tab: "edit" }));
    } catch (err) {
      setError(err instanceof Error ? err.message : "The page was not created.");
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
        <DialogTitle>New page</DialogTitle>
        <DialogDescription>A page of plain markdown that every connected agent can read.</DialogDescription>
      </DialogHeader>
      <FormField label="Title" error={error && !title.trim() ? error : undefined}>
        <Input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Returns policy" autoFocus maxLength={240} />
      </FormField>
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
      {error && title.trim() ? <Notice tone="danger" title={error} live /> : null}
      <DialogFooter>
        <DialogClose render={<Button variant="secondary" />}>Cancel</DialogClose>
        <Button type="submit" variant="primary" pending={pending}>
          Create page
        </Button>
      </DialogFooter>
    </form>
  );
}
