"""The app's log, for a report to support: $XDG_STATE_HOME/lovearound/log.txt
(~/.local/state/lovearound/ by default, as the XDG base directory spec puts
state that is not worth a backup).

- The app rotates its own file: past 512 KB log.txt becomes log.1.txt (one
  older file is kept, so about 1 MB in all); at start, a log file nobody has
  written to for 14 days is deleted, and that is logged.
- A line: local time with its UTC offset, the pid, the thread and area, the
  message. Written and flushed line by line, so a crash keeps the tail.
- Never: refresh, ID or device tokens, Authorization headers, request or
  response bodies, invite codes in full (code() keeps 3 characters), contact
  or device names. Email and uid are logged: support needs them.

Imports nothing from gi: it runs before GTK is known to work. Until setup() is
called (tests, a bare import) nothing is written.
"""
import datetime
import os
import sys
import threading
import time
import traceback
import urllib.parse

NAME = "log.txt"
OLD = "log.1.txt"
MAX_BYTES = 512 * 1024
KEEP_DAYS = 14

_lock = threading.RLock()
_file = None
_dir = None
_echo = False
# Called with the new file after a rotation (faulthandler is pointed at it).
_on_rotate = []


def state_dir(environ=None):
    """$XDG_STATE_HOME/lovearound; a relative XDG_STATE_HOME is invalid by the spec and ignored."""
    env = os.environ if environ is None else environ
    base = env.get("XDG_STATE_HOME") or ""
    if not os.path.isabs(base):
        base = os.path.join(env.get("HOME") or os.path.expanduser("~"), ".local", "state")
    return os.path.join(base, "lovearound")


def setup(directory=None, echo=None):
    """Opens the log for this process. Returns its path, or None when the folder
    can't be written (the app goes on, logging to stderr only)."""
    global _file, _dir, _echo
    with _lock:
        _echo = sys.stderr is not None and sys.stderr.isatty() if echo is None else echo
        _dir = directory or state_dir()
        try:
            os.makedirs(_dir, exist_ok=True)
            removed = cleanup(_dir)
            _file = _open()
        except OSError as error:
            _file = None
            _stderr("lovearound: can't write the log in %s: %s\n" % (_dir, error))
            return None
    for name in removed:
        info("log", "deleted %s: not written for %d days" % (name, KEEP_DAYS))
    return path()


def close():
    global _file
    with _lock:
        if _file is not None:
            try:
                _file.close()
            except OSError:
                pass
            _file = None


def path():
    return os.path.join(_dir, NAME) if _dir else None


def old_path():
    return os.path.join(_dir, OLD) if _dir else None


def stream():
    """The open log file, for faulthandler; None when there is none."""
    return _file


def on_rotate(callback):
    _on_rotate.append(callback)


def cleanup(directory, now=None, days=KEEP_DAYS):
    """Deletes log*.txt in `directory` last written more than `days` ago; their names."""
    now = time.time() if now is None else now
    removed = []
    try:
        names = os.listdir(directory)
    except OSError:
        return removed
    for name in sorted(names):
        if not (name.startswith("log") and name.endswith(".txt")):
            continue
        full = os.path.join(directory, name)
        try:
            if now - os.path.getmtime(full) > days * 86400:
                os.remove(full)
                removed.append(name)
        except OSError:
            pass
    return removed


def _open():
    return open(os.path.join(_dir, NAME), "a", encoding="utf-8", errors="replace", buffering=1)


def _rotate_if_needed():
    """log.txt → log.1.txt once it is past MAX_BYTES. Called with the lock held."""
    global _file
    try:
        if _file.tell() < MAX_BYTES:
            return
        os.replace(os.path.join(_dir, NAME), os.path.join(_dir, OLD))
        fresh = _open()
    except OSError:
        return
    old, _file = _file, fresh
    # faulthandler holds the old file: pointed at the new one before that one closes.
    for callback in _on_rotate:
        try:
            callback(fresh)
        except Exception:  # noqa: BLE001 - a log must not take the app down
            pass
    try:
        old.close()
    except OSError:
        pass


def stamp(now=None):
    """2026-12-11 14:03:22.517 +0100"""
    now = (now or datetime.datetime.now()).astimezone()
    return now.strftime("%Y-%m-%d %H:%M:%S.") + "%03d" % (now.microsecond // 1000) + now.strftime(" %z")


def format_line(area, message, now=None, pid=None, thread=None):
    if thread is None:
        current = threading.current_thread()
        thread = "main" if current is threading.main_thread() else current.name
    text = str(message).replace("\r", "")
    # A traceback's lines stay readable, each under the line it belongs to.
    text = text.rstrip("\n").replace("\n", "\n    ")
    return "%s [%d] %s/%s: %s\n" % (stamp(now), os.getpid() if pid is None else pid, thread, area, text)


def _stderr(text):
    try:
        if sys.stderr is not None:
            sys.stderr.write(text)
            sys.stderr.flush()
    except (OSError, ValueError):
        pass


def write(area, message):
    line = format_line(area, message)
    with _lock:
        if _file is not None:
            try:
                _rotate_if_needed()
                _file.write(line)
                _file.flush()
            except (OSError, ValueError):
                pass
        if _echo:
            _stderr(line)


def info(area, message):
    write(area, message)


def warning(area, message):
    write(area, "warning: " + str(message))


def error(area, message, exc=None):
    """`exc`: an exception whose traceback goes into the log too."""
    if exc is not None:
        message = "%s\n%s" % (message, "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)))
    write(area, "error: " + str(message))


def enabled():
    return _file is not None or _echo


# ---- what may be logged ---------------------------------------------------------------

def code(text):
    """An invite code, or anything like a secret, as its first 3 characters."""
    text = str(text or "")
    return text[:3] + "…" if len(text) > 3 else text


def length(text):
    """Free text as its length only."""
    return "<%d chars>" % len(text or "")


def link(url):
    """A lovearound:// (or needed://) link without what it carries: a sign-in
    link's sealed session or token, an invite code past 3 characters."""
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return "<a link>"
    if parts.netloc == "add":
        return "%s://add/%s" % (parts.scheme, code(parts.path.strip("/")))
    keys = sorted(k for k, _ in urllib.parse.parse_qsl(parts.query))
    return "%s://%s%s" % (parts.scheme, parts.netloc, " (%s)" % ", ".join(keys) if keys else "")


def args(argv):
    """The command line with its links shortened by link()."""
    out = []
    for arg in argv:
        out.append(link(arg) if "://" in arg and not arg.startswith("-") else arg)
    return " ".join(out)
