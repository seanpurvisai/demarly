export const NEW_THREAD_HREF = "/desk?new=1";
export const NEEDS_YOU_HREF = "/desk?needs=1";
export const threadHref = (id: string) => "/desk?thread=" + encodeURIComponent(id);

/** Keep the current composer mounted while its approval sheet is open. */
export function needsYouHref(thread: string | null, newThread = false) {
  if (thread) return threadHref(thread) + "&needs=1";
  return newThread ? NEW_THREAD_HREF + "&needs=1" : NEEDS_YOU_HREF;
}
