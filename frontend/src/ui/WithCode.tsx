import { type FormEvent, type ReactNode, useState } from "react";
import { useChange } from "../api/useChange";
import { Button } from "./Button";
import { CodeField } from "./Field";
import { Failure } from "./Notice";

/** A button for something that always asks for the code from your authenticator app. */
export function WithCode({
  name,
  change,
  isDisabled = false,
  children,
}: {
  name: string;
  change: (code: string) => Promise<void>;
  isDisabled?: boolean;
  /** What happens then. */
  children: ReactNode;
}) {
  const [isAsking, setIsAsking] = useState(false);
  const attempt = useChange(change, () => setIsAsking(false));
  if (!isAsking) {
    return (
      <Button look="main" disabled={isDisabled} onClick={() => setIsAsking(true)}>
        {name}
      </Button>
    );
  }
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    attempt.mutate(String(new FormData(event.currentTarget).get("code")));
  };
  return (
    <form onSubmit={submit} className="grid w-full max-w-sm gap-4">
      <p>{children}</p>
      <CodeField autoFocus />
      <Failure error={attempt.error} />
      <div className="flex gap-2">
        <Button type="submit" look="main" disabled={attempt.isPending}>
          {name}
        </Button>
        <Button onClick={() => setIsAsking(false)}>Cancel</Button>
      </div>
    </form>
  );
}
