"""App state behind the menu. Contact colors, the own signal color and all
settings stay on this computer: the server only knows contacts and labels."""
import datetime
import random
import time
import urllib.parse

from gi.repository import GLib, GObject

from . import config, log, palette, tasks
from .i18n import tr, trn
from .anyone_wait import AnyoneWait, boottime
from .api import API, APIError
from .auth import Auth, AuthError, SecretStore
from .http import Unreachable
from .settings import Settings
from .stream import Stream

# This app's kind of device on the server.
KIND = "linux"
# The two switches that live on the server once this computer is a device.
DEVICE_SWITCHES = ("receiveHere", "acceptAnyone")

# pausedUntil for "Пока не сниму".
FOREVER = 253402300799.0
# The right end of "Смайликов за раз".
MAX_EMOJI = 60
DEFAULT_EMOJI = 40
# The steps of "Свечение не чаще раза в".
GAPS = [1, 5, 15, 30, 60, 300, 900, 3600]
ANYONE_ID = "★anyone"
# "Рядом" holds 12 at most: the server refuses a 13th.
MAX_CLOSE = 12
ALPHABET = set("23456789ABCDEFGHJKMNPQRSTVWXYZ")


def gap_index(gap):
    """The step nearest to `gap`, so the slider shows what is in effect."""
    return min(range(len(GAPS)), key=lambda i: abs(GAPS[i] - gap))


