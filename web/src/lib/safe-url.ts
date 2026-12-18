// From the Demarly v1 frontend (same owners). Extended with an http(s) variant for local links.

/**
 * The URL, only when it is an absolute https URL; otherwise null.
 *
 * Use before navigating to (or linking) a backend-returned URL such as an OAuth sign-in
 * link: `location.assign`, `location.href =` and `window.open` would run a `javascript:` URL.
 */
export function httpsUrlOrNull(url: unknown): string | null {
  if (typeof url !== "string" || !url) return null;
  try {
    return new URL(url).protocol === "https:" ? url : null;
  } catch {
    return null;
  }
}

/**
 * Like httpsUrlOrNull but also allows plain http (local agents and the local API run on
 * http://localhost). Never allows javascript:, data:, file: or relative URLs.
 */
export function httpUrlOrNull(url: unknown): string | null {
  if (typeof url !== "string" || !url) return null;
  try {
    const p = new URL(url).protocol;
    return p === "https:" || p === "http:" ? url : null;
  } catch {
    return null;
  }
}
