"""The log, the report, the crash handler and the loop guard; the file on the
clipboard and the crash window where there is a display (Xvfb)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

from lovearound import config, crash, i18n, log, report
from tests import until

i18n.set_language("ru")


class Isolated(unittest.TestCase):
    """XDG_STATE_HOME and XDG_CACHE_HOME in a temporary folder, the log open there."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        env = {"XDG_STATE_HOME": os.path.join(self.tmp, "state"), "XDG_CACHE_HOME": os.path.join(self.tmp, "cache"),
               "XDG_CONFIG_HOME": os.path.join(self.tmp, "config")}
        patch = mock.patch.dict(os.environ, env)
        patch.start()
        self.addCleanup(patch.stop)
        self.state = os.path.join(env["XDG_STATE_HOME"], "lovearound")
        log.setup(echo=False)
        self.addCleanup(self._close)
        # app.main() sets the language from the settings.
        self.addCleanup(i18n.set_language, "ru")

    def _close(self):
        log.close()
        log._dir = None
        log._on_rotate.clear()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def text(self, name=log.NAME):
        with open(os.path.join(self.state, name), encoding="utf-8") as f:
            return f.read()


class LogTest(Isolated):
    def test_the_folder_follows_xdg(self):
        self.assertEqual(log.state_dir({"XDG_STATE_HOME": "/s", "HOME": "/h"}), "/s/lovearound")
        self.assertEqual(log.state_dir({"HOME": "/h"}), "/h/.local/state/lovearound")
        # A relative one is invalid by the spec.
        self.assertEqual(log.state_dir({"XDG_STATE_HOME": "rel", "HOME": "/h"}), "/h/.local/state/lovearound")
        self.assertEqual(log.path(), os.path.join(self.state, "log.txt"))

    def test_a_line(self):
        log.info("stream", "connected")
        line = self.text().splitlines()[-1]
        # 2026-12-11 14:03:22.517 +0100 [123] main/stream: connected
        self.assertRegex(line, r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3} [+-]\d{4} \[%d\] main/stream: connected$"
                         % os.getpid())
        done = threading.Event()
        threading.Thread(target=lambda: (log.warning("api", "slow"), done.set()), name="worker").start()
        done.wait(2)
        self.assertIn("worker/api: warning: slow", self.text())

    def test_written_at_once(self):
        log.info("app", "tail")
        # Another reader sees it without a close or flush by the test.
        with open(log.path(), encoding="utf-8") as f:
            self.assertIn("tail", f.read())

    def test_a_traceback_stays_under_its_line(self):
        try:
            raise ValueError("boom")
        except ValueError as error:
            log.error("task", "failed", error)
        text = self.text()
        self.assertIn("error: failed\n    Traceback (most recent call last):", text)
        self.assertIn("    ValueError: boom", text)

    def test_rotates_at_512_kb_keeping_one(self):
        rotated = []
        log.on_rotate(rotated.append)
        line = "x" * 1000
        for _ in range(600):
            log.info("fill", line)
        self.assertTrue(os.path.exists(os.path.join(self.state, "log.1.txt")))
        self.assertLess(os.path.getsize(log.path()), log.MAX_BYTES)
        self.assertEqual(len(rotated), 1)
        for _ in range(600):
            log.info("fill", line)
        names = sorted(n for n in os.listdir(self.state) if n.startswith("log"))
        self.assertEqual(names, ["log.1.txt", "log.txt"])
        self.assertLessEqual(os.path.getsize(os.path.join(self.state, "log.1.txt")), log.MAX_BYTES + 2000)

    def test_old_files_go_at_start(self):
        old = os.path.join(self.state, "log.1.txt")
        with open(old, "w") as f:
            f.write("old\n")
        fifteen_days = time.time() - 15 * 86400
        os.utime(old, (fifteen_days, fifteen_days))
        log.close()
        log.setup(echo=False)
        self.assertFalse(os.path.exists(old))
        self.assertIn("deleted log.1.txt: not written for 14 days", self.text())

    def test_what_is_never_logged(self):
        # A sign-in link carries the session (sealed, or the refresh token in the clear).
        self.assertEqual(log.link("lovearound://signin?state=S&epk=E&box=B"), "lovearound://signin (box, epk, state)")
        self.assertEqual(log.link("needed://signin?state=S&uid=u&rt=SECRET"), "needed://signin (rt, state, uid)")
        self.assertEqual(log.link("lovearound://add/GSSV7-A33HN"), "lovearound://add/GSS…")
        self.assertEqual(log.args(["--background", "lovearound://add/GSSV7-A33HN"]),
                         "--background lovearound://add/GSS…")
        self.assertEqual(log.length("Мама"), "<4 chars>")


