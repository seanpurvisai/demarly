"use client";
// Transient confirmations ("Token copied", "Handoff cancelled"). The provider is mounted in the
// root layout, so any client component can call:
//
//   const { toast } = useToast();
//   toast({ title: "Source added", tone: "success" });
//   toast({ title: "Could not save", description: err.message, tone: "danger" });
//
// Toasts stack bottom-right, are announced politely (danger: assertively) and close after
// 6 s (danger: 10 s). Hovering or focusing a toast keeps it open.
import { CircleAlert, CircleCheck, Info, TriangleAlert, X } from "lucide-react";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

export type ToastTone = "neutral" | "success" | "attention" | "danger";

export type ToastInput = {
  title: string;
  description?: string;
  tone?: ToastTone;
  /** One optional action, e.g. { label: "Undo", onClick }. */
  action?: { label: string; onClick: () => void };
  durationMs?: number;
};

type ToastItem = ToastInput & { id: number };

type ToastApi = { toast: (t: ToastInput) => number; dismiss: (id: number) => void };

const ToastContext = createContext<ToastApi | null>(null);

export function useToast(): ToastApi {
  const ctx = useContext(ToastContext);
  if (!ctx) throw new Error("useToast must be used inside <ToastProvider> (mounted in the root layout).");
  return ctx;
}

const GLYPH: Record<ToastTone, typeof Info> = {
  neutral: Info,
  success: CircleCheck,
  attention: TriangleAlert,
  danger: CircleAlert,
};
const TEXT: Record<ToastTone, string> = {
  neutral: "text-muted-foreground",
  success: "text-success",
  attention: "text-attention",
  danger: "text-danger",
};

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([]);
  const nextId = useRef(1);

  const dismiss = useCallback((id: number) => setItems((xs) => xs.filter((x) => x.id !== id)), []);
  const toast = useCallback((t: ToastInput) => {
    const id = nextId.current++;
    setItems((xs) => [...xs.slice(-3), { ...t, id }]);
    return id;
  }, []);
  const value = useMemo(() => ({ toast, dismiss }), [toast, dismiss]);

  return (
    <ToastContext.Provider value={value}>
      {children}
      <div className="pointer-events-none fixed right-4 bottom-4 z-[60] flex w-[min(24rem,calc(100%-2rem))] flex-col gap-2">
        <div aria-live="polite" aria-atomic="false" className="flex flex-col gap-2">
          {items
            .filter((t) => t.tone !== "danger")
            .map((t) => (
              <ToastView key={t.id} item={t} onDismiss={dismiss} />
            ))}
        </div>
        <div aria-live="assertive" aria-atomic="false" className="flex flex-col gap-2">
          {items
            .filter((t) => t.tone === "danger")
            .map((t) => (
              <ToastView key={t.id} item={t} onDismiss={dismiss} />
            ))}
        </div>
      </div>
    </ToastContext.Provider>
  );
}

function ToastView({ item, onDismiss }: { item: ToastItem; onDismiss: (id: number) => void }) {
  const tone = item.tone ?? "neutral";
  const Glyph = GLYPH[tone];
  const [held, setHeld] = useState(false);
  const duration = item.durationMs ?? (tone === "danger" ? 10_000 : 6_000);

  useEffect(() => {
    if (held) return;
    const t = setTimeout(() => onDismiss(item.id), duration);
    return () => clearTimeout(t);
  }, [held, duration, item.id, onDismiss]);

  return (
    <div
      data-tone={tone}
      className="toast-enter pointer-events-auto flex items-start gap-3 rounded-lg border border-rule-strong bg-overlay py-3 pr-3 pl-4 shadow-lg"
      onMouseEnter={() => setHeld(true)}
      onMouseLeave={() => setHeld(false)}
      onFocus={() => setHeld(true)}
      onBlur={() => setHeld(false)}
    >
      <Glyph className={cn("mt-0.5 size-4 shrink-0", TEXT[tone])} aria-hidden="true" />
      <div className="min-w-0 flex-1">
        <p className="text-small font-medium text-foreground">{item.title}</p>
        {item.description ? <p className="mt-0.5 text-small text-muted-foreground">{item.description}</p> : null}
        {item.action ? (
          <Button
            variant="link"
            size="sm"
            className="mt-1"
            onClick={() => {
              item.action?.onClick();
              onDismiss(item.id);
            }}
          >
            {item.action.label}
          </Button>
        ) : null}
      </div>
      <Button variant="ghost" size="icon-sm" className="-mt-1 -mr-2" aria-label="Dismiss" onClick={() => onDismiss(item.id)}>
        <X aria-hidden="true" />
      </Button>
    </div>
  );
}
