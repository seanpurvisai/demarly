"use client";
// The composer: Enter sends, Shift+Enter adds a line, `@` opens the agent picker, files dropped or
// attached go to Knowledge and are noted in the text.
import { ArrowUp, Paperclip } from "lucide-react";
import Link, { useSample } from "@/lib/workspace";
import { useId, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Kbd } from "@/components/ui/kbd";
import { Notice } from "@/components/ui/notice";
import { StatusPill } from "@/components/ui/status-pill";
import { Textarea } from "@/components/ui/textarea";
import { Tooltip } from "@/components/ui/tooltip";
import { Working } from "@/components/ui/working";
import { AgentLogo, agentToneStyle } from "@/features/agents/agent-logo";
import type { Agent } from "@/features/agents/types";
import { SAMPLE_FILES, useSourceUpload } from "@/features/knowledge/client";
import type { Handoff } from "@/features/handoffs/types";
import { formatBytes } from "@/lib/format";
import { ORCHESTRATOR_NAME } from "@/lib/brand";
import { cn } from "@/lib/utils";

import { ComposerLoader } from "./composer-loader";
import { filterAgents, findMentionQuery, hasBroadcastMention, insertMention, leadingMention, mentionHandle, suggestedAgents } from "./mentions";

interface Attachment {
  id: string;
  name: string;
  size: number;
  state: "uploading" | "done" | "failed";
  error?: string;
}

/** Why the composer is off, or null. */
export type ComposerBlock = { title: string; body: string; action?: { label: string; href?: string; onClick?: () => void } } | null;

