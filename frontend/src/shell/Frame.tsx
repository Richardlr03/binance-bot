import { Link, type LinkProps } from "@tanstack/react-router";
import { Menu, X } from "lucide-react";
import { createContext, type ReactNode, useContext, useRef } from "react";
import { Button } from "../ui/Button";
import { MODES, type Mode } from "./mode";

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

interface FrameProps {
  username: string;
  mode: Mode;
  onSignOut: () => void;
  children: ReactNode;
}

const OpenMenu = createContext<() => void>(() => undefined);
const CurrentMode = createContext<Mode>("demo");

/** The navigation around every page. On a phone it moves into a menu. */
export function Frame({ username, mode, onSignOut, children }: FrameProps) {
  const menu = useRef<HTMLDialogElement>(null);
  const close = () => menu.current?.close();
  const contents = (
    <Contents username={username} mode={mode} onSignOut={onSignOut} onNavigate={close} />
  );
  return (
    <OpenMenu value={() => menu.current?.showModal()}>
      <CurrentMode value={mode}>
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
      </CurrentMode>
    </OpenMenu>
  );
}

function Contents({
  username,
  mode,
  onSignOut,
  onNavigate,
}: Omit<FrameProps, "children"> & { onNavigate: () => void }) {
  const { name, meaning, colour } = MODES[mode];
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
                  activeOptions={{ exact: place.to === "/" }}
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
  const mode = useContext(CurrentMode);
  return (
    <>
      <header className="flex min-h-13 items-center gap-3 bg-pane px-4 lg:px-6">
        <Button aria-label="Menu" onClick={openMenu} className="-ml-2 p-2 lg:hidden">
          <Menu size={20} aria-hidden="true" />
        </Button>
        <h1 className="text-title font-semibold">{title}</h1>
        <div className="ml-auto text-right text-small text-muted">
          {note}
          <span className={`block ${MODES[mode].colour}`}>{MODES[mode].name}</span>
        </div>
      </header>
      {children}
    </>
  );
}

/** Most answers come at once, so it only dims after a moment. */
const DIM = "in-aria-busy:*:opacity-50 in-aria-busy:*:transition-opacity in-aria-busy:*:delay-200";

/**
 * Panes meet edge to edge, like the windows of a trading terminal. What is in them is dimmed inside
 * something with `aria-busy`, which still shows the last answer while a new one is on its way.
 */
export function Pane({ className = "", ...rest }: React.ComponentProps<"section">) {
  return <section className={`min-w-0 bg-pane px-4 py-5 lg:px-6 ${DIM} ${className}`} {...rest} />;
}
