"""The report for support: one file, LoveAround-YYYY-MM-DD-HHMM.txt in
~/.cache/lovearound/. A header (app version, OS, architecture, desktop,
locale, local time with its UTC offset, the account, the user's own words if
any), then the older log file, then the current one. Reports older than a day
are deleted at start. Imports nothing from gi."""
import datetime
import glob
import locale
import os
import platform
import sys
import time

from . import config, i18n, log
from .i18n import tr

KEEP_SECONDS = 24 * 60 * 60
PATTERN = "LoveAround-*.txt"


def folder():
    return config.cache_dir()


def os_name(path="/etc/os-release"):
    """"Ubuntu 24.04.1 LTS", from os-release; "Linux" when it says nothing."""
    for candidate in (path, "/usr/lib/os-release"):
        try:
            with open(candidate, encoding="utf-8") as f:
                for line in f:
                    if line.startswith("PRETTY_NAME="):
                        name = line.split("=", 1)[1].strip().strip('"').strip("'")
                        if name:
                            return name
        except OSError:
            continue
    return "Linux"


def desktop(environ=None):
    env = os.environ if environ is None else environ
    name = env.get("XDG_CURRENT_DESKTOP") or env.get("DESKTOP_SESSION") or "?"
    return "%s (%s)" % (name, env.get("XDG_SESSION_TYPE") or ("wayland" if env.get("WAYLAND_DISPLAY") else "x11"))


def file_name(now=None):
    return (now or datetime.datetime.now()).strftime("LoveAround-%Y-%m-%d-%H%M.txt")


def header(user_text=None, account=None, crash=None, extra=None, now=None):
    now = (now or datetime.datetime.now()).astimezone()
    try:
        loc = ".".join(filter(None, locale.getlocale())) or os.environ.get("LANG") or "C"
    except ValueError:
        loc = os.environ.get("LANG") or "C"
    lines = [
        "Love Around support report",
        "App: Love Around %s (linux)" % config.VERSION,
        "OS: %s, Linux %s" % (os_name(), platform.release()),
        "Arch: %s" % platform.machine(),
        "Desktop: %s" % desktop(),
        "Python: %s" % platform.python_version(),
        "Locale: %s, app language %s" % (loc, i18n.language()),
        "Time: %s (UTC%s)" % (now.strftime("%Y-%m-%d %H:%M:%S"), now.strftime("%z")),
    ]
    for key, value in (extra or {}).items():
        lines.append("%s: %s" % (key, value))
    if account:
        lines.append("Account: %s" % account)
    if crash:
        lines.append("Crash: %s" % crash)
    text = (user_text or "").strip()
    if text:
        lines += ["", "What happened, in the user's words:", text]
    return "\n".join(lines) + "\n"


def _log_part(path):
    name = os.path.basename(path or "") or "log"
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            body = f.read()
    except (OSError, TypeError):
        body = "(none)\n"
    return "\n===== %s =====\n%s" % (name, body if body.endswith("\n") else body + "\n")


def build(user_text=None, account=None, crash=None, extra=None, directory=None, now=None):
    """Writes the report; its path. OSError when the folder can't be written."""
    directory = directory or folder()
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, file_name(now))
    tmp = path + ".part"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(header(user_text, account, crash, extra, now))
        f.write(_log_part(log.old_path()))
        f.write(_log_part(log.path()))
    os.replace(tmp, path)
    log.info("report", "made %s, %d KB%s" % (os.path.basename(path), size_kb(path),
                                            ", with the user's text " + log.length(user_text) if user_text else ""))
    return path


def cleanup(directory=None, now=None):
    """Deletes reports older than a day; their names."""
    now = time.time() if now is None else now
    removed = []
    for path in glob.glob(os.path.join(directory or folder(), PATTERN)):
        try:
            if now - os.path.getmtime(path) > KEEP_SECONDS:
                os.remove(path)
                removed.append(os.path.basename(path))
        except OSError:
            pass
    if removed:
        log.info("report", "deleted old reports: " + ", ".join(removed))
    return removed


def size_kb(path):
    try:
        return max(1, int(round(os.path.getsize(path) / 1024)))
    except OSError:
        return 0


def size_text(path):
    return tr("{n} КБ", n=size_kb(path))


def describe(path):
    """«LoveAround-2026-12-11-1403.txt · 48 КБ · журнал работы, версия, Ubuntu 24.04»"""
    return " · ".join((os.path.basename(path), size_text(path), tr("журнал работы, версия, {os}", os=os_name())))


if __name__ == "__main__":  # pragma: no cover - by hand: python3 -m lovearound.report
    log.setup()
    print(build(" ".join(sys.argv[1:]) or None))
