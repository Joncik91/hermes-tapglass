"""Tapglass artifact store: named, versioned pages under <home>/tapglass/artifacts. Pure Python,
standard library only; it reuses core's helpers and PageError, and imports nothing from Hermes.

The contracts are in the plugin documentation; each line of them has a test.
"""
import hmac
import json
import os
import re
import secrets
import shutil
import stat
import threading
import time

from . import core

_NAME = re.compile(r"[a-z0-9]([a-z0-9-]{0,38}[a-z0-9])?\Z")
_KEY = re.compile(r"[0-9a-f]{32}\Z")
_VERSION = re.compile(r"v\.([1-9][0-9]{0,18})\.html\Z")
_TEMP = re.compile(r"\.tmp\.[0-9a-f]{16}\Z")
_META_MAX = 1024
DAMAGED = '"%s" is damaged: send /tapglass delete %s'
FULL = "Not saved: 100 pages are stored, the limit. The user can remove one with /tapglass delete NAME."
_LIMIT = 100
_KEEP = 10
_HOUR = 3600
_LOCK = threading.Lock()                 # the one lock over every write


class StoreLimit(Exception):
    """A new name was refused at the limit of 100. The message is the reply, literally."""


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
    """Read a regular file following no link, with private-file fstat checks."""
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


def _prepare(name, html):
    """The checks save makes before any path is built: the name and the text."""
    _check_name(name)
    if not isinstance(html, str):
        raise core.PageError("page must be text")
    try:
        data = html.encode("utf-8")
    except UnicodeEncodeError:
        raise core.PageError("page must be UTF-8 text") from None
    if not 1 <= len(data) <= core.PAGE_MAX:
        raise core.PageError("page size out of range")
    return data


def _count_entries(artifacts, uid):
    """How many entries of artifacts/ are the calling user's artifacts, damaged ones included.

    Only entries named a.<uid>.<name> with a valid name count; anything else is ignored."""
    try:
        entries = os.listdir(artifacts)
    except OSError:
        return 0
    head = "a.%d." % uid
    return sum(1 for e in entries if e.startswith(head) and name_ok(e[len(head):]))


def _trim(folder, n):
    """Remove versions beyond the newest 10; a failure here never fails the save."""
    try:
        entries = os.listdir(folder)
    except OSError:
        return
    for entry in entries:
        m = _VERSION.fullmatch(entry)
        if m is not None and int(m.group(1)) <= n - _KEEP:
            core._unlink_quietly(os.path.join(folder, entry))


def _remove_tree(path):
    """Remove a directory tree without ever following a link."""
    try:
        names = os.listdir(path)
    except OSError:
        core._unlink_quietly(path)
        return
    for entry in names:
        child = os.path.join(path, entry)
        try:
            st = os.lstat(child)
        except OSError:
            continue
        if stat.S_ISDIR(st.st_mode):
            _remove_tree(child)
        else:
            core._unlink_quietly(child)
    try:
        os.rmdir(path)
    except OSError:
        pass


def _sweep(directory):
    """Remove temp entries older than one hour; a failure here never fails the save."""
    try:
        entries = os.listdir(directory)
    except OSError:
        return
    now = time.time()
    for entry in entries:
        if _TEMP.fullmatch(entry) is None:
            continue
        path = os.path.join(directory, entry)
        try:
            st = os.lstat(path)
        except OSError:
            continue
        if now - st.st_mtime < _HOUR:
            continue
        if stat.S_ISDIR(st.st_mode):
            _remove_tree(path)
        else:
            core._unlink_quietly(path)


def _store(home, uid, name, data, capped):
    """The locked write: html becomes the next version; returns (version, whether the text was already current).

    Everything is decided here, under the one lock: whether the name is new at the limit of 100
    (when `capped`, which the tool path sets) and whether the text equals the current one.
    So two concurrent calls cannot pass the limit or misreport."""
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
                if not os.path.lexists(folder):
                    if capped and _count_entries(artifacts, uid) >= _LIMIT:
                        raise StoreLimit(FULL)
                    tmp_dir = os.path.join(artifacts, ".tmp." + secrets.token_hex(8))
                    os.mkdir(tmp_dir, 0o700)
                    _write_private(os.path.join(tmp_dir, "artifact.json"),
                                   json.dumps({"v": 1, "key": secrets.token_hex(16)}).encode("utf-8"))
                    _write_private(os.path.join(tmp_dir, "v.1.html"), data)
                    os.rename(tmp_dir, folder)
                    tmp_dir = None
                    _sweep(artifacts)
                    return (1, False)
                try:
                    _check_dir(folder, create=False)
                except core.PageError:
                    raise _damaged(name) from None
                _meta(folder, name)
                n = _current(folder, name)
                current = _read_version(folder, name, n)
                if current == data:
                    _trim(folder, n)
                    _sweep(artifacts)
                    _sweep(folder)
                    return (n, True)
                m = n + 1
                tmp_file = os.path.join(folder, ".tmp." + secrets.token_hex(8))
                _write_private(tmp_file, data)
                os.replace(tmp_file, os.path.join(folder, "v.%d.html" % m))
                tmp_file = None
                _trim(folder, m)
                _sweep(artifacts)
                _sweep(folder)
                return (m, False)
            finally:
                if tmp_file is not None:
                    core._unlink_quietly(tmp_file)
                if tmp_dir is not None:
                    _discard_dir(tmp_dir)
    except OSError as e:
        raise core.PageError(type(e).__name__) from None


