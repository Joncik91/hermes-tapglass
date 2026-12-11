# Settings

Set with `hermes config set plugins.entries.tapglass.settings.<key> <value>`,
then `hermes gateway restart`. A missing or malformed setting keeps the viewer
closed and logs `tapglass: config <key>`.

| Key | Needed | Value |
|---|---|---|
| `origin` | yes | the address Tailscale Serve shows, in lower case: `https://host` or `https://host:port` |
| `allow` | yes | one numeric Telegram user id |
| `port` | no | local port, 1024 to 65535; default `8787` |
| `ts_login` | no | your Tailscale login name, exactly as Tailscale reports it (usually email-style, not a machine name); every other identity is refused |
| `test_mode` | tests only | `true` accepts a test signing key and a `http://127.0.0.1:PORT` origin |
| `test_public_key_hex` | tests only | 64 hex characters; refused unless `test_mode` is `true` |

Never set the test keys on a real install: whoever holds the matching private
key can sign in as your user.

Settings are read once, when the gateway starts the viewer.
