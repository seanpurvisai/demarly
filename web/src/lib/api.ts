// The one HTTP client for the Demarly API (SPEC §3 "Web data").
//
//   const agents = await api.get<Agent[]>("/agents");
//   await api.post<Handoff>("/handoffs", { agent_id, title });
//   await upload<Source>("/knowledge/sources", file, { onProgress: (p) => setPct(p.percent) });
//
// Paths are relative to the API base and start with "/". Errors are always `ApiError`.

import { goToLogin } from "@/features/auth/redirect";

export const API_BASE_URL: string = (process.env.NEXT_PUBLIC_API_URL || "http://localhost:8100/api").replace(
  /\/+$/,
  "",
);

export type QueryValue = string | number | boolean | null | undefined;
export type Query = Record<string, QueryValue | QueryValue[]>;

/** URL for an API path, with optional query string (null/undefined values dropped). */
export function apiUrl(path: string, query?: Query): string {
  if (/^https?:\/\//i.test(path)) throw new Error(`apiUrl expects a path, got a full URL: ${path}`);
  const p = path.startsWith("/") ? path : `/${path}`;
  const url = `${API_BASE_URL}${p}`;
  if (!query) return url;
  const params = new URLSearchParams();
  for (const [key, raw] of Object.entries(query)) {
    const values = Array.isArray(raw) ? raw : [raw];
    for (const v of values) {
      if (v === null || v === undefined) continue;
      params.append(key, String(v));
    }
  }
  const qs = params.toString();
  if (!qs) return url;
  return url + (url.includes("?") ? "&" : "?") + qs;
}

/**
 * Error from the API or the network.
 * - `status` is the HTTP status, or 0 when the request never got a response.
 * - `code` is the API's machine code (`{"error": {"code"}}`), or a client code:
 *   `network_error`, `http_<status>`, `aborted`.
 */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: unknown;

  constructor(status: number, code: string, message: string, details?: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.details = details;
  }

  /** True when the API could not be reached at all (server down, CORS, offline). */
  get isNetwork(): boolean {
    return this.status === 0 && this.code === "network_error";
  }

  get isNotFound(): boolean {
    return this.status === 404;
  }
}

export function isApiError(err: unknown, code?: string): err is ApiError {
  return err instanceof ApiError && (code === undefined || err.code === code);
}

const STATUS_MESSAGES: Record<number, string> = {
  400: "The request was not accepted.",
  401: "You are signed out.",
  403: "You do not have access to this.",
  404: "Not found.",
  409: "This changed while you were working. Reload and try again.",
  413: "That file is too large.",
  422: "Some fields need attention.",
  429: "Too many requests. Wait a moment and try again.",
  500: "The API hit an error.",
  502: "The API is not responding.",
  503: "The API is not available right now.",
};

function fallbackMessage(status: number): string {
  return STATUS_MESSAGES[status] ?? (status >= 500 ? "The API hit an error." : `Request failed (${status}).`);
}

/**
 * Build an ApiError from a status and a parsed (or unparsed) body. Understands the API's
 * `{"error": {"code", "message", "details"}}` shape, FastAPI's `{"detail": ...}` and plain text.
 */
export function apiErrorFromBody(status: number, body: unknown): ApiError {
  if (body && typeof body === "object") {
    const b = body as Record<string, unknown>;
    const e = b.error;
    if (e && typeof e === "object") {
      const err = e as Record<string, unknown>;
      const code = typeof err.code === "string" && err.code ? err.code : `http_${status}`;
      const message = typeof err.message === "string" && err.message ? err.message : fallbackMessage(status);
      return new ApiError(status, code, message, err.details);
    }
    if (typeof e === "string" && e) {
      return new ApiError(status, `http_${status}`, e, undefined);
    }
    if ("detail" in b) {
      const d = b.detail;
      const message = typeof d === "string" && d ? d : fallbackMessage(status);
      return new ApiError(status, status === 422 ? "validation_error" : `http_${status}`, message, d);
    }
  }
  if (typeof body === "string" && body.trim() && body.length < 300 && !body.trimStart().startsWith("<")) {
    return new ApiError(status, `http_${status}`, body.trim(), undefined);
  }
  return new ApiError(status, `http_${status}`, fallbackMessage(status), undefined);
}

/** Read a failed Response into an ApiError. Never throws. */
export async function parseApiError(res: Response): Promise<ApiError> {
  let text = "";
  try {
    text = await res.text();
  } catch {
    // body unreadable; fall through to the status message
  }
  let body: unknown = text;
  if (text) {
    try {
      body = JSON.parse(text);
    } catch {
      body = text;
    }
  }
  return apiErrorFromBody(res.status, body);
}

export const NETWORK_ERROR_MESSAGE = "Cannot reach the Demarly API.";