class ReportTest(Isolated):
    def test_one_file_with_the_header_and_both_logs(self):
        with open(os.path.join(self.state, "log.1.txt"), "w") as f:
            f.write("older line\n")
        log.info("app", "newer line")
        path = report.build("Не входит", account="me@example.com, uid u1", crash="ValueError: boom")
        self.assertRegex(os.path.basename(path), r"^LoveAround-\d{4}-\d\d-\d\d-\d{4}\.txt$")
        self.assertEqual(os.path.dirname(path), os.path.join(self.tmp, "cache", "lovearound"))
        with open(path, encoding="utf-8") as f:
            text = f.read()
        for part in ("App: Love Around %s (linux)" % config.VERSION, "OS: ", "Arch: ", "Locale: ", "Time: ",
                     "Account: me@example.com, uid u1", "Crash: ValueError: boom", "Не входит"):
            self.assertIn(part, text)
        self.assertRegex(text, r"Time: \d{4}-\d\d-\d\d \d\d:\d\d:\d\d \(UTC[+-]\d{4}\)")
        self.assertLess(text.index("===== log.1.txt"), text.index("older line"))
        self.assertLess(text.index("older line"), text.index("===== log.txt"))
        self.assertLess(text.index("===== log.txt"), text.index("newer line"))
        self.assertRegex(report.describe(path), r"^LoveAround-.*\.txt · \d+ КБ · журнал работы, версия, ")

    def test_old_reports_go(self):
        folder = report.folder()
        os.makedirs(folder)
        old, new = os.path.join(folder, "LoveAround-2026-01-01-1000.txt"), os.path.join(folder, "LoveAround-x.txt")
        for path in (old, new):
            open(path, "w").close()
        two_days = time.time() - 2 * 86400
        os.utime(old, (two_days, two_days))
        self.assertEqual(report.cleanup(), ["LoveAround-2026-01-01-1000.txt"])
        self.assertTrue(os.path.exists(new))

    def test_os_name(self):
        with tempfile.NamedTemporaryFile("w", suffix="os-release", delete=False) as f:
            f.write('NAME="Ubuntu"\nPRETTY_NAME="Ubuntu 24.04.1 LTS"\n')
        self.addCleanup(os.remove, f.name)
        self.assertEqual(report.os_name(f.name), "Ubuntu 24.04.1 LTS")


