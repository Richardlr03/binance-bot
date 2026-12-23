# Binance bot

Portfolio analytics and automated Spot trading for one Binance account.

On this computer the app works with [Binance Demo
Trading](https://www.binance.com/en/support/faq/detail/9be58f73e5e14338809e3b705b9687dd), Binance's
own practice environment with virtual money. Later it can read your real account too, with a key that
can do nothing else. It never places a real order from here.
[docs/proposal.md](docs/proposal.md) is the approved plan. [docs/decisions](docs/decisions) explains
the choices made along the way.

**Built so far (Phases 1 and 2):** the database, the paper/live stamp, sign-in, the connection to
Demo Trading or your real account, the sync of your history, and the Settings and Portfolio pages.
The Dashboard has its design, but its figures come in Phase 3. The other seven pages open but are
empty.

**Moved to Phase 5:** checking the history of your real account, and importing a statement file from
Binance. The layout of that file is not documented, so it needs one real file to work from.

## Start it

You need Docker Desktop, [uv](https://docs.astral.sh/uv/), Node 22.12 or newer, and pnpm 10.

The first time:

```powershell
uv run bot new-env          # makes the local passwords and keys, in deploy/local
pnpm install                # installs the dashboard's packages
pnpm db:up                  # starts the database
uv run bot init-db          # creates its tables
uv run bot create-account   # asks for a username and password, and connects your authenticator app
```

After that, `pnpm dev` starts everything. The app is at <http://localhost:5173>.

## Connect Demo Trading

You need a normal Binance account. Binance does not offer Demo Trading in every country.

1. Open Settings in the app and choose **Make a key pair**. It shows a public key.
2. Open [API Management in Demo Trading](https://demo.binance.com/en/my/settings/api-management). You
   are in the right place when the top of the page offers to go **Back to Live**.
3. Choose **Create API**, then **Self-generated**, and paste the public key. **Enable Reading** is the
   only permission that is needed for now.
4. Enter the API key that Binance shows in the app, with a code from your authenticator app.

If Binance does not offer **Self-generated** there, choose **System-generated**. In the app, use **I
already have a key with a secret key**.

Your history starts at that moment, with the virtual coins you have then. The app reads what is new
every hour, for as long as `pnpm dev` runs. The Portfolio page shows your coins, and whether your
history adds up to them.

**When you reset your virtual funds on Binance**, choose **Start again** on the Portfolio page too. A
reset leaves no record that the app can read, so it cannot see one by itself.

## Use your real account later

The plan does this in Phase 5. It is built, but so far it is only tested against a stand-in for
Binance.

1. Add the line `BOT_BINANCE_ACCOUNT=real` to `deploy/local/.env`, then start `pnpm dev` again.
2. Connect it in Settings. The key comes from API Management in your real account, with **Enable
   Reading** as the only permission that is on. The app deletes a key that can do more.

The first sync takes about half an hour. Demo Trading keeps its own key and history, and comes back
when you remove that line.

## Commands

| Command | What it does |
|---|---|
| `pnpm dev` | Starts the database, the API, the sync program and the dashboard. Ctrl+C stops the last three |
| `pnpm db:down` | Stops the database. Its data stays |
| `pnpm check` | Runs every check: style, types, tests, leaked secrets and the browser tests |
| `pnpm check --quick` | The same without the browser tests |
| `uv run bot reset-account` | Replaces your password and authenticator, and signs out everywhere |
| `uv run bot end-sessions` | Signs out every browser |
| `uv run bot rebuild-history` | Works out your history again from the records that were read |

The browser tests use the Chrome installed on this computer.

To look at the Dashboard with figures in it, open <http://localhost:5173/design-preview.html> while
`pnpm dev` is running. Those figures are made up, and the page is left out of the normal build.

## Good to know

- **Keep both files in `deploy/local`.** `.env` holds the database password and the key that
  encrypts your authenticator secret. `.env.worker` holds the key that opens your stored Binance
  key. Git ignores them, so they exist only on this computer.
- **One database, one purpose.** Each database is marked *paper* or *live* when it is created, and a
  program made for the other kind refuses to start.
- **Every page says which money it shows:** Demo Trading, or your real account. The two never mix.
- **The tests never contact Binance.** They use a stand-in that keeps its own books, in
  `tests/backend/stand_in.py`.
- **Commits are checked for secrets.** Git runs that check by itself after
  `git config core.hooksPath .githooks`, which is needed once in every new copy of this repository.