def save(home, uid, name, html):
    """Store html as the next version of the artifact and return the new version number."""
    data = _prepare(name, html)
    return _store(home, uid, name, data, capped=False)[0]


def put(home, uid, name, html):
    """The tool's write: like save, and a new name is refused at the limit of 100 with FULL.

    Returns (version, whether the text was already current)."""
    data = _prepare(name, html)
    return _store(home, uid, name, data, capped=True)


def name_ok(name):
    """Whether name follows the store's artifact-name rule."""
    try:
        _check_name(name)
    except core.PageError:
        return False
    return True


def _locate(home, uid, name):
    """The folder path, with tap and artifacts checked as read() checks them. Reads create nothing."""
    _check_name(name)
    tap = os.path.join(home, "tapglass")
    folder = os.path.join(tap, "artifacts", "a.%d.%s" % (uid, name))
    _check_dir(tap, create=False)
    _check_dir(os.path.join(tap, "artifacts"), create=False)
    return folder


def _open_folder(home, uid, name):
    """The artifact's folder with its safety checks: a present but unsafe folder is damaged."""
    folder = _locate(home, uid, name)
    if os.path.lexists(folder):
        try:
            _check_dir(folder, create=False)
        except core.PageError:
            raise _damaged(name) from None
    else:
        _check_dir(folder, create=False)
    return folder


def key(home, uid, name):
    """The artifact's stored key, or PageError when it is damaged. Reads create nothing."""
    return _meta(_open_folder(home, uid, name), name)


def version_path(home, uid, name, n):
    """Version n's file path, or PageError when the artifact is damaged."""
    if not isinstance(n, int) or isinstance(n, bool) or n < 1:
        raise core.PageError("bad version number")
    return os.path.join(_open_folder(home, uid, name), "v.%d.html" % n)


def current(home, uid, name):
    """(n, path) of the artifact's current version, or PageError when it is damaged. Reads create nothing."""
    folder = _open_folder(home, uid, name)
    n = _current(folder, name)
    return n, os.path.join(folder, "v.%d.html" % n)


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


def versions(home, uid, name):
    """(entries, current n): entries are (n, mtime) of the readable version files, ordered by
    version number descending; a version that is not a readable page is left out.
    PageError when the artifact is damaged. Reads create nothing."""
    folder = _open_folder(home, uid, name)
    _meta(folder, name)
    current = _current(folder, name)
    _read_version(folder, name, current)
    entries = []
    for entry in os.listdir(folder):
        m = _VERSION.fullmatch(entry)
        if m is None:
            continue
        n = int(m.group(1))
        path = os.path.join(folder, entry)
        try:
            _safe_read(path, core.PAGE_MAX)
            when = os.lstat(path).st_mtime
        except (core.PageError, OSError):
            continue
        entries.append((n, when))
    entries.sort(key=lambda item: -item[0])
    return entries, current


def restore(home, uid, name, n):
    """Version n's bytes as a new version: (new_n, whether it already was the current text).

    Version n is read first, then written under the lock, so nothing is lost and "newest wins" stays true."""
    if not isinstance(n, int) or isinstance(n, bool) or n < 1:
        raise core.PageError("no version")
    folder = _open_folder(home, uid, name)
    tmp_file = None
    with _LOCK:
        try:
            try:
                _check_dir(folder, create=False)
            except core.PageError:
                raise _damaged(name) from None
            _meta(folder, name)
            current = _current(folder, name)
            try:
                data = _safe_read(os.path.join(folder, "v.%d.html" % n), core.PAGE_MAX)
            except core.PageError:
                raise core.PageError("no version") from None
            if data == _read_version(folder, name, current):
                _trim(folder, current)
                _sweep(folder)
                return (current, True)
            tmp_file = os.path.join(folder, ".tmp." + secrets.token_hex(8))
            _write_private(tmp_file, data)
            os.replace(tmp_file, os.path.join(folder, "v.%d.html" % (current + 1)))
            tmp_file = None
            m = current + 1
            _trim(folder, m)
            _sweep(folder)
            return (m, False)
        except OSError as e:
            raise core.PageError(type(e).__name__) from None
        finally:
            if tmp_file is not None:
                core._unlink_quietly(tmp_file)


