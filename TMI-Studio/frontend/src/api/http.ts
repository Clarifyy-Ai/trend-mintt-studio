/**
 * Low-level HTTP: same-origin, cookie auth (credentials: "include"). No token is ever stored or
 * hard-coded here; the backend sets an HttpOnly per-launch session cookie.
 */

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  constructor(status: number, message: string, code = "") {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
  /** Endpoint is missing in this backend build (shell screens show "Not available yet"). */
  get notAvailable(): boolean {
    return this.status === 404 || this.status === 405 || this.status === 501;
  }
}

export type Fetcher = (input: string, init?: RequestInit) => Promise<Response>;

let fetcher: Fetcher = (input, init) => fetch(input, init);
let baseUrl = "";

/** Tests inject a fake fetch; the packaged app keeps the global one. */
export function configureHttp(opts: { fetch?: Fetcher; baseUrl?: string }): void {
  if (opts.fetch) fetcher = opts.fetch;
  if (opts.baseUrl !== undefined) baseUrl = opts.baseUrl.replace(/\/$/, "");
}

export function apiUrl(path: string): string {
  return baseUrl + path;
}

export interface RequestOpts {
  method?: "GET" | "POST" | "PATCH" | "PUT" | "DELETE";
  body?: unknown;
  form?: FormData;
  signal?: AbortSignal;
}

function errorMessage(data: unknown, status: number): { message: string; code: string } {
  if (data && typeof data === "object") {
    const d = data as Record<string, unknown>;
    // /api/v1 error shape: {"error":{"code","message"}}; legacy FastAPI: {"detail": "..."}
    const err = d.error as Record<string, unknown> | undefined;
    if (err && typeof err.message === "string") return { message: err.message, code: String(err.code ?? "") };
    if (typeof d.detail === "string") return { message: d.detail, code: "" };
    if (Array.isArray(d.detail)) return { message: "Invalid request", code: "validation" };
  }
  return { message: `Request failed (${status})`, code: "" };
}

export async function request<T>(path: string, opts: RequestOpts = {}): Promise<T> {
  const init: RequestInit = { method: opts.method ?? "GET", credentials: "include", headers: {}, signal: opts.signal };
  if (opts.form) init.body = opts.form;
  else if (opts.body !== undefined) {
    init.body = JSON.stringify(opts.body);
    (init.headers as Record<string, string>)["Content-Type"] = "application/json";
  }
  const res = await fetcher(apiUrl(path), init);
  const text = await res.text();
  let data: unknown = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = text;
    }
  }
  if (!res.ok) {
    const { message, code } = errorMessage(data, res.status);
    throw new ApiError(res.status, message, code);
  }
  return data as T;
}