class CrashTest(Isolated):
    def setUp(self):
        super().setUp()
        self.spawned = []
        self.exits = []
        saved = crash.spawn, crash.exit_now, crash.ready, crash.mode, crash._fatal_now
        crash.spawn = lambda command, **kw: self.spawned.append((command, kw))
        crash.exit_now = self.exits.append
        crash.ready, crash.mode, crash._fatal_now = False, "app", False
        crash._seen.clear()

        def restore():
            crash.spawn, crash.exit_now, crash.ready, crash.mode, crash._fatal_now = saved
        self.addCleanup(restore)

    @staticmethod
    def raised():
        try:
            {}["missing"]
        except KeyError:
            return sys.exc_info()

    def test_the_command_that_starts_the_app_again(self):
        self.assertEqual(config.self_command("/usr/bin/lovearound", "/usr/bin/python3"),
                         ["/usr/bin/python3", "/usr/bin/lovearound"])
        self.assertEqual(config.self_command("/src/lovearound/__main__.py", "/usr/bin/python3"),
                         ["/usr/bin/python3", "-m", "lovearound"])

    def test_an_exception_while_starting_is_fatal(self):
        with mock.patch.object(config, "self_command", return_value=["/usr/bin/python3", "/usr/bin/lovearound"]):
            crash.excepthook(*self.raised())
        self.assertEqual(self.exits, [70])
        command, options = self.spawned[0]
        self.assertEqual(command, ["/usr/bin/python3", "/usr/bin/lovearound", "--crashed"])
        # Detached: its own session, nothing inherited.
        self.assertTrue(options["start_new_session"])
        self.assertEqual(options["stdin"], subprocess.DEVNULL)
        text = self.text()
        self.assertIn("crash: error: fatal error while starting, Love Around closes:", text)
        self.assertIn("KeyError: 'missing'", text)
        self.assertIn("started the crash window", text)
        last = crash.last_crash()
        self.assertTrue(last["reason"].startswith("KeyError: 'missing' (test_support.py:"), last)
        self.assertFalse(last["previous"])

    def test_once_up_a_callback_error_is_logged_and_the_app_goes_on(self):
        crash.ready = True
        for _ in range(5):
            crash.excepthook(*self.raised())
        self.assertEqual(self.spawned, [])
        self.assertEqual(self.exits, [])
        text = self.text()
        self.assertEqual(text.count("uncaught in a callback; the app goes on:"), 2)  # in full, then counted
        self.assertEqual(text.count("Traceback"), 1)
        self.assertIn("again, 2 times in a minute", text)

    def test_a_thread_error_is_not_fatal(self):
        def boom():
            raise RuntimeError("in a thread")
        with mock.patch.object(threading, "excepthook", crash.thread_hook):
            thread = threading.Thread(target=boom, name="saver")
            thread.start()
            thread.join()
        self.assertEqual(self.spawned, [])
        self.assertIn("uncaught in thread saver; the app goes on", self.text())

    def test_the_loop_guard(self):
        now = time.time()
        crash.record("a", now - 700)
        crash.record("b", now - 300)
        crash.record("c", now - 100)
        self.assertFalse(crash.in_loop(now))
        crash.record("d", now)
        self.assertTrue(crash.in_loop(now))
        self.assertFalse(crash.in_loop(now + 601))

    def test_no_start_at_login_in_a_crash_loop(self):
        for _ in range(3):
            crash.record("x")
        from lovearound import app
        with mock.patch.object(log, "setup"), mock.patch.object(crash, "install"):
            self.assertEqual(app.main(["lovearound", "--background"]), 0)
        self.assertIn("not starting at login", self.text())

    def test_the_crash_window_itself_crashing_starts_no_other(self):
        crash.mode = "crashed"
        with mock.patch.object(crash, "native_message") as message:
            crash.excepthook(*self.raised())
        self.assertEqual(self.spawned, [])
        message.assert_called_once()
        self.assertEqual(self.exits, [70])

    def test_a_native_crash_is_found_at_the_next_start(self):
        pid = 999999
        with open(os.path.join(self.state, crash.RUNNING_FILE), "w") as f:
            json.dump({"pid": pid}, f)
        with open(log.path(), "a") as f:
            f.write(log.format_line("app", "start: Love Around dev", pid=pid, thread="main"))
            f.write("Fatal Python error: Segmentation fault\n\nThread 0x2 [saver] (most recent call first):\n"
                    '  File "/usr/lib/python3/threading.py", line 369 in wait\n\n'
                    "Current thread 0x1 [python3] (most recent call first):\n"
                    '  File "/usr/lib/lovearound/lovearound/effect.py", line 80 in draw\n')
        line = crash.check_previous_run()
        self.assertEqual(line, 'Fatal Python error: Segmentation fault (File "/usr/lib/lovearound/lovearound/effect.py",'
                               ' line 80 in draw)')
        self.assertEqual(self.spawned[0][0][-2:], ["--crashed", "--previous"])
        self.assertTrue(crash.last_crash()["previous"])
        self.assertFalse(os.path.exists(os.path.join(self.state, crash.RUNNING_FILE)))

    def test_a_kill_is_only_a_line(self):
        with open(os.path.join(self.state, crash.RUNNING_FILE), "w") as f:
            json.dump({"pid": 999998}, f)
        with open(log.path(), "a") as f:
            f.write(log.format_line("app", "start: Love Around dev", pid=999998, thread="main"))
        self.assertIsNone(crash.check_previous_run())
        self.assertEqual(self.spawned, [])
        self.assertIn("ended without an exit", self.text())