def gap_title(gap):
    if gap < 60:
        return tr("{n} с", n=int(gap))
    if gap < 3600:
        return tr("{n} мин", n=int(gap // 60))
    return tr("{n} ч", n=int(gap // 3600))


def people_count(n):
    """"23 человека", "2 человека", "5 человек"."""
    return trn("{n} человек", n)


def invite_id(text):
    """The code from an invite link (or the bare code), as typed."""
    text = (text or "").strip()
    for marker in ("/i/",) + tuple(s + "://add/" for s in config.URL_SCHEMES):
        at = text.rfind(marker)
        if at >= 0:
            text = text[at + len(marker):]
    for stop in "/?#":
        text = text.split(stop)[0]
    # 10 characters of the server's alphabet, dashes anywhere (`GSSV7-A33HN`).
    # The server never says whether a code is taken, so this is the only
    # check a typo gets: no 0, 1, I, L, O or U.
    code = text.upper().replace("-", "")
    if len(code) != 10 or not set(code) <= ALPHABET:
        return None
    return text


def bare(code):
    return code.upper().replace("-", "")


def sort_key(label):
    return label.casefold()


def until_morning(now):
    """8:00 today if still ahead, else tomorrow."""
    today8 = now.replace(hour=8, minute=0, second=0, microsecond=0)
    return today8 if today8 > now else today8 + datetime.timedelta(days=1)


class AppModel(GObject.Object):
    __gsignals__ = {
        # Anything the menu, the book or the settings show.
        "changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "icon-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        # A signal glowed here, in this color: the tray flashes it.
        "received": (GObject.SignalFlags.RUN_FIRST, None, (int,)),
        "show-menu": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "open-book": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "open-settings": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "signed-out": (GObject.SignalFlags.RUN_FIRST, None, ()),
        # "Выйти из системы" on the banner that asks for a new login.
        "log-out": (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    def __init__(self, auth=None, settings=None):
        super().__init__()
        self.settings = settings or Settings()
        self.auth = auth or Auth(SecretStore(self.settings))
        self.api = API(self.auth)
        self.stream = Stream(self.auth)
        self.serial = tasks.Serial()
        # Set by the app: play(color, emoji, count, calm), presenting(), sound(), open_uri(uri).
        self.overlay = None
        self.presenting = lambda: False
        self.reduce_motion = lambda: False
        self.play_sound = lambda: None
        self.open_uri = lambda uri: None
        self.clipboard_text = lambda: None
        self.set_clipboard = lambda text: None

        self.signed_in = False
        self.email = None
        # How the account signed in ("google.com", "apple.com", "password"), for Settings → Аккаунт.
        self.provider = None
        self.my_uid = None
        self.invite_url = None
        self.contacts = []
        # "main" or ("add", invite or None)
        self.route = "main"
        # The contact that was just sent a signal, for "Улетело ♥".
        self.sent = None
        self.problem = None
        # The problem is a sign-in that failed: the sign-in screen shows it as a block with a way to tell us.
        self.sign_in_failed = False
        # Set by the app: ui.support.Reports, for that block.
        self.reports = None
        self.waiting_for_browser = False
        self.online = False
        # No connection for a while (or none since launch): the menu says signals
        # won't arrive. Not just `not online`, which would flash on every launch.
        self.offline = False
        # GNOME hasn't seen the extension that draws the glow yet: it was
        # installed after this login. Set by the app.
        self.needs_relogin = False
        # The hour between signals to anyone.
        self.anyone = AnyoneWait(self.settings)
        self.anyone_sending = False
        # The send to anyone on its way; signed out meanwhile, its answer is nobody's.
        self._anyone_send = None
        # The device just made in Settings → Устройства: its token is shown once.
        self.created_device = None
        self.last_shown = 0.0
        self.pending_add = None
        self._sent_reset = None
        self._going_offline = None
        self._reorder_save = None
        # Making this computer's device now; no room for one (409) until the next launch.
        self._making_device = False
        self.no_room_for_device = False

        self.stream.anyone = self.takes_anyone
        self.stream.on_signal = self.receive
        self.stream.on_auth_lost = self._session_lost
        self.stream.on_online = self._connection_changed
        # Not halfway through saving a new order: that would show it half-applied.
        self.stream.on_sync = lambda: self.serial.after(self.reload)
        self.stream.on_bad_device = self._device_gone
        self.stream.on_limits = self._limits

        # A pause ends by itself.
        GLib.timeout_add_seconds(30, self._pause_tick)

    def changed(self):
        self.emit("changed")

    # ---- settings ---------------------------------------------------------------

    def get(self, key):
        return self.settings[key]

    @staticmethod
    def _shown(key, value):
        """A setting's value for the log: free text only as its length."""
        if isinstance(value, str) and key != "language":
            return log.length(value)
        return repr(value)

    def set(self, key, value):
        if self.settings[key] == value:
            return
        log.info("settings", "%s = %s" % (key, self._shown(key, value)))
        before = self.settings[key]
        self.settings[key] = value
        if key in DEVICE_SWITCHES and self.stream.device:
            self._change_own_device(key, value, before)
        elif key in DEVICE_SWITCHES and self.stream.anyone != self.takes_anyone:
            self.stream.anyone = self.takes_anyone
            self.stream.restart()
        if key == "receiveHere":
            # Not receiving here dims the heart, like a pause.
            self.emit("icon-changed")
        self.changed()

    def _change_own_device(self, key, value, before):
        """The switch is the device's: the server applies it (and reconnects the socket)."""
        id_ = self.stream.device
        change = {"capabilities": ["receive"] if value else []} if key == "receiveHere" else {"accept_anyone": value}

        def fail(error):
            log.warning("device", "own device %s: %s not saved: %s" % (id_, key, error))
            if isinstance(error, AuthError) and error.ends_session:
                return self._session_lost(error)
            if self.settings[key] == value:
                self._set_quietly(key, before)
            self.problem = str(error) if isinstance(error, APIError) and error.status == 429 else tr("Не получилось сохранить")
            self.changed()

        tasks.run(self.api.change_device, id_, change, fail=fail)

    def _set_quietly(self, key, value):
        """A switch's value as the server has it: shown, not sent back."""
        if self.settings[key] == value:
            return
        log.info("settings", "%s = %s, as the server has it" % (key, self._shown(key, value)))
        self.settings[key] = value
        if key == "receiveHere":
            self.emit("icon-changed")
        self.changed()

    @property
    def own_device_id(self):
        """This computer's device on the server, for the account signed in; None if not made."""
        mine = self.settings["device"]
        if isinstance(mine, dict) and mine.get("uid") == self.my_uid and mine.get("id"):
            return mine["id"]
        return None

    def _make_device(self, then=None):
        """Makes this computer's device and carries the local switches over to it once; then
        the socket becomes the device's. `then`: called after, made or not (only for a stream
        that is not running)."""
        if self._making_device:
            return  # the one being made starts the stream when it is done
        if self.no_room_for_device:
            if then:
                then()
            return
        self._making_device = True
        log.info("device", "making this computer's device")
        uid, receive, anyone = self.my_uid, self.settings["receiveHere"], self.settings["acceptAnyone"]
        name = GLib.get_host_name() or "Linux"

        def make():
            device = self.api.make_device(KIND, name[:64])
            # Always «от кого угодно»: unset, the list would say false and the next load
            # would switch it off here.
            change = {"accept_anyone": anyone}
            if not receive:
                change["capabilities"] = []
            if change:
                try:
                    device = self.api.change_device(device.id, change)
                except Exception:  # noqa: BLE001 — made all the same; the switch shows the server's
                    pass
            return device

        def done(device):
            self._making_device = False
            if not self.signed_in or self.my_uid != uid:
                return
            log.info("device", "this computer is device %s" % device.id)
            self.settings["device"] = {"uid": uid, "id": device.id}
            self.stream.device = device.id
            if then:
                then()
            elif self.stream.running:
                self.stream.restart()
            else:
                self.stream.start()
            self.changed()

        def fail(error):
            self._making_device = False
            log.warning("device", "this computer's device not made: %s" % error)
            if isinstance(error, AuthError) and error.ends_session:
                return self._session_lost(error)
            if isinstance(error, APIError) and error.status == 409:
                self.no_room_for_device = True
            if then:
                then()
            elif self.signed_in and not self.stream.running:
                self.stream.start()  # stopped by a refused device meanwhile: a plain socket

        tasks.run(make, done=done, fail=fail)

    def _device_gone(self):
        """The socket's device is no computer of this account (removed from another app):
        made again; a plain socket meanwhile, if that fails."""
        log.info("device", "device %s is gone from the account: making a new one" % self.stream.device)
        self.stream.device = None
        if self.settings["device"] and self.settings["device"].get("uid") == self.my_uid:
            self.settings["device"] = None
        if self.signed_in:
            self._make_device(then=self.stream.start)

    def _mirror_own(self, devices):
        """The server is right about the two switches: another app may have changed them."""
        mine = next((d for d in devices if d.id == self.stream.device), None) if self.stream.device else None
        if mine is not None:
            self._set_quietly("receiveHere", "receive" in mine.capabilities)
            self._set_quietly("acceptAnyone", bool(mine.accept_anyone))

    @property
    def takes_anyone(self):
        """The stream asks for signals to anyone only while this computer shows them."""
        return self.settings["acceptAnyone"] and self.settings["receiveHere"]

    @property
    def min_gap(self):
        return GAPS[gap_index(self.settings["minGap"])]

    # ---- session ----------------------------------------------------------------

    def start(self):
        session = self.auth.session
        if session is None:
            return
        self.signed_in = True
        self.email = session.email
        self.my_uid = session.uid
        log.info("auth", "signed in as %s, uid %s; device %s" % (session.email or "no email", session.uid,
                                                                self.own_device_id or "not made yet"))
        # The stream reloads the contacts once it is connected; with no device yet the first
        # load makes one, and the socket becomes the device's.
        self.stream.device = self.own_device_id
        self.stream.start()
        self._connection_changed(self.online)
        self.changed()

    def reload(self):
        def fetch():
            me, contacts = self.api.me(), self.api.contacts()
            try:
                devices = self.api.devices() if self.stream.device else None
            except (APIError, Unreachable):
                devices = None
            return me, contacts, devices

        def done(result):
            me, contacts, devices = result
            if not self.signed_in:
                return
            if devices is not None:
                self._mirror_own(devices)
            elif not self.stream.device:
                self._make_device()
            self.my_uid = me.get("uid") or self.my_uid
            log.info("book", "loaded: %d contacts, %d close" % (len(contacts), sum(1 for c in contacts if c.close)))
            # The calls refreshed the ID token, which says how the account signed in.
            self.provider = self.auth.provider
            self.invite_url = me.get("invite_url") or self.invite_url
            self.contacts = contacts
            self.problem = None
            self.changed()

        def fail(error):
            log.warning("book", "not loaded: %s" % error)
            if isinstance(error, AuthError) and error.ends_session:
                self._session_lost(error)
            elif self.signed_in:
                self.problem = tr("Нет связи с сервером. Попробуем ещё раз чуть позже.")
                self.changed()

        tasks.run(fetch, done=done, fail=fail)

    def _connection_changed(self, up):
        if self._going_offline:
            GLib.source_remove(self._going_offline)
            self._going_offline = None
        if up:
            self.online = True
            self.offline = False
            self.changed()
        else:
            def gone():
                self._going_offline = None
                log.info("stream", "offline for 5 s: the menu says so")
                self.online = False
                self.offline = True
                self.changed()
                return False
            self._going_offline = GLib.timeout_add_seconds(5, gone)

    # ---- signals ----------------------------------------------------------------

    def send(self, contact):
        log.info("signal", "sending to contact %s" % contact.id)
        self.sent = contact.id
        last = dict(self.settings["lastSent"])
        last[contact.id] = time.time()
        self.settings["lastSent"] = last
        if self._sent_reset:
            GLib.source_remove(self._sent_reset)

        def reset():
            self._sent_reset = None
            self.sent = None
            self.changed()
            return False
        self._sent_reset = GLib.timeout_add(2000, reset)
        # The sender sees the glow too, in the contact's color: silent, and even on pause.
        if self.overlay:
            self.overlay.play(self.color_for(contact).color, "warm", self.settings["emojiCount"], self.calm_effect)
        self.changed()

        def ok(_):
            log.info("signal", "sent to contact %s" % contact.id)
            self.problem = None
            self.changed()

        def fail(error):
            log.warning("signal", "not sent to contact %s: %s" % (contact.id, error))
            self.sent = None
            if isinstance(error, AuthError) and error.ends_session:
                self._session_lost(error)
            else:
                self.problem = tr("Не улетело, проверь интернет")
            self.changed()

        tasks.run(self.api.signal, contact.id, done=ok, fail=fail)

    def send_to_anyone(self):
        """"Кому-нибудь на свете": one random person online who takes them. The
        server spends the hour on the try and accepts it even with nobody
        online, so "Улетело" is all the sender ever learns."""
        if self.anyone_wait() is not None or self.anyone_sending:
            return
        log.info("signal", "sending to anyone")
        started_at = boottime()
        send = self._anyone_send = object()
        self.anyone_sending = True
        self.changed()

        # What `limits` says meanwhile goes into self.anyone by itself; a
        # failure leaves that as it is.
        def ok(_):
            log.info("signal", "sent to anyone")
            if self._anyone_send is not send:
                return
            self.anyone_sending = False
            self.anyone.accepted(started_at)
            self.problem = None
            if self.overlay:
                self.overlay.play(palette.STAR, "stars", DEFAULT_EMOJI, self.calm_effect)
            self.changed()

        def fail(error):
            log.warning("signal", "not sent to anyone: %s" % error)
            if self._anyone_send is not send:
                return
            self.anyone_sending = False
            if isinstance(error, AuthError) and error.ends_session:
                self._session_lost(error)
            elif isinstance(error, APIError) and error.status == 429:
                # Sent from another device this hour: the server says how long is left.
                self.anyone.refused(error.retry_after)
                self.problem = None
            else:
                self.problem = tr("Не улетело, проверь интернет")
            self.changed()

        tasks.run(self.api.signal_anyone, done=ok, fail=fail)

    def _limits(self, seconds, opened_at):
        self.anyone.told(seconds, opened_at)
        self.changed()

    def anyone_wait(self):
        """Whole minutes until the next signal to anyone, or None if it can go now."""
        return self.anyone.minutes()

    def anyone_just_sent(self):
        """One has just gone from this computer: "Улетело"."""
        return self.anyone.just_sent()

    @property
    def signal_color(self):
        return palette.at(self.settings["myColor"]).color

    def receive(self):
        if self.is_paused:
            return log.info("signal", "not shown: paused (%s)" % self.pause_text())
        if not self.settings["receiveHere"]:
            return log.info("signal", "not shown: «Получать сердечки» is off here")
        # Not shown, and not saved for later: a signal is about the moment.
        if self.settings["quietWhenPresenting"] and self.presenting():
            return log.info("signal", "not shown: something is full screen, mirrored or shared")
        # The server lets one signal per sender through each second; a rarer
        # glow is this computer's own choice, and the ones in between are not shown.
        now = time.monotonic()
        if self.last_shown and now - self.last_shown < self.min_gap:
            return log.info("signal", "not shown: %.0f s since the last glow, fewer than %d" % (
                now - self.last_shown, self.min_gap))
        self.last_shown = now
        log.info("signal", "shown")
        self.play_effect()

    def play_effect(self):
        """The incoming-signal effect, also used by "Показать, как это выглядит"."""
        if self.overlay:
            self.overlay.play(self.signal_color, "warm", self.settings["emojiCount"], self.calm_effect, incoming=True)
        self.emit("received", self.signal_color)
        if self.settings["sound"]:
            self.play_sound()

    @property
    def calm_effect(self):
        return self.settings["calm"] or self.reduce_motion()

    # ---- pause --------------------------------------------------------------------

    @property
    def is_paused(self):
        until = self.settings["pausedUntil"]
        return until is not None and until > time.time()

    def pause_text(self):
        until = self.settings["pausedUntil"]
        if not self.is_paused:
            return ""
        if until >= FOREVER:
            return tr("Пауза, пока не снимешь")
        when = datetime.datetime.fromtimestamp(until)
        time_ = when.strftime("%H:%M")
        return tr("Пауза до {time}", time=time_) if when.date() == datetime.date.today() \
            else tr("Пауза до завтра, {time}", time=time_)

    def pause(self, length):
        if length == "hour":
            until = time.time() + 3600
        elif length == "morning":
            until = until_morning(datetime.datetime.now()).timestamp()
        else:
            until = FOREVER
        log.info("pause", "on: %s" % length)
        self.settings["pausedUntil"] = until
        self.emit("icon-changed")
        self.changed()

    def resume(self, why="by hand"):
        log.info("pause", "off: %s" % why)
        self.settings["pausedUntil"] = None
        self.emit("icon-changed")
        self.changed()

    def _pause_tick(self):
        until = self.settings["pausedUntil"]
        if until is not None and until <= time.time():
            self.resume("its time is up")
        return True

    # ---- contacts -----------------------------------------------------------------

    @property
    def close_contacts(self):
        """Circles on top of the menu, in the order set by hand."""
        return [c for c in self.contacts if c.close]

    @property
    def other_contacts(self):
        """Everyone else, the most recently signalled first, then by name."""
        return self.others_by_recency(self.settings["lastSent"])

    def others_by_recency(self, last):
        return sorted((c for c in self.contacts if not c.close),
                      key=lambda c: (-last.get(c.id, 0), sort_key(c.label)))

    @property
    def contacts_by_name(self):
        return sorted(self.contacts, key=lambda c: sort_key(c.label))

    def find(self, query):
        q = query.strip().casefold()
        return [c for c in self.contacts_by_name if q in c.label.casefold()]

    @property
    def close_full(self):
        return len(self.close_contacts) >= MAX_CLOSE

    @property
    def new_contact_is_close(self):
        """New contacts start among the close ones while there is room."""
        return not self.close_full

    def contact(self, id_):
        return next((c for c in self.contacts if c.id == id_), None)

    def color_index(self, contact):
        """A contact's color is kept on the contact, so every device shows the same one."""
        return (contact.color or 0) % len(palette.ALL)

    def color_for(self, contact):
        return palette.at(self.color_index(contact))

    @property
    def free_color(self):
        """For a new contact, as the server picks: a color nobody in the book
        has yet, at random; any one once all are taken."""
        used = {c.color for c in self.contacts}
        free = [i for i in range(len(palette.ALL)) if i not in used]
        return random.choice(free or range(len(palette.ALL)))

    def add_contact(self, code, label, color, close, done, fail):
        log.info("book", "adding by code %s, close %s, color %s" % (log.code(code), close, color))

        def added(contact):
            log.info("book", "added contact %s" % contact.id)
            if contact.color is None:
                contact.color = color
            self.contacts.append(contact)
            self.changed()
            done(contact)
        tasks.run(self.api.add_contact, code, label, close, color, done=added, fail=fail)

    def update_contact(self, contact, label, color, done=None, fail=None):
        """Name and color; where they are is the book's drag, not this."""
        new_label = label if label != contact.label else None
        new_color = color if color != self.color_index(contact) else None

        def saved(_):
            current = self.contact(contact.id)
            if current:
                current.label = label
                current.color = color
            self.changed()
            if done:
                done(None)

        if new_label is not None or new_color is not None:
            log.info("book", "contact %s:%s%s" % (contact.id, " renamed, " + log.length(label) if new_label is not None
                                                  else "", " color %s" % color if new_color is not None else ""))
            self.serial.submit(self.api.update_contact, contact.id, new_label, None, None, new_color, done=saved, fail=fail)
        else:
            saved(None)

    def set_close(self, contact, close):
        """Into "Рядом" or out of it: shown at once, saved behind."""
        current = self.contact(contact.id)
        if current is None or current.close == close:
            return
        current.close = close
        log.info("book", "contact %s %s «Рядом»" % (contact.id, "into" if close else "out of"))
        self.changed()

        def fail(error):
            full = isinstance(error, APIError) and error.status == 409 and error.message == "too_many_close"
            self._save_failed(str(error) if full else tr("Не получилось сохранить"))(error)
        self.serial.submit(self.api.update_contact, contact.id, None, None, close, fail=fail)

    def remove(self, contact, done, fail):
        log.info("book", "removing contact %s" % contact.id)

        def removed(_):
            self.contacts = [c for c in self.contacts if c.id != contact.id]
            last = dict(self.settings["lastSent"])
            last.pop(contact.id, None)
            self.settings["lastSent"] = last
            self.changed()
            done(None)
        tasks.run(self.api.delete_contact, contact.id, done=removed, fail=fail)

    def move(self, contact, target):
        """Puts a close contact in the target's circle, the others shift."""
        close = self.close_contacts
        ids = [c.id for c in close]
        if contact.id == target.id or contact.id not in ids or target.id not in ids:
            return
        person = close.pop(ids.index(contact.id))
        close.insert(ids.index(target.id), person)
        self._reorder_close(close)

    def place(self, contact, close_at):
        """A drag in the book: into "Рядом" at this place among the circles, or out of it with None.
        False when "Рядом" is full: nothing changes."""
        person = self.contact(contact.id)
        if person is None:
            return True
        if close_at is None:
            self.set_close(person, False)
            return True
        if not person.close and self.close_full:
            log.info("book", "contact %s not into «Рядом»: it holds %d already" % (person.id, MAX_CLOSE))
            return False
        self.set_close(person, True)
        close = [c for c in self.close_contacts if c.id != person.id]
        close.insert(min(close_at, len(close)), person)
        self._reorder_close(close)
        return True

    def _reorder_close(self, close):
        """Shown at once; saved a moment after the last change, so a drag across
        several circles is one save."""
        # The close ones keep their slots in the whole list, in the new order.
        slots = [i for i, c in enumerate(self.contacts) if c.close]
        for slot, person in zip(slots, close):
            self.contacts[slot] = person
        self.changed()
        if self._reorder_save:
            GLib.source_remove(self._reorder_save)
        self._reorder_save = GLib.timeout_add(700, self._save_positions)

    def _save_positions(self):
        self._reorder_save = None
        updates = []
        for index, contact in enumerate(self.contacts):
            if contact.position != index:
                contact.position = index
                updates.append((contact.id, index))
        if updates:
            log.info("book", "new order: %d positions to save" % len(updates))

            def save():
                for id_, position in updates:
                    self.api.update_contact(id_, position=position)
            self.serial.submit(save, fail=self._save_failed(tr("Не получилось сохранить порядок")))
        return False

    def _save_failed(self, text):
        def fail(error):
            log.warning("book", "not saved: %s; loading the book again" % error)
            self.problem = text
            self.changed()
            self.reload()
        return fail

    def pasted_invite(self, text):
        """The code of an invite link on the clipboard, unless it is this user's own."""
        code = invite_id(text) if text else None
        if code is None:
            return None
        own = invite_id(self.invite_url) if self.invite_url else None
        if own and bare(own) == bare(code):
            log.info("link", "the clipboard holds the user's own invite")
            return None
        log.info("link", "the clipboard holds an invite: %s" % log.code(code))
        return code

    # ---- links --------------------------------------------------------------------

    def handle(self, url):
        parts = urllib.parse.urlsplit(url)
        if parts.scheme not in config.URL_SCHEMES:
            return log.info("link", "not ours: %s" % parts.scheme)
        if parts.netloc == "add":
            # The whole link, not the path: its leading "/" would leave invite_id an empty id.
            invite = invite_id(url)
            if invite is None:
                return log.info("link", "an add link without an invite code")
            log.info("link", "add %s: %s" % (log.code(invite), "the add form" if self.signed_in else
                                              "after signing in"))
            if self.signed_in:
                self.route = ("add", invite)
            else:
                self.pending_add = invite
            self.changed()
            self.emit("show-menu")
        elif parts.netloc == "signin":
            # The browser can hand over the same link twice (the page's own
            # redirect, then its "back" button, or a restored tab): the first
            # one signs in and uses up the state, so a late copy is no news.
            if self.signed_in and not self.waiting_for_browser:
                return log.info("auth", "sign-in link again, already signed in: nothing to do")
            log.info("auth", "sign-in link from the browser")

            def done(_):
                self.waiting_for_browser = False
                self.problem = None
                self.sign_in_failed = False
                self._did_sign_in()
                self.emit("show-menu")

            def fail(error):
                self.waiting_for_browser = False
                if self.signed_in:  # a copy that lost the race to the first one
                    return
                log.warning("auth", "sign-in failed: %s" % (error.code if isinstance(error, AuthError) else error))
                self.problem = error.reason if isinstance(error, AuthError) else self.error_text(error)
                self.sign_in_failed = True
                self.changed()
                self.emit("show-menu")

            tasks.run(self.auth.complete_sign_in, url, done=done, fail=fail)

    # ---- account ------------------------------------------------------------------

    def sign_in_in_browser(self):
        """Google, Apple and email all happen on the site's /signin/ page."""
        self.waiting_for_browser = True
        self.problem = None
        self.sign_in_failed = False
        log.info("auth", "sign-in: opening the browser")
        self.open_uri(self.auth.sign_in_url())
        self.changed()

    def open_sign_in_methods(self):
        self.open_uri(config.SIGN_IN_METHODS)

    def _did_sign_in(self):
        self.problem = None
        self.start()
        if self.pending_add:
            self.route = ("add", self.pending_add)
            self.pending_add = None
        else:
            self.route = "main"
        self.changed()

    def _session_lost(self, error=None):
        """The server no longer takes the session (a refresh refused, the account
        disabled): signed out, and the sign-in screen says why."""
        log.warning("auth", "the session is over: %s" % (getattr(error, "code", None) or "signed out"))
        self.sign_out("the session is over")
        if isinstance(error, AuthError) and error.code is not None:
            self.problem = error.reason
            self.sign_in_failed = True
        else:
            self.problem = tr("Нужно войти заново")
        self.changed()

    def sign_out_here(self):
        """«Выйти»: this computer's device goes too (best effort), then the session."""
        own = self.own_device_id

        def gone(_=None):
            if self.settings["device"] and self.settings["device"].get("id") == own:
                self.settings["device"] = None
            self.sign_out("«Выйти»")

        log.info("auth", "«Выйти»: device %s goes too" % (own or "none"))
        if own is None:
            return self.sign_out("«Выйти»")
        self.stream.stop()
        tasks.run(self.api.delete_device, own, done=gone, fail=gone)

    def sign_out(self, why="signed out"):
        log.info("auth", "sign out: %s" % why)
        self.sign_in_failed = False
        self.stream.stop()
        self.stream.device = None
        self.no_room_for_device = False
        self.auth.sign_out()
        self._anyone_send = None
        self.anyone_sending = False
        self.anyone.clear()
        if self._going_offline:
            GLib.source_remove(self._going_offline)
            self._going_offline = None
        self.offline = False
        self.created_device = None
        self.signed_in = False
        self.email = None
        self.provider = None
        self.my_uid = None
        self.invite_url = None
        self.contacts = []
        self.route = "main"
        self.emit("signed-out")
        self.changed()

    def delete_account(self, done, fail):
        log.info("auth", "deleting the account")

        def deleted(_):
            log.info("auth", "account deleted")
            self.settings["lastSent"] = {}
            self.settings["device"] = None
            self.sign_out("the account was deleted")
            done(None)
        tasks.run(self.api.delete_me, done=deleted, fail=fail)

    @staticmethod
    def error_text(error):
        if isinstance(error, (AuthError, APIError)):
            return str(error)
        if isinstance(error, Unreachable):
            return tr("Нет связи с сервером, проверь интернет")
        return tr("Не получилось, попробуй ещё раз")
