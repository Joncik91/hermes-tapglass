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
  with a valid page link, opens a page.
- A button link never expires and can be tapped again and again; but every
  tap needs a Telegram sign-in of the allowed user that is at most 300
  seconds old, and the Tailscale login when it is set. A gateway restart does
  not void buttons.
- A page is shown in a sandboxed frame with a Content-Security-Policy. In
  tests on Chromium and WebKit it makes no network request, posts no form,
  opens no window or nested frame and cannot navigate away.
- The listener binds `127.0.0.1` only and checks the `Host` header.
- Request size, connection count, request time and sign-in rate are limited.
- The bot token is never read.

## What it does not protect

1. **Nothing is protected from the Hermes user or the agent.** Either can write
   pages, read the in-memory key with enough effort, or replace the plugin.
2. A sign-in proves that the allowed user opened this bot's Mini App recently.
   It does not prove which button was tapped, or that the user consented to
   anything.
3. While the viewer is on, any admitted device can reach the health check.
   When there is no login check — `ts_login` is `none`, or it is unset and
   Tailscale reports no login (for example a tagged machine) — it can also
   reach the sign-in page and its script.
4. `ts_login` does not stop local processes: they reach the port directly and
   can send any header. Another operating-system user on the machine is such a
   process.
5. **The link has no expiry.** Whoever holds it and can also produce a fresh
   sign-in of the owner for this bot can open the page, at any time. Taking a
   link back means to delete the page (`/tapglass delete NAME`), or
   `/tapglass off` for all of them.
6. **A sign-in can be replayed.** An intercepted sign-in, together with its
   link, can be replayed for up to 300 seconds. Up to 0.3.0, a one-use token
   on the sign-in stopped that; this version has none. Interception needs a
   broken phone, a broken machine, or the next item.
7. **While the viewer is down, another local account could take its port.**
   A tap then hands it the link and a sign-in. This applies to every button
   still in the chat, not only to a short-lived one.
8. **The key in the link is no secret from the agent or the Hermes user:** it
   is stored in the page's `artifact.json`. Nothing here protects against
   them; see item 1.
9. Inside Telegram, a page can see the app's bridge
   (`window.TelegramWebviewProxy`). On one Android phone (12 December 2026)
   the sandbox checks passed and the page's requests to open a website and to
   close the screen did nothing. In Telegram's published code, Android ignores
   bridge messages from another origin only when Telegram's server marks the
   launch as same-origin, and when it does so is not documented; iPhone
   accepts them only from the main frame and has **not been tested** here.
   This protection belongs to Telegram, not Tapglass: keep the app updated.
   `postMessage` is not blocked; the surrounding page has no listener for it.
10. Nobody reviews page content. A page can look like a login form. Whether a
    page can leak data by DNS prefetch is not tested.
11. A button lost to a network error is not sent again.
12. On Windows the pages inherit the permissions of your Hermes home; their
    privacy there is not verified.
13. The viewer uses Python's `http.server`, which is not meant to face the
    internet. Keep it behind Tailscale Serve and never use Funnel.
14. Only one user and the gateway's main profile are served. Other profiles run
    as the same operating-system user, so this is not isolation.
15. The off switch is not protected from the agent. After
    `hermes plugins disable` without a restart, the port can keep answering old
    buttons until you send `/tapglass off` or restart the gateway.
16. Folders above `<Hermes home>/tapglass` are not checked: whoever can write
    them can swap the page store.

## Apps

The `tapglass_app` tool sends a lasting button for a web app this machine
serves. Know these limits:

1. **Apps are not authenticated by Tapglass.** Tapglass does not check who
   opens an app: any device your tailnet admits
   can open `https://HOST:PORT/` in a browser, without Telegram. An app that
   needs to know the Telegram user must check initData itself: verify its
   Ed25519 signature with Telegram's public key, or its HMAC with the bot
   token (core.telegram.org/bots/webapps).
2. **An app is not sandboxed.** It is the Mini App's main page, not a frame.
   If it loads `telegram-web-app.js` it gets initData for this bot and the
   bridge methods. An app is trusted like the agent that started its server.
3. That initData is valid for this bot. A service that accepts this bot's
   initData without its own one-time token can be fooled by an app within its
   freshness window. The viewer is not such a service: the viewer also needs
   the page's link, which the button carries.
4. Tapglass cannot take back an app button: not on `/tapglass off`, not on
   restart. It opens the app while the app runs and Serve shares it. Stop the
   app, or remove its share.
