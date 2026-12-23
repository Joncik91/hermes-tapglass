"""Tapglass artifact store: named, versioned pages under <home>/tapglass/artifacts. Pure Python,
standard library only; it reuses core's helpers and PageError, and imports nothing from Hermes.

The contracts are in the plugin documentation; each line of them has a test.
"""
import hmac
import json
import os
import re
import secrets
import stat
import threading

from . import core

_NAME = re.compile(r"[a-z0-9]([a-z0-9-]{0,38}[a-z0-9])?\Z")
_KEY = re.compile(r"[0-9a-f]{32}\Z")
_VERSION = re.compile(r"v\.([1-9][0-9]{0,18})\.html\Z")
_META_MAX = 1024
DAMAGED = '"%s" is damaged: send /tapglass delete %s'
_LOCK = threading.Lock()                 # the one lock over every write


def _damaged(name):
    return core.PageError(DAMAGED % (name, name))


def _check_dir(path, create):
    """The folder rule: a real, private, own-uid directory. create=True may make it 0700."""
    if create:
        core._private_dir(path)
        return
    try:
        st = os.lstat(path)
    except OSError as e:
        raise core.PageError(type(e).__name__) from None
    if os.name == "posix":
        ok = stat.S_ISDIR(st.st_mode) and os.getuid() == st.st_uid and stat.S_IMODE(st.st_mode) & 0o077 == 0
    else:
        ok = stat.S_ISDIR(st.st_mode) and not os.path.islink(path)
    if not ok:
        raise core.PageError("refusing unsafe store directory")


def _safe_read(path, maximum):
    """Read a regular file following no link, with the same fstat checks viewer.server.read_page uses."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) \
        | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_BINARY", 0)
    if os.name != "posix" and os.path.islink(path):
        raise core.PageError("not a plain file")
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        raise core.PageError("absent") from None
    except OSError as e:
        raise core.PageError(type(e).__name__) from None
    try:
        st = os.fstat(fd)
        if os.name == "posix":
            ok = stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid()
        else:
            ok = stat.S_ISREG(st.st_mode)
        if not ok or not 1 <= st.st_size <= maximum:
            raise core.PageError("not a plain file")
        chunks = []
        while True:
            b = os.read(fd, 65536)
            if not b:
                break
            chunks.append(b)
            if sum(len(c) for c in chunks) > maximum:
                raise core.PageError("file too large")
        return b"".join(chunks)
    except core.PageError:
        raise
    except OSError as e:
        raise core.PageError(type(e).__name__) from None
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def _write_private(path, data):
    """Create path 0600 whatever the umask, write and fsync it."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, 0o600)
    try:
        written = 0
        while written < len(data):
            written += os.write(fd, data[written:])
        os.fsync(fd)
    finally:
        os.close(fd)


def _discard_dir(path):
    """Best-effort removal of a temp folder this process just made."""
    try:
        for name in os.listdir(path):
            core._unlink_quietly(os.path.join(path, name))
        os.rmdir(path)
    except OSError:
        pass


def _meta(folder, name):
    """The artifact's metadata, or damaged. Never holds page text in the message."""
    try:
        raw = _safe_read(os.path.join(folder, "artifact.json"), _META_MAX)
    except core.PageError:
        raise _damaged(name) from None
    try:
        d = json.loads(raw.decode("utf-8", "strict"))
    except (ValueError, UnicodeDecodeError):
        raise _damaged(name) from None
    if not isinstance(d, dict) or set(d) != {"v", "key"} or type(d["v"]) is not int or d["v"] != 1 \
            or not isinstance(d["key"], str) or _KEY.fullmatch(d["key"]) is None:
        raise _damaged(name)
    return d["key"]


def _current(folder, name):
    """The highest version number among entries named exactly v.<n>.html, or damaged."""
    try:
        names = os.listdir(folder)
    except OSError:
        raise _damaged(name) from None
    best = 0
    for entry in names:
        m = _VERSION.fullmatch(entry)
        if m is not None:
            best = max(best, int(m.group(1)))
    if best < 1:
        raise _damaged(name)
    return best


def _read_version(folder, name, n):
    try:
        return _safe_read(os.path.join(folder, "v.%d.html" % n), core.PAGE_MAX)
    except core.PageError:
        raise _damaged(name) from None


def _check_name(name):
    if not isinstance(name, str) or _NAME.fullmatch(name) is None:
        raise core.PageError("bad artifact name")


