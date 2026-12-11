# Security

## The short version

The viewer runs inside the Hermes gateway, as the Hermes user. **A tricked
agent, or anyone who exploits a flaw in the viewer, has that user's account**:
the bot token, Hermes' other secrets, and every file that user can read. Every
device your tailnet policy admits, and every local process, can reach the
viewer. Its defences bound what a request can do. They do not separate the
viewer from the agent.

If Hermes runs as root, all of this applies to root. Run Hermes as an ordinary
user.

## What the viewer does protect

- Only a launch signed by Telegram, for your bot, for the one allowed user,
  with a button token made by the running process, opens a page.
- A token lasts 5 minutes and signs in once. A restart voids all of them.
- A page is shown in a sandboxed frame with a Content-Security-Policy. In
  tests on Chromium and WebKit it makes no network request, posts no form,
  opens no window or nested frame and cannot navigate away.
- The listener binds `127.0.0.1` only and checks the `Host` header.
- Request size, connection count, request time and sign-in rate are limited.
- The bot token is never read.

## What it does not protect

1. **Nothing is protected from the Hermes user or the agent.** Either can write
   pages, read the in-memory key with enough effort, or replace the plugin.
2. A sign-in proves that the allowed user opened this bot's Mini App recently,
   with a token this process made. It does not prove which button was tapped,
   or that the user consented to anything.
3. While the viewer is on, any admitted device can reach the health check.
   Without `ts_login` it can also reach the sign-in page and its script.
4. `ts_login` does not stop local processes: they reach the port directly and
   can send any header. Another operating-system user on the machine is such a
   process.
5. While the viewer is down, another local account could take the port. New
   buttons are not sent to it, but tapping an **old** button would send that
   token and your Telegram sign-in data there, and it could show its own page.
6. How the Telegram app enforces the sandbox and policy, including its own
   bridge inside the frame, is **not yet verified**. `postMessage` is not
   blocked; the surrounding page has no listener for it.
7. Nobody reviews page content. A page can look like a login form. Whether a
   page can leak data by DNS prefetch is not tested.
8. A button lost to a network error is not sent again.
9. On Windows the pages inherit the permissions of your Hermes home; their
   privacy there is not verified.
10. The viewer uses Python's `http.server`, which is not meant to face the
    internet. Keep it behind Tailscale Serve and never use Funnel.
11. Only one user and the gateway's main profile are served. Other profiles run
    as the same operating-system user, so this is not isolation.
12. The off switch is not protected from the agent. After
    `hermes plugins disable` without a restart, the port can keep answering old
    buttons until you send `/tapglass off` or restart the gateway.
13. Folders above `<Hermes home>/tapglass` are not checked: whoever can write
    them can swap the page store.

## Not tested live

No part of this release has been tested on a real phone, a real tailnet, macOS
or Windows.

## Privileges

Tapglass needs no root. The only privileged step is configuring Tailscale Serve
(`sudo` on Linux).

## Reporting a vulnerability

Please report it privately, not in a public issue: on the repository's
**Security** tab, choose **Report a vulnerability**.
