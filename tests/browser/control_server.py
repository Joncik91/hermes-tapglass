"""The real viewer, with exactly the named protections loosened. Only the negative controls use `loosen`."""
import functools
import os
import socket
import threading
import time

import server as S
from tapglass import store
from test_initdata import BOT_ID, PUB

KEY = bytes(range(32))


def _target(handler):
    path = handler.path.split("?", 1)[0]
    return {"/launch": "shell", "/app/page": "page", "/shell.js": "js"}.get(path)


class Viewer:
    """loosen: list of (target, where, old, new). target: shell|page|js; where: csp|body|header.
    old=None appends `new` to the body. `applied` records which entries really changed something."""

    def __init__(self, home, loosen=()):
        self.applied = set()
        entries = list(enumerate(loosen))
        viewer = self

        class Loosened(S.Handler):             # per server: nothing carries over to the next run
            def _send(handler, status, body=b"", ctype="application/json", extra=None):
                extra = dict(extra or {})
                for i, (target, where, old, new) in entries:
                    if target != _target(handler) or status != 200:
                        continue
                    if where == "csp" and old in extra.get("Content-Security-Policy", ""):
                        extra["Content-Security-Policy"] = extra["Content-Security-Policy"].replace(old, new)
                        viewer.applied.add(i)
                    elif where == "body" and old is None:
                        body = body + new.encode()
                        viewer.applied.add(i)
                    elif where == "body" and old.encode() in body:
                        body = body.replace(old.encode(), new.encode())
                        viewer.applied.add(i)
                S.Handler._send(handler, status, body, ctype, extra)

            def send_header(handler, keyword, value):
                for i, (target, where, old, new) in entries:
                    if where == "header" and target == _target(handler) and (keyword, value) == old:
                        value = new
                        viewer.applied.add(i)
                S.Handler.send_header(handler, keyword, value)

        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        sock.listen(64)
        self.origin = "http://127.0.0.1:%d" % sock.getsockname()[1]
        self.cfg = S.Config(key=KEY, allow=7, bot_id_reader=lambda: BOT_ID,
                            public_key_hex=PUB, origin=self.origin, ts_login=None, clock=time.time,
                            read_artifact=functools.partial(store.read, home),
                            read_pages=functools.partial(store.pages, home))
        self.srv = S.build_server(self.cfg, sock)
        self.srv.RequestHandlerClass = Loosened
        threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()
