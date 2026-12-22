"use client";
// Per-file upload queue shared by the drop zone, the page-wide drop target and the rail.
// Each file is its own request so it has its own progress, outcome, retry and dismiss.
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useSWRConfig } from "swr";

import { isApiError } from "@/lib/api";

import { KB_PATHS } from "./api";
import { useSourceUpload } from "./client";
import { mergeSource } from "./live";
import type { Source } from "./types";

export type UploadState = "queued" | "uploading" | "done" | "failed";

export interface UploadItem {
  id: string;
  file: File;
  state: UploadState;
  percent: number;
  error: string | null;
  source: Source | null;
}

interface UploadsApi {
  items: UploadItem[];
  add: (files: File[]) => void;
  retry: (id: string) => void;
  dismiss: (id: string) => void;
  clearFinished: (ids: ReadonlySet<string>) => void;
}

const UploadsContext = createContext<UploadsApi | null>(null);

const MAX_PARALLEL = 3;

/** Plain-language reason for a failed upload. The API's own message is kept when it has one. */
export function uploadErrorMessage(err: unknown, file: File): string {
  if (isApiError(err)) {
    if (err.code === "aborted") return "Upload cancelled.";
    if (err.isNetwork) return "Could not reach the API. Check that it is running, then retry.";
    if (err.status === 413) return `${file.name} is larger than the API accepts.`;
    return err.message;
  }
  return err instanceof Error ? err.message : "The upload did not finish.";
}

let counter = 0;

export function UploadsProvider({ children }: { children: ReactNode }) {
  const uploadSourceFile = useSourceUpload();
  const { mutate } = useSWRConfig();
  const [items, setItems] = useState<UploadItem[]>([]);
  const ref = useRef<UploadItem[]>([]);
  const controllers = useRef(new Map<string, AbortController>());

  const commit = useCallback((next: UploadItem[]) => {
    ref.current = next;
    setItems(next);
  }, []);

  const patch = useCallback(
    (id: string, p: Partial<UploadItem>) => commit(ref.current.map((i) => (i.id === id ? { ...i, ...p } : i))),
    [commit],
  );

  const pumpRef = useRef<() => void>(() => {});

  const start = useCallback(
    (item: UploadItem) => {
      const ctl = new AbortController();
      controllers.current.set(item.id, ctl);
      uploadSourceFile(item.file, {
        signal: ctl.signal,
        onProgress: (p) => patch(item.id, { percent: p.percent }),
      })
        .then((sources) => {
          const source = Array.isArray(sources) ? (sources[0] ?? null) : null;
          if (ref.current.some((i) => i.id === item.id)) patch(item.id, { state: "done", percent: 100, source, error: null });
          for (const s of Array.isArray(sources) ? sources : []) {
            void mutate(KB_PATHS.sources, (cur: Source[] | undefined) => mergeSource(cur, s), { revalidate: false });
          }
          void mutate(KB_PATHS.sources);
          void mutate(KB_PATHS.stats);
        })
        .catch((err: unknown) => {
          if (isApiError(err, "aborted")) return;
          if (ref.current.some((i) => i.id === item.id)) {
            patch(item.id, { state: "failed", error: uploadErrorMessage(err, item.file) });
          }
        })
        .finally(() => {
          controllers.current.delete(item.id);
          pumpRef.current();
        });
    },
    [mutate, patch, uploadSourceFile],
  );

  useEffect(() => {
    pumpRef.current = () => {
      const active = ref.current.filter((i) => i.state === "uploading").length;
      const toStart = ref.current.filter((i) => i.state === "queued").slice(0, Math.max(0, MAX_PARALLEL - active));
      if (!toStart.length) return;
      const ids = new Set(toStart.map((i) => i.id));
      commit(ref.current.map((i) => (ids.has(i.id) ? { ...i, state: "uploading" as const, percent: 0 } : i)));
      for (const i of toStart) start(i);
    };
  }, [commit, start]);

  useEffect(() => {
    const live = controllers.current;
    return () => {
      for (const c of live.values()) c.abort();
    };
  }, []);

  const api = useMemo<UploadsApi>(
    () => ({
      items,
      add: (files) => {
        if (!files.length) return;
        const added: UploadItem[] = files.map((file) => ({
          id: `up_${++counter}`,
          file,
          state: "queued",
          percent: 0,
          error: null,
          source: null,
        }));
        commit([...added, ...ref.current]);
        pumpRef.current();
      },
      retry: (id) => {
        commit(ref.current.map((i) => (i.id === id && i.state === "failed" ? { ...i, state: "queued", error: null, percent: 0 } : i)));
        pumpRef.current();
      },
      dismiss: (id) => {
        controllers.current.get(id)?.abort();
        commit(ref.current.filter((i) => i.id !== id));
      },
      clearFinished: (ids) => commit(ref.current.filter((i) => !ids.has(i.id))),
    }),
    [items, commit],
  );

  return <UploadsContext.Provider value={api}>{children}</UploadsContext.Provider>;
}

export function useUploads(): UploadsApi {
  const ctx = useContext(UploadsContext);
  if (!ctx) throw new Error("useUploads must be used inside <UploadsProvider>.");
  return ctx;
}
