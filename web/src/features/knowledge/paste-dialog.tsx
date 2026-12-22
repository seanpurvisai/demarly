"use client";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Notice } from "@/components/ui/notice";
import { Textarea } from "@/components/ui/textarea";
import { useToast } from "@/components/ui/toast";

import { useKnowledgeApi } from "./client";
import { useRefreshKnowledge } from "./hooks";
import type { Source } from "./types";

export function PasteTextDialog({
  open,
  onOpenChange,
  onCreated,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onCreated?: (sources: Source[]) => void;
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent size="lg">
        {open ? (
          <PasteForm
            onDone={(sources) => {
              onCreated?.(sources);
              onOpenChange(false);
            }}
          />
        ) : null}
      </DialogContent>
    </Dialog>
  );
}

function PasteForm({ onDone }: { onDone: (sources: Source[]) => void }) {
  const knowledgeApi = useKnowledgeApi();
  const { toast } = useToast();
  const refresh = useRefreshKnowledge();
  const [title, setTitle] = useState("");
  const [text, setText] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async () => {
    if (!title.trim() || !text.trim()) {
      setError("Add a name and some text.");
      return;
    }
    setPending(true);
    setError(null);
    try {
      const sources = await knowledgeApi.createTextSource(title.trim(), text);
      refresh();
      toast({ title: "Source added", description: "It will be ready in a moment.", tone: "success" });
      onDone(sources);
    } catch (err) {
      setError(err instanceof Error ? err.message : "The text was not added.");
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
        <DialogTitle>Paste text as a source</DialogTitle>
        <DialogDescription>
          Notes, a policy or a snippet. It becomes a page, split into records with citation ids.
        </DialogDescription>
      </DialogHeader>
      <FormField label="Name">
        <Input
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          placeholder="Returns policy"
          autoFocus
          maxLength={240}
        />
      </FormField>
      <FormField label="Text">
        <Textarea
          value={text}
          onChange={(e) => setText(e.target.value)}
          rows={8}
          maxRows={16}
          placeholder="Paste or type here"
        />
      </FormField>
      {error ? <Notice tone="danger" title={error} live /> : null}
      <DialogFooter>
        <DialogClose render={<Button variant="secondary" />}>Cancel</DialogClose>
        <Button type="submit" variant="primary" pending={pending}>
          Add source
        </Button>
      </DialogFooter>
    </form>
  );
}
