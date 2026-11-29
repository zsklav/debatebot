// One fetch helper. Writes send JSON, because the server rejects other write types
// (a guard against cross-site form posts). DELETE sends no body.

export class ApiError extends Error {
  constructor(message: string, public status: number) { super(message); }
}

type Method = "GET" | "POST" | "PATCH" | "DELETE";

export async function api<T>(path: string, method: Method = "GET", body?: unknown): Promise<T> {
  const init: RequestInit = method === "GET" ? { cache: "no-store" }
    : method === "DELETE" ? { method }
    : { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body ?? {}) };
  let response: Response;
  try {
    response = await fetch(path, init);
  } catch {
    throw new ApiError("Could not reach the server. Your input is kept.", 0);
  }
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    throw new ApiError(message(data.detail, response.status), response.status);
  }
  return response.json() as Promise<T>;
}

function message(detail: unknown, status: number): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail) && detail[0]?.loc) {
    const field = (detail[0].loc as string[]).filter(part => part !== "body").join(" > ");
    return `Check "${field}": ${detail[0].msg}`;
  }
  if (status === 401) return "Sign in to continue.";
  return "Request failed. Check the input limits and server setup.";
}

/** POST, then read newline-delimited JSON events as the server sends them. */
export async function stream<T>(path: string, body: unknown, onEvent: (event: T) => void): Promise<void> {
  let response: Response;
  try {
    response = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body ?? {}) });
  } catch {
    throw new ApiError("Could not reach the server.", 0);
  }
  if (!response.ok || !response.body) {
    const data = await response.json().catch(() => ({}));
    throw new ApiError(message(data.detail, response.status), response.status);
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    buffer += decoder.decode(value, { stream: !done });
    let newline: number;
    while ((newline = buffer.indexOf("\n")) >= 0) {
      const line = buffer.slice(0, newline).trim();
      buffer = buffer.slice(newline + 1);
      if (line) onEvent(JSON.parse(line) as T);
    }
    if (done) break;
  }
}
