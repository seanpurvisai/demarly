"use client";
// /agents/new: pick the agent you already use, then follow one guided panel. Selecting a tile
// starts (or resumes) a connection attempt; everything after that follows the attempt's phase.
import { ArrowLeft, Check, ChevronRight, Cloud, Server, Terminal } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { useCallback, useEffect, useReducer, useRef, useState, type KeyboardEvent } from "react";
import { useSWRConfig } from "swr";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Page } from "@/components/ui/page";
import { PageHeader } from "@/components/ui/page-header";
import { WorkingDots } from "@/components/ui/working";
import { BRIDGE_CONNECT_ENABLED } from "@/features/bridge/flags";
import { BridgeKindLogos, StepBridgeDone, StepBridgeName, StepBridgeRun } from "@/features/bridge/enroll-steps";
import { SURFACES } from "@/lib/brand";
import { cn } from "@/lib/utils";

import { AgentLogo } from "../agent-logo";
import { agentsApi } from "../api";
import { actionMessage } from "../error-notice";
import { useAgents } from "../hooks";
import type { ConnectAttempt } from "../types";
import { ConnectPanel } from "./connect-panel";
import {
  DEFAULT_ACCESS_COPY,
  TILES,
  forgetAttempt,
  isLive,
  panelView,
  tileFor,
  type Tile,
  type TileId,
} from "./connect-model";
import { initialWizardState, wizardReducer } from "./reducer";
import { attemptKey, useAttempt, useConnectEvents, useLiveAttempts, useNow, useSavedProgress } from "./use-connect";

/** How long a finished attempt is still worth resuming when its tile is picked again. */
const RESUME_FINISHED_MS = 30 * 60_000;
const BRIDGE_TILE = "bridge" as const;

