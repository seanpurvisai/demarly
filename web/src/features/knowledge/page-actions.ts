"use client";
import { useCallback } from "react";
import { useSWRConfig } from "swr";

import { isApiError } from "@/lib/api";

import { KB_PATHS } from "./api";
import { useKnowledgeApi } from "./client";
import { useRefreshKnowledge } from "./hooks";
import type { Page, PageUpdateBody } from "./types";

/** The hash the API reports in a 409 `hash_mismatch`, if it sent one. */
export function currentHashFrom(err: unknown): string | null {
  if (!isApiError(err, "hash_mismatch")) return null;
  const d = err.details as { current_hash?: unknown } | null | undefined;
  return typeof d?.current_hash === "string" ? d.current_hash : null;
}

/**
 * Title, parent and position changes that do not touch the body. If the page moved on under us
 * (hash_mismatch) the change is retried once against the current hash: renaming does not
 * conflict with someone else's text edit.
 */
export function usePageMetaUpdate() {
  const knowledgeApi = useKnowledgeApi();
  const { mutate } = useSWRConfig();
  const refresh = useRefreshKnowledge();
  return useCallback(
    async (page: Page, patch: Omit<PageUpdateBody, "expected_hash" | "body_md">): Promise<Page> => {
      let next: Page;
      try {
        next = await knowledgeApi.updatePage(page.id, { ...patch, expected_hash: page.content_hash });
      } catch (err) {
        const hash = currentHashFrom(err);
        if (!hash) throw err;
        next = await knowledgeApi.updatePage(page.id, { ...patch, expected_hash: hash });
      }
      void mutate(KB_PATHS.page(page.id), next, { revalidate: false });
      refresh({ sources: false });
      return next;
    },
    [mutate, refresh, knowledgeApi],
  );
}
