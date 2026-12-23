import { useMutation, useQueryClient } from "@tanstack/react-query";
import { getRouteApi, useRouter } from "@tanstack/react-router";
import { type FormEvent, useRef } from "react";
import { sessionQuery, signIn } from "../api/session";
import { Button } from "../ui/Button";
import { CodeField, Field } from "../ui/Field";
import { Failure } from "../ui/Notice";

const route = getRouteApi("/sign-in");

export function SignInPage() {
  const { next } = route.useSearch();
  const router = useRouter();
  const queryClient = useQueryClient();
  const codeField = useRef<HTMLInputElement>(null);
  const attempt = useMutation({
    mutationFn: signIn,
    // The password does not stay in this page's memory after it was sent.
    gcTime: 0,
    onSuccess: (session) => {
      queryClient.setQueryData(sessionQuery.queryKey, session);
      router.history.replace(next ?? "/");
    },
    onError: () => {
      // The code will soon be too old, whichever part was wrong.
      if (!codeField.current) return;
      codeField.current.value = "";
      codeField.current.focus();
    },
  });

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    attempt.mutate({
      username: String(form.get("username")),
      password: String(form.get("password")),
      code: String(form.get("code")),
    });
  };

  return (
    <main className="grid min-h-dvh place-items-center bg-ground p-4">
      <form onSubmit={submit} className="grid w-full max-w-sm gap-4 bg-pane p-6 sm:p-8">
        <h1 className="text-title font-semibold">Sign in to Binance bot</h1>
        <Field label="Username" name="username" autoComplete="username" autoCapitalize="none" />
        <Field label="Password" name="password" type="password" autoComplete="current-password" />
        <CodeField ref={codeField} />
        <Failure error={attempt.error} />
        <Button type="submit" look="main" disabled={attempt.isPending} className="mt-2">
          {attempt.isPending ? "Signing in" : "Sign in"}
        </Button>
      </form>
    </main>
  );
}
