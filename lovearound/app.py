"""Love Around's start: the log and the crash handler first, then the app
(application.py), or with --crashed only the crash window (ui/crashwindow.py).
Imports nothing from gi at the top: a missing library must still end in a
message and a line in the log, not a bare traceback."""
import json
import os
import platform
import sys

from . import config, crash, log
from .report import os_name


def main(argv=None):
    argv = list(sys.argv if argv is None else argv)
    crashed = "--crashed" in argv
    log.setup()
    log.info("app", "start: Love Around %s, %s, Linux %s %s, Python %s; args: %s" % (
        config.VERSION, os_name(), platform.release(), platform.machine(), platform.python_version(),
        log.args(argv[1:]) or "(none)"))
    crash.install("crashed" if crashed else "app")
    try:
        return _run(argv, crashed)
    except SystemExit:
        raise
    except BaseException:  # noqa: BLE001 - this is the handler of last resort
        crash.fatal(*sys.exc_info(), where="in the main loop" if crash.ready else "while starting")


def _language():
    """The language picked in Settings, read without making settings.json: the
    app's first launch is known by that file not being there yet."""
    try:
        with open(os.path.join(config.config_dir(), "settings.json"), encoding="utf-8") as f:
            value = json.load(f).get("language")
        return value if isinstance(value, str) else ""
    except (OSError, ValueError, AttributeError):
        return ""


def _run(argv, crashed):
    from . import STARTUP_ERROR, i18n
    i18n.set_language(_language())
    if STARTUP_ERROR is not None:
        # No GTK to show anything with, the crash window included.
        log.error("app", "a library is missing: %s" % STARTUP_ERROR)
        crash.native_message(crash.startup_failed_text())
        return 1
    if crashed:
        from .ui import crashwindow
        return crashwindow.run(argv)
    if "--background" in argv and crash.in_loop():
        log.warning("app", "exit: %d crashes in %d minutes; not starting at login" % (
            crash.LOOP_CRASHES, crash.LOOP_SECONDS // 60))
        return 0
    from .application import App
    app = App()
    status = app.run(argv)
    if not app.primary:
        log.info("app", "exit: handed over to the running Love Around, status %d" % status)
    else:
        crash.mark_stopped()
        log.info("app", "exit: done (%s), status %d" % (app.exit_reason or "the main loop ended", status))
    return status


if __name__ == "__main__":
    sys.exit(main())
