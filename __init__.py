"""Tapglass Hermes plugin: an always-on viewer for pages the agent hands over, opened from a Telegram button."""
import asyncio

_NOT_CONNECTED = "Page stored, but Telegram is not connected yet. Send /tapglass in a moment."

_bound = None  # (bot, loop) once the Telegram handler has run on the gateway loop
_tasks = set()  # strong references to running expire tasks, until they end


def bind(application):
    """Remember the bot together with the loop it belongs to; called from the telegram handler on the gateway loop."""
    global _bound
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    _bound = (application.bot, loop)


async def _tool(args, **_):
    """The `tapglass_page` tool: store the page, check the viewer, send its button."""
    raise NotImplementedError


async def _command(raw_args, *, source=None, **_):
    """/tapglass, /tapglass on|off|status."""
    raise NotImplementedError


def register(ctx):
    from .viewer import adapter
    adapter.register(ctx)
    ctx.register_tool(name="tapglass_page", toolset="tapglass", schema={}, handler=_tool, is_async=True)
    ctx.register_command("tapglass", handler=_command)


async def _send_and_schedule(bot, chat_id, url, text, ttl):
    """Send the button on the bot's loop and schedule its removal there, keeping the task alive until it ends."""
    import telegram

    from .tapglass import core

    message = await bot.send_message(chat_id=chat_id, text=text,
                                     reply_markup=core._markup(telegram, url, text))
    task = asyncio.get_running_loop().create_task(core._expire(bot, chat_id, message.message_id, ttl))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def send_button(chat_id, url, text, ttl=300):
    """Send the viewer button on the bot's own event loop. None when sent, else the text to answer with."""
    bound = _bound
    if bound is None:
        return _NOT_CONNECTED
    bot, bot_loop = bound
    if not bot_loop.is_running():
        return _NOT_CONNECTED

    try:
        caller_loop = asyncio.get_running_loop()
    except RuntimeError:
        caller_loop = None

    coro = _send_and_schedule(bot, chat_id, url, text, ttl)
    if caller_loop is bot_loop:
        await coro
    else:
        await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(coro, bot_loop))
    return None
