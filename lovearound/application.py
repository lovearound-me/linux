"""The app: one instance per session (a second launch, or a lovearound:// link,
goes to the running one), a heart in the tray, and the windows behind it.
Started by app.main(), which sets up the log and the crash handler first."""
import signal

from gi.repository import Gio, GLib, Gtk

from . import config, crash, i18n, log, overlay, report, system, update
from .i18n import tr
from .model import AppModel
from .presenting import Presenting
from .tray import Tray

# How long a tray may take to show up after login before the popup is shown instead.
TRAY_GRACE_SECONDS = 4
INTO_ACCOUNT = ("--settings", "--tab=account")


class App(Gtk.Application):
    def __init__(self):
        super().__init__(application_id=config.APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.model = None
        self.popup = None
        self.book = None
        self.settings_window = None
        self.tray = None
        self.has_tray = None
        self.pending_restart = None
        self.report_window = None
        self.reports = None
        self.exit_reason = None
        # do_startup ran: this is the primary instance, not a launch that hands its command line over.
        self.primary = False
        self.add_main_option("background", 0, GLib.OptionFlags.NONE, GLib.OptionArg.NONE,
                             tr("Только значок в трее, без окна"), None)
        self.add_main_option("quit", 0, GLib.OptionFlags.NONE, GLib.OptionArg.NONE, tr("Закрыть приложение"), None)
        self.add_main_option("show-signal", 0, GLib.OptionFlags.NONE, GLib.OptionArg.NONE,
                             tr("Показать, как выглядит сигнал"), None)
        self.add_main_option("settings", 0, GLib.OptionFlags.NONE, GLib.OptionArg.NONE, tr("Открыть настройки"), None)
        self.add_main_option("tab", 0, GLib.OptionFlags.HIDDEN, GLib.OptionArg.STRING, "", None)
        self.updater = None

    # ---- start ----------------------------------------------------------------

    def do_startup(self):
        Gtk.Application.do_startup(self)
        from .ui import style, support
        from .ui.popup import Popup
        self.primary = True
        # The primary instance: a second launch only hands its command line over.
        log.info("app", "primary instance; %s, %s" % (report.desktop(), "GTK %d.%d.%d" % (
            Gtk.get_major_version(), Gtk.get_minor_version(), Gtk.get_micro_version())))
        crash.check_previous_run()
        crash.mark_running()
        report.cleanup()
        for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, number, self._signal, number)
        style.setup()
        # Runs with no window open.
        self.hold()

        self.system = system.System()
        self.model = model = AppModel()
        i18n.set_language(model.get("language"))
        self.overlay = overlay.Overlay(self)
        self.presenting = Presenting(self.overlay.shell)
        model.overlay = self.overlay
        model.presenting = self.presenting.now
        model.reduce_motion = self.system.reduce_motion
        model.play_sound = self.system.play_sound
        model.open_uri = self.system.open_uri
        model.clipboard_text = self.system.clipboard_text
        model.set_clipboard = self.system.set_clipboard
        self.reports = support.Reports(self._account)
        model.reports = self.reports
        if model.auth.session is not None:
            log.info("auth", "session from the keyring: uid %s, %s" % (model.auth.session.uid, model.auth.session.email))
        else:
            log.info("auth", "no session: signed out")

        self.popup = Popup(self, model)
        model.connect("show-menu", lambda _: self.popup.show_at(fresh=False))
        model.connect("open-book", lambda _, id_: self.show_book(id_ or None))
        model.connect("open-settings", lambda _: self.show_settings())
        model.connect("signed-out", lambda _: self._signed_out())
        model.connect("log-out", lambda _: self.system.log_out())
        log_out = Gio.SimpleAction.new("log-out", None)
        log_out.connect("activate", lambda *_: self.system.log_out())
        self.add_action(log_out)

        connection = self.get_dbus_connection()
        if connection is not None:
            self.tray = Tray(model, {
                "toggle": self.popup.toggle,
                "popup": lambda: self.popup.show_at(),
                "book": lambda: self.show_book(None),
                "settings": self.show_settings,
                "add": self.show_add,
                "updates": self.check_updates,
                "update": self.install_update,
                "report": self.show_report,
                "copy-report": self.copy_report,
                "log-folder": self.reports.reveal_log,
                "quit": lambda: self.quit_app("«Закрыть приложение» in the tray menu"),
            })
            self.tray.on_watcher = self._tray_changed
            self.overlay.on_fallback = self.tray.flash
            self.tray.start(connection)
            self.presenting.start_kwin(connection)
        else:
            log.warning("tray", "no D-Bus session connection: no tray")

        def woke():
            model.stream.restart("woke up from sleep")
            model.changed()  # the minutes, which no timer counted in the sleep
        self.system.on_wake(woke)
        self._install_monitor = self.system.watch_install(self._new_version)
        get_sh = update.installed_get_sh()
        if get_sh:
            self.updater = update.Updater(get_sh, config.VERSION, self._update_changed, self._updated)
            self.updater.start()

        # The first launch puts the app into autostart, like the Mac app's login
        # item; remembered only once the file is there (a home the user couldn't
        # write to used to swallow it), so turned off later by hand it stays off.
        if not model.get("autostartAdded") and self.system.set_autostart(True):
            log.info("app", "first launch: added to autostart")
            model.set("autostartAdded", True)
        # And on GNOME the Shell extension that draws the glow, at every start
        # unless the user turned it off in Extensions (disabled-extensions).
        if overlay.is_gnome_shell() and self.system.enable_extension_at_login(system.EXTENSION):
            self.system.enable_extension(system.EXTENSION)
            self._check_relogin()
        model.start()
        # Up: from the next turn of the main loop an exception in a callback is no longer fatal.
        GLib.idle_add(self._ready)

    def _ready(self):
        crash.ready = True
        log.info("app", "ready")
        return False

    def _account(self):
        model = self.model
        if model and model.signed_in:
            return "%s, uid %s" % (model.email or "?", model.my_uid or "?")
        return None

    def _signal(self, number):
        self.quit_app("signal %s" % signal.Signals(number).name)
        return GLib.SOURCE_REMOVE

    def _check_relogin(self):
        """Installed after this login, the extension stays unknown to GNOME
        Shell until the next one: say so on the popup, and once in a
        notification, both with a way to log out."""
        model = self.model
        model.needs_relogin = (self.system.extension_installed(system.EXTENSION)
                               and self.system.extension_state(system.EXTENSION) is None)
        if model.needs_relogin:
            log.info("overlay", "the GNOME extension is installed but unknown to the Shell until the next login")
        if model.needs_relogin and not model.get("reloginNoticeShown"):
            note = Gio.Notification.new(tr("Свечение включится после нового входа"))
            from .ui.popup import RELOGIN_TEXT
            note.set_body(tr(RELOGIN_TEXT))
            note.add_button(tr("Выйти из системы"), "app.log-out")
            self.send_notification("relogin", note)
            model.set("reloginNoticeShown", True)
        model.changed()

    def _tray_changed(self, present):
        if present != self.has_tray:
            log.info("tray", "the heart is in the panel" if present else "no tray to show the heart in")
        self.has_tray = present
        if self.settings_window:
            self.settings_window.refresh()

    def do_command_line(self, command_line):
        options = command_line.get_options_dict().end().unpack()
        args = command_line.get_arguments()[1:]
        how = "from another launch" if command_line.get_is_remote() else "at start"
        log.info("app", "command line %s: %s" % (how, log.args(args) or "(none)"))
        if options.get("quit"):
            self.quit_app("lovearound --quit")
            return 0
        links = [a for a in args if config.is_link(a)]
        for link in links:
            log.info("link", "%s %s" % (log.link(link), how))
            self.model.handle(link)
        if options.get("settings"):
            self.show_settings(options.get("tab"))
        elif options.get("show-signal"):
            self.model.play_effect()
        elif not links and not options.get("background"):
            # Opened by hand from the app list: the menu, wherever the tray is.
            self.popup.show_at()
            if self.model.settings.first_launch:
                # Wayland gives the clipboard only to a focused window.
                GLib.timeout_add(400, self._first_launch_invite)
        elif options.get("background") and not command_line.get_is_remote():
            # Started at login: the window only if there is nothing else to click.
            GLib.timeout_add_seconds(TRAY_GRACE_SECONDS, self._no_tray_check)
        return 0

    def _first_launch_invite(self):
        """Downloaded from someone's Love ID page: the page put the link on the
        clipboard, so the first launch opens «Добавить» with it (after signing
        in). Only the first launch looks; nothing leaves the computer."""
        self.model.settings.first_launch = False
        code = self.model.pasted_invite(self.model.clipboard_text())
        log.info("link", "first launch: %s" % ("an invite on the clipboard, " + log.code(code) if code
                                                else "no invite on the clipboard"))
        if code:
            self.model.handle(f"{config.URL_SCHEMES[0]}://add/{code}")
        return False

    def _no_tray_check(self):
        if not self.has_tray and not self.model.signed_in:
            log.info("app", "no tray %d s after login and signed out: the popup" % TRAY_GRACE_SECONDS)
            self.popup.show_at()
        return False

    # ---- windows ----------------------------------------------------------------

    def _signed_out(self):
        for window in (self.book, self.settings_window):
            if window:
                window.hide()
        self.popup.show_at()

    def show_book(self, contact_id=None):
        from .ui.book import BookWindow
        self.popup.hide()
        if self.book is None:
            self.book = BookWindow(self, self.model)
            self.book.connect("hide", lambda _: log.info("window", "book closed"))
            self.book.show_all()
        log.info("window", "book opened" + (" at contact " + contact_id if contact_id else ""))
        self.book.open(contact_id)

    def show_settings(self, tab=None):
        from .ui.settings import SettingsWindow
        self.popup.hide()
        if self.settings_window is None:
            self.settings_window = SettingsWindow(self, self.model, self.system, self.notes)
            self.settings_window.connect("hide", lambda _: log.info("window", "settings closed"))
        log.info("window", "settings opened" + (" at " + tab if tab else ""))
        self.settings_window.open(tab)

    def set_language(self, code):
        """Every window and menu in the new language: the app starts again, back in Settings."""
        if code == self.model.get("language"):
            return
        self.model.set("language", code)
        self._restart("language changed", *INTO_ACCOUNT)

    def show_add(self):
        if not self.model.signed_in:
            self.popup.show_at()
            return
        self.model.route = ("add", None)
        self.model.changed()
        self.popup.show_at(fresh=False)

    def check_updates(self):
        if self.updater:
            self.show_settings("account")
            self.updater.check(asked=True)
        elif self.system.check_updates():
            log.info("update", "opened the desktop's updater")
        else:
            log.info("update", "no updater on this desktop: opening the site")
            self.system.open_uri(config.SITE)

    # ---- support ------------------------------------------------------------------

    def show_report(self):
        """«Сообщить о проблеме…»."""
        from .ui.support import ReportWindow
        self.popup.hide()
        if self.report_window is None:
            self.report_window = ReportWindow(self, self.reports)
        self.report_window.open()

    def copy_report(self):
        """«Скопировать отчёт для поддержки» in the tray: Wayland gives the
        clipboard only to the focused app, so the popup opens and copies, and
        says so at its bottom."""
        self.popup.show_at(fresh=False)
        self.popup.copy_report()

    def quit_app(self, reason="quit"):
        log.info("app", "exit: " + reason)
        self.exit_reason = reason
        if self.presenting:
            self.presenting.stop()
        self.release()
        self.quit()

    # ---- what this desktop can't do -------------------------------------------------

    def notes(self):
        """For Settings → Сигнал: (text, button title, action)."""
        out = []
        kind = self.overlay.kind()
        gnome = overlay.is_gnome_shell()
        if kind == "notify":
            if gnome:
                state = self.system.extension_state(system.EXTENSION)
                if state is None:
                    out.append((tr("Свечение по краям экрана в GNOME рисует расширение Love Around. GNOME увидит его "
                                "после нового входа в систему, а пока сигнал приходит уведомлением."),
                                tr("Выйти из системы"), self.system.log_out))
                else:
                    out.append((tr("Свечение по краям экрана в GNOME рисует расширение Love Around, а оно выключено. "
                                "Пока сигнал приходит уведомлением."), tr("Включить"),
                                lambda: self.system.enable_extension(system.EXTENSION, self._refresh_settings)))
            elif overlay.is_wayland():
                out.append((tr("Этот рабочий стол не даёт рисовать поверх всех окон (нет wlr-layer-shell), "
                            "поэтому сигнал приходит уведомлением."), None, None))
            else:
                out.append((tr("Без композитора прозрачное свечение не нарисовать, поэтому сигнал приходит "
                            "уведомлением."), None, None))
        if self.has_tray is False or (self.has_tray is None and self.tray and not self.tray.watcher_seen):
            if gnome:
                state = self.system.extension_state(system.APPINDICATOR)
                if state is not None and state != system.ENABLED:
                    out.append((tr("Сердечко в верхней панели GNOME показывает расширение AppIndicator, а оно "
                                "выключено."), tr("Включить"),
                                lambda: self.system.enable_extension(system.APPINDICATOR, self._refresh_settings)))
                else:
                    out.append((tr("В GNOME значок в панели появляется с расширением AppIndicator "
                                "(пакет gnome-shell-extension-appindicator). Без него открывай Love Around "
                                "из списка приложений."), None, None))
            else:
                out.append((tr("Трея на этом рабочем столе нет: открывай Love Around из списка приложений."), None, None))
        return out

    def _refresh_settings(self):
        if self.settings_window:
            self.settings_window.refresh()

    # ---- updates ----------------------------------------------------------------------

    def install_update(self):
        """The tray's "Обновить до …": Settings shows how it goes, and the app restarts back into it."""
        self.show_settings("account")
        self.updater.install()

    def _update_changed(self):
        if self.settings_window:
            self.settings_window.refresh_update()
        if self.tray:
            self.tray.set_update(self.updater.state, self.updater.version)

    def _updated(self):
        """The user asked for this release, so it is not held back until nobody is looking."""
        self._restart("updated by the user", *INTO_ACCOUNT)

    def _restart(self, reason, *args):
        log.info("app", "exit: restarting (%s)" % reason)
        self.presenting.stop()
        crash.mark_stopped()
        self.system.restart(*args)

    def _new_version(self, version):
        """apt or install.sh put a new version in place: switch to it when nobody is looking."""
        # An update the user asked for restarts once get.sh has finished, not while install.sh still runs.
        if self.pending_restart or (self.updater and self.updater.installing):
            return
        log.info("update", "version %s was installed; restarting into it once no window is open" % version)

        def when_idle():
            busy = any(window.get_visible() for window in (self.popup, self.book, self.settings_window) if window)
            if busy:
                return True
            self.pending_restart = None
            self._restart("version %s installed" % version)
            return False
        self.pending_restart = GLib.timeout_add_seconds(5, when_idle)

