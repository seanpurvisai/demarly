"use client";
// SWR wiring. Server state goes through SWR (SPEC §8); there is no global state library.
//
//   const { data, error, isLoading, mutate } = useApi<Agent[]>("/agents");
//   const { data } = useApi<Agent>(id ? `/agents/${id}` : null);   // null key = don't fetch
//
// Features keep their typed hooks in src/features/<name>/ and build on `useApi` or `useSWR`
// with `fetcher` (the default fetcher is already installed by <SWRProvider>).
import type { ReactNode } from "react";
import useSWR, { SWRConfig, type SWRConfiguration, type SWRResponse } from "swr";

import { api, ApiError } from "@/lib/api";

/** Default SWR fetcher: the key is an API path. */
export const fetcher = <T,>(path: string): Promise<T> => api.get<T>(path);

/** Do not hammer the API with retries for client errors (4xx); retry network/5xx a few times. */
export function shouldRetry(err: unknown): boolean {
  if (err instanceof ApiError) {
    if (err.code === "aborted") return false;
    if (err.status >= 400 && err.status < 500) return false;
  }
  return true;
}

export const swrConfig: SWRConfiguration = {
  fetcher,
  revalidateOnFocus: true,
  dedupingInterval: 2000,
  errorRetryCount: 3,
  onErrorRetry: (err, _key, config, revalidate, { retryCount }) => {
    if (!shouldRetry(err)) return;
    if (retryCount >= (config.errorRetryCount ?? 3)) return;
    setTimeout(() => revalidate({ retryCount }), Math.min(30_000, 1000 * 2 ** retryCount));
  },
};

export function SWRProvider({ children }: { children: ReactNode }) {
  return <SWRConfig value={swrConfig}>{children}</SWRConfig>;
}

export function useApi<T>(path: string | null, config?: SWRConfiguration<T, ApiError>): SWRResponse<T, ApiError> {
  return useSWR<T, ApiError>(path, config ?? {});
}
