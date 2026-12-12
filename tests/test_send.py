"""The button goes out on the bot's own event loop, whichever loop asks (L1-L4).
Our open bug: tools run on a worker thread's loop, and the bot's HTTP client belongs to the gateway loop.
Real path: L1 with a real Bot runs in the `hermes` set (needs python-telegram-bot); here the bot is a stand-in that,
like the real one, fails when it is used from another loop."""
import asyncio
import os
import sys
import threading
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_adapter import Base  # noqa: E402

URL = "https://pages.example/launch?lt=x"
NOT_CONNECTED = "Page stored, but Telegram is not connected yet. Send /tapglass in a moment."


def fake_telegram():
    module = types.ModuleType("telegram")
    for name in ("InlineKeyboardMarkup", "InlineKeyboardButton", "WebAppInfo"):
        def init(self, *args, **kwargs):
            self.args, self.kwargs = args, kwargs
        setattr(module, name, type(name, (), {"__init__": init}))
    return module


class Bot:
    id = 1

    def __init__(self, loop):
        self.loop, self.sent, self.deleted, self.gone = loop, [], [], threading.Event()

    def _own_loop(self):
        if asyncio.get_running_loop() is not self.loop:
            raise RuntimeError("bound to a different event loop")

    async def send_message(self, chat_id, text, reply_markup=None):
        self._own_loop()
        self.sent.append((threading.get_ident(), chat_id, text, reply_markup))
        return types.SimpleNamespace(message_id=11)

    async def delete_message(self, chat_id, message_id):
        self._own_loop()
        self.deleted.append((threading.get_ident(), chat_id, message_id))
        self.gone.set()


class L(Base):
    def setUp(self):
        super().setUp()
        previous = sys.modules.get("telegram")
        sys.modules["telegram"] = fake_telegram()
        self.addCleanup(lambda: sys.modules.update(telegram=previous) if previous else sys.modules.pop("telegram"))
        self.x = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.x.run_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop_x)
        self.bot = Bot(self.x)
        self.ctx, entry, _ = self.build()
        self.plugin = sys.modules[entry["adapter_factory"].__module__.rsplit(".viewer.", 1)[0]]

    def stop_x(self):
        async def cancel_all():
            for task in asyncio.all_tasks():
                if task is not asyncio.current_task():
                    task.cancel()
        asyncio.run_coroutine_threadsafe(cancel_all(), self.x).result(5)
        self.x.call_soon_threadsafe(self.x.stop)
        self.thread.join(5)
        self.x.close()

    def connect_telegram(self):
        """What Hermes does: run the registered handler factory on the gateway loop."""
        async def wire():
            for factory in self.ctx.handlers:
                factory(types.SimpleNamespace(bot=self.bot), None)
        asyncio.run_coroutine_threadsafe(wire(), self.x).result(5)

    def check_one_send_on_x(self):
        self.assertEqual(len(self.bot.sent), 1)
        ident, chat_id, text, markup = self.bot.sent[0]
        self.assertEqual((ident, chat_id), (self.thread.ident, 7))
        self.assertTrue(text)
        button = markup.args[0][0][0]
        self.assertEqual(button.args, ("Open",))
        self.assertEqual(button.kwargs["web_app"].kwargs, {"url": URL})

    def test_L1_sent_on_the_bot_loop_from_another_loop(self):
        self.connect_telegram()
        self.assertIsNone(self.run_(self.plugin.send_button(7, URL, "Open")))
        self.check_one_send_on_x()

    def test_L2_the_button_is_removed_on_the_bot_loop(self):
        self.connect_telegram()
        y = asyncio.new_event_loop()
        self.assertIsNone(y.run_until_complete(self.plugin.send_button(7, URL, "Open", ttl=1)))
        y.close()
        self.assertTrue(self.bot.gone.wait(5), "no deleteMessage")
        self.assertEqual(self.bot.deleted, [(self.thread.ident, 7, 11)])
        asyncio.run_coroutine_threadsafe(asyncio.sleep(0.2), self.x).result(5)     # let done callbacks run
        self.assertEqual(len(self.plugin._tasks), 0, "a finished button is still held")

    def test_L5_a_lasting_button_is_never_scheduled_for_removal(self):
        self.connect_telegram()
        __import__(self.plugin.__name__ + ".tapglass.core")
        core = sys.modules[self.plugin.__name__ + ".tapglass.core"]
        real, scheduled = core._expire, []

        def expire(*args):
            scheduled.append(args[-1])
            return real(*args)

        core._expire = expire
        self.assertIsNone(self.run_(self.plugin.send_button(7, URL, "Open", ttl=None)))
        self.assertEqual(scheduled, [], "a removal is scheduled")
        self.check_one_send_on_x()
        self.assertEqual(len(self.plugin._tasks), 0, "a removal is scheduled")
        asyncio.run_coroutine_threadsafe(asyncio.sleep(1.5), self.x).result(5)
        self.assertEqual(self.bot.deleted, [])

    def test_L3_a_caller_on_the_bot_loop_does_not_deadlock(self):
        self.connect_telegram()
        sent = asyncio.run_coroutine_threadsafe(self.plugin.send_button(7, URL, "Open"), self.x)
        self.assertIsNone(sent.result(5))
        self.check_one_send_on_x()

    def test_L4_before_telegram_connects_nothing_is_sent(self):
        self.assertEqual(self.run_(self.plugin.send_button(7, URL, "Open")), NOT_CONNECTED)
        self.assertEqual(self.bot.sent, [])


if __name__ == "__main__":
    unittest.main()
