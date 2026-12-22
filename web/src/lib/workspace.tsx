"use client";
// A preview uses the same views in its own navigation and data boundary. The context
// is absent in the signed-in app. No session flags, shared stores or network interception.
import NextLink from "next/link";
import { usePathname as useNextPathname, useRouter as useNextRouter } from "next/navigation";
import { createContext, useContext, useMemo, type ComponentProps } from "react";

import type { deskApi } from "@/features/desk/api";
import type { knowledgeApi } from "@/features/knowledge/api";

export { useSearchParams } from "next/navigation";

export interface SampleWorkspace {
  desk: typeof deskApi;
  knowledge: typeof knowledgeApi;
  exportUrl: () => string;
}

export const SampleContext = createContext<SampleWorkspace | null>(null);
export const useSample = () => useContext(SampleContext);

/** Keep in-app links in the preview, including new tabs, browser history and deep links. */
export function sampleHref(href: string): string {
  if (/^\/(desk|connectors|knowledge)(?:[/?#]|$)/.test(href)) return `/dev${href}`;
  if (href === "/agents" || href === "/agents/new") return "/dev/map";
  const profile = /^\/agents\/([\w-]+)$/.exec(href);
  return profile ? `/dev/map?agent=${profile[1]}` : href;
}

export default function WorkspaceLink({ href, ...props }: ComponentProps<typeof NextLink>) {
  const sample = useSample();
  return <NextLink {...props} href={sample && typeof href === "string" ? sampleHref(href) : href} />;
}

export function usePathname() {
  const path = useNextPathname();
  return useSample() && path?.startsWith("/dev/") ? path.slice(4) : path;
}

export function useRouter() {
  const router = useNextRouter();
  const sample = useSample();
  return useMemo<typeof router>(() => sample ? {
    ...router,
    push: (href, options) => router.push(sampleHref(href), options),
    replace: (href, options) => router.replace(sampleHref(href), options),
  } : router, [router, sample]);
}
