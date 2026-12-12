# Settings

Set with `hermes config set plugins.entries.tapglass.settings.<key> <value>`,
then `hermes gateway restart`. A malformed setting, or a needed one that is
missing and cannot be found, keeps the viewer closed and logs
`tapglass: config <key>`.

Most installs need only `allow`, which `/tapglass setup` pairs: `origin` is
found from Tailscale when unset, and so is the login.

| Key | Needed | Value |
|---|---|---|
| `origin` | no | the address the viewer is served on, `https://host` or `https://host:port`; found from Tailscale when unset |
| `allow` | yes | one numeric Telegram user id |
| `port` | no | local port, 1024 to 65535; default `8787` |
| `ts_login` | no | your Tailscale login name, exactly as Tailscale reports it (usually email-style, not a machine name); found when unset; `none` turns the check off |
| `tailscale` | no | full path, when Tailscale is not in a standard place |
| `test_mode` | tests only | `true` accepts a test signing key and a `http://127.0.0.1:PORT` origin |
| `test_public_key_hex` | tests only | 64 hex characters; refused unless `test_mode` is `true` |

Never set the test keys on a real install: whoever holds the matching private
key can sign in as your user.

The `tailscale` value may use letters, digits, space and `._/\:()+-`, and must
be an absolute path. For any other path, or when Tailscale cannot be reached,
set `origin` (and `ts_login`) by hand as in
[INSTALL.md#manual-setup](INSTALL.md#manual-setup).

Settings are read once, when the gateway starts the viewer.
