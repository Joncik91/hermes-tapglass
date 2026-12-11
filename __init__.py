"""Tapglass Hermes plugin: an always-on viewer for pages the agent hands over, opened from a Telegram button."""


def register(ctx):
    from .viewer import adapter
    adapter.register(ctx)


async def send_button(chat_id, url, text, ttl=300):
    """Send the viewer button on the bot's own event loop. None when sent, else the text to answer with."""
    raise NotImplementedError
