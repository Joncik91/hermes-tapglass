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

```sh
hermes plugins remove tapglass
hermes gateway restart
```

Removing the plugin also removes its settings.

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
