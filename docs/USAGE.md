# Using Tapglass

Back to the [README](../README.md).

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
| `/tapglass app PORT` | sends a button for an app already shared on that local port, with no agent step |
| `/tapglass app` | sends one button per app already shared on this machine (at most 5), with no agent step |

## Text, page or app?

| You want | Use |
|---|---|
| text, a table, a checklist, a command | a normal chat message |
| one screen with a chart or a custom layout | a page (`tapglass_page`) |
| something you keep using: a dashboard, a form, a tool | an app (`tapglass_app`) |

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

Send `/tapglass off`. This closes the listener; old buttons stop working.

## Limits and retention

| What | Limit |
|---|---|
| page | one HTML file, UTF-8, at most 256 KiB |
| page content | inline CSS and JavaScript, `data:` images; no network access |
| stored pages | newest 100, at most 30 days; removed when a new page is stored |
| button | 5 minutes, one sign-in |
| users | one |
| Hermes profiles | the gateway's main profile only |
