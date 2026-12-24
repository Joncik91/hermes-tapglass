# Install and set up

Back to the [README](../README.md). Settings: [CONFIG.md](CONFIG.md). Problems: [TROUBLESHOOTING.md](TROUBLESHOOTING.md).

## Requirements

- Hermes 0.22.5 or newer, with its Telegram platform already working.
- [Tailscale](https://tailscale.com/) on this machine and on your phone, with
  MagicDNS and HTTPS certificates enabled for your tailnet.
- The Telegram app on your phone.

Tapglass runs inside the Hermes gateway. It needs no root, no second service
and no secret of its own.

## Install

To get the latest version:

```sh
hermes plugins install Joncik91/hermes-tapglass --yes-deps --enable
hermes gateway restart
```

`--yes-deps` accepts the one Python dependency, `cryptography`. To stay on one
reviewed version instead, add `--ref` with its full 40-character commit id; the
release notes give that line.

## Configure

1. Send `/tapglass setup` to your bot in a private chat. It prints the
   commands still needed, numbered, for example one Tailscale Serve line in
   the shape `tailscale serve --bg --https=PORT LOCALPORT`, then the settings
   to set and `hermes gateway restart`. On Linux, and on macOS if it is refused, put `sudo` in front: `sudo tailscale serve --bg --https=PORT LOCALPORT`.
2. Run the commands it prints, in order.
3. Send `/tapglass setup` again. When nothing is left, it answers `Ready`.

Tapglass never asks you to run anything else as administrator.

If you prefer to choose the values yourself, or the setup command cannot find
something, see [Manual setup](#manual-setup) below.

All settings are in [CONFIG.md](CONFIG.md). **Restart the gateway after
install, enable, disable or a settings change.**

Tapglass writes to the Hermes log, `~/.hermes/logs/agent.log` (not
`gateway.log`). It shows `tapglass: viewer listening on 127.0.0.1:8787`.

## Check that it works

1. Send `/tapglass status` to your bot. It says the viewer is on. If it lists
   something as `Missing`, run the setup command it names.
2. Send `/new`, then ask for a page: "Make me a page that says hello."
3. Tap **Open NAME**. The page opens in Telegram.
4. Tap the same button again. It opens the page again: a button keeps
   working. A tap is accepted only with a fresh Telegram sign-in (at most 300
   seconds old) from the allowed user; a refused sign-in or a wrong link is
   answered with `Denied. Ask for a new button.`

## Manual setup

Your numeric Telegram user id is shown by sending `/whoami` to your bot.

Serve gives the viewer an HTTPS address that only your tailnet can reach.
**Never turn on Funnel for this port**, and **never `tailscale serve reset`**
(it removes every share on the machine, not only this one).

### Linux (tested live)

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

### If port 443 is already in use

`tailscale serve status` lists what your machine already shares. Do not replace
an existing share. Give Tapglass its own HTTPS port instead, and put that port in
the address you configure below:

```sh
sudo tailscale serve --bg --https=8443 8787
```

The address then ends in `:8443` (for example `https://MACHINE.TAILNET.ts.net:8443`).
If port 8787 is taken by another program, set `port` (see [CONFIG.md](CONFIG.md))
and point Serve at that port.

### Settings by hand

```sh
hermes config set plugins.entries.tapglass.settings.origin https://MACHINE.TAILNET.ts.net
hermes config set plugins.entries.tapglass.settings.allow 123456789
hermes gateway restart
```

Recommended: also name your Tailscale login, so other people on your tailnet are
refused before they reach sign-in (or set it to `none` to turn the check off):

```sh
hermes config set plugins.entries.tapglass.settings.ts_login YOUR-TAILSCALE-LOGIN
hermes gateway restart
```