def _remove_entry(path):
    """Remove a file, link or tree at path without ever following a link at path itself."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return
    if stat.S_ISDIR(st.st_mode):
        shutil.rmtree(path)
    else:
        os.unlink(path)


def delete(home, uid, name):
    """Take the artifact away: rename its folder into artifacts/ as .tmp.<hex>, then remove it,
    never following a link at the top. Returns (how many v.<n>.html entries it had, the path left
    when the removal failed). The rename alone frees the name and kills the buttons;
    a failing rename raises OSError."""
    folder = None
    count = 0
    with _LOCK:
        folder = _locate(home, uid, name)
        try:
            st = os.lstat(folder)
        except OSError:
            raise core.PageError("absent") from None
        if stat.S_ISDIR(st.st_mode) and not os.path.islink(folder):
            try:
                count = sum(1 for e in os.listdir(folder) if _VERSION.fullmatch(e) is not None)
            except OSError:
                count = 0
        tmp = os.path.join(os.path.dirname(folder), ".tmp." + secrets.token_hex(8))
        os.rename(folder, tmp)
        try:
            _remove_entry(tmp)
            leftover = None
        except OSError:
            leftover = tmp
        _sweep(os.path.dirname(folder))
    return (count, leftover)


def read(home, uid, name, key):
    """The artifact's current version, or PageError. Reads create nothing."""
    if not isinstance(key, str):
        raise core.PageError("bad artifact key")
    folder = _open_folder(home, uid, name)
    stored_key = _meta(folder, name)
    if not hmac.compare_digest(stored_key.encode("ascii"), key.encode("utf-8", "strict")):
        raise core.PageError("wrong artifact key")
    return _read_version(folder, name, _current(folder, name))


def _menu_key(path):
    """The stored menu key, or None when the file counts as absent. Never writes."""
    try:
        raw = _safe_read(path, _META_MAX)
    except core.PageError:
        return None
    try:
        d = json.loads(raw.decode("utf-8", "strict"))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(d, dict) or set(d) != {"v", "key"} or type(d["v"]) is not int or d["v"] != 1 \
            or not isinstance(d["key"], str) or _KEY.fullmatch(d["key"]) is None:
        return None
    return d["key"]


def menu_on(home):
    """The menu key: the stored one, or a new one written as {"v":1,"key":"<32 hex>"} at 0600."""
    tap = os.path.join(home, "tapglass")
    path = os.path.join(tap, "menu.json")
    with _LOCK:
        try:
            _check_dir(tap, create=True)
            stored = _menu_key(path)
            if stored is not None:
                flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NONBLOCK", 0)
                try:
                    fd = os.open(path, flags)
                except OSError as e:
                    raise core.PageError(type(e).__name__) from None
                try:
                    st = os.fstat(fd)
                    if os.name == "posix" and stat.S_IMODE(st.st_mode) & 0o077:
                        os.chmod(fd, 0o600)
                except OSError as e:
                    raise core.PageError(type(e).__name__) from None
                finally:
                    os.close(fd)
                return stored
            try:
                st = os.lstat(path)
            except FileNotFoundError:
                st = None
            except OSError as e:
                raise core.PageError(type(e).__name__) from None
            if st is not None and stat.S_ISDIR(st.st_mode):
                raise core.PageError("menu.json is a folder")
            if st is not None and not core._unlink_quietly(path):
                raise core.PageError("cannot remove the old menu file")
            key = secrets.token_hex(16)
            _write_private(path, ('{"v":1,"key":"%s"}' % key).encode("ascii"))
            return key
        except OSError as e:
            raise core.PageError(type(e).__name__) from None


def pages(home, uid, menu_key):
    """The caller's pages for the menu: {"name", "key", "date"}, damaged first, then newest first.

    PageError when the menu file is absent or damaged or the key is wrong; it reads no page then."""
    if not isinstance(menu_key, str):
        raise core.PageError("bad menu key")
    tap = os.path.join(home, "tapglass")
    _check_dir(tap, create=False)
    path = os.path.join(tap, "menu.json")
    stored = _menu_key(path)
    if stored is None:
        raise core.PageError("no usable menu file")
    if not hmac.compare_digest(stored.encode("ascii"), menu_key.encode("utf-8", "strict")):
        raise core.PageError("wrong menu key")
    found = []
    for name, damaged, date in artifacts(home, uid):
        if damaged:
            found.append({"name": name, "key": None, "date": 0})
            continue
        try:
            k = key(home, uid, name)
        except core.PageError:
            continue
        found.append({"name": name, "key": k, "date": int(date)})
    found.sort(key=lambda p: (0, p["name"]) if p["key"] is None else (1, -p["date"], p["name"]))
    return found
