import { queryOptions } from "@tanstack/react-query";
import { ApiError, request } from "./client";

export interface Session {
  username: string;
  expires_at: string;
}

export interface SignInForm {
  username: string;
  password: string;
  code: string;
}

/** Null means nobody is signed in. */
export const sessionQuery = queryOptions({
  queryKey: ["session"],
  staleTime: Number.POSITIVE_INFINITY,
  queryFn: async (): Promise<Session | null> => {
    try {
      return await request<Session>("GET", "/api/session");
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) return null;
      throw error;
    }
  },
});

export function signIn(form: SignInForm): Promise<Session> {
  return request("POST", "/api/session", form);
}

export function signOut(): Promise<void> {
  return request("DELETE", "/api/session");
}

/** A browser that is signed in. */
export interface SignedInBrowser {
  id: number;
  current: boolean;
  created_at: string;
  last_seen_at: string;
  ip_address: string | null;
  user_agent: string | null;
}

export const browsersQuery = queryOptions({
  queryKey: ["browsers"],
  queryFn: () => request<SignedInBrowser[]>("GET", "/api/sessions"),
});

export function signOutEverywhere(): Promise<void> {
  return request("DELETE", "/api/sessions");
}
