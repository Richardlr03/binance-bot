import { Link, type LinkProps } from "@tanstack/react-router";
import { Menu, X } from "lucide-react";
import { createContext, type ReactNode, useContext, useRef } from "react";
import type { Environment } from "../api/status";
import { Button } from "../ui/Button";

interface Place {
  to: NonNullable<LinkProps["to"]>;
  name: string;
}

const PLACES: { group: string; places: Place[] }[] = [
  {
    group: "Your account",
    places: [
      { to: "/", name: "Dashboard" },
      { to: "/portfolio", name: "Portfolio" },
      { to: "/analytics", name: "Analytics" },
      { to: "/transactions", name: "Transaction history" },
    ],
  },
  {
    group: "The bot",
    places: [
      { to: "/bot", name: "Trading bot" },
      { to: "/strategies", name: "Strategies" },
      { to: "/positions", name: "Open positions" },
      { to: "/orders", name: "Order history" },
      { to: "/risk", name: "Risk management" },
    ],
  },
  { group: "The app", places: [{ to: "/settings", name: "Settings" }] },
];

const ENVIRONMENTS = {
  paper: { name: "Paper trading", meaning: "The bot's orders are simulated.", colour: "text-ink" },
  live: { name: "Live trading", meaning: "The bot's orders are real.", colour: "text-attention" },
};

interface FrameProps {
  username: string;
  environment: Environment;
  onSignOut: () => void;
  children: ReactNode;
}

const OpenMenu = createContext<() => void>(() => undefined);
const CurrentEnvironment = createContext<Environment>("paper");

/** The navigation around every page. On a phone it moves into a menu. */
export function Frame({ username, environment, onSignOut, children }: FrameProps) {
  const menu = useRef<HTMLDialogElement>(null);
  const close = () => menu.current?.close();
  const contents = (
    <Contents
      username={username}
      environment={environment}
      onSignOut={onSignOut}
      onNavigate={close}
    />
  );
  return (
    <OpenMenu value={() => menu.current?.showModal()}>
      <CurrentEnvironment value={environment}>
        <div className="grid min-h-dvh bg-rule lg:grid-cols-[13.5rem_minmax(0,1fr)] lg:gap-px">
          <div className="sticky top-0 hidden h-dvh overflow-y-auto bg-ground lg:block">
            {contents}
          </div>
          <main className="flex min-w-0 flex-col gap-px">{children}</main>
        </div>
        <dialog
          ref={menu}
          aria-label="Menu"
          closedby="any"
          className="m-0 h-dvh max-h-none w-72 max-w-[85vw] bg-ground text-ink backdrop:bg-ground/75"
        >
          <Button aria-label="Close menu" className="absolute top-3 right-3 p-2" onClick={close}>
            <X size={20} aria-hidden="true" />
          </Button>
          {contents}
        </dialog>
      </CurrentEnvironment>
    </OpenMenu>
  );
}

function Contents({
  username,
  environment,
  onSignOut,
  onNavigate,
}: Omit<FrameProps, "children"> & { onNavigate: () => void }) {
  const { name, meaning, colour } = ENVIRONMENTS[environment];
  return (
    <div className="flex min-h-full flex-col px-2.5 pt-4 pb-3">
      <p className="px-2.5 pb-4 font-semibold">Binance bot</p>
      <nav aria-label="Pages" className="flex flex-col gap-4">
        {PLACES.map(({ group, places }) => (
          <ul key={group} aria-label={group}>
            {places.map((place) => (
              <li key={place.to}>
                <Link
                  to={place.to}
                  onClick={onNavigate}
                  activeOptions={{ exact: true }}
                  className="block rounded px-2.5 py-1.5 pointer-coarse:py-2.5 text-muted hover:text-ink aria-[current]:bg-raised aria-[current]:text-ink"
                >
                  {place.name}
                </Link>
              </li>
            ))}
          </ul>
        ))}
      </nav>
      <div className="mt-auto px-2.5 pt-6 text-small text-muted">
        <p className={colour}>{name}</p>
        <p>{meaning}</p>
      </div>
      <div className="mt-3 flex items-center justify-between gap-2 border-t border-rule pt-2 pl-2.5 text-small">
        <span className="truncate">{username}</span>
        <Button onClick={onSignOut} className="shrink-0">
          Sign out
        </Button>
      </div>
    </div>
  );
}

/** One screen: its title in a bar at the top, then its panes. */
export function Page({
  title,
  note,
  children,
}: {
  title: string;
  note?: ReactNode;
  children: ReactNode;
}) {
  const openMenu = useContext(OpenMenu);
  const environment = useContext(CurrentEnvironment);
  return (
    <>
      <header className="flex min-h-13 items-center gap-3 bg-pane px-4 lg:px-6">
        <Button aria-label="Menu" onClick={openMenu} className="-ml-2 p-2 lg:hidden">
          <Menu size={20} aria-hidden="true" />
        </Button>
        <h1 className="text-title font-semibold">{title}</h1>
        <div className="ml-auto text-right text-small text-muted">
          {note}
          <span className={`block lg:hidden ${ENVIRONMENTS[environment].colour}`}>
            {ENVIRONMENTS[environment].name}
          </span>
        </div>
      </header>
      {children}
    </>
  );
}

/** Panes meet edge to edge, like the windows of a trading terminal. */
export function Pane({ className = "", ...rest }: React.ComponentProps<"section">) {
  return <section className={`min-w-0 bg-pane px-4 py-5 lg:px-6 ${className}`} {...rest} />;
}
