"""`lovearound --crashed`: only the window that says Love Around closed, with
the report for support. No single instance, no tray, no network. Started
detached by crash.py from the process that is going away (or, after a native
crash, by the next start: «…в прошлый раз»)."""
import sys

from gi.repository import GLib, Gtk

from .. import config, crash, log, report
from ..i18n import tr
from . import support
from . import widgets as w

WIDTH = 440
# Closed while the report is still on the clipboard: the process stays (no
# window) until something else is copied, so the paste still works, for this long at most.
LINGER_SECONDS = 15 * 60


class CrashWindow(Gtk.Window):
    def __init__(self, previous=False, last=None, looping=False):
        super().__init__(title="Love Around")
        self.looping = looping
        last = last or {}
        self.reports = support.Reports(crash=last.get("reason"))
        self.set_resizable(False)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.set_icon_name(config.APP_ID)
        self.get_style_context().add_class("la")
        self.connect("delete-event", lambda *_: self.close_window() or True)

        root = w.vbox(14)
        w.pad(root, 22)
        root.set_size_request(WIDTH, -1)
        self.add(root)

        icon = Gtk.Image.new_from_icon_name("dialog-warning-symbolic", Gtk.IconSize.DIALOG)
        icon.set_pixel_size(28)
        icon.get_style_context().add_class("danger")
        icon.set_valign(Gtk.Align.START)
        title = tr("Love Around неожиданно закрылся в прошлый раз") if previous else tr("Love Around неожиданно закрылся")
        head = w.vbox(6, w.label(title, "big", wrap=True, width_chars=34),
                      w.label(tr("Мы записали, что происходило перед этим. Отправь нам отчёт — так мы быстрее "
                                 "найдём причину."), "muted", wrap=True, width_chars=46))
        root.pack_start(w.hbox(12, icon, head), False, False, 0)

        path = self.reports.make()
        self.card = support.report_card(path, report.describe(path) if path else tr("Не получилось собрать отчёт"),
                                          48)
        root.pack_start(self.card, False, False, 0)
        root.pack_start(w.label(tr(support.NOTE), "note", wrap=True, width_chars=50), False, False, 0)

        details = "%s · %s\n%s" % (config.VERSION, report.os_name(), last.get("reason") or "?")
        text = w.label(details, "note", wrap=True, selectable=True, width_chars=50)
        text.set_margin_top(4)
        expander = Gtk.Expander(label=tr("Подробности"))
        expander.add(text)
        root.pack_start(expander, False, False, 0)

        if looping:
            root.pack_start(w.label(tr("Love Around закрылся несколько раз подряд, поэтому сам больше не запустится. "
                                       "Напиши нам, разберёмся."), "danger", "small", wrap=True, width_chars=50),
                            False, False, 0)

        grid = Gtk.Grid(column_spacing=8, row_spacing=8, column_homogeneous=True)
        grid.attach(w.button(tr("Написать в поддержку"), "primary", action=self._write), 0, 0, 1, 1)
        grid.attach(w.button(tr("Скопировать отчёт"), "secondary", action=self._copy), 1, 0, 1, 1)
        grid.attach(w.button(tr("Открыть папку"), "secondary", action=self.reports.reveal), 0, 1, 1, 1)
        # Started again after a crash in the last run, the app is already running.
        if looping or previous:
            last_button = w.button(tr("Закрыть"), "secondary", action=self.close_window)
        else:
            last_button = w.button(tr("Запустить снова"), "secondary", action=self._again)
        grid.attach(last_button, 1, 1, 1, 1)
        root.pack_start(grid, False, False, 0)
        self.notice = support.notice_label()
        root.pack_start(self.notice, False, False, 0)
        root.show_all()

    def _copy(self):
        if self.reports.copy():
            support.show_notice(self.notice)

    def _write(self):
        if self.reports.write_to_support():
            support.show_notice(self.notice)

    def _again(self):
        command = config.self_command()
        try:
            crash.spawn(command, start_new_session=True)
            log.info("crash", "«Запустить снова»: " + " ".join(command))
        except OSError as error:
            log.error("crash", "can't start the app again: %s" % error)
            return
        self.close_window()

    def close_window(self):
        clipboard = support.FileClipboard.shared()
        self.hide()
        if not clipboard.owned:
            log.info("crash", "crash window closed")
            Gtk.main_quit()
            return
        log.info("crash", "crash window closed; staying until the report leaves the clipboard")
        clipboard.on_lost = Gtk.main_quit
        GLib.timeout_add_seconds(LINGER_SECONDS, lambda: Gtk.main_quit() or False)


def run(argv):
    previous = "--previous" in argv
    log.info("crash", "crash window: start, %s" % ("after the last run" if previous else "this run crashed"))
    ok, _ = Gtk.init_check(sys.argv[:1])
    if not ok:
        log.error("crash", "no display for the crash window")
        crash.native_message(crash.startup_failed_text())
        return 1
    # The window is the app's on the dock and in the window list.
    GLib.set_prgname(config.APP_ID)
    GLib.set_application_name("Love Around")
    from . import style
    style.setup()
    window = CrashWindow(previous, crash.last_crash(), crash.in_loop())
    window.present()
    # Callbacks from here on: an exception is logged, the window stays.
    crash.ready = True
    Gtk.main()
    return 0