function handleAuthError(error: ApiError) {
  if (error.status === 401 && error.code === "owner_sign_in_required") goToLogin();
  return error;
}

function networkError(cause: unknown): ApiError {
  if (cause instanceof DOMException && cause.name === "AbortError") {
    return new ApiError(0, "aborted", "The request was cancelled.", undefined);
  }
  return new ApiError(0, "network_error", NETWORK_ERROR_MESSAGE, cause instanceof Error ? cause.message : undefined);
}

export type RequestOptions = Omit<RequestInit, "method" | "body"> & { query?: Query };

async function request<T>(method: string, path: string, body?: unknown, opts: RequestOptions = {}): Promise<T> {
  const { query, headers, ...init } = opts;
  const h = new Headers(headers);
  h.set("Accept", "application/json");
  let payload: BodyInit | undefined;
  if (body instanceof FormData || body instanceof Blob || typeof body === "string") {
    payload = body;
  } else if (body !== undefined) {
    h.set("Content-Type", "application/json");
    payload = JSON.stringify(body);
  }

  let res: Response;
  try {
    res = await fetch(apiUrl(path, query), {
      credentials: "include",
      cache: "no-store",
      ...init,
      method,
      headers: h,
      body: payload,
    });
  } catch (err) {
    throw networkError(err);
  }

  if (!res.ok) throw handleAuthError(await parseApiError(res));
  if (res.status === 204 || res.status === 205) return undefined as T;

  const text = await res.text();
  if (!text) return undefined as T;
  const type = res.headers.get("content-type") || "";
  if (type.includes("json")) return JSON.parse(text) as T;
  return text as T;
}

export const api = {
  get: <T>(path: string, opts?: RequestOptions) => request<T>("GET", path, undefined, opts),
  post: <T>(path: string, body?: unknown, opts?: RequestOptions) => request<T>("POST", path, body, opts),
  put: <T>(path: string, body?: unknown, opts?: RequestOptions) => request<T>("PUT", path, body, opts),
  patch: <T>(path: string, body?: unknown, opts?: RequestOptions) => request<T>("PATCH", path, body, opts),
  del: <T = void>(path: string, opts?: RequestOptions) => request<T>("DELETE", path, undefined, opts),
};

export type UploadProgress = { loaded: number; total: number; percent: number };

export type UploadOptions = {
  /** Form field name used when a single File/Blob is passed. Default "file". */
  field?: string;
  /** Extra form fields appended alongside the file(s). */
  fields?: Record<string, string>;
  method?: "POST" | "PUT";
  onProgress?: (p: UploadProgress) => void;
  signal?: AbortSignal;
  query?: Query;
};

/**
 * Multipart upload with progress (fetch has no upload progress, so this uses XHR).
 * Pass a FormData you built, a single File/Blob, or an array of Files (each appended under `field`).
 */
export function upload<T>(path: string, data: FormData | Blob | Blob[], opts: UploadOptions = {}): Promise<T> {
  const { field = "file", fields, method = "POST", onProgress, signal, query } = opts;
  let form: FormData;
  if (data instanceof FormData) {
    form = data;
  } else {
    form = new FormData();
    for (const blob of Array.isArray(data) ? data : [data]) {
      if (blob instanceof File) form.append(field, blob, blob.name);
      else form.append(field, blob);
    }
  }
  if (fields) for (const [k, v] of Object.entries(fields)) form.append(k, v);

  return new Promise<T>((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open(method, apiUrl(path, query));
    xhr.withCredentials = true;
    xhr.setRequestHeader("Accept", "application/json");
    xhr.responseType = "text";

    if (onProgress) {
      xhr.upload.onprogress = (e) => {
        const total = e.lengthComputable ? e.total : 0;
        onProgress({ loaded: e.loaded, total, percent: total ? Math.round((e.loaded / total) * 100) : 0 });
      };
    }

    const onAbort = () => xhr.abort();
    signal?.addEventListener("abort", onAbort, { once: true });
    const cleanup = () => signal?.removeEventListener("abort", onAbort);

    xhr.onload = () => {
      cleanup();
      const text = xhr.responseText;
      let body: unknown = text;
      try {
        body = text ? JSON.parse(text) : undefined;
      } catch {
        body = text;
      }
      if (xhr.status >= 200 && xhr.status < 300) resolve(body as T);
      else reject(handleAuthError(apiErrorFromBody(xhr.status, body)));
    };
    xhr.onerror = () => {
      cleanup();
      reject(new ApiError(0, "network_error", NETWORK_ERROR_MESSAGE, undefined));
    };
    xhr.onabort = () => {
      cleanup();
      reject(new ApiError(0, "aborted", "The upload was cancelled.", undefined));
    };

    if (signal?.aborted) {
      cleanup();
      reject(new ApiError(0, "aborted", "The upload was cancelled.", undefined));
      return;
    }
    xhr.send(form);
  });
}
