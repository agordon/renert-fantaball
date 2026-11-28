// Thin fetch wrapper for the Flask API. The browser talks to Flask directly (CORS allow-list on the server).
// On another device (a classmate on the same Wi-Fi) the API is the same machine as the page, on port 5010.
export const API_URL = process.env.NEXT_PUBLIC_API_URL
  ?? (typeof window !== "undefined" ? `${window.location.protocol}//${window.location.hostname}:5010` : "http://127.0.0.1:5010");

const TOKEN_KEY = "fb.token";
export const getToken = () => (typeof window === "undefined" ? null : window.localStorage.getItem(TOKEN_KEY));
export const setToken = (t: string | null) => { if (t) window.localStorage.setItem(TOKEN_KEY, t); else window.localStorage.removeItem(TOKEN_KEY); };
export const SIGNED_OUT_EVENT = "fb:signed-out";

export class ApiError extends Error {
  constructor(message: string, public status: number) { super(message); }
}

export async function api<T = any>(path: string, opts: { method?: string; body?: unknown } = {}): Promise<T> {
  let res: Response;
  const headers: Record<string, string> = {};
  if (opts.body !== undefined) headers["Content-Type"] = "application/json";
  const token = getToken();
  if (token) headers["Authorization"] = `Bearer ${token}`;
  try {
    res = await fetch(API_URL + "/api" + path, {
      method: opts.method ?? "GET",
      credentials: "include",
      headers: Object.keys(headers).length ? headers : undefined,
      body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
    });
  } catch {
    throw new ApiError("Cannot reach the FantaBall server. Is the Flask backend running on " + API_URL + "?", 0);
  }
  const data = await res.json().catch(() => ({}));
  if (res.status === 401 && token && typeof window !== "undefined") window.dispatchEvent(new Event(SIGNED_OUT_EVENT));   // session expired
  if (!res.ok) throw new ApiError(data.error ?? `Request failed (${res.status})`, res.status);
  return data as T;
}
