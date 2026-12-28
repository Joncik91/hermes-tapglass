# Changelog

## 0.4.1 (2026-12-28)

- New command `/tapglass menu on`: a permanent **Pages** button next to the
  message box in the allowed user's chat. Tapping it opens a list of the
  stored pages; from there you open one. In that chat it takes the place of
  the command list button; commands still work when you type them, and
  `/help` lists them. `/tapglass menu off` gives the bot's default menu
  button back. [Security](SECURITY.md#the-menu-button) tells what the menu
  link is worth.
- The button is off until you send `/tapglass menu on`. Turning it on writes
  a random key to `<Hermes home>/tapglass/menu.json`.
- Upgrading from 0.4.0 keeps your stored pages, and their buttons keep
  working. Before you uninstall, send `/tapglass menu off`: Telegram keeps
  the button otherwise.

## 0.4.0 (2026-12-25)

- Page buttons now keep working: a button can be tapped again and again, and
  survives a gateway restart. No expiry, no one use, and the button is not
  removed. Each tap still needs a fresh Telegram sign-in (at most 300 seconds
  old) from the allowed user, and the Tailscale login when it is set. The
  link carries the page's name and a random key stored in the page's
  `artifact.json`.
- Pages are stored under names in `<Hermes home>/tapglass/artifacts`, one
  folder per page. Saving the same name again makes a new version, and an old
  button then shows the new text. At most 100 pages and the newest 10
  versions of each, with no time limit: nothing is removed by age. At 100, a
  new name is refused.
- New commands: `/tapglass list`, `/tapglass open NAME`,
  `/tapglass restore NAME [N]` (without N it lists the versions) and
  `/tapglass delete NAME` (removes the page and all versions; its old buttons
  open nothing). `/tapglass` alone sends the button of the newest page.
- `/tapglass off` closes the viewer for page buttons: no page button opens
  until `/tapglass on`. It cannot take back an app button already sent.
- Old buttons and old pages are not carried over: the old
  `<Hermes home>/tapglass/pages` folder is unused. Uninstalling keeps
  `tapglass/artifacts`.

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