class SignInFailureTest(unittest.TestCase):
    def test_reasons(self):
        from lovearound.auth import AuthError
        self.assertEqual(AuthError("BAD_CALLBACK").reason, "Браузер вернул ссылку, но приложение её не приняло.")
        self.assertEqual(AuthError("BAD_BOX").reason, "Браузер вернул ссылку, но приложение не смогло её открыть.")
        self.assertEqual(AuthError("TOKEN_EXPIRED").reason, "Сервер не принял сохранённый вход.")
        self.assertEqual(AuthError("USER_DISABLED").reason, "Этот аккаунт отключён")

    def test_a_refused_session_says_so_on_the_sign_in_screen(self):
        from lovearound.auth import Auth, AuthError, MemoryStore, Session
        from lovearound.model import AppModel
        from lovearound.settings import Settings
        with tempfile.TemporaryDirectory() as tmp:
            m = AppModel(Auth(MemoryStore(Session("u", "e", "r"))), Settings(os.path.join(tmp, "s.json")))
            m.start()
            m.stream.stop()
            m._session_lost(AuthError("INVALID_REFRESH_TOKEN"))
            self.assertFalse(m.signed_in)
            self.assertTrue(m.sign_in_failed)
            self.assertEqual(m.problem, "Сервер не принял сохранённый вход.")
            m.sign_in_in_browser()
            self.assertFalse(m.sign_in_failed)


class TrayTest(unittest.TestCase):
    def test_the_support_items(self):
        from lovearound import tray
        actions = {k: (lambda: None) for k in ("popup", "updates", "update", "report", "copy-report", "log-folder",
                                                "quit")}
        items = tray.menu_items(types.SimpleNamespace(signed_in=False), actions)
        keys = [i.key for i in items]
        self.assertEqual(keys[-6:], ["updates", "report", "copy-report", "log-folder", "sep-quit", "quit"])
        labels = {i.key: i.label for i in items}
        self.assertEqual(labels["report"], "Сообщить о проблеме…")
        self.assertEqual(labels["copy-report"], "Скопировать отчёт для поддержки")
        self.assertEqual(labels["log-folder"], "Открыть папку с логом")


def has_display():
    if not os.environ.get("DISPLAY"):
        return False
    from gi.repository import Gtk
    return Gtk.init_check(None)[0]


@unittest.skipUnless(has_display() and shutil.which("xclip"), "needs X11 (Xvfb) and xclip")
class ClipboardTest(Isolated):
    def paste(self, target):
        """What another app gets for `target`; xclip asks while our main loop answers."""
        process = subprocess.Popen(["xclip", "-selection", "clipboard", "-t", target, "-o"], stdout=subprocess.PIPE)
        self.assertTrue(until(lambda: process.poll() is not None, timeout=5))
        return process.stdout.read().decode()

    def test_the_report_goes_on_the_clipboard_as_a_file(self):
        from lovearound.ui import support
        reports = support.Reports(lambda: "me@example.com, uid u1")
        path = reports.copy("слова")
        self.assertTrue(path)
        uri = "file://" + path
        targets = self.paste("TARGETS")
        self.assertIn("text/uri-list", targets)
        self.assertIn("x-special/gnome-copied-files", targets)
        self.assertEqual(self.paste("text/uri-list").strip(), uri)
        self.assertEqual(self.paste("x-special/gnome-copied-files"), "copy\n" + uri)
        with open(path, encoding="utf-8") as f:
            self.assertIn("слова", f.read())
        # Something else copied: the owner knows it no longer holds the clipboard.
        subprocess.run(["xclip", "-selection", "clipboard"], input=b"other", check=True)
        clipboard = support.FileClipboard.shared()
        self.assertTrue(until(lambda: not clipboard.owned))


@unittest.skipUnless(has_display(), "needs a display (Xvfb)")
class CrashWindowTest(Isolated):
    def buttons(self, window):
        from gi.repository import Gtk
        found = []

        def walk(widget):
            if isinstance(widget, Gtk.Button) and widget.get_label():
                found.append(widget.get_label())
            if isinstance(widget, Gtk.Container):
                for child in widget.get_children():
                    walk(child)
        walk(window)
        return found

    def test_the_four_buttons(self):
        from lovearound.ui import crashwindow
        window = crashwindow.CrashWindow(False, {"reason": "KeyError: 'x' (popup.py:1, MainThread)"})
        self.assertCountEqual(self.buttons(window), ["Написать в поддержку", "Скопировать отчёт", "Открыть папку",
                                                "Запустить снова"])
        self.assertTrue(window.reports.last and os.path.exists(window.reports.last))
        window.destroy()

    def test_in_a_loop_no_start_again(self):
        from lovearound.ui import crashwindow
        window = crashwindow.CrashWindow(False, {}, looping=True)
        self.assertNotIn("Запустить снова", self.buttons(window))
        self.assertIn("Закрыть", self.buttons(window))
        window.destroy()


if __name__ == "__main__":
    unittest.main()
