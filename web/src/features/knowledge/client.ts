"use client";
import { useCallback } from "react";

import { ApiError } from "@/lib/api";
import { useSample } from "@/lib/workspace";

import { exportAllUrl, knowledgeApi, uploadSourceFile } from "./api";
import { useRefreshKnowledge } from "./hooks";

export function useKnowledgeApi() {
  return useSample()?.knowledge ?? knowledgeApi;
}

export function useExportUrl() {
  return useSample()?.exportUrl ?? exportAllUrl;
}

export const SAMPLE_FILES = ".txt,.md,.markdown,.csv";

/** Preview inputs stay on this device. Only small, plain-text files need no server parser. */
export function useSourceUpload() {
  const sample = useSample();
  const refresh = useRefreshKnowledge();
  const importText = useCallback<typeof uploadSourceFile>(async (file, opts) => {
    if (!sample || !/\.(txt|md|markdown|csv)$/i.test(file.name) || file.size > 256 * 1024) {
      throw new ApiError(422, "sample_file", "Choose a Markdown, text or CSV file up to 256 KB for the demo.");
    }
    const text = await file.text();
    if (opts?.signal?.aborted) throw new ApiError(0, "aborted", "Import cancelled.");
    const sources = await sample.knowledge.createTextSource(file.name, text);
    refresh();
    return sources;
  }, [sample, refresh]);
  return sample ? importText : uploadSourceFile;
}
