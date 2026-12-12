# Changelog

## 0.2.0 (2026-12-12)

- New command `/tapglass setup`: it prints the commands still needed (usually
  one Tailscale Serve line and an `allow` line), and `Ready` when nothing is
  left.
- `origin` and the Tailscale login are found from Tailscale when unset, so
  most installs need no Serve lookup by hand.
- Set `ts_login none` to turn the login check off.
- New setting `tailscale`: the full path to the binary, when it is not in a
  standard place.
- A page that sets no colours is now readable: it is shown on white.
- A Funnel address is refused: the viewer stays private to your tailnet.
- When the local port is busy, `/tapglass setup` suggests a free port.
- Upgrading: an install without `ts_login` now takes the login from Tailscale
  and refuses other logins; set `ts_login none` to turn that off; when
  Tailscale reports no login (a tagged machine) the check stays off.

## 0.1.0 (not released)

First release.

- Tool `tapglass_page`: store one HTML page and send a Telegram button for it.
- Command `/tapglass` with `on`, `off` and `status`.
- Viewer inside the Hermes gateway, on `127.0.0.1`, behind Tailscale Serve.
- Telegram sign-in checked with Telegram's public key; one allowed user.
