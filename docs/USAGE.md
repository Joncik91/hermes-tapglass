# Using Tapglass

Back to the [README](../README.md).

## Use

In your private chat with the bot:

> Make me a page that compares these three options.

The agent calls `tapglass_page` and a button **Open NAME** appears. The button
stays in the chat and keeps working: tap it again and again, and it still
opens after a gateway restart. Each tap needs a fresh Telegram sign-in (at
most 300 seconds old) from the allowed user, and the Tailscale login when it
is set. Pages are stored under names, so the agent can update one behind the
same button, and you can list, reopen and delete them.

| Command | What it does |
|---|---|
| `/tapglass` | sends a button for the newest stored page |
| `/tapglass list` | lists the stored pages, at most 10 buttons (newest first), and names the rest |
| `/tapglass open NAME` | sends a button for the page NAME |
| `/tapglass restore NAME [N]` | without N, lists the versions of NAME; with N, brings version N's text back as a new version |
| `/tapglass delete NAME` | removes the page and all its versions; its old buttons open nothing |
| `/tapglass menu on` | turns on a **Pages** button next to the message box, which opens a list of the stored pages |
| `/tapglass menu off` | turns that button off again: this chat has the bot's default menu button back |
| `/tapglass status` | shows whether the viewer is on, and how many pages are stored |
| `/tapglass off` | closes the viewer, and keeps it closed after restarts |
| `/tapglass on` | opens it again |
| `/tapglass app PORT` | sends a button for an app already shared on that local port, with no agent step |
| `/tapglass app` | sends one button per app already shared on this machine (at most 5), with no agent step |

## The menu button

Send `/tapglass menu on` to put a permanent **Pages** button next to the
message box in this chat. It opens a list of the stored pages; from there you
open one. In this chat it takes the place of the command list button, but the
commands still work when you type them, and `/help` lists them. Send
`/tapglass menu off` to have the bot's default menu button back. What the menu
link is worth is in [SECURITY.md](../SECURITY.md#the-menu-button).

## Text, page or app?

| You want | Use |
|---|---|
| text, a table, a checklist, a command | a normal chat message |
| one screen with a chart or a custom layout | a page (`tapglass_page`) |
| something you keep and update: a report, a list | a page (`tapglass_page`) |
| something that runs: a dashboard, a form that saves, a tool with a back end | an app (`tapglass_app`) |

For real tables and checklists in chat messages, turn on Hermes' rich messages
in Hermes' `config.yaml`, then restart the gateway. This is a Hermes setting,
not part of Tapglass, and it is off by default:

```yaml
platforms:
  telegram:
    extra:
      rich_messages: true
```

Hermes' Telegram guide notes that rich messages can be harder to copy as plain
text.

## Apps

Ask the agent to share a web app that already runs on this machine:

> Open my app on port 3000.

The agent calls `tapglass_app` and a button **Open app on port 3000** appears.
The button stays in the chat: tapping it opens the app for as long as the app
runs and Tailscale Serve shares it. Apps are not authenticated by Tapglass:
any device your tailnet admits can open the app in a browser, without
Telegram. Bind your apps to `127.0.0.1` so only Serve reaches them.

Faster, with no agent step: send `/tapglass app 3000`. It runs the same
checks and sends the same button.

Send `/tapglass app` with no port for one button per app already shared, at
most 5, lowest port first. Any local port Tailscale Serve shares at `/`
counts as an app; the Tapglass viewer is left out, and Tapglass shares
nothing new.

`/tapglass off` stops new app buttons. It cannot take back one already sent.
To stop sharing, run `tailscale serve --https=PORT off`: on Linux put `sudo`
in front; on macOS add `sudo` if it is refused.

## Turn it off

Send `/tapglass off`. This closes the viewer for the page button: no page
button opens until you send `/tapglass on`, and it stays closed after
restarts. An app button is different: `/tapglass off` cannot take back one
already sent. It keeps opening while the app runs and Tailscale Serve shares
it.

## Limits and retention

| What | Limit |
|---|---|
| page | one HTML file, UTF-8, at most 256 KiB |
| page content | inline CSS and JavaScript, `data:` images; no network access |
| stored pages | 100 pages, the newest 10 versions of each, no time limit; nothing is removed by age |
| stored names | at 100, a new name is refused until you delete one (`/tapglass delete NAME`) |
| button | keeps working: no expiry, no one-use, not removed on use; each tap needs a fresh sign-in |
| users | one |
| Hermes profiles | the gateway's main profile only |
