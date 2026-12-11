"""The server's REST API; see docs/schema.md. Called on worker threads."""
import time
from dataclasses import dataclass

from . import config, http, log
from .i18n import N_, tr


@dataclass
class Contact:
    """A contact from the server, with the owner's color for them."""

    # The server's id for this entry; the person's own id never leaves it.
    id: str
    label: str
    position: int = 0
    # A close person: a circle on top of the menu, first in the book.
    close: bool = False
    # The person's Love ID link, to pass on to people who know them; None for
    # contacts added before the server kept it, or by a wrong code.
    invite_url: str = None
    # An index into the palette, kept on the server so every device shows the
    # same one; None from a server older than the field.
    color: int = None

    @classmethod
    def from_json(cls, j):
        return cls(str(j["id"]), j.get("label") or "", int(j.get("position") or 0), bool(j.get("close")),
                   j.get("invite_url") or None, int(j["color"]) if j.get("color") is not None else None)


@dataclass
class Device:
    """One place the hearts go: a phone, a computer, Telegram, a watch, a lamp, a board."""

    id: str
    name: str
    capabilities: list
    last_seen_at: str = None
    kind: str = None
    online: bool = False
    # Paired devices: what the device itself can do; None for a board made in an app.
    requested_capabilities: list = None
    accept_anyone: bool = False
    # {"from": "23:00", "to": "08:00", "tz": "Europe/Lisbon"} or None.
    quiet_hours: dict = None
    # "all", "close" or a list of contact ids.
    book: object = None
    # A phone's pause: no notification until then.
    paused_until: str = None
    # Telegram: «Принимает» went off because the bot is blocked.
    blocked: bool = False
    # What the device told about itself (parts); None if nothing.
    about: dict = None
    # "phone": it talks through a phone over Bluetooth.
    link: str = None

    @classmethod
    def from_json(cls, j):
        requested = j.get("requested_capabilities")
        return cls(str(j["id"]), j.get("name") or "", list(j.get("capabilities") or []), j.get("last_seen_at"),
                   j.get("kind"), bool(j.get("online")), list(requested) if isinstance(requested, list) else None,
                   bool(j.get("accept_anyone")), j.get("quiet_hours") or None, j.get("book"), j.get("paused_until"),
                   bool(j.get("blocked")), j.get("about") or None, j.get("link"))


def too_many_key(retry_after):
    """A 429's words by the server's wait in seconds: a minute, a few minutes, or an hour
    (also when the wait is not known). A Russian key for tr()."""
    if retry_after is None or retry_after > 1200:
        return N_("Слишком много попыток, попробуй через час")
    if retry_after <= 90:
        return N_("Слишком много попыток, попробуй через минуту")
    return N_("Слишком много попыток, попробуй через несколько минут")


def anyone_sent_after_429(now, retry_after):
    """When the last signal to anyone went (seconds), for a 429 to one: the server says how
    long is left of its hour. Not known: as if it went two minutes ago."""
    if retry_after is None:
        return now - 120
    return now - (3600 - retry_after)


class APIError(Exception):
    def __init__(self, status, message="", retry_after=None):
        super().__init__("%d %s" % (status, message))
        self.status = status
        self.message = message
        # A limit's wait in seconds (429), if the server said it.
        self.retry_after = retry_after

    def __str__(self):
        if self.status == 400 and self.message == "own_code":
            return tr("Это твоя собственная ссылка")
        if self.status == 400 and self.message == "code":
            return tr("Не похоже на ссылку-приглашение")
        if self.status == 409 and self.message == "book_full":
            return tr("В списке уже 200 человек")
        if self.status == 409 and self.message == "no_token":
            return tr("Подключи заново по коду")
        if self.status == 409 and self.message == "too_many_devices":
            return tr("Устройств уже много, отключи лишние")
        if self.status == 409 and self.message == "too_many_close":
            return tr("Рядом уже 12 человек: сначала убери кого-нибудь.")
        return {
            404: tr("Не нашли"),
            409: tr("Уже есть в списке"),
            429: tr(too_many_key(self.retry_after)),
        }.get(self.status, tr("Сервер не ответил, попробуй ещё раз"))


