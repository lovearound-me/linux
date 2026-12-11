"""Help from support: the report as a file on the clipboard, the bot in
Telegram, the folder with the log, and the pieces of UI that offer them (the
report card, «Сообщить о проблеме», the sign-in failure block, the Settings
footer). The crash window (crashwindow.py) uses the same."""
import os

from gi.repository import Gdk, Gio, GLib, Gtk

from .. import log, report
from ..i18n import N_, tr
from . import widgets as w

BOT = "https://t.me/LoveAroundHelpBot"
COPIED = N_("Отчёт скопирован — вставь его в чат поддержки (Ctrl+V)")
NOTE = N_("«Написать в поддержку» скопирует отчёт и откроет @LoveAroundHelpBot в Telegram — там нажми Ctrl+V и "
          "отправь. В отчёте есть email и id твоего аккаунта; паролей, ключей и сообщений нет.")


class FileClipboard:
    """A file on the clipboard the way file managers copy one, so Ctrl+V in
    Telegram or a mail attaches it: text/uri-list (KDE and most apps) and
    x-special/gnome-copied-files (GNOME). PyGObject has no
    gtk_clipboard_set_with_data (two callbacks, one user_data), so this is what
    it does inside: a selection owner that answers requests for as long as it
    lives. The owner is one invisible widget kept for the life of the process.
    Wayland takes the clipboard only from the focused app: copy from a click in
    one of our windows (or once the popup is active)."""

    TARGETS = ("x-special/gnome-copied-files", "text/uri-list")
    _shared = None

    def __init__(self):
        self.owner = Gtk.Invisible()
        self.uri = None
        self.owned = False
        self.on_lost = None
        for info, target in enumerate(self.TARGETS):
            Gtk.selection_add_target(self.owner, Gdk.SELECTION_CLIPBOARD, Gdk.Atom.intern(target, False), info)
        self.owner.connect("selection-get", self._get)
        self.owner.connect("selection-clear-event", self._lost)

    @classmethod
    def shared(cls):
        if cls._shared is None:
            cls._shared = cls()
        return cls._shared

    def copy(self, path):
        self.uri = GLib.filename_to_uri(os.path.abspath(path), None)
        self.owner.realize()
        self.owned = Gtk.selection_owner_set(self.owner, Gdk.SELECTION_CLIPBOARD, Gtk.get_current_event_time())
        if self.owned:
            log.info("report", "on the clipboard as a file: " + os.path.basename(path))
        else:
            log.warning("report", "the clipboard refused the file")
        return self.owned

    def _get(self, widget, data, info, time_):
        if not self.uri:
            return
        if self.TARGETS[info] == "text/uri-list":
            data.set_uris([self.uri])
        else:
            data.set(data.get_target(), 8, ("copy\n" + self.uri).encode())
        log.info("report", "pasted somewhere as " + self.TARGETS[info])

    def _lost(self, *_):
        if self.owned:
            log.info("report", "the clipboard holds something else now")
        self.owned = False
        if self.on_lost:
            self.on_lost()
        return False


def open_uri(uri):
    try:
        Gio.AppInfo.launch_default_for_uri(uri, None)
        log.info("support", "opened " + uri)
    except GLib.Error as error:
        log.warning("support", "can't open %s: %s; trying xdg-open" % (uri, error.message))
        try:
            GLib.spawn_async(["xdg-open", uri], flags=GLib.SpawnFlags.SEARCH_PATH)
        except GLib.Error as again:
            log.error("support", "xdg-open %s: %s" % (uri, again.message))


def reveal(path):
    """The file selected in the file manager (org.freedesktop.FileManager1), else its folder opened."""
    path = os.path.abspath(path)
    folder = path if os.path.isdir(path) else os.path.dirname(path)
    uri = GLib.filename_to_uri(path, None)

    def fallback(why):
        log.info("support", "no file manager over D-Bus (%s): opening the folder" % why)
        open_uri(GLib.filename_to_uri(folder, None))

    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    except GLib.Error as error:
        return fallback(error.message)

    def done(bus, result):
        try:
            bus.call_finish(result)
            log.info("support", "showed %s in the file manager" % os.path.basename(path))
        except GLib.Error as error:
            fallback(error.message)
    bus.call("org.freedesktop.FileManager1", "/org/freedesktop/FileManager1", "org.freedesktop.FileManager1",
             "ShowItems", GLib.Variant("(ass)", ([uri], "")), None, Gio.DBusCallFlags.NONE, 5000, None, done)


class Reports:
    """Makes the report and hands it on; `account()` gives "email, uid" when signed in."""

    def __init__(self, account=lambda: None, crash=None):
        self.account = account
        self.crash = crash
        self.last = None

    def make(self, user_text=None):
        try:
            self.last = report.build(user_text, self.account(), self.crash, extra={
                "GTK": "%d.%d.%d" % (Gtk.get_major_version(), Gtk.get_minor_version(), Gtk.get_micro_version())})
        except OSError as error:
            log.error("report", "can't make the report: %s" % error)
            self.last = None
        return self.last

    def copy(self, user_text=None):
        """The report on the clipboard; its path, or None."""
        path = self.make(user_text)
        if path and FileClipboard.shared().copy(path):
            return path
        return None

    def write_to_support(self, user_text=None):
        """Copied, and the bot opened in Telegram, where Ctrl+V attaches it."""
        path = self.copy(user_text)
        log.info("support", "«Написать в поддержку»" + ("" if path else " without a report on the clipboard"))
        open_uri(BOT)
        return path

    def reveal(self):
        """The report just made, else the log."""
        if self.last and os.path.exists(self.last):
            reveal(self.last)
        else:
            self.reveal_log()

    @staticmethod
    def reveal_log():
        path = log.path()
        reveal(path if path and os.path.exists(path) else log.state_dir())


