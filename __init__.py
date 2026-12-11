"""Tapglass Hermes plugin: an always-on viewer for pages the agent hands over, opened from a Telegram button."""


def register(ctx):
    from .viewer import adapter
    adapter.register(ctx)
