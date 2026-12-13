# Changelog

## 0.3.0 (2026-12-13)

- New tool `tapglass_app`: a lasting Telegram button for a web app this
  machine serves over Tailscale. The button is not removed when used, and
  `/tapglass off` cannot take back one already sent; stop the app or remove
  its share instead.
- New command `/tapglass app PORT`: the same app button with no agent step.
- `/tapglass app` with no port sends one button per app already shared (at most 5).
- The Funnel check is stricter: Funnel is refused on any Serve mapping that
  reaches the port, not only on the mapping the viewer is found on, and
  Funnel inside a Foreground block is seen too.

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

## 0.1.0 (unreleased)

First release.

- Tool `tapglass_page`: store one HTML page and send a Telegram button for it.
- Command `/tapglass` with `on`, `off` and `status`.
- Viewer inside the Hermes gateway, on `127.0.0.1`, behind Tailscale Serve.
- Telegram sign-in checked with Telegram's public key; one allowed user.