export function ConnectWizard() {
  const params = useSearchParams();
  const { mutate } = useSWRConfig();
  const [picked, setSelected] = useState<TileId | typeof BRIDGE_TILE | null>(() => tileFor(params.get("agent"))?.product ?? null);
  const [attemptId, setAttemptId] = useState<string | null>(() => params.get("attempt"));
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);
  const [grokUpgradeId, setGrokUpgradeId] = useState<string | null>(() => params.get("reconnect"));
  const [saved, updateSaved] = useSavedProgress();
  const createdHere = useRef(new Set<string>());
  const request = useRef(0);
  const panelRef = useRef<HTMLDivElement>(null);
  const [choosing, setChoosing] = useState(false);
  const pickerRef = useRef<HTMLDivElement>(null);

  const { data: liveAttempts } = useLiveAttempts();
  const { data: agents } = useAgents();
  const { data: fetched } = useAttempt(attemptId);
  useConnectEvents();
  const now = useNow();

  // Opened from a link with only ?attempt=: its tile is picked once it loads.
  const selected = picked ?? (fetched ? tileFor(fetched.product)?.product ?? null : null);
  const showPicker = !selected || choosing;
  const tile = selected && selected !== BRIDGE_TILE ? tileFor(selected) : null;
  const attempt = fetched && tile && fetched.product === tile.product ? fetched : null;

  // Keep the URL in step so a reload lands on the same panel and attempt.
  useEffect(() => {
    const q = new URLSearchParams();
    if (selected) q.set("agent", selected);
    if (attemptId && selected !== BRIDGE_TILE) q.set("attempt", attemptId);
    else if (selected === "grok_bot" && grokUpgradeId) q.set("reconnect", grokUpgradeId);
    const next = q.toString() ? `?${q}` : window.location.pathname;
    if (`?${q}` !== window.location.search) window.history.replaceState(window.history.state, "", next);
  }, [selected, attemptId, grokUpgradeId]);

  // Another tab started again on this tile: follow it.
  const savedForTile = tile ? saved.attempts[tile.product] ?? null : null;
  const lastSaved = useRef(savedForTile);
  useEffect(() => {
    if (!grokUpgradeId && savedForTile && savedForTile !== lastSaved.current && savedForTile !== attemptId) setAttemptId(savedForTile);
    lastSaved.current = savedForTile;
  }, [savedForTile, attemptId, grokUpgradeId]);

  const adopt = useCallback(
    (t: TileId, a: ConnectAttempt) => {
      void mutate(attemptKey(a.id), a, { revalidate: false });
      setAttemptId(a.id);
      lastSaved.current = a.id;
      updateSaved((p) => ({ ...p, attempts: { ...p.attempts, [t]: a.id } }));
    },
    [mutate, updateSaved],
  );

  const create = useCallback(
    async (t: TileId, reconnectAgentId?: string | null) => {
      const mine = ++request.current;
      setCreating(true);
      setCreateError(null);
      try {
        const a = await agentsApi.createAttempt({ product: t, ...(reconnectAgentId ? { reconnect_agent_id: reconnectAgentId } : {}) });
        if (mine !== request.current) return;
        createdHere.current.add(a.id);
        adopt(t, a);
        void mutate("/connect-attempts");
      } catch (err) {
        if (mine === request.current) setCreateError(actionMessage(err));
      } finally {
        if (mine === request.current) setCreating(false);
      }
    },
    [adopt, mutate],
  );

  const openGrokSetup = useCallback(async (agentId: string) => {
    const mine = ++request.current;
    setGrokUpgradeId(agentId);
    setSelected("grok_bot");
    setAttemptId(null);
    setCreateError(null);
    setCreating(false);
    try {
      const existing = await agentsApi.getAutomaticChecking(agentId);
      if (mine !== request.current) return;
      // Inspecting an existing bot must not replace an in-progress connection for a new one.
      void mutate(attemptKey(existing.id), existing, { revalidate: false });
      setAttemptId(existing.id);
    } catch (err) {
      if (mine === request.current) setCreateError(actionMessage(err));
    }
  }, [mutate]);

  /** Resume a live (or just finished) attempt for this tile, or start one. */
  const open = useCallback(
    async (t: TileId) => {
      const mine = ++request.current;
      setCreateError(null);
      setAttemptId(null);
      const live = liveAttempts?.find((a) => a.product === t && !a.reconnect_agent_id);
      let resume: ConnectAttempt | null = live ?? null;
      const savedId = saved.attempts[t];
      if (!resume && savedId) {
        setCreating(true);
        resume = await agentsApi.getAttempt(savedId).catch(() => null);
        if (resume && !isLive(resume) && Date.now() - Date.parse(resume.updated_at) > RESUME_FINISHED_MS) resume = null;
      }
      if (mine !== request.current) return;
      if (resume) {
        setCreating(false);
        adopt(t, resume);
      } else {
        await create(t);
      }
    },
    [liveAttempts, saved.attempts, adopt, create],
  );

  // Opened with ?attempt= missing but ?agent= present (or ?reconnect=): start or resume once.
  const booted = useRef(false);
  useEffect(() => {
    if (booted.current || !tile || attemptId) return;
    booted.current = true;
    const product = tile.product;
    const reconnect = grokUpgradeId;
    void Promise.resolve().then(() => {
      if (reconnect && product === "grok_bot") return openGrokSetup(reconnect);
      return reconnect ? create(product, reconnect) : open(product);
    });
  }, [tile, attemptId, grokUpgradeId, create, open, openGrokSetup]);

  const revealPanel = () => {
    setChoosing(false);
    requestAnimationFrame(() => {
      panelRef.current?.querySelector("button")?.focus({ preventScroll: true });
      panelRef.current?.scrollIntoView({ block: "nearest" });
    });
  };

  const choose = (t: TileId | typeof BRIDGE_TILE) => {
    revealPanel();
    if (t === selected && !grokUpgradeId) return;
    // Leaving a tile the user never acted on: close its unused link instead of leaving it pending.
    if (attempt && createdHere.current.has(attempt.id) && attempt.phase === "waiting") {
      const acted = saved.acted[attempt.id];
      if (!acted?.connector && !acted?.message) {
        const id = attempt.id;
        void agentsApi.cancelAttempt(id).catch(() => undefined);
        updateSaved((p) => forgetAttempt(p, id));
      }
    }
    booted.current = true;
    setGrokUpgradeId(null);
    setSelected(t);
    if (t === BRIDGE_TILE) {
      setAttemptId(null);
    } else {
      void open(t);
    }
  };

  const acted = attempt ? saved.acted[attempt.id] ?? {} : {};
  const consentDismissedAt = attempt ? saved.consentDismissed[attempt.id] : undefined;
  const view = tile ? panelView({ tile, attempt, acted, consentDismissedAt, now }) : null;
  const manualGrokBots = agents?.filter((agent) => agent.can_set_up_automatic_checking) ?? [];

  return (
    <Page>
      <PageHeader
        slug={SURFACES.agents}
        title="Connect an agent"
        className={showPicker ? undefined : "mb-2"}
        description={showPicker ? "Choose where you use your agent. Each connection gets its own private link." : undefined}
      />
      <div>
        <div ref={pickerRef} hidden={!showPicker} className="min-w-0 space-y-4">
          <TileGrid selected={selected} live={liveAttempts ?? []} current={attempt} onChoose={choose} />
          {manualGrokBots.length > 0 ? (
            <details className="max-w-3xl text-small">
              <summary className="cursor-pointer py-2 font-semibold">
                Set up automatic checking for existing Grok bots ({manualGrokBots.length})
              </summary>
              <div className="mt-1 flex flex-wrap gap-2">
                {manualGrokBots.map((agent) => (
                  <Button key={agent.id} variant="secondary" size="sm"
                    className="h-auto min-h-9 max-w-full whitespace-normal text-left [overflow-wrap:anywhere]"
                    aria-label={`Set up automatic checking for ${agent.name}`}
                    onClick={() => {
                      booted.current = true;
                      void openGrokSetup(agent.id);
                      revealPanel();
                    }}
                  >
                    {agent.name}
                  </Button>
                ))}
              </div>
            </details>
          ) : null}
          <p className="max-w-3xl border-t border-rule pt-4 text-small text-muted-foreground">{DEFAULT_ACCESS_COPY}</p>
        </div>
        <div ref={panelRef} id="connect-panel" hidden={showPicker} className="min-w-0 max-w-2xl scroll-mt-4">
          <Button className="mb-3" variant="ghost" size="sm" onClick={() => {
            setChoosing(true);
            requestAnimationFrame(() => pickerRef.current?.querySelector<HTMLButtonElement>('[data-tile][aria-current="true"]')?.focus());
          }}>
            <ArrowLeft aria-hidden="true" /> Choose another agent
          </Button>
          {selected === BRIDGE_TILE ? (
            <BridgePath onLeave={() => setSelected(null)} />
          ) : tile && view ? (
            <ConnectPanel
              key={tile.product}
              tile={tile}
              attempt={attempt}
              view={view}
              acted={acted}
              creating={creating}
              createError={createError}
              now={now}
              onActed={(patch) => {
                if (!attempt) return;
                const id = attempt.id;
                updateSaved((p) => ({ ...p, acted: { ...p.acted, [id]: { ...p.acted[id], ...patch } } }));
              }}
              onStartAgain={() => {
                setGrokUpgradeId(null);
                void create(tile.product);
              }}
              onReconnect={() => void create(tile.product, attempt?.agent_id)}
              onRetryConsent={() => {
                if (!attempt) return;
                const id = attempt.id;
                updateSaved((p) => ({ ...p, consentDismissed: { ...p.consentDismissed, [id]: attempt.updated_at } }));
              }}
              onRetryCreate={() => void (tile.product === "grok_bot" && grokUpgradeId
                ? openGrokSetup(grokUpgradeId)
                : create(tile.product))}
              onNewCode={async () => {
                if (!attempt) return;
                await agentsApi.newVpsCode(attempt.link_id);
                const id = attempt.id;
                updateSaved((p) => ({ ...p, acted: { ...p.acted, [id]: { ...p.acted[id], message: false } } }));
                await mutate(attemptKey(id));
              }}
              onAttempt={(a) => void mutate(attemptKey(a.id), a, { revalidate: false })}
              onCancel={async () => {
                if (!attempt) return;
                const done = await agentsApi.cancelAttempt(attempt.id).catch(() => null);
                if (done) void mutate(attemptKey(done.id), done, { revalidate: false });
                void mutate("/connect-attempts");
              }}
            />
          ) : null}
        </div>
      </div>
    </Page>
  );
}

