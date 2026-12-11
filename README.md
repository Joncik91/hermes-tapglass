# Tapglass

A Hermes plugin that lets your agent show you a page, safely, from your phone.

## What it does

You ask your agent for something visual: a chart, a table, a small calculator.
It writes one HTML page and sends you a Telegram button. The button opens the
page in a Telegram Mini App, served by your own machine over your Tailscale
network (tailnet).

- Only the one Telegram user you configure can open a page.
- Nothing is public: the viewer listens on `127.0.0.1` only, and Tailscale
  Serve makes it reachable to the devices your tailnet lets in.
- Pages run in a sandbox. In our Chromium and WebKit tests they cannot load
  from the network, submit forms, open windows or navigate away. Inside the
  Telegram app this is not yet verified (see [SECURITY.md](SECURITY.md)).
- No bot token is read: sign-ins are checked with Telegram's public key.

Status: early release. The test suite runs on Linux. It has **not yet been
tested live** on a phone or on any operating system.

## Requirements

- Hermes 0.22.5 or newer, with its Telegram platform already working.
- [Tailscale](https://tailscale.com/) on this machine and on your phone, with
  MagicDNS and HTTPS certificates enabled for your tailnet.
- The Telegram app on your phone.

Tapglass runs inside the Hermes gateway. It needs no root, no second service
and no secret of its own.

## Install

Pick the commit you want to run, then:

```sh
hermes plugins install OWNER/tapglass --ref SHA --yes-deps --enable
```

`SHA` is the full 40-character commit id. `--yes-deps` accepts the one Python
dependency, `cryptography`.

## Set up Tailscale Serve

Serve gives the viewer an HTTPS address that only your tailnet can reach.
**Never turn on Funnel for this port**, and **never `tailscale serve reset`**
(it removes every share on the machine, not only this one).

### Linux (not yet tested live)

```sh
sudo tailscale serve --bg 8787
tailscale serve status
```

Run it with `sudo`. Do **not** make the account that runs Hermes a Tailscale
"operator" to avoid `sudo`: an operator can also expose ports to the public
internet, and your agent runs as that account.

### macOS (not yet tested)

```sh
tailscale serve --bg 8787
tailscale serve status
```

### Windows (not yet tested)

In a terminal (use an Administrator terminal if it is refused):

```sh
tailscale serve --bg 8787
tailscale serve status
```

`serve status` shows your address, such as
`https://MACHINE.TAILNET.ts.net`. You need it in the next step, copied exactly as
shown (lower case; an upper-case address is refused).

## Configure

Your numeric Telegram user id is shown by sending `/whoami` to your bot.

```sh
hermes config set plugins.entries.tapglass.settings.origin https://MACHINE.TAILNET.ts.net
hermes config set plugins.entries.tapglass.settings.allow 123456789
hermes gateway restart
```

Recommended: also name your Tailscale login, so other people on your tailnet are
refused before they reach sign-in:

```sh
hermes config set plugins.entries.tapglass.settings.ts_login YOUR-TAILSCALE-LOGIN
hermes gateway restart
```

All settings are in [docs/CONFIG.md](docs/CONFIG.md). **Restart the gateway
after install, enable, disable or a settings change.**

Tapglass writes to the Hermes log, `~/.hermes/logs/agent.log` (not `gateway.log`). It shows
`tapglass: viewer listening on 127.0.0.1:8787`.

## Use

In your private chat with the bot:

> Make me a page that compares these three options.

The agent calls `tapglass_page` and a button **Open page** appears. A button
works once, within 5 minutes, and is then removed.

| Command | What it does |
|---|---|
| `/tapglass` | sends a new button for your latest page |
| `/tapglass status` | shows whether the viewer is on, and how many pages are stored |
| `/tapglass off` | closes the viewer, and keeps it closed after restarts |
| `/tapglass on` | opens it again |

## Turn it off

Send `/tapglass off`. This closes the listener; old buttons stop working.

## Update

An install pinned to a commit moves only when you say so:

```sh
hermes plugins install OWNER/tapglass --ref NEW_SHA --force --yes-deps --enable
hermes gateway restart
```

## Uninstall

```sh
hermes plugins remove tapglass
hermes gateway restart
```

Removing the plugin also removes its settings.

Stored pages stay in the `tapglass` folder of your Hermes home (by default
`~/.hermes/tapglass`); delete that folder if you no longer want them.

Then remove the share (add `sudo` on Linux):

```sh
tailscale serve --https=443 off
```

If you serve something else on port 443, check `tailscale serve status` first.

## Limits and retention

| What | Limit |
|---|---|
| page | one HTML file, UTF-8, at most 256 KiB |
| page content | inline CSS and JavaScript, `data:` images; no network access |
| stored pages | newest 100, at most 30 days; removed when a new page is stored |
| button | 5 minutes, one sign-in |
| users | one |
| Hermes profiles | the gateway's main profile only |

## Security

The viewer runs inside the Hermes gateway, as the Hermes user. **A tricked
agent, or anyone who exploits a flaw in the viewer, has that user's account.**
Tapglass does not protect you from your own agent. Read
[SECURITY.md](SECURITY.md) before you install it.

## Troubleshooting

| You see | Do this |
|---|---|
| `viewer is not answering (not configured)` | set `origin` and `allow`, restart |
| `viewer is not answering (viewer off)` | send `/tapglass on` |
| `viewer is not answering (no answer)` or `(timeout)` | check `tailscale serve status` and the Hermes log (`agent.log`) |
| `viewer is not answering (another server)` | another program holds the port, or an old plugin copy is still loaded: restart the gateway |
| `viewer port 8787 is in use` in `agent.log` | free the port, or set `port` and point Serve at it |
| `tapglass: config NAME` in `agent.log` | the setting `NAME` is missing or malformed |
| `Telegram is not connected yet` | wait a moment, send `/tapglass` |
| `Denied. Ask for a new button.` | the button expired, was used, or the gateway restarted: send `/tapglass` |
| `{"error":"identity"}` instead of the page | the device's Tailscale login is not exactly `ts_login` |
| `Not allowed.` | you are not the user in `allow`, or `allow` is missing (`agent.log` says `tapglass: config allow`) |
| `Open this from the Telegram button` | the address was opened in a browser |
| the agent does not use the tool | ask it to use `tapglass_page` |

## Development

See [CONTRIBUTING.md](CONTRIBUTING.md).

## Licence

MIT, see [LICENSE](LICENSE).
