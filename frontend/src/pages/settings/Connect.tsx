import { useMutation, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, type ReactNode, useRef, useState } from "react";
import { type Connection, connect, makeKeyPair } from "../../api/binance";
import { useIsDemo } from "../../api/status";
import { Button } from "../../ui/Button";
import { CodeField, Field } from "../../ui/Field";
import { Attention, Failure } from "../../ui/Notice";

// Two pages that look the same. A key from one of them does not work for the other.
const REAL_KEYS = "https://www.binance.com/en/my/settings/api-management";
const DEMO_KEYS = "https://demo.binance.com/en/my/settings/api-management";

export function Connect({ connection }: { connection: Connection }) {
  const [usesSecret, setUsesSecret] = useState(false);
  const { status, reason, public_key: publicKey } = connection;
  return (
    <div className="grid gap-5">
      {status === "refused" && reason ? <Attention>The key was deleted. {reason}</Attention> : null}
      {status === "preparing" && reason ? <Attention>{reason}</Attention> : null}
      {usesSecret ? (
        <WithSecret onBack={() => setUsesSecret(false)} />
      ) : publicKey ? (
        <WithKeyPair publicKey={publicKey} onUseSecret={() => setUsesSecret(true)} />
      ) : (
        <Start onUseSecret={() => setUsesSecret(true)} />
      )}
    </div>
  );
}

function useKeyPair() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: makeKeyPair,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["binance"] }),
  });
}

function Start({ onUseSecret }: { onUseSecret: () => void }) {
  const attempt = useKeyPair();
  const isDemo = useIsDemo();
  return (
    <div className="grid max-w-prose gap-4">
      {isDemo ? (
        <p className="text-muted">
          This app uses Demo Trading: Binance's own practice environment, with virtual money. You
          reach it with your normal Binance account, but it has API keys of its own. A key from
          there cannot do anything in your real account, so here it may trade: the bot places its
          orders with it.
        </p>
      ) : (
        <p className="text-muted">
          This app only reads your account. It needs an API key that can do nothing else: a key that
          can trade or withdraw is refused and deleted.
        </p>
      )}
      <p className="text-muted">
        First the app makes a key pair. Binance gets the public half. The private half is locked
        away on this computer, so there is no secret to copy.
      </p>
      <Failure error={attempt.error} />
      <div className="flex flex-wrap gap-2">
        <Button look="main" disabled={attempt.isPending} onClick={() => attempt.mutate()}>
          Make a key pair
        </Button>
        <Button onClick={onUseSecret}>I already have a key with a secret key</Button>
      </div>
    </div>
  );
}

/** Three steps that have to happen in this order, partly on Binance's site. */
function WithKeyPair({ publicKey, onUseSecret }: { publicKey: string; onUseSecret: () => void }) {
  const again = useKeyPair();
  const isDemo = useIsDemo();
  return (
    <div className="grid max-w-prose gap-6">
      <Step number={1} title="Copy the public key">
        <PublicKey text={publicKey} />
      </Step>
      <Step number={2} title="Create the API key on Binance">
        {isDemo ? <DemoKey /> : <RealKey />}
      </Step>
      <Step number={3} title="Enter the API key that Binance shows">
        <KeyForm />
      </Step>
      <div className="flex flex-wrap gap-2 border-t border-rule pt-4">
        <Button onClick={() => again.mutate()} disabled={again.isPending} className="-ml-2.5">
          Make a new key pair
        </Button>
        <Button onClick={onUseSecret}>Use a key with a secret key</Button>
      </div>
    </div>
  );
}

function RealKey() {
  return (
    <p className="text-muted">
      Open <ApiManagement at={REAL_KEYS} /> on Binance, press Create API and choose Self-generated.
      Paste the public key and give it a name. Leave Enable Reading as the only permission that is
      on.
    </p>
  );
}

