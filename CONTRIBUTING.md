# Contributing

## Run the tests

As an ordinary user, on Python 3.11 or newer:

```sh
python -m pip install pytest cryptography "python-telegram-bot==22.8"
python -m pytest -q tests --ignore=tests/browser
```

The tests use a stand-in for Hermes (`tests/hermes_stub`), so Hermes does not
need to be installed.

The browser tests in `tests/browser` check page isolation in real Chromium and
WebKit; `tests/browser/Dockerfile` has what they need.

## Rules

- A change in behaviour comes with a test that fails without it.
- A security fix says what it fixes and has a test for it.
- `viewer/server.py` and `viewer/initdata.py` import nothing from Hermes.
- No secret, token or personal address in code, tests, logs or issues.
- Report vulnerabilities privately, see [SECURITY.md](SECURITY.md).