// ---- tiles ------------------------------------------------------------------------------------

function TileGrid({
  selected,
  live,
  current,
  onChoose,
}: {
  selected: string | null;
  live: ConnectAttempt[];
  current: ConnectAttempt | null;
  onChoose: (t: TileId | typeof BRIDGE_TILE) => void;
}) {
  const ref = useRef<HTMLDivElement>(null);

  // Arrow keys move focus between tiles; Enter or Space opens one.
  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const keys = ["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End"];
    if (!keys.includes(e.key)) return;
    const buttons = Array.from(ref.current?.querySelectorAll<HTMLButtonElement>("button[data-tile]") ?? []);
    const at = buttons.indexOf(document.activeElement as HTMLButtonElement);
    if (at < 0) return;
    e.preventDefault();
    const grids = Array.from(ref.current?.querySelectorAll<HTMLElement>("[data-tile-grid]") ?? []);
    if ((e.key === "ArrowLeft" || e.key === "ArrowRight") && grids[0]?.offsetLeft !== grids[1]?.offsetLeft) {
      const column = grids.findIndex((grid) => grid.contains(buttons[at]));
      const row = Array.from(grids[column].children).indexOf(buttons[at]);
      const adjacent = grids[column + (e.key === "ArrowLeft" ? -1 : 1)]?.querySelectorAll<HTMLButtonElement>("button");
      adjacent?.[Math.min(row, adjacent.length - 1)]?.focus();
      return;
    }
    const step = e.key === "ArrowLeft" || e.key === "ArrowUp" ? -1 : 1;
    const next = e.key === "Home" ? 0 : e.key === "End" ? buttons.length - 1 : Math.min(buttons.length - 1, Math.max(0, at + step));
    buttons[next]?.focus();
  };

  const groups = [
    { title: "Cloud agents", icon: Cloud, hint: "Sign in from the app", tiles: TILES.filter((t) => t.family === "cloud") },
    { title: "Terminal agents", icon: Terminal, hint: "Run a command and sign in", tiles: TILES.filter((t) => t.family === "terminal") },
    { title: "Agents on your server", icon: Server, hint: "Send a private setup message", tiles: TILES.filter((t) => t.family === "vps") },
  ];

  return (
    <div ref={ref} onKeyDown={onKeyDown} className="grid gap-6 lg:grid-cols-3 lg:gap-4 xl:gap-6">
      {groups.map((g) => (
        <section key={g.title} aria-label={g.title} className="min-w-0">
          <h2 className="flex items-center gap-2 font-display text-section">
            <g.icon className="size-4 text-accent" aria-hidden="true" />{g.title}
          </h2>
          <p className="mt-1 mb-3 text-small text-muted-foreground">{g.hint}</p>
          <div data-tile-grid className="grid grid-cols-1 gap-2.5">
            {g.tiles.map((t) => {
              const mine = current && current.product === t.product ? current : null;
              const busy = (mine ? isLive(mine) : live.some((a) => a.product === t.product)) && mine?.phase !== "testing_wake";
              const connected = mine?.phase === "connected";
              return (
                <TileButton
                  key={t.product}
                  tile={t}
                  selected={selected === t.product}
                  state={connected ? "connected" : busy ? "busy" : null}
                  onClick={() => onChoose(t.product)}
                />
              );
            })}
          </div>
        </section>
      ))}
      {BRIDGE_CONNECT_ENABLED ? (
        <section aria-label="On this computer" className="flex flex-col gap-2">
          <h2 className="text-caption font-semibold text-muted-foreground">On this computer</h2>
          <div data-tile-grid className="grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-2">
            <button
              type="button"
              data-tile
              aria-current={selected === BRIDGE_TILE ? "true" : undefined}
              onClick={() => onChoose(BRIDGE_TILE)}
              className={tileClass(selected === BRIDGE_TILE)}
            >
              <BridgeKindLogos size={36} />
              <span className="text-small font-semibold">Claude Code or Codex</span>
            </button>
          </div>
        </section>
      ) : null}
    </div>
  );
}

