# Troubleshooting

Back to the [README](../README.md). Messages are written to `~/.hermes/logs/agent.log`.

`/tapglass setup` and `/tapglass status` both report what is missing: setup
prints each message as a numbered line like `1. <message>. ...`, and status
writes it after `Missing:`. Each of these rows matches one of those messages;
send `/tapglass setup` after fixing a row.

| You see | Do this |
|---|---|
| `Tailscale was not found` | install Tailscale, or set `tailscale` to its full path (see [CONFIG.md](CONFIG.md)) |
| `Tailscale is not running` | start Tailscale and sign in, then try again |
| `Tailscale did not answer` | check `tailscale status` answers in a terminal, then try again |
| `Tailscale status could not be read` | check your Tailscale version is current, then try again |
| `HTTPS certificates are off in your tailnet` | turn on HTTPS certificates in the Tailscale admin console |
| `port 8787 is used by another program` | free the port, or set `port` and point Serve at it |
| `Tailscale Serve does not point at port 8787` | run the Serve line `/tapglass setup` prints |
| `Funnel is on for this address` | run `tailscale funnel status` to see it, then turn Funnel off for that port; the viewer must stay private to your tailnet |
| `no free Serve HTTPS port (443, 8443 and 10000 are used)` | remove one of those Serve shares, or run Serve yourself with another HTTPS port and set `origin` |
| `no free local port from 8787 to 8807` | set `port` to a free port (see [CONFIG.md](CONFIG.md)) |
| `the viewer could not start (config tailscale)` | the `tailscale` setting is not a valid path: set a full path with allowed characters (see [CONFIG.md](CONFIG.md)), or remove it and set `origin` (and `ts_login`) by hand as in [INSTALL.md#manual-setup](INSTALL.md#manual-setup) |
| `tapglass: config NAME` in `agent.log` | the setting `NAME` is missing or malformed; for `config tailscale`, set a full path to the binary with allowed characters (see [CONFIG.md](CONFIG.md)), or remove the setting and set `origin` (and `ts_login`) by hand as in [INSTALL.md#manual-setup](INSTALL.md#manual-setup) |
| `viewer is not answering (not configured)` | set `origin` and `allow`, restart |
| `viewer is not answering (viewer off)` | send `/tapglass on` |
| `viewer is not answering (setup needed)` | send `/tapglass setup` and run what it prints |
| `viewer is not answering (no answer)` or `(timeout)` | check `tailscale serve status` and the Hermes log (`agent.log`) |
| `viewer is not answering (another server)` | another program holds the port, or an old plugin copy is still loaded: restart the gateway |
| `viewer port 8787 is in use` in `agent.log` | free the port, or set `port` and point Serve at it |
| `Telegram is not connected yet` | wait a moment, send `/tapglass` |
| `Denied. Ask for a new button.` | the Telegram sign-in was not accepted or not from the allowed user, the link is malformed, or the viewer did not answer: check the connection and tap again, or send `/tapglass` for a new button |
| `This screen is too old. Close it and tap the button again.` | the screen was open for more than 300 seconds before the tap: close it and tap the button again |
| `This page is no longer stored. Ask the agent for it again.` | the page was deleted (`/tapglass delete NAME`), or the link's key is wrong: ask the agent to store and send it again |
| `This button's link is not valid` or `no longer valid` | the menu key changed or `tapglass/menu.json` is gone: send `/tapglass menu on` |
| `{"error":"identity"}` instead of the page | the device's Tailscale login is not exactly `ts_login` |
| `Not allowed.` | you are not the user in `allow`, or `allow` is missing (`agent.log` says `tapglass: config allow`) |
| `Open this from the Telegram button` | the address was opened in a browser |
| `No button: port 8787 is the Tapglass viewer` | that port is the viewer itself: give the tool your app's port |
| `No button: Tapglass is off` | send `/tapglass on` first |
| the menu button opens nothing | the Serve address, the bot or the allowed user changed since `/tapglass menu on`: send `/tapglass menu on` again |
| the agent does not use the tool | ask it to use `tapglass_page` or `tapglass_app` |
