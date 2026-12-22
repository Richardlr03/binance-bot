import { useMutation, useQueryClient } from "@tanstack/react-query";
import { getRouteApi, useRouter } from "@tanstack/react-router";
import { type ComponentProps, type FormEvent, useRef } from "react";
import { sessionQuery, signIn } from "../api/session";
import { Button } from "../ui/Button";

const route = getRouteApi("/sign-in");

export function SignInPage() {
  const { next } = route.useSearch();
  const router = useRouter();
  const queryClient = useQueryClient();
  const codeField = useRef<HTMLInputElement>(null);
  const attempt = useMutation({
    mutationFn: signIn,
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
        <Field
          label="Code from your authenticator app"
          name="code"
          ref={codeField}
          inputMode="numeric"
          autoComplete="one-time-code"
          minLength={6}
          maxLength={12}
        />
        {attempt.error ? (
          <p role="alert" className="text-loss">
            {attempt.error.message}
          </p>
        ) : null}
        <Button type="submit" look="main" disabled={attempt.isPending} className="mt-2">
          {attempt.isPending ? "Signing in" : "Sign in"}
        </Button>
      </form>
    </main>
  );
}

function Field({ label, ...input }: ComponentProps<"input"> & { label: string }) {
  return (
    <label className="grid gap-1.5">
      <span className="text-muted">{label}</span>
      <input
        required
        className="w-full rounded border border-rule bg-ground px-3 py-2 text-ink"
        {...input}
      />
    </label>
  );
}
