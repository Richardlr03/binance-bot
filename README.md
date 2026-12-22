# Binance bot

Portfolio analytics and automated Spot trading for one Binance account.

On this computer the bot only trades on paper: its orders are simulated and never sent to Binance.
[docs/proposal.md](docs/proposal.md) is the approved plan. [docs/decisions](docs/decisions) explains
the choices made along the way.

**Built so far (Phase 1, in progress):** the database, the paper/live stamp, sign-in, and the design
of the Dashboard. The other nine pages open but are empty. Nothing connects to Binance yet.

## Start it

You need Docker Desktop, [uv](https://docs.astral.sh/uv/), Node 22.12 or newer, and pnpm 10.

The first time:

```powershell
uv run bot new-env          # makes the local passwords and keys, in deploy/local/.env
pnpm install                # installs the dashboard's packages
pnpm db:up                  # starts the database
uv run bot init-db          # creates its tables
uv run bot create-account   # asks for a username and password, and connects your authenticator app
```

After that, `pnpm dev` starts everything. The app is at <http://localhost:5173>.

## Commands

| Command | What it does |
|---|---|
| `pnpm dev` | Starts the database, the API and the dashboard. Ctrl+C stops the last two |
| `pnpm db:down` | Stops the database. Its data stays |
| `pnpm check` | Runs every check: style, types, tests, leaked secrets and the browser tests |
| `pnpm check --quick` | The same without the browser tests |
| `uv run bot reset-account` | Replaces your password and authenticator, and signs out everywhere |
| `uv run bot end-sessions` | Signs out every browser |

The browser tests use the Chrome installed on this computer.

To look at the Dashboard with figures in it, open <http://localhost:5173/design-preview.html> while
`pnpm dev` is running. Those figures are made up, and the page is left out of the normal build.

## Good to know

- **Keep `deploy/local/.env`.** It holds the database password and the key that encrypts your
  authenticator secret. Git ignores it, so it exists only on this computer.
- **One database, one purpose.** Each database is marked *paper* or *live* when it is created, and a
  program made for the other kind refuses to start.
- **Commits are checked for secrets.** Git runs that check by itself after
  `git config core.hooksPath .githooks`, which is needed once in every new copy of this repository.
