# 1. Sign-in

**Decided:** December 2026, Phase 1

One person uses this app, and it will control real money. These are the choices behind its sign-in.

- **Sessions live in the database, not in a signed token.** Any browser can then be signed out at
  once. The database holds only hashes, so a stolen copy cannot be used to sign in.
- **Changes need a second token.** The browser sends the session cookie by itself, even when another
  site triggers the request. So every change must also carry a token that only this app's own pages
  can read, and must come from this app's address.
- **An authenticator code works once.** The database remembers the last one used. A code seen over
  your shoulder is worthless.
- **Wrong attempts lock sign-in.** After five in a row it locks for one minute, then two, four and so
  on, up to an hour. Browsers that are already signed in are not affected.
- **Failed attempts do not say which part was wrong.** The audit log does.
- **Sessions end** after 12 hours without use, and after 7 days in any case. Pages refresh by
  themselves, which does not count as use when nobody has touched them for five minutes.
- **There is no "forgot password" page.** `uv run bot reset-account` replaces both the password and
  the authenticator. It needs access to the computer that runs the app.

**Known limit:** someone who knows the username can keep sign-in locked by guessing on purpose. On
this computer nobody else can reach the page. For the live server, the plan is a private network.