class API:
    def __init__(self, auth):
        self.auth = auth

    def me(self):
        return self._request("GET", "v1/me")

    def contacts(self):
        return [Contact.from_json(j) for j in self._request("GET", "v1/contacts").get("contacts") or []]

    def add_contact(self, code, label, close, color):
        """Always answers the same whether or not the code belongs to anyone."""
        return Contact.from_json(self._request("POST", "v1/contacts",
                                               {"code": code, "label": label, "close": close, "color": color}))

    def update_contact(self, id_, label=None, position=None, close=None, color=None):
        body = {k: v for k, v in (("label", label), ("position", position), ("close", close), ("color", color))
                if v is not None}
        self._request("PATCH", "v1/contacts/" + id_, body)

    def delete_contact(self, id_):
        self._request("DELETE", "v1/contacts/" + id_)

    def signal(self, contact_id):
        self._request("POST", "v1/events", {"type": "signal", "to": {"contact": contact_id}})

    def signal_anyone(self):
        """202 even with nobody online to take it; 429 if one already went this hour."""
        self._request("POST", "v1/events", {"type": "signal", "to": {"anyone": True}})

    def devices(self):
        return [Device.from_json(j) for j in self._request("GET", "v1/devices").get("devices") or []]

    def add_device(self, name, capabilities):
        """The token comes back only here, once."""
        j = self._request("POST", "v1/devices", {"name": name, "kind": "custom", "capabilities": capabilities})
        return Device.from_json(j["device"]), j["token"]

    def make_device(self, kind, name):
        """This app's own device (a computer or a phone): it signs in as its person, no token."""
        j = self._request("POST", "v1/devices", {"kind": kind, "name": name, "capabilities": ["receive"]})
        return Device.from_json(j["device"])

    def delete_device(self, id_):
        self._request("DELETE", "v1/devices/" + id_)

    def change_device(self, id_, change):
        """Name, capabilities, accept_anyone, quiet_hours, book: the device as it is after."""
        return Device.from_json(self._request("PATCH", "v1/devices/" + id_, change))

    def new_device_token(self, id_):
        """A board's new token, shown once; the old one stops at once."""
        return self._request("POST", "v1/devices/%s/token" % id_)["token"]

    def delete_me(self):
        self._request("DELETE", "v1/me")

    def _request(self, method, path, body=None):
        """Logged: method, path (ids only), status, the error code, how long it took. Never the
        token or a body."""
        for attempt in range(2):
            token = self.auth.token(force_refresh=attempt > 0)
            headers = {"Authorization": "Bearer " + token, "X-Client": config.CLIENT}
            started = time.monotonic()
            try:
                status, json_ = http.call(method, config.API_BASE + "/" + path, body=body, headers=headers)
            except http.Unreachable as error:
                log.warning("api", "%s /%s: no answer after %d ms: %s" % (
                    method, path, (time.monotonic() - started) * 1000, error))
                raise
            ms = (time.monotonic() - started) * 1000
            if status == 401 and attempt == 0:
                log.info("api", "%s /%s → 401 in %d ms; again with a fresh token" % (method, path, ms))
                continue
            if not 200 <= status < 300:
                # `code` is for programs; `error` is the same in words and may change.
                wait = json_.get("retry_after")
                wait = wait if isinstance(wait, (int, float)) and not isinstance(wait, bool) and wait > 0 else None
                code = json_.get("code") or json_.get("error") or ""
                log.warning("api", "%s /%s → %d %s in %d ms%s" % (method, path, status, code or "(no code)", ms,
                                                                 ", retry after %d s" % wait if wait else ""))
                raise APIError(status, code, retry_after=wait)
            log.info("api", "%s /%s → %d in %d ms" % (method, path, status, ms))
            return json_
        raise APIError(401, "unauthorized")
