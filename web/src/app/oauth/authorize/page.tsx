import type { Metadata } from "next";

import { ConsentScreen } from "@/features/oauth/consent";

export const metadata: Metadata = {
  title: "Allow access",
  robots: { index: false, follow: false },
  referrer: "no-referrer",
};

type SearchParams = Promise<Record<string, string | string[] | undefined>>;

function first(value: string | string[] | undefined): string | null {
  const v = Array.isArray(value) ? value[0] : value;
  return v && v.length <= 200 ? v : null;
}

/**
 * Consent page for OAuth clients (claude.ai connectors, ChatGPT, the MCP Inspector). The API's
 * /oauth/authorize sends the browser here with `?request=oar_...` (or `?error=<code>`); every
 * parameter that matters stays on the server, keyed by that id.
 */
export default async function AuthorizePage({ searchParams }: { searchParams: SearchParams }) {
  const params = await searchParams;
  const requestId = first(params.request);
  return (
    <ConsentScreen
      requestId={requestId && requestId.startsWith("oar_") ? requestId : null}
      error={first(params.error)}
    />
  );
}
