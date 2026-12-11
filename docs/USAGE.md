# Using Tapglass

Back to the [README](../README.md).

## Use

In your private chat with the bot:

> Make me a page that compares these three options.

The agent calls `tapglass_page` and a button **Open page** appears. A button
works once, within 5 minutes, and is then removed.

| Command | What it does |
|---|---|
| `/tapglass` | sends a new button for your latest page |
| `/tapglass status` | shows whether the viewer is on, and how many pages are stored |
| `/tapglass off` | closes the viewer, and keeps it closed after restarts |
| `/tapglass on` | opens it again |

## Turn it off

Send `/tapglass off`. This closes the listener; old buttons stop working.

## Limits and retention

| What | Limit |
|---|---|
| page | one HTML file, UTF-8, at most 256 KiB |
| page content | inline CSS and JavaScript, `data:` images; no network access |
| stored pages | newest 100, at most 30 days; removed when a new page is stored |
| button | 5 minutes, one sign-in |
| users | one |
| Hermes profiles | the gateway's main profile only |
