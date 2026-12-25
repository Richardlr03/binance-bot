import { isAway } from "../lib/presence";

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
    /** What is wrong with single fields of a form, by their names. */
    readonly problems: Readonly<Record<string, string>> = {},
  ) {
    super(message);
    this.name = "ApiError";
  }
}

type Method = "GET" | "POST" | "PUT" | "DELETE";

export async function request<T>(method: Method, path: string, body?: unknown): Promise<T> {
  const headers = new Headers();
  if (body !== undefined) headers.set("Content-Type", "application/json");
  if (method !== "GET") headers.set("X-CSRF-Token", pageToken());
  if (isAway()) headers.set("X-Away", "1");

  let response: Response;
  try {
    response = await fetch(path, {
      method,
      headers,
      body: body === undefined ? null : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, UNREACHABLE);
  }
  if (!response.ok) throw await explain(response);
  return response.status === 204 ? (undefined as T) : ((await response.json()) as T);
}

/** Null when there is nothing to show yet, because Binance was never connected, for example. */
export async function requestIfThere<T>(path: string): Promise<T | null> {
  try {
    return await request<T>("GET", path);
  } catch (error) {
    if (error instanceof ApiError && error.status === 409) return null;
    throw error;
  }
}

/** Adds what is given to an address. Anything empty is left out. */
export function withParameters(
  path: string,
  parameters: Record<string, string | number | boolean | null | undefined>,
): string {
  const given = Object.entries(parameters).filter(([, value]) => value || value === 0);
  const text = new URLSearchParams(given.map(([name, value]) => [name, `${value}`])).toString();
  return text ? `${path}?${text}` : path;
}

const UNREACHABLE = "Cannot reach the app's server. Check that it is running, then try again.";

async function explain(response: Response): Promise<ApiError> {
  const { status } = response;
  const answer: unknown = await response.json().catch(() => null);
  if (hasDetail(answer)) return new ApiError(status, answer.detail, answer.problems);
  // Without an explanation it did not come from the app, but from whatever sits in front of it.
  return new ApiError(status, status >= 500 ? UNREACHABLE : `The server refused this (${status}).`);
}

function hasDetail(
  answer: unknown,
): answer is { detail: string; problems?: Record<string, string> } {
  return (
    typeof answer === "object" &&
    answer !== null &&
    "detail" in answer &&
    typeof answer.detail === "string"
  );
}

/** Sent back with every change, to prove that the request comes from this page. */
function pageToken(): string {
  const cookie = document.cookie.split("; ").find((entry) => entry.startsWith("__Host-csrf="));
  return cookie?.slice("__Host-csrf=".length) ?? "";
}