def save(home, uid, name, html):
    """Store html as the next version of the artifact and return the new version number."""
    _check_name(name)
    if not isinstance(html, str):
        raise core.PageError("page must be text")
    try:
        data = html.encode("utf-8")
    except UnicodeEncodeError:
        raise core.PageError("page must be UTF-8 text") from None
    if not 1 <= len(data) <= core.PAGE_MAX:
        raise core.PageError("page size out of range")
    tap = os.path.join(home, "tapglass")
    artifacts = os.path.join(tap, "artifacts")
    folder = os.path.join(artifacts, "a.%d.%s" % (uid, name))
    try:
        _check_dir(tap, create=True)
        _check_dir(artifacts, create=True)
        tmp_dir = None
        tmp_file = None
        with _LOCK:
            try:
                try:
                    _check_dir(folder, create=False)
                except core.PageError:
                    if os.path.lexists(folder):
                        raise _damaged(name) from None
                    tmp_dir = os.path.join(artifacts, ".tmp." + secrets.token_hex(8))
                    os.mkdir(tmp_dir, 0o700)
                    _write_private(os.path.join(tmp_dir, "artifact.json"),
                                   json.dumps({"v": 1, "key": secrets.token_hex(16)}).encode("utf-8"))
                    _write_private(os.path.join(tmp_dir, "v.1.html"), data)
                    os.rename(tmp_dir, folder)
                    tmp_dir = None
                    return 1
                stored_key = _meta(folder, name)
                n = _current(folder, name) + 1
                _read_version(folder, name, n - 1)
                tmp_file = os.path.join(folder, ".tmp." + secrets.token_hex(8))
                _write_private(tmp_file, data)
                os.replace(tmp_file, os.path.join(folder, "v.%d.html" % n))
                tmp_file = None
                return n
            finally:
                if tmp_file is not None:
                    core._unlink_quietly(tmp_file)
                if tmp_dir is not None:
                    _discard_dir(tmp_dir)
    except OSError as e:
        raise core.PageError(type(e).__name__) from None


def name_ok(name):
    """Whether name follows the store's artifact-name rule."""
    try:
        _check_name(name)
    except core.PageError:
        return False
    return True


def key(home, uid, name):
    """The artifact's stored key, or PageError when it is damaged. Reads create nothing."""
    _check_name(name)
    folder = os.path.join(home, "tapglass", "artifacts", "a.%d.%s" % (uid, name))
    _check_dir(folder, create=False)
    return _meta(folder, name)


def version_path(home, uid, name, n):
    """Version n's file path, or PageError when the artifact is damaged."""
    _check_name(name)
    folder = os.path.join(home, "tapglass", "artifacts", "a.%d.%s" % (uid, name))
    _check_dir(folder, create=False)
    return os.path.join(folder, "v.%d.html" % n)


def _state(folder, name):
    """(damaged, date, version): date is the current version file's mtime, 0.0 when damaged."""
    try:
        _check_dir(folder, create=False)
        _meta(folder, name)
        n = _current(folder, name)
        _read_version(folder, name, n)
        return (False, os.lstat(os.path.join(folder, "v.%d.html" % n)).st_mtime, n)
    except OSError:
        return (True, 0.0, 0)
    except core.PageError:
        return (True, 0.0, 0)


def artifacts(home, uid):
    """The caller's artifacts as (name, damaged, date), newest information last-read; reads create nothing.

    Only entries of artifacts/ named a.<uid>.<name> with a valid name count; anything else is ignored."""
    folder_of = os.path.join(home, "tapglass", "artifacts")
    try:
        names = os.listdir(folder_of)
    except OSError:
        return []
    found = []
    head = "a.%d." % uid
    for entry in names:
        if not entry.startswith(head):
            continue
        name = entry[len(head):]
        if not name_ok(name):
            continue
        folder = os.path.join(folder_of, entry)
        damaged, date, _ = _state(folder, name)
        found.append((name, damaged, date))
    return found


def count(home, uid):
    """How many artifact folders the caller has, damaged ones included."""
    return len(artifacts(home, uid))


def read(home, uid, name, key):
    """The artifact's current version, or PageError. Reads create nothing."""
    _check_name(name)
    if not isinstance(key, str):
        raise core.PageError("bad artifact key")
    tap = os.path.join(home, "tapglass")
    artifacts = os.path.join(tap, "artifacts")
    folder = os.path.join(artifacts, "a.%d.%s" % (uid, name))
    _check_dir(tap, create=False)
    _check_dir(artifacts, create=False)
    if os.path.lexists(folder):
        try:
            _check_dir(folder, create=False)
        except core.PageError:
            raise _damaged(name) from None
    else:
        _check_dir(folder, create=False)
    stored_key = _meta(folder, name)
    if not hmac.compare_digest(stored_key.encode("ascii"), key.encode("utf-8", "strict")):
        raise core.PageError("wrong artifact key")
    return _read_version(folder, name, _current(folder, name))