function tileClass(selected: boolean) {
  return cn(
    "press group flex min-h-20 min-w-0 items-center gap-3 rounded-xl border bg-surface p-3 text-left shadow-sm",
    "transition-colors duration-[var(--duration-fast)] hover:border-control hover:bg-raised",
    "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring",
    selected ? "border-accent bg-selected hover:bg-selected" : "border-rule",
  );
}

function TileButton({ tile, selected, state, onClick }: { tile: Tile; selected: boolean; state: "busy" | "connected" | null; onClick: () => void }) {
  return (
    <button type="button" data-tile aria-current={selected ? "true" : undefined} onClick={onClick} className={tileClass(selected)}>
      <AgentLogo product={tile.product} size={48} />
      <span className="flex min-w-0 flex-1 flex-col">
        <span className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-body font-semibold text-foreground">
          {tile.name}
          {tile.experimental ? <Badge variant="attention">Experimental</Badge> : null}
        </span>
        <span className="text-caption text-muted-foreground">{tile.line}</span>
        {state === "busy" ? (
          <span className="mt-1 inline-flex items-center gap-1.5 text-caption font-medium text-accent">
            <WorkingDots /> In progress
          </span>
        ) : state === "connected" ? (
          <span className="mt-1 inline-flex items-center gap-1 text-caption font-medium text-success">
            <Check aria-hidden="true" className="size-3" />Connected
          </span>
        ) : null}
      </span>
      <ChevronRight aria-hidden="true" className="size-4 shrink-0 text-subtle-foreground group-hover:text-accent" />
    </button>
  );
}

// ---- parked bridge path -----------------------------------------------------------------------

function BridgePath({ onLeave }: { onLeave: () => void }) {
  const [state, dispatch] = useReducer(wizardReducer, initialWizardState);
  useEffect(() => {
    if (state.step === 1) onLeave();
  }, [state.step, onLeave]);
  return (
    <section className="rounded-xl border border-rule bg-surface p-4 sm:p-6">
      {state.step === 2 ? <StepBridgeName state={state} dispatch={dispatch} /> : null}
      {state.step === 3 ? <StepBridgeRun state={state} dispatch={dispatch} /> : null}
      {state.step === 4 ? <StepBridgeDone state={state} dispatch={dispatch} /> : null}
    </section>
  );
}
