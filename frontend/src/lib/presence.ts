// Pages ask the server for news by themselves. That must not count as using the app, or a page that
// is left open would keep you signed in without end.
const AWAY_AFTER = 5 * 60_000;
const SIGNS_OF_USE = ["pointermove", "pointerdown", "keydown", "wheel"];

let lastUsed = Date.now();

export function watchForUse(page: EventTarget): void {
  for (const sign of SIGNS_OF_USE) {
    page.addEventListener(sign, () => {
      lastUsed = Date.now();
    });
  }
}

/** Nobody has touched this page for a while. */
export function isAway(): boolean {
  return Date.now() - lastUsed > AWAY_AFTER;
}