def report_card(path, text, width_chars=34):
    """«Отчёт для поддержки» with a document mark, and a line about it."""
    icon = Gtk.Image.new_from_icon_name("text-x-generic-symbolic", Gtk.IconSize.MENU)
    icon.set_pixel_size(18)
    well = Gtk.Box()
    w.classes(well, "kind-icon")
    well.set_size_request(36, 36)
    well.set_valign(Gtk.Align.CENTER)
    well.set_center_widget(icon)
    title = w.label(tr("Отчёт для поддержки"), "strong")
    line = w.label(text, "note", wrap=True, width_chars=width_chars)
    box = w.hbox(12, well, w.vbox(2, title, line))
    card = w.card(box, padding=12)
    card.title = title
    card.line = line
    return card


def notice_label():
    label = w.label("", "ok", "small", wrap=True, width_chars=36)
    label.set_no_show_all(True)
    return label


def show_notice(label, text=COPIED, seconds=6):
    label.set_text(tr(text))
    label.show()
    source = getattr(label, "_hide", None)
    if source:
        GLib.source_remove(source)

    def hide():
        label._hide = None
        label.hide()
        return False
    label._hide = GLib.timeout_add_seconds(seconds, hide)


class ReportWindow(Gtk.Window):
    """«Сообщить о проблеме»: a few words if one likes, the report card, and the two ways to send it."""

    def __init__(self, app, reports):
        super().__init__(title=tr("Сообщить о проблеме"), application=app)
        self.reports = reports
        self.set_resizable(False)
        self.get_style_context().add_class("la")
        self.connect("delete-event", lambda *_: self.hide() or True)
        self.connect("hide", lambda _: log.info("window", "«Сообщить о проблеме» closed"))

        root = w.vbox(14)
        w.pad(root, 20)
        root.set_size_request(400, -1)
        self.add(root)
        root.pack_start(w.label(tr("Сообщить о проблеме"), "title"), False, False, 0)

        self.text = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, accepts_tab=False)
        self.text.set_left_margin(8)
        self.text.set_right_margin(8)
        self.text.set_top_margin(6)
        self.text.set_bottom_margin(6)
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        scroll.set_size_request(-1, 84)
        scroll.add(self.text)
        w.classes(scroll, "textbox")
        root.pack_start(w.vbox(6, w.caption(tr("Что случилось? Можно не писать")), scroll), False, False, 0)

        self.card = report_card("", "", 44)
        self.card.line.set_text(tr("Версия, {os}, журнал работы и твой текст — одним файлом. В нём email и id "
                                   "аккаунта, без паролей и ключей.", os=report.os_name()))
        root.pack_start(self.card, False, False, 0)

        buttons = Gtk.Box(spacing=8, homogeneous=True)
        buttons.pack_start(w.button(tr("Написать в поддержку"), "primary", action=self._write), True, True, 0)
        buttons.pack_start(w.button(tr("Скопировать отчёт"), "secondary", action=self._copy), True, True, 0)
        root.pack_start(buttons, False, False, 0)
        self.notice = notice_label()
        root.pack_start(self.notice, False, False, 0)
        root.show_all()

    def open(self):
        # The size of the report as it is now, without the text yet.
        path = self.reports.make()
        self.card.title.set_text(tr("Отчёт для поддержки") + (" · " + report.size_text(path) if path else ""))
        log.info("window", "«Сообщить о проблеме» opened")
        self.present()
        self.text.grab_focus()

    def _words(self):
        buffer = self.text.get_buffer()
        return buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False).strip() or None

    def _copy(self):
        if self.reports.copy(self._words()):
            show_notice(self.notice)

    def _write(self):
        if self.reports.write_to_support(self._words()):
            show_notice(self.notice)


def sign_in_failure(reason, reports, on_copied):
    """In place of the sign-in screen's error line: what went wrong, what to try,
    and a way to tell us."""
    title = w.label(tr("Вход не завершился"), "danger", "strong", wrap=True, width_chars=34)
    text = w.label(reason + " " + tr("Нажми „Войти через браузер“ ещё раз; не выйдет — напиши нам, разберёмся."),
                   "small", wrap=True, width_chars=34)
    buttons = Gtk.Box(spacing=8, homogeneous=True)

    def write():
        if reports.write_to_support():
            on_copied()

    def copy():
        if reports.copy():
            on_copied()
    buttons.pack_start(w.button(tr("Написать нам"), "small-button", action=write), True, True, 0)
    buttons.pack_start(w.button(tr("Скопировать отчёт"), "small-button", action=copy), True, True, 0)
    return w.card(w.vbox(4, title, text), buttons, padding=12, spacing=10, cls="blocked")


def footer(version, reports, notice):
    """The bottom line of Settings: the version and two links."""
    label = Gtk.Label(xalign=0.5, justify=Gtk.Justification.CENTER)
    label.set_line_wrap(True)
    label.set_max_width_chars(60)
    label.get_style_context().add_class("note")
    esc = GLib.markup_escape_text
    label.set_markup("%s · <a href=\"copy\">%s</a> · <a href=\"folder\">%s</a>" % (
        esc("Love Around " + version), esc(tr("Скопировать отчёт для поддержки")), esc(tr("Открыть папку с логом"))))
    label.set_track_visited_links(False)

    def activate(_, uri):
        if uri == "copy":
            if reports.copy():
                show_notice(notice)
        elif uri == "folder":
            reports.reveal_log()
        return True
    label.connect("activate-link", activate)
    return label