function DemoKey() {
  return (
    <div className="grid gap-2 text-muted">
      <p>
        Open <ApiManagement at={DEMO_KEYS} /> in Demo Trading. You are in the right place when the
        top of the page offers to go “Back to Live”.
      </p>
      <p>
        Press Create API and choose Self-generated. Paste the public key and give it a name.{" "}
        <DemoPermissions />
      </p>
      <p>
        If Self-generated is not offered there, choose System-generated and use a key with a secret
        key below.
      </p>
    </div>
  );
}

function DemoPermissions() {
  return "Leave Enable Reading on, and also allow Spot trading, because the bot needs it for its orders. It uses no other permission.";
}

function ApiManagement({ at }: { at: string }) {
  return (
    <a href={at} target="_blank" rel="noreferrer" className="text-ink underline underline-offset-4">
      API Management
    </a>
  );
}

function Step({ number, title, children }: { number: number; title: string; children: ReactNode }) {
  return (
    <section className="grid grid-cols-[1.25rem_minmax(0,1fr)] gap-x-2">
      <span aria-hidden="true" className="text-muted">
        {number}.
      </span>
      <h3 className="font-medium">{title}</h3>
      <div className="col-start-2 pt-2">{children}</div>
    </section>
  );
}

function PublicKey({ text }: { text: string }) {
  const [isCopied, setIsCopied] = useState(false);
  const box = useRef<HTMLTextAreaElement>(null);
  const copy = async () => {
    // Selected as well, for a browser that does not allow copying from here.
    box.current?.select();
    await navigator.clipboard.writeText(text);
    setIsCopied(true);
  };
  return (
    <div className="grid justify-items-start gap-2">
      <textarea
        ref={box}
        readOnly
        rows={4}
        value={text}
        aria-label="Public key"
        className="w-full resize-none rounded border border-rule bg-ground px-3 py-2 break-all"
      />
      <Button look="plain" onClick={copy}>
        {isCopied ? "Copied" : "Copy"}
      </Button>
    </div>
  );
}

function WithSecret({ onBack }: { onBack: () => void }) {
  const isDemo = useIsDemo();
  return (
    <div className="grid max-w-prose gap-4">
      {isDemo ? (
        <p className="text-muted">
          In Demo Trading, open <ApiManagement at={DEMO_KEYS} />, press Create API and choose
          System-generated. <DemoPermissions />
        </p>
      ) : (
        <p className="text-muted">
          On Binance this kind is called System-generated. Its only permission should be Enable
          Reading.
        </p>
      )}
      <KeyForm hasSecret onRefused={onBack} />
      <div>
        <Button onClick={onBack} className="-ml-2.5">
          Use a key pair instead
        </Button>
      </div>
    </div>
  );
}

function KeyForm({
  hasSecret = false,
  onRefused,
}: {
  hasSecret?: boolean;
  onRefused?: () => void;
}) {
  const queryClient = useQueryClient();
  const form = useRef<HTMLFormElement>(null);
  const attempt = useMutation({
    mutationFn: connect,
    // The key does not stay in this page's memory after it was sent.
    gcTime: 0,
    onSuccess: () => {
      // Normally this form is gone in a moment, because the key is being checked. It only stays
      // when the key was refused at once, and then it must not keep that key. It is emptied before
      // the page says so, because by then you may be typing the next one.
      form.current?.reset();
      return queryClient.invalidateQueries();
    },
  });
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const typed = new FormData(event.currentTarget);
    const keys = {
      api_key: String(typed.get("api_key")),
      ...(hasSecret ? { secret: String(typed.get("secret")) } : {}),
      code: String(typed.get("code")),
    };
    attempt.mutate(keys, { onSuccess: () => onRefused?.() });
  };
  return (
    <form ref={form} onSubmit={submit} className="grid max-w-sm gap-4">
      <Field label="API key" name="api_key" autoComplete="off" spellCheck={false} />
      {hasSecret ? (
        <Field label="Secret key" name="secret" type="password" autoComplete="off" />
      ) : null}
      <CodeField />
      <Failure error={attempt.error} />
      <div>
        <Button type="submit" look="main" disabled={attempt.isPending}>
          Connect
        </Button>
      </div>
    </form>
  );
}
