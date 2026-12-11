"""A stand-in for the `tailscale` program, for tests. Never contacts anything.

Run by a wrapper script as:  python fake_tailscale.py STATE_DIR WRAPPER ARGS...
STATE_DIR holds `mode` (a word), `status.json`, `serve.json`, `foreign` and, as the fake runs, `calls.jsonl` (one line
per call: the argv with the wrapper path first, the pid, what stdin held) and `gpid` (a grandchild's pid).
"""
import json
import os
import subprocess
import sys
import time


def main():
    state, wrapper, args = sys.argv[1], sys.argv[2], sys.argv[3:]
    with open(os.path.join(state, "mode"), encoding="utf-8") as f:
        mode = f.read().strip()
    held = sys.stdin.buffer.read().decode("latin-1")
    with open(os.path.join(state, "calls.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps({"argv": [wrapper] + args, "pid": os.getpid(), "stdin": held}) + "\n")
    delay = os.path.join(state, "delay")
    if os.path.exists(delay):
        with open(delay, encoding="utf-8") as f:
            time.sleep(float(f.read()))
    if args == ["status", "--json", "--peers=false"]:
        name = "status.json"
    elif args == ["serve", "status", "--json"]:
        name = "serve.json"
    else:
        sys.exit(64)
    with open(os.path.join(state, name), "rb") as f:
        body = f.read()
    out = sys.stdout.buffer
    if mode == "ok":
        out.write(body)
    elif mode == "hang":
        time.sleep(30)
    elif mode == "huge":
        out.write(body + b" " * (300 * 1024))
    elif mode == "fail":
        sys.exit(1)
    elif mode == "garbage":
        out.write(b"not json")
    elif mode in ("fork", "escape"):
        code = ("import os, sys, time\n"
                "if sys.argv[1] == 'escape': os.setsid()\n"
                "end = time.time() + 30\n"
                "while time.time() < end:\n"
                "    os.write(1, b'x'); time.sleep(0.01)\n")
        child = subprocess.Popen([sys.executable, "-c", code, mode], close_fds=False)
        with open(os.path.join(state, "gpid"), "w", encoding="utf-8") as f:
            f.write(str(child.pid))
        if mode == "escape":
            time.sleep(30)
    elif mode in ("swap-fifo", "swap-link"):
        out.write(body)
        out.flush()
        path = os.readlink("/proc/self/fd/1")
        os.unlink(path)
        if mode == "swap-fifo":
            os.mkfifo(path)
        else:
            os.symlink(os.path.join(state, "foreign"), path)
    else:
        sys.exit(65)
    out.flush()


if __name__ == "__main__":
    main()
