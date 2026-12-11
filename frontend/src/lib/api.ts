import { extension } from "./extension";

export interface User { id: number; username: string; role: "asha" | "supervisor"; full_name: string; profile: Record<string, string> }

const TOKEN_KEY = "JanVaani.token";
const USER_KEY = "JanVaani.user";

export const auth = {
  get token(): string | null { return localStorage.getItem(TOKEN_KEY); },
  get user(): User | null {
    try { return JSON.parse(localStorage.getItem(USER_KEY) || "null"); } catch { return null; }
  },
  save(token: string, user: User) { localStorage.setItem(TOKEN_KEY, token); localStorage.setItem(USER_KEY, JSON.stringify(user)); extension.signIn(token); },
  clear() { localStorage.removeItem(TOKEN_KEY); localStorage.removeItem(USER_KEY); extension.signOut(); },
};

export class ApiError extends Error {
  constructor(public status: number, public detail: any) {
    super(typeof detail === "string" ? detail : detail?.message || `HTTP ${status}`);
  }
}

export async function api<T = any>(path: string, opts: RequestInit & { json?: unknown } = {}): Promise<T> {
  const headers: Record<string, string> = { ...(opts.headers as Record<string, string>) };
  if (auth.token) headers.Authorization = `Bearer ${auth.token}`;
  let body = opts.body;
  if (opts.json !== undefined) { headers["Content-Type"] = "application/json"; body = JSON.stringify(opts.json); }
  const r = await fetch(path, { ...opts, headers, body });
  if (r.status === 204) return undefined as T; // no content (e.g. a successful delete)
  const data = r.headers.get("content-type")?.includes("json") ? await r.json() : await r.text();
  if (!r.ok) throw new ApiError(r.status, (data as any)?.detail ?? data);
  return data as T;
}

export function wsUrl(path: string): string {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  return `${proto}://${location.host}${path}`;
}

export const pdfUrl = (recordId: string, v: number, lang: string, download = false) =>
  `/api/records/${recordId}/pdf?token=${encodeURIComponent(auth.token || "")}&lang=${lang}&v=${v}${download ? "&dl=1" : ""}`;

/** Fetch an authenticated file (an export) and hand it to the browser as a download. */
export async function download(path: string): Promise<void> {
  const r = await fetch(path, { headers: auth.token ? { Authorization: `Bearer ${auth.token}` } : {} });
  if (!r.ok) {
    const data = r.headers.get("content-type")?.includes("json") ? await r.json() : await r.text();
    throw new ApiError(r.status, (data as any)?.detail ?? data);
  }
  const name = /filename="([^"]+)"/.exec(r.headers.get("content-disposition") ?? "")?.[1] ?? "export";
  const url = URL.createObjectURL(await r.blob());
  const a = Object.assign(document.createElement("a"), { href: url, download: name });
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** After "Continue with Google" the server sends the person back to /#google_code=... or /#google_error=...
 *  Reads that once and removes it from the address bar (the code is single use and expires in a minute). */
export function googleReturn(): { code?: string; error?: string } | null {
  const h = new URLSearchParams(location.hash.slice(1));
  const code = h.get("google_code") ?? undefined, error = h.get("google_error") ?? undefined;
  if (!code && !error) return null;
  history.replaceState(null, "", location.pathname + location.search);
  return { code, error };
}
