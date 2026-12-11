# Troubleshooting

Back to the [README](../README.md). Messages are written to `~/.hermes/logs/agent.log`.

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
