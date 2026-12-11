"""Never vanish silently.

- An uncaught exception while the app starts (do_startup and the first command
  line: the app would run half made, without its tray or windows), or one that
  gets out of the main loop, is fatal: its traceback goes to the log, then
  `lovearound --crashed` starts detached (no single instance, no tray, no
  network, only the crash window) and this process exits.
- Once the app is up, an exception in a GLib/GTK callback is not fatal:
  PyGObject hands it to sys.excepthook and goes on, so it is logged in full,
  without a window (the same one again within a minute is counted, not
  repeated). So is an exception that ends a thread.
- Native crashes (a segfault in a library) can't run Python: faulthandler
  writes the Python stack of every thread into the log, and the next start
  finds the run that ended that way (running.json is still there) and shows
  the crash window, "…в прошлый раз".
- Loop guard: 3 crashes within 10 minutes and the window offers no
  «Запустить снова», and a start at login (--background) doesn't start.

Imports nothing from gi: it has to work when GTK doesn't.
"""
import faulthandler
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import traceback

from . import config, log

LOOP_CRASHES = 3
LOOP_SECONDS = 600
CRASH_FILE = "crash.json"
RUNNING_FILE = "running.json"
# What faulthandler writes first on a native crash.
FATAL_MARK = "Fatal Python error"
REPEAT_SECONDS = 60

# Set once the app is up: an exception in a callback from then on is not fatal.
ready = False
# "app" or "crashed": the crash window itself never starts another one.
mode = "app"
_fatal_now = False
_seen = {}

# For tests: what starts a process and what ends this one.
spawn = subprocess.Popen
exit_now = os._exit


def install(role="app"):
    global mode
    mode = role
    sys.excepthook = excepthook
    threading.excepthook = thread_hook
    stream = log.stream()
    if stream is not None:
        faulthandler.enable(file=stream, all_threads=True)
        log.on_rotate(lambda fresh: faulthandler.enable(file=fresh, all_threads=True))


# ---- uncaught exceptions ----------------------------------------------------------------

def _where(tb):
    frames = traceback.extract_tb(tb) if tb else []
    if not frames:
        return ""
    last = frames[-1]
    return "%s:%d in %s" % (os.path.basename(last.filename), last.lineno, last.name)


def reason(kind, value, tb):
    """One line for the crash window's «Подробности»."""
    text = "".join(traceback.format_exception_only(kind, value)).strip().splitlines()
    first = text[-1] if text else kind.__name__
    where = _where(tb)
    return "%s (%s, %s)" % (first, where, threading.current_thread().name) if where else first


def excepthook(kind, value, tb):
    if issubclass(kind, KeyboardInterrupt):
        log.info("app", "exit: interrupted (Ctrl+C)")
        exit_now(130)
        return
    if ready:
        _not_fatal("uncaught in a callback; the app goes on", kind, value, tb)
    else:
        fatal(kind, value, tb, "while starting" if mode == "app" else "in the crash window")


def thread_hook(args):
    if args.exc_type is SystemExit:
        return
    name = args.thread.name if args.thread is not None else "?"
    _not_fatal("uncaught in thread %s; the app goes on" % name, args.exc_type, args.exc_value, args.exc_traceback)


def _not_fatal(what, kind, value, tb):
    key = (kind.__name__, _where(tb))
    now = time.monotonic()
    first, count = _seen.get(key, (None, 0))
    if first is not None and now - first < REPEAT_SECONDS:
        _seen[key] = (first, count + 1)
        if count + 1 in (2, 10, 100, 1000):
            log.error("error", "%s: the same %s at %s again, %d times in a minute" % (what, key[0], key[1], count + 1))
        return
    _seen[key] = (now, 1)
    log.error("error", what + ":\n" + "".join(traceback.format_exception(kind, value, tb)))


def fatal(kind, value, tb, where):
    """Logs, starts the crash window, ends this process. Never returns."""
    global _fatal_now
    if _fatal_now:
        exit_now(70)
        return
    _fatal_now = True
    try:
        log.error("crash", "fatal error %s, Love Around closes:\n%s"
                  % (where, "".join(traceback.format_exception(kind, value, tb))))
        line = reason(kind, value, tb)
        if mode == "app":
            record(line)
            mark_stopped()
            show_crash_window()
        else:
            native_message(startup_failed_text())
    except Exception:  # noqa: BLE001 - nothing more can be done here
        pass
    finally:
        exit_now(70)


# ---- crashes on record and the loop guard -----------------------------------------------

