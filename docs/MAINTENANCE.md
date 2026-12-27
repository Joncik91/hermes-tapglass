# Update and uninstall

Back to the [README](../README.md).

## Update

An unpinned install gets the latest version with:

```sh
hermes plugins update tapglass
hermes gateway restart
```

An install pinned to a commit moves only when you say so:

```sh
hermes plugins install Joncik91/hermes-tapglass --ref NEW_SHA --force --yes-deps --enable
hermes gateway restart
```

## Uninstall

First, if the menu button was ever on, send `/tapglass menu off`. Removing the
plugin does not remove the button: Telegram keeps the setting.

Then remove the plugin:

```sh
hermes plugins remove tapglass
hermes gateway restart
```

Removing the plugin also removes its settings.

If you uninstall without sending `/tapglass menu off` first, the button stays
and opens nothing: install it again, send `/tapglass menu off`, and remove the
plugin again.

After that, `tapglass/menu.json` may be deleted. `menu off` removes the button, not the link: the key in that file stays
valid until the file is deleted, and a reinstall would use it again.

Stored pages stay in the `tapglass/artifacts` folder of your Hermes home (by
default `~/.hermes/tapglass/artifacts`); they are kept when you uninstall.
Delete that folder if you no longer want them.

Pages stored by Tapglass 0.3.0 and earlier lived in `tapglass/pages`. That
folder is unused by this version and is not carried over; remove it with:

```sh
rm -r ~/.hermes/tapglass/pages
```

Then remove the share (add `sudo` on Linux):

```sh
tailscale serve --https=443 off
```

If you serve something else on port 443, check `tailscale serve status` first.
