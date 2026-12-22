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
