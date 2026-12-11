# Contributing

## Run the tests

As an ordinary user, on Python 3.11 or newer:

```sh
python -m pip install -r requirements-test.txt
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

## Pull requests

Fork the repository, make a branch, and make your change with a test
that fails without it. Run the tests, then open a pull request and fill
in its checklist. CI must pass. Report vulnerabilities privately as
[SECURITY.md](SECURITY.md) says, never in a pull request or issue.

## Releases

For maintainers:

1. Set the version in `plugin.yaml` and `CHANGELOG.md` in a pull
   request.
2. Merge it.
3. Tag the merged `main` commit: `git tag -a vX.Y.Z`.
4. Push the tag: `git push origin vX.Y.Z`.
5. After the workflow finishes, check that the release names that
   commit.

The tag runs all CI jobs first. A release is only a note naming the
commit to install; nothing is deployed.