def _state(name):
    return os.path.join(log.state_dir(), name)


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            value = json.load(f)
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json(path, value):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(value, f)
        os.replace(tmp, path)
    except OSError as error:
        log.warning("crash", "can't write %s: %s" % (os.path.basename(path), error))


def record(line, now=None, previous=False):
    """A crash, for the window («Подробности») and the loop guard."""
    now = time.time() if now is None else now
    path = _state(CRASH_FILE)
    data = _read_json(path)
    times = [t for t in data.get("crashes") or [] if isinstance(t, (int, float))][-9:] + [now]
    _write_json(path, {"crashes": times, "last": {"time": now, "reason": line, "version": config.VERSION,
                                                   "previous": previous}})


def last_crash():
    return _read_json(_state(CRASH_FILE)).get("last") or {}


def in_loop(now=None):
    """3 crashes within the last 10 minutes."""
    now = time.time() if now is None else now
    times = _read_json(_state(CRASH_FILE)).get("crashes") or []
    return sum(1 for t in times if isinstance(t, (int, float)) and 0 <= now - t <= LOOP_SECONDS) >= LOOP_CRASHES


# ---- the crash window -------------------------------------------------------------------

def crash_window_command(previous=False):
    return config.self_command() + ["--crashed"] + (["--previous"] if previous else [])


def show_crash_window(previous=False):
    command = crash_window_command(previous)
    try:
        spawn(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
              start_new_session=True, close_fds=True)
        log.info("crash", "started the crash window: " + " ".join(command))
        return True
    except OSError as error:
        log.error("crash", "can't start the crash window: %s" % error)
        native_message(startup_failed_text())
        return False


def startup_failed_text():
    from .i18n import tr
    return tr("Love Around не смог запуститься. Что случилось, записано в журнал: {path}",
              path=log.path() or log.state_dir())


def native_message(text):
    """No GTK to show a window with: the desktop's own dialog, or a notification, or stderr."""
    for command in (["zenity", "--error", "--title=Love Around", "--no-markup", "--text=" + text],
                    ["kdialog", "--title", "Love Around", "--error", text],
                    ["notify-send", "--app-name=Love Around", "Love Around", text]):
        if shutil.which(command[0]):
            try:
                spawn(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                      start_new_session=True)
                log.info("crash", "said so with " + command[0])
                return command[0]
            except OSError:
                continue
    try:
        sys.stderr.write("lovearound: " + text + "\n")
    except (OSError, ValueError, AttributeError):
        pass
    return None


# ---- a run that ended without a word ----------------------------------------------------

def mark_running():
    _write_json(_state(RUNNING_FILE), {"pid": os.getpid(), "started": time.time(), "version": config.VERSION})


def mark_stopped():
    try:
        os.remove(_state(RUNNING_FILE))
    except OSError:
        pass


def _alive_lovearound(pid):
    try:
        with open("/proc/%d/cmdline" % pid, "rb") as f:
            return b"lovearound" in f.read()
    except OSError:
        return False


def _read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except (OSError, TypeError):
        return ""


def native_crash_after(text, pid):
    """The first lines faulthandler wrote after the last start of `pid` in `text`, or None."""
    start = text.rfind("[%d] main/app: start" % pid)
    if start < 0:
        return None
    at = text.find(FATAL_MARK, start)
    if at < 0:
        return None
    lines = [line.strip() for line in text[at:].splitlines() if line.strip()]
    # The crashing thread's innermost frame; faulthandler lists the other threads first.
    current = next((i for i, line in enumerate(lines) if line.startswith("Current thread ")), 0)
    where = next((line for line in lines[current + 1:] if line.startswith("File ")), "")
    return lines[0] + (" (" + where + ")" if where else "")


def check_previous_run():
    """At the start of the app (the primary instance only): did the last run end
    without a word? A native crash shows the crash window; a kill only a log line."""
    running = _read_json(_state(RUNNING_FILE))
    pid = running.get("pid")
    if not isinstance(pid, int) or pid == os.getpid():
        return None
    if _alive_lovearound(pid):
        log.info("app", "another Love Around (pid %d) is still running here" % pid)
        return None
    line = native_crash_after(_read(log.old_path()) + _read(log.path()), pid)
    mark_stopped()
    if line is None:
        log.info("app", "the last run (pid %d) ended without an exit: killed, logged out or the computer went off"
                 % pid)
        return None
    log.error("crash", "the last run (pid %d) crashed: %s" % (pid, line))
    record(line, previous=True)
    show_crash_window(previous=True)
    return line
