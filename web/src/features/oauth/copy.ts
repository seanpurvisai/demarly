// Plain-language copy for the consent page. Pure functions, so they are unit tested.

export type ScopeExplanation = { scope: string; title: string; detail: string; writes: boolean };

const SCOPES: Record<string, Omit<ScopeExplanation, "scope">> = {
  "kb:read": {
    title: "Read your knowledge base",
    detail: "Search and read the pages and records in your shared knowledge base.",
    writes: false,
  },
  "kb:write": {
    title: "Suggest changes to your knowledge base",
    detail: "Propose edits and add log entries. Proposed edits wait for your review.",
    writes: true,
  },
  "connectors:read": {
    title: "Look up actions in your connected apps",
    detail: "Find which actions your connected apps offer and read the outcome of earlier calls.",
    writes: false,
  },
  "connectors:write": {
    title: "Run actions in your connected apps",
    detail: "Send, create or update things in the apps you connected. Actions that need your approval wait for it.",
    writes: true,
  },
  "handoffs:work": {
    title: "Work on handoffs",
    detail: "Pick up work sent to the agents behind this link, report progress, ask you questions and deliver results.",
    writes: true,
  },
  "handoffs:delegate": {
    title: "Hand work to your other agents",
    detail: "See your agents, send them handoffs, follow their progress and cancel them.",
    writes: true,
  },
};

/** Order the page lists scopes in: reading before writing, knowledge, connectors, handoffs. */
const ORDER = ["kb:read", "kb:write", "connectors:read", "connectors:write", "handoffs:work", "handoffs:delegate"];

export function explainScope(scope: string): ScopeExplanation {
  const known = SCOPES[scope];
  if (known) return { scope, ...known };
  return { scope, title: "An unrecognised permission", detail: `Demarly does not know “${scope}”. It grants nothing.`, writes: false };
}

/** Explanations for the requested scopes, without duplicates, in a stable order. */
export function explainScopes(scopes: readonly string[]): ScopeExplanation[] {
  const unique = Array.from(new Set(scopes));
  const rank = (s: string) => {
    const i = ORDER.indexOf(s);
    return i === -1 ? ORDER.length : i;
  };
  return unique.sort((a, b) => rank(a) - rank(b) || a.localeCompare(b)).map(explainScope);
}

const KINDS: Record<string, string> = {
  claude: "Claude account",
  chatgpt: "ChatGPT account",
  grok: "Grok account",
  muse: "Muse account",
  hermes: "Hermes gateway",
  openclaw: "OpenClaw gateway",
  bridge: "Bridge",
  custom: "Custom connection",
};

export function kindLabel(kind: string): string {
  return KINDS[kind] ?? "Connection";
}

/** Messages for `?error=` codes the authorization endpoint sends here instead of to the app. */
export function authorizeErrorMessage(code: string): { title: string; detail: string } {
  switch (code) {
    case "invalid_client":
      return {
        title: "This app is not registered with Demarly",
        detail: "Remove the connector in the app and add it again so it can register itself.",
      };
    case "invalid_redirect_uri":
      return {
        title: "The app asked to return to an address it did not register",
        detail: "Demarly did not follow it. Remove the connector in the app and add it again.",
      };
    case "rate_limited":
      return { title: "Too many sign-in attempts", detail: "Wait a few minutes, then start again from the app." };
    default:
      return {
        title: "The sign-in request was incomplete",
        detail: "Start the connection again from the app you are connecting.",
      };
  }
}

/** Messages for API errors when loading or answering a request. */
export function requestErrorMessage(status: number, code: string, fallback: string): { title: string; detail: string } {
  if (status === 404) {
    return {
      title: "This request does not exist",
      detail: "It may belong to another workspace, or the link was copied wrong. Start again from the app.",
    };
  }
  if (status === 410 && code === "link_inactive") {
    return { title: "This link is no longer active", detail: "Turn the link back on in Settings, then start again from the app." };
  }
  if (status === 410) {
    return {
      title: "This request has expired or was already answered",
      detail: "Requests last ten minutes and can be answered once. Start the connection again from the app.",
    };
  }
  if (status === 0) return { title: "Cannot reach Demarly", detail: "Check that the API is running, then reload this page." };
  return { title: "Something went wrong", detail: fallback };
}

const FORBIDDEN_SCHEMES = new Set(["javascript:", "data:", "vbscript:", "file:", "blob:", "about:"]);

/**
 * The redirect URL from the decision, if the browser may be sent there. The API builds it from a
 * redirect URI the client registered (https, loopback http or a native app scheme); this is a
 * second check so a bad value can never run script in this page.
 */
export function safeRedirect(url: unknown): string | null {
  if (typeof url !== "string" || !url) return null;
  try {
    const parsed = new URL(url);
    if (FORBIDDEN_SCHEMES.has(parsed.protocol)) return null;
    const loopback = ["localhost", "[::1]"].includes(parsed.hostname) || parsed.hostname.startsWith("127.");
    if (parsed.protocol === "http:" && !loopback) return null;
    return url;
  } catch {
    return null;
  }
}
