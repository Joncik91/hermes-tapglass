# Tapglass

A Hermes plugin that lets your agent show you a page, safely, from your phone.

You ask your agent for something visual: a chart, a table, a small calculator.
It writes one HTML page and sends you a Telegram button. The button opens the
page in a Telegram Mini App, served by your own machine over your Tailscale
network.

- Only the one Telegram user you configure can open a page.
- A button keeps working: tap it again and again, and it still opens after a
  gateway restart. Pages are stored under names and versions, and the agent
  can update a page behind an old button.
- `tapglass_app` sends a lasting button for your own web app on the same
  link, private to your tailnet. `/tapglass app PORT` sends the same button
  without waiting for the agent ([Usage](docs/USAGE.md#apps)).
- `/tapglass menu on` puts a permanent **Pages** button next to the message
  box in your chat, which opens a list of the stored pages.
- Nothing is public: the viewer listens on `127.0.0.1` only. Tailscale Serve
  makes it reachable to your tailnet. Funnel is refused.
- Pages run in a sandbox: no network, no forms, no popups, no navigation.
- No bot token is read: sign-ins are checked with Telegram's public key.
- It runs `tailscale status` and `serve status` to find your address, sends
  the button through your bot, and the page on your phone loads Telegram's
  script from telegram.org.

**Status:** early release (0.5.0). Tested on Linux with an Android phone,
including the lasting page button, with a tap the next day (23 and 24
December 2026), and the menu button's list and pages (27 December 2026).
Updating a page behind an old button and the list, open, restore and delete
commands are covered by automated tests, not tried on a phone. iPhone is not
tested. macOS and Windows pass the automated tests in CI and are not yet
tested live.

**Read [SECURITY.md](SECURITY.md) first.** The viewer runs inside the Hermes
gateway, as the Hermes user. A tricked agent, or anyone who exploits a flaw in
the viewer, has that user's account.

## Quick start

You need Hermes 0.22.5 or newer with Telegram working, and Tailscale on this
machine and on your phone.

```sh
hermes plugins install Joncik91/hermes-tapglass --yes-deps --enable
hermes gateway restart
```

Then send `/tapglass setup` to your bot. On a first run it prints the commands
to run (typically a Tailscale Serve line, the `allow` setting and a gateway
restart); once you have run them and send it again, it says `Ready`.
Details: [docs/INSTALL.md](docs/INSTALL.md).

## Documentation

| Page | What is in it |
|---|---|
| [Install and set up](docs/INSTALL.md) | requirements, setup, configuration, first check, manual setup |
| [Using Tapglass](docs/USAGE.md) | commands, turning it off, limits and retention |
| [Settings](docs/CONFIG.md) | every setting |
| [Update and uninstall](docs/MAINTENANCE.md) | moving to a new commit, removing everything |
| [Troubleshooting](docs/TROUBLESHOOTING.md) | messages and what to do |
| [Security](SECURITY.md) | what it protects, what it does not, reporting a problem |
| [Contributing](CONTRIBUTING.md) | tests, pull requests, releases |
| [Changelog](CHANGELOG.md) | what changed |

## Licence

MIT, see [LICENSE](LICENSE).