export function Composer({
  agents,
  agentsError,
  replyTargets,
  block,
  onSend,
  autoFocus = false,
  suggestAgents = false,
}: {
  agents: Agent[] | undefined;
  agentsError?: boolean;
  /** Open handoffs a plain reply could reach, in preference order. More than one asks the sender to choose. */
  replyTargets: Handoff[];
  block: ComposerBlock;
  onSend: (text: string) => void | Promise<void>;
  autoFocus?: boolean;
  suggestAgents?: boolean;
}) {
  const sample = useSample();
  const uploadSourceFile = useSourceUpload();
  const [text, setText] = useState("");
  const [caret, setCaret] = useState(0);
  const [active, setActive] = useState(0);
  const [dismissed, setDismissed] = useState<number | null>(null);
  const [attachments, setAttachments] = useState<Attachment[]>([]);
  const [dragging, setDragging] = useState(false);
  const [sending, setSending] = useState(false);
  const [sendError, setSendError] = useState<string | null>(null);
  const ref = useRef<HTMLTextAreaElement>(null);
  const file = useRef<HTMLInputElement>(null);
  const depth = useRef(0);
  const listId = useId();

  const workers = (agents ?? []).filter((a) => !a.is_orchestrator);
  const noAgents = !!agents && workers.length === 0;
  const mention = findMentionQuery(text, caret);
  const matches = mention && dismissed !== mention.start ? filterAgents(agents ?? [], mention.query) : [];
  const picking = matches.length > 0;
  const index = Math.min(active, Math.max(0, matches.length - 1));
  const uploading = attachments.some((a) => a.state === "uploading");

  const disabled = !!block || noAgents || !!agentsError;
  const shortcuts = suggestAgents && !text && !disabled && !sending && !uploading ? suggestedAgents(workers) : [];
  const target = leadingMention(text, workers);
  const replyTarget = replyTargets.length === 1 ? replyTargets[0] : null;
  const ambiguousReply = replyTargets.length > 1;
  const recipient = target ?? workers.find((a) => a.id === replyTarget?.agent_id);
  const broadcast = hasBroadcastMention(text);
  const mentionedUnknown = !target && !broadcast && /^\s*@\S/.test(text) && !picking;

  const focusAt = (position: number) => {
    requestAnimationFrame(() => {
      const el = ref.current;
      if (!el) return;
      el.focus();
      el.setSelectionRange(position, position);
      setCaret(position);
    });
  };

  const choose = (agent: Agent) => {
    if (!mention) return;
    const next = insertMention(text, mention, agent.name);
    setText(next.text);
    setActive(0);
    focusAt(next.caret);
  };

  const submit = async () => {
    const body = text.trim();
    if (!body || disabled || sending || uploading) return;
    setSending(true);
    setSendError(null);
    setText("");
    setCaret(0);
    setAttachments([]);
    try {
      await onSend(body);
    } catch (err) {
      setText(body);
      setSendError(err instanceof Error ? err.message : "The message did not go through. Nothing was sent.");
    } finally {
      setSending(false);
      ref.current?.focus();
    }
  };

  const upload = (files: File[]) => {
    for (const f of files) {
      const id = `${f.name}-${f.size}-${Math.random().toString(36).slice(2, 7)}`;
      setAttachments((cur) => [...cur, { id, name: f.name, size: f.size, state: "uploading" }]);
      uploadSourceFile(f)
        .then(() => {
          setAttachments((cur) => cur.map((a) => (a.id === id ? { ...a, state: "done" } : a)));
          setText((t) => `${t}${t && !t.endsWith("\n") ? "\n" : ""}Added to Knowledge: ${f.name}.`);
        })
        .catch((err: unknown) => {
          const message = err instanceof Error ? err.message : "The upload failed.";
          setAttachments((cur) => cur.map((a) => (a.id === id ? { ...a, state: "failed", error: message } : a)));
        });
    }
  };

  const hint = (() => {
    if (sample) return text.trim() ? "Messages here stay in this tab. No agents will be contacted." : null;
    if (broadcast) return "Sends this to every connected, unpaused agent; an open handoff takes it as a reply.";
    if (target && /\s@\S/.test(text)) return "Sends this to each agent you mention; an open handoff takes it as a reply.";
    if (target) {
      const open = replyTargets.find((h) => h.agent_id === target.id);
      if (open?.state === "needs_input") return `${target.name} is waiting for an answer. This message answers that question.`;
      if (open) return `${target.name} has an open handoff. This message goes to it as a follow-up.`;
      return `Starts a new handoff to ${target.name}.`;
    }
    if (ambiguousReply) {
      return replyTargets.some((h) => h.state === "needs_input")
        ? "More than one agent is waiting for an answer. Your next message will ask which one it is for."
        : "Several handoffs are open. Your next message will ask which one it is for.";
    }
    if (replyTarget) {
      const who = replyTarget.agent_name ?? "that agent";
      return replyTarget.state === "needs_input"
        ? `${who} is waiting for an answer. Your next message goes to ${who} as the answer.`
        : `${who} has an open handoff. Your next message goes to ${who} as a follow-up. Start with @agent to hand something else off.`;
    }
    return null;
  })();

  return (
    <div
      className="desk-composer relative bg-background px-4 pt-2 pb-4 md:px-6"
      onDragEnter={(e) => {
        if (disabled || !e.dataTransfer.types.includes("Files")) return;
        e.preventDefault();
        depth.current += 1;
        setDragging(true);
      }}
      onDragOver={(e) => {
        if (disabled || !e.dataTransfer.types.includes("Files")) return;
        e.preventDefault();
        e.dataTransfer.dropEffect = "copy";
      }}
      onDragLeave={() => {
        depth.current = Math.max(0, depth.current - 1);
        if (depth.current === 0) setDragging(false);
      }}
      onDrop={(e) => {
        depth.current = 0;
        setDragging(false);
        if (disabled || !e.dataTransfer.files.length) return;
        e.preventDefault();
        upload(Array.from(e.dataTransfer.files));
      }}
    >
      {!disabled && (hint || mentionedUnknown) ? (
        <p className="mb-2 flex items-center gap-2 px-1 text-small text-foreground" role="status">
          {target ? <AgentLogo {...target} size={18} /> : replyTarget || ambiguousReply ? <span className="size-1.5 shrink-0 rounded-full bg-accent" aria-hidden="true" /> : null}
          <span>{mentionedUnknown ? `No connected agent has that name. ${ORCHESTRATOR_NAME} will say who you can mention.` : hint}</span>
        </p>
      ) : null}

      {block ? (
        <Notice
          tone="neutral"
          title={block.title}
          action={
            block.action ? (
              block.action.href ? (
                <Button variant="secondary" size="sm" render={<Link href={block.action.href} />} nativeButton={false}>
                  {block.action.label}
                </Button>
              ) : (
                <Button variant="secondary" size="sm" onClick={block.action.onClick}>
                  {block.action.label}
                </Button>
              )
            ) : undefined
          }
        >
          {block.body}
        </Notice>
      ) : noAgents ? (
        <Notice
          tone="attention"
          title="Connect an agent to start"
          action={
            <Button variant="secondary" size="sm" render={<Link href="/agents/new" />} nativeButton={false}>
              Connect an agent
            </Button>
          }
        >
          {ORCHESTRATOR_NAME} hands work to the agents you connect. Without one there is nobody to send it to.
        </Notice>
      ) : agentsError ? (
        <Notice tone="attention" title="The agent list did not load">
          Messages are off until it does, so nothing is sent to the wrong place. Check that the API is running.
        </Notice>
      ) : (
        <div
          data-attachments={attachments.length ? "" : undefined}
          style={recipient ? agentToneStyle(recipient) : undefined}
          className={cn(
            "desk-input relative rounded-2xl border border-control bg-surface transition-[border-color,box-shadow] duration-[var(--duration-fast)]",
            dragging && "border-ring bg-selected",
          )}
        >
          {sending || uploading || replyTarget?.state === "working" ? <ComposerLoader /> : null}
          {picking ? (
            <ul
              id={listId}
              role="listbox"
              aria-label="Agents"
              className="elevation-popover absolute right-0 bottom-full left-0 z-20 mb-2 max-h-72 overflow-y-auto rounded-lg border border-rule-strong bg-overlay p-1"
            >
              {matches.map((a, i) => (
                <li
                  key={a.id}
                  id={`${listId}-${i}`}
                  role="option"
                  aria-selected={i === index}
                  className={cn(
                    "flex cursor-pointer flex-wrap items-center gap-x-3 gap-y-0.5 rounded-sm px-2.5 py-2 text-small pointer-coarse:min-h-11",
                    i === index && "bg-selected",
                  )}
                  onMouseDown={(e) => {
                    e.preventDefault();
                    choose(a);
                  }}
                  onMouseEnter={() => setActive(i)}
                >
                  <AgentLogo {...a} size={30} />
                  <span className="font-semibold">{a.name}</span>
                  {a.title ? <span className="truncate text-muted-foreground">{a.title}</span> : null}
                  <span className="flex-1" />
                  {a.status === "paused" || a.status === "offline" ? <StatusPill status={a.status} variant="plain" /> : null}
                  {a.status === "paused" ? <span className="basis-full pl-9 text-caption text-muted-foreground">Paused. A handoff waits until you resume it.</span> : null}
                  {a.status === "offline" ? <span className="basis-full pl-9 text-caption text-muted-foreground">Offline. A handoff waits in its inbox until it checks in.</span> : null}
                </li>
              ))}
            </ul>
          ) : null}
          <Textarea
            ref={ref}
            value={text}
            rows={2}
            className="border-0 bg-transparent px-4 pt-3 pb-1 text-body shadow-none hover:border-0 focus-visible:outline-none"
            maxRows={10}
            autoFocus={autoFocus}
            aria-label={`Message ${ORCHESTRATOR_NAME}`}
            aria-autocomplete="list"
            aria-controls={picking ? listId : undefined}
            aria-activedescendant={picking ? `${listId}-${index}` : undefined}
            placeholder={`Tell ${ORCHESTRATOR_NAME} what needs doing, or @ an agent`}
            onChange={(e) => {
              setText(e.target.value);
              setCaret(e.target.selectionStart ?? e.target.value.length);
              setActive(0);
              setDismissed(null);
            }}
            onSelect={(e) => setCaret(e.currentTarget.selectionStart ?? 0)}
            onKeyDown={(e) => {
              if (e.nativeEvent.isComposing) return;
              if (picking) {
                if (e.key === "ArrowDown") {
                  e.preventDefault();
                  setActive((index + 1) % matches.length);
                  return;
                }
                if (e.key === "ArrowUp") {
                  e.preventDefault();
                  setActive((index - 1 + matches.length) % matches.length);
                  return;
                }
                if (e.key === "Enter" || e.key === "Tab") {
                  e.preventDefault();
                  choose(matches[index]);
                  return;
                }
                if (e.key === "Escape") {
                  e.preventDefault();
                  setDismissed(mention?.start ?? null);
                  return;
                }
              }
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                void submit();
              }
            }}
          />
      {attachments.length ? (
        <ul className="flex flex-col gap-0.5 px-4 pb-1" aria-label="Attachments">
          {attachments.map((a) => (
            <li key={a.id} className="flex flex-wrap items-center gap-x-3 text-small">
              <span className="min-w-0 truncate font-semibold">{a.name}</span>
              <span className="tabular text-caption text-muted-foreground">{formatBytes(a.size)}</span>
              {a.state === "uploading" ? <Working label="Uploading to Knowledge" /> : null}
              {a.state === "done" ? <span className="text-caption text-muted-foreground">Added to Knowledge</span> : null}
              {a.state === "failed" ? <span className="text-caption text-danger">Not added. {a.error}</span> : null}
              {a.state === "failed" ? (
                <Button variant="ghost" size="sm" onClick={() => setAttachments((cur) => cur.filter((x) => x.id !== a.id))}>
                  Dismiss
                </Button>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}

          <div className="desk-input-tools flex items-center gap-2 px-2 pb-2">
            <input
              ref={file}
              type="file"
              accept={sample ? SAMPLE_FILES : undefined}
              multiple
              className="sr-only"
              tabIndex={-1}
              aria-label="Attach files to Knowledge"
              onChange={(e) => {
                if (e.target.files?.length) upload(Array.from(e.target.files));
                e.target.value = "";
              }}
            />
            <Tooltip content={sample ? "Attach Markdown, text or CSV files to Knowledge" : "Attach files to Knowledge"}>
              <Button variant="ghost" size="icon-sm" aria-label="Attach files to Knowledge" onClick={() => file.current?.click()}>
                <Paperclip aria-hidden="true" />
              </Button>
            </Tooltip>
            <p className="desk-input-keys hidden min-w-0 truncate text-caption text-subtle-foreground sm:block">
              <Kbd>Enter</Kbd> sends · <Kbd>Shift</Kbd> <Kbd>Enter</Kbd> new line
            </p>
            <span className="flex-1" />
            <Button variant="primary" size="sm" pending={sending} disabled={!text.trim() || uploading} onClick={() => void submit()}>
              Send <ArrowUp aria-hidden="true" />
            </Button>
          </div>
        </div>
      )}

      {sendError ? (
        <Notice tone="danger" live title="Not sent" className="mt-2">
          {sendError} Your text is back in the box.
        </Notice>
      ) : null}

      {!disabled && !sample && (
        <p className={cn("desk-composer-help mt-2 px-1 text-caption text-subtle-foreground", suggestAgents && "text-center")}>
          {ORCHESTRATOR_NAME} handles /status, /agents and /ask. Attachments go to Knowledge.
        </p>
      )}
      {shortcuts.length > 0 && (
        <ul className="mx-auto mt-6 flex max-w-[37.5rem] flex-wrap justify-center gap-2" aria-label="Mention an agent">
          {shortcuts.map((a) => (
            <li key={a.id} className="min-w-0 max-w-52 flex-[1_1_min(45%,11.5rem)]">
              <button type="button" className="desk-recipient" title={a.name} aria-label={"Mention " + a.name}
                style={agentToneStyle(a)} onClick={() => {
                  const handle = "@" + mentionHandle(a.name) + " ";
                  setText(handle);
                  focusAt(handle.length);
                }}>
                <AgentLogo {...a} size={32} />
                <span className="line-clamp-2 min-w-0 text-left text-small leading-4 font-medium [overflow-wrap:anywhere]">{a.name}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
