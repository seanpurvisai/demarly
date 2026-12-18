import { isApiError } from "@/lib/api";

/** A calm, plain sentence for a failed knowledge request. Never throws, never leaks a stack. */
export function describeKbError(err: unknown): { title: string; detail: string } {
  if (isApiError(err)) {
    if (err.isNetwork) {
      return { title: "Knowledge is not reachable", detail: "The Demarly API did not answer. Check that it is running, then try again." };
    }
    if (err.status === 404 && err.code !== "not_found") {
      return {
        title: "Knowledge is not switched on",
        detail: "This API does not serve the knowledge routes yet. Start it with the knowledge feature enabled.",
      };
    }
    return { title: "Knowledge could not load", detail: err.message };
  }
  return { title: "Knowledge could not load", detail: err instanceof Error ? err.message : "Something went wrong. Try again." };
}

/** True when the failure means "this thing does not exist" rather than "the service is down". */
export function isMissing(err: unknown): boolean {
  return isApiError(err) && err.status === 404 && (err.code === "not_found" || err.code === "page_not_found" || err.code === "http_404");
}