5. Funnel is refused only for Serve proxies of the plain forms, with or
   without a path. `https+insecure://`, unix sockets, TCP forwards, service
   shares, and Funnel turned on after the button was sent are not detected.
6. Apps are not isolated from each other or from other HTTPS services on the
   same host name: cookies ignore ports. The viewer sets and reads no cookie,
   so app cookies reach no Tapglass state.

## What Tapglass runs

To find your setup, Tapglass runs one program, `tailscale`, with one of two
argv and no other arguments:

- `tailscale status --json --peers=false`
- `tailscale serve status --json`

Each runs with `shell=False`, so never through a shell, with no input on
stdin. Its output is capped at 256 KiB and each run has a 2 seconds deadline.
It never changes Tailscale: Serve shares, Funnel and the rest of the tailnet
are only read.

Which program is run comes from the `tailscale` setting, or else the first
standard place. **Tapglass does not check that this file is Tailscale: anyone
who can change your settings or that file can make it run another program as
the Hermes user.** A program it starts that leaves its process group, or any
program it starts on Windows, is not stopped.

Why this matters: the plugin runs inside the agent's process, so anything it
can do, a tricked agent can make it do. Changing Serve needs root or Tailscale
operator rights, and an operator can also turn on Funnel, which exposes a port
to the public internet. That is why Tapglass only reads, and the one line that
exposes a port is typed by a person.

## The menu button

`/tapglass menu on` puts a permanent **Pages** button next to the message box
in the allowed user's chat. It changes one bot setting, only on the typed
command and only in that chat. The button opens a list of the stored pages;
opening a page from it needs the same Telegram sign-in as a page button. The
bot token is still not read.

Know these limits:

1. **The menu link has no expiry, and it is worth more than a page link.**
   With a fresh sign-in of the allowed user it gives **every page**. Sending
   `/tapglass menu off` removes the button, but **does not remove the link**.
   The link alone opens nothing; it still needs a Telegram sign-in. To make it
   worthless: delete `tapglass/menu.json` in the Hermes home (you can ask your
   agent to), then send `/tapglass menu on`, which makes a new key.
   `/tapglass off` closes everything at once. Neither takes back page keys a
   list already handed out; `/tapglass delete NAME` does that per page.
2. **A sign-in can be replayed with it.** An intercepted sign-in plus the menu
   link can be replayed for up to 300 seconds — then for all pages instead of
   one.
3. **While the viewer is down, another local account could take its port.** A
   tap then hands it the link and a sign-in. This applies to every button
   today, but a permanent button will be tapped more often.
4. **The key is no secret from the agent or the Hermes user:** it is in
   `tapglass/menu.json`. Nothing here protects against them.

Removing or disabling the plugin does not remove the button: Telegram keeps the
setting, and the button then opens nothing. Send `/tapglass menu off` first (see
[MAINTENANCE.md](docs/MAINTENANCE.md#uninstall)). `menu off` sets the bot's
default menu button, which is the command list unless you set another one in
@BotFather.

## Tested

Linux was tested live with an Android phone on 0.1.0 and 0.2.0. iPhone has not
been tested. macOS and Windows have not been tested live; they pass the
automated tests only. Refusing a second person and the `/tapglass setup`
command are covered by automated tests, not tried live. On 12 and 13
December 2026, with 0.3.0 before release on an Android phone, a
`tapglass_app` button opened its app, `/tapglass app PORT` sent the button at
once, and the same button opened the app again 10 minutes later. On 23 and 24
December 2026, with the lasting page button of 0.4.0 before release on an
Android phone, a page button kept working, including a tap the next day.
On 25 December 2026, updating a page behind an old button and the `/tapglass
list`, `/tapglass restore` and `/tapglass delete` commands were tried there
too; `/tapglass open` is covered by automated tests only. On 27 and 28
December 2026, with the menu button of 0.4.1 before release on an Android
phone, these were tried: the list and its pages, the refusal of a sign-in
older than 300 seconds, a tap after a gateway restart, and turning the button
off and on. Typing `/` showed no command list while the button was on. Longer
periods and the other limits of app buttons are covered by automated tests or
by no test.

## Privileges

Tapglass needs no root. The only privileged step is the Tailscale Serve line,
and it is run by a person, never by the plugin (`sudo` on Linux).

## Reporting a vulnerability

Please report it privately, not in a public issue: on the repository's
**Security** tab, choose **Report a vulnerability**.
