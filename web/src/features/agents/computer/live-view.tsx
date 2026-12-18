"use client";
// The large live view of an agent's computer: a sandboxed frame of the proxied screen, with
// Take control / Hand back and Reconnect. The frame runs as an opaque origin (allow-scripts
// only), so the screen page can never act on the app's or the API's cookies. Closing the view
// hands control back.
import { RefreshCw } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Notice } from "@/components/ui/notice";
import { StatusPill } from "@/components/ui/status-pill";
import { Working } from "@/components/ui/working";
import { ApiError } from "@/lib/api";

import { computerApi, liveViewUrl, type ComputerStatus, type LiveView, type ScreenPolicy } from "./api";
import { CONNECT_TIMEOUT_MS, RENEW_SECONDS, computerError, computerPill, readFrameReport, type FrameReport } from "./model";

type Busy = "control" | "hand_back" | "reconnect" | null;
type Loaded = { key: string; view: LiveView | null; error: string | null };

function message(err: unknown, fallback: string): string {
  return err instanceof ApiError ? computerError(err.code, err.message || fallback) : fallback;
}

export function LiveViewDialog({
  agentId,
  agentName,
  status,
  open,
  onOpenChange,
  onChanged,
}: {
  agentId: string;
  agentName: string;
  status: ComputerStatus;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Re-read the status after a change made here. */
  onChanged: () => Promise<unknown>;
}) {
  const running = status.state === "running";
  const holding = status.control.holder === "you";
  const policy: ScreenPolicy = holding ? "control" : "view";
  const [attempt, setAttempt] = useState(0);
  const key = `${policy}:${attempt}`;
  const [loaded, setLoaded] = useState<Loaded>({ key: "", view: null, error: null });
  const [report, setReport] = useState<{ key: string; state: FrameReport }>({ key: "", state: "loading" });
  const [timedOut, setTimedOut] = useState<string | null>(null);
  const [busy, setBusy] = useState<Busy>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const frame = useRef<HTMLIFrameElement>(null);

  // Ask for a live view whenever the view opens, the policy changes or the person retries.
  useEffect(() => {
    if (!open || !running) return;
    let cancelled = false;
    computerApi
      .live(agentId, policy)
      .then((view) => !cancelled && setLoaded({ key, view, error: null }))
      .catch((err) => !cancelled && setLoaded({ key, view: null, error: message(err, "The screen did not respond.") }));
    return () => {
      cancelled = true;
    };
  }, [agentId, open, running, policy, key]);

  const current = loaded.key === key ? loaded : null;
  const frameState = report.key === key ? report.state : "loading";

  // Reports from the framed page. Its origin is opaque, so match the sending window instead.
  useEffect(() => {
    if (!open) return;
    const onMessage = (event: MessageEvent) => {
      if (!frame.current || event.source !== frame.current.contentWindow) return;
      const state = readFrameReport(event.data);
      if (state) setReport({ key, state });
    };
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, [open, key]);

  // A frame that never connects shows Retry instead of a blank screen.
  useEffect(() => {
    if (!open || !current?.view || frameState === "connected") return;
    const timer = setTimeout(() => setTimedOut(key), CONNECT_TIMEOUT_MS);
    return () => clearTimeout(timer);
  }, [open, current?.view, frameState, key]);

  // Keep the control lease while the view is open.
  const leaseId = holding ? status.control.lease_id : null;
  useEffect(() => {
    if (!open || !leaseId) return;
    const timer = setInterval(() => {
      computerApi.renewControl(agentId, leaseId).catch(async (err) => {
        setProblem(message(err, "Your control of this screen ended. Take control again."));
        await onChanged();
      });
    }, RENEW_SECONDS * 1000);
    return () => clearInterval(timer);
  }, [agentId, open, leaseId, onChanged]);

  const act = async (what: Exclude<Busy, null>, call: () => Promise<unknown>, fallback: string) => {
    setBusy(what);
    setProblem(null);
    try {
      await call();
    } catch (err) {
      setProblem(message(err, fallback));
    } finally {
      await onChanged();
      setBusy(null);
    }
  };

  const retry = () => setAttempt((n) => n + 1);
  const close = (next: boolean) => {
    if (!next && holding) {
      // Closing the view hands control back, so the agent is not left blocked by a closed window.
      void computerApi.handBack(agentId).catch(() => undefined).finally(() => void onChanged());
    }
    onOpenChange(next);
  };

  const failed = frameState === "failed" || frameState === "disconnected" || timedOut === key;
  const pill = computerPill(status);
  const viewUrl = current?.view ? liveViewUrl(current.view) : null;

  return (
    <Dialog open={open} onOpenChange={close}>
      <DialogContent size="lg" className="max-w-6xl gap-3">
        <DialogHeader>
          <DialogTitle>{agentName}&rsquo;s computer</DialogTitle>
          <DialogDescription>
            {holding
              ? "You are in control. Click the screen, then type. Hand back when you are done."
              : "View only. Take control to click and type on this screen."}
          </DialogDescription>
        </DialogHeader>

        <div className="flex flex-wrap items-center gap-3" aria-live="polite">
          <StatusPill status={pill.status} label={pill.label} />
          {status.agent_working && !holding ? (
            <span className="text-small text-muted-foreground">It is working. You can take control when it finishes.</span>
          ) : null}
        </div>

        {problem ? <Notice tone="danger" live title="That did not work">{problem}</Notice> : null}

        <div
          className="relative w-full overflow-hidden rounded-lg border border-rule bg-sunken"
          style={{ aspectRatio: `${status.screen_width} / ${status.screen_height}` }}
        >
          {!running ? (
            <p className="absolute inset-0 flex items-center justify-center p-6 text-center text-small text-muted-foreground">{status.message}</p>
          ) : current?.error ? (
            <div className="absolute inset-0 flex flex-col items-center justify-center gap-3 p-6 text-center">
              <p className="text-small">{current.error}</p>
              <Button size="sm" onClick={retry}>Retry</Button>
            </div>
          ) : viewUrl ? (
            <>
              <iframe
                key={key}
                ref={frame}
                src={viewUrl}
                title={`Live screen of ${agentName}`}
                sandbox="allow-scripts"
                referrerPolicy="no-referrer"
                className="absolute inset-0 h-full w-full border-0"
              />
              {failed ? (
                <div className="absolute inset-0 flex flex-col items-center justify-center gap-3 bg-sunken p-6 text-center">
                  <p className="text-small">{timedOut === key ? "The screen did not respond." : "The connection to the screen closed."}</p>
                  <Button size="sm" onClick={retry}>Retry</Button>
                </div>
              ) : frameState !== "connected" ? (
                <div className="pointer-events-none absolute right-3 bottom-3">
                  <Working label="Connecting" />
                </div>
              ) : null}
            </>
          ) : (
            <div className="absolute inset-0 flex items-center justify-center">
              <Working label="Opening the screen" />
            </div>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-3">
          {holding ? (
            <Button variant="primary" pending={busy === "hand_back"} disabled={busy !== null} onClick={() => void act("hand_back", () => computerApi.handBack(agentId), "Could not hand back.")}>
              Hand back
            </Button>
          ) : (
            <Button
              variant="primary"
              pending={busy === "control"}
              disabled={busy !== null || !status.can_take_control}
              onClick={() => void act("control", () => computerApi.takeControl(agentId), "Could not take control.")}
            >
              Take control
            </Button>
          )}
          <Button
            variant="ghost"
            pending={busy === "reconnect"}
            disabled={busy !== null || status.state === "unavailable"}
            onClick={() => void act("reconnect", async () => { await computerApi.start(agentId, true); retry(); }, "Could not reconnect.")}
          >
            <RefreshCw aria-hidden="true" />
            Reconnect
          </Button>
          <span className="text-caption text-muted-foreground">
            {holding ? "Closing this view hands control back." : status.control.holder === "someone_else" ? "Someone else is in control right now." : null}
          </span>
        </div>
      </DialogContent>
    </Dialog>
  );
}
