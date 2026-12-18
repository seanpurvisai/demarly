const DESK = "/desk";
const CHECK_ORIGIN = "https://demarly.invalid";
let navigatingToLogin = false;

export function loginDestination(value: string | undefined): string {
  if (!value?.startsWith("/") || value.startsWith("//")) return DESK;
  if (!URL.canParse(value, CHECK_ORIGIN)) return DESK;
  const url = new URL(value, CHECK_ORIGIN);
  if (url.origin !== CHECK_ORIGIN || url.pathname.startsWith("//") || /^\/login\/?$/.test(url.pathname)) {
    return DESK;
  }
  return url.pathname + url.search + url.hash;
}

export function goToLogin() {
  if (typeof window === "undefined" || navigatingToLogin || window.location.pathname === "/login") return;
  navigatingToLogin = true;
  const { pathname, search, hash } = window.location;
  const params = new URLSearchParams({ next: pathname + search + hash });
  window.location.replace(`/login?${params}`);
}
