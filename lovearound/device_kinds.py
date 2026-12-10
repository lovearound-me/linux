"""The kinds of device as every app shows them: the group in «Устройства», the icon and
the kind's name, the status line and what a card holds (the server's
docs/superpowers/specs/2026-12-10-device-cards-design.md; Android's DeviceKinds.kt and the
web's device-kinds.js are the same model). Words come back as Russian keys for tr()."""
import datetime

from .i18n import N_


APPS = {"ios": ("phone", "iPhone"), "android": ("phone", N_("Телефон Android")), "macos": ("laptop", "Mac"),
        "windows": ("monitor", "Windows"), "linux": ("monitor", "Linux"), "telegram": ("telegram", "Telegram")}
THINGS = {"watchos": ("watch", "Apple Watch"), "wearos": ("watch", N_("Часы Wear OS")), "watch": ("watch", N_("Часы")),
          "lamp": ("lamp", N_("Лампа")), "toy": ("lamp", N_("Игрушка")), "custom": ("cpu", N_("Своя плата"))}
WATCHES = ("watch", "watchos", "wearos")
COMPUTERS = ("macos", "windows", "linux")
PHONES = ("ios", "android")


def kind_info(kind):
    """(group, icon, name): group "apps" or "things"; an unknown kind is «Устройство»."""
    if kind in APPS:
        return ("apps",) + APPS[kind]
    if kind in THINGS:
        return ("things",) + THINGS[kind]
    return ("things", "chip", N_("Устройство"))


def is_phone(d):
    return d.kind in PHONES


def is_computer(d):
    return d.kind in COMPUTERS


def is_telegram(d):
    return d.kind == "telegram"


def is_watch(d):
    return d.kind in WATCHES


def parse_time(text):
    try:
        at = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except (AttributeError, TypeError, ValueError):
        return None
    return at if at.tzinfo else at.replace(tzinfo=datetime.timezone.utc)


def paused_till(d, now):
    """When a phone's pause ends, if it is still ahead."""
    at = parse_time(d.paused_until)
    return at if at and at > now else None


def _does(d):
    receives, sends = "receive" in d.capabilities, "send" in d.capabilities
    if receives and sends:
        return N_("принимает и отправляет")
    return N_("принимает") if receives else N_("отправляет") if sends else N_("не принимает")


def status_line(d, now, hhmm, ago, tr=lambda key, **args: key.format(**args), own=None):
    """What follows «<kind name> · »: (text, None | "danger" | "ok"). `tr` is the app's
    translation; the default leaves the Russian. `own`: the id of the device this app is."""
    if own is not None and d.id == own:
        return tr(N_("это устройство")), "ok"
    key, args, mark = _status(d, now, hhmm, ago)
    return tr(key, **args), mark


def _status(d, now, hhmm, ago):
    if is_phone(d):
        till = paused_till(d, now)
        return (N_("на паузе до {time}"), {"time": hhmm(till)}, None) if till else (_does(d), {}, None)
    if is_telegram(d):
        return (N_("Не принимает: бот заблокирован"), {}, "danger") if d.blocked else (_does(d), {}, None)
    if is_watch(d):
        return _does(d), {}, None
    if d.online:
        return N_("в сети"), {}, "ok"
    seen = parse_time(d.last_seen_at)
    if seen:
        return N_("был в сети {ago}"), {"ago": ago(seen)}, None
    if d.link == "phone" and not is_computer(d):
        return N_("через телефон"), {}, None
    return N_("ещё не подключался"), {}, None


def _may(d, capability):
    return d.requested_capabilities is None or capability in d.requested_capabilities


def sections(d):
    """The card's parts, in order: receive, who, book, does, name, token."""
    if kind_info(d.kind)[0] == "apps":
        return ["receive", "who", "name"]
    out = []
    if d.link != "phone":
        out.append("who")
    if is_watch(d) or (d.about and _may(d, "send")):
        out.append("book")
    out += ["does", "name"]
    if d.requested_capabilities is None and not is_watch(d) and d.link != "phone":
        out.append("token")
    return out


def removal(d, own=None):
    """"hide" (it comes back by itself), "unlink" (Telegram), "disconnect", or None for the
    device this app is (`own`): it would come back at its next connect."""
    if own is not None and d.id == own:
        return None
    if is_telegram(d):
        return "unlink"
    return "hide" if kind_info(d.kind)[0] == "apps" else "disconnect"


def groups(devices):
    """[(group, devices)]: apps first, each in the server's order, empty ones left out."""
    out = [(g, [d for d in devices if kind_info(d.kind)[0] == g]) for g in ("apps", "things")]
    return [(g, ds) for g, ds in out if ds]
