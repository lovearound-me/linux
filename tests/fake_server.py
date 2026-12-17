"""A stand-in for Firebase's token refresh and the server on localhost, for tests and
for screenshots: REST under /v1, the stream at /v1/stream, and /test/* to
push a signal or look at what the app did.

    python3 tests/fake_server.py 8765
    LOVEAROUND_API=http://127.0.0.1:8765 \
    LOVEAROUND_TOKEN=http://127.0.0.1:8765/token python3 -m lovearound
"""
import json
import sys
import urllib.parse

import gi

gi.require_version("Soup", "3.0")
from gi.repository import GLib, Soup  # noqa: E402

INVITE = "https://lovearound.me/i/GSSV7-A33HN"
COMPUTERS = ("macos", "windows", "linux")
CODES = ["QK4TR7ZPMA", "8HXNW3DCVF", "T9MBE5KWYG", "R2JHC6NXQE", "M7VDA4TPKH"]


class Fake:
    def __init__(self):
        self.contacts = []
        self.devices = []
        self.events = []
        self.patches = []
        self.sockets = []
        self.next_id = 1
        self.anyone_sent = False
        # The `device` each socket asked for ("" without one).
        self.stream_devices = []
        self.deleted = []

    def seed(self, names, close=5):
        for i, name in enumerate(names):
            contact = {"id": "c%d" % self.next_id, "label": name, "position": i, "close": i < close, "color": i % 12}
            if i < len(names) - 1:  # the last one added before the server kept codes
                contact["invite_url"] = "https://lovearound.me/i/%s-%s" % (CODES[i % len(CODES)][:5], CODES[i % len(CODES)][5:])
            self.contacts.append(contact)
            self.next_id += 1


fake = Fake()


def reply(msg, status, body=None):
    msg.set_status(status, None)
    if body is not None:
        data = json.dumps(body).encode()
        msg.set_response("application/json", Soup.MemoryUse.COPY, data)


def body_of(msg):
    data = msg.get_request_body().flatten().get_data()
    return data


def handle(server, msg, path, query):
    method = msg.get_method()
    raw = body_of(msg)
    if path == "/token":
        form = dict(urllib.parse.parse_qsl(raw.decode()))
        if form.get("refresh_token", "").startswith("bad"):
            return reply(msg, 400, {"error": {"message": "TOKEN_EXPIRED"}})
        return reply(msg, 200, {"id_token": "id-token", "refresh_token": form.get("refresh_token"),
                                "expires_in": "3600", "user_id": "uid"})
    if path.startswith("/test/"):
        what = path[len("/test/"):]
        if what == "signal":
            for conn in fake.sockets:
                if conn.get_state() == Soup.WebsocketState.OPEN:
                    conn.send_text(json.dumps({"type": "event", "event": {"type": "signal", "v": 1}}))
            return reply(msg, 200, {"sockets": len(fake.sockets)})
        if what == "send":
            # Any message, as it is, to every socket.
            for conn in fake.sockets:
                if conn.get_state() == Soup.WebsocketState.OPEN:
                    conn.send_text(raw.decode())
            return reply(msg, 200, {})
        if what == "seed":
            fake.seed(json.loads(raw)["names"], json.loads(raw).get("close", 5))
            return reply(msg, 200, {})
        if what == "forget-device":
            # Removed from another app.
            gone = json.loads(raw)["id"]
            fake.devices[:] = [d for d in fake.devices if d["id"] != gone]
            for conn in fake.sockets:
                if conn.get_state() == Soup.WebsocketState.OPEN:
                    conn.close(Soup.WebsocketCloseCode.NORMAL, None)
            return reply(msg, 200, {})
        if what == "change-device":
            j = json.loads(raw)
            next(d for d in fake.devices if d["id"] == j["id"]).update(j)
            return reply(msg, 200, {})
        if what == "state":
            return reply(msg, 200, {"contacts": fake.contacts, "events": fake.events, "patches": fake.patches,
                                    "devices": fake.devices, "stream_devices": fake.stream_devices,
                                    "deleted": fake.deleted,
                                    "sockets": sum(c.get_state() == Soup.WebsocketState.OPEN for c in fake.sockets)})
    if not path.startswith("/v1/"):
        return reply(msg, 404, {"error": "not found"})
    if msg.get_request_headers().get_one("Authorization") != "Bearer id-token":
        return reply(msg, 401, {"error": "unauthorized"})
    route = path[len("/v1/"):]
    j = json.loads(raw) if raw else {}
    if route == "me":
        if method == "DELETE":
            fake.contacts.clear()
            return reply(msg, 204)
        return reply(msg, 200, {"uid": "uid", "invite_url": INVITE})
    if route == "contacts":
        if method == "POST":
            contact = {"id": "c%d" % fake.next_id, "label": j["label"], "position": len(fake.contacts),
                       "close": bool(j.get("close")), "invite_url": "https://lovearound.me/i/" + j["code"],
                       "color": j["color"] if j.get("color") is not None else 7}
            fake.next_id += 1
            fake.contacts.append(contact)
            return reply(msg, 201, contact)
        return reply(msg, 200, {"contacts": sorted(fake.contacts, key=lambda c: c["position"])})
    if route.startswith("contacts/"):
        id_ = route.split("/", 1)[1]
        contact = next((c for c in fake.contacts if c["id"] == id_), None)
        if contact is None:
            return reply(msg, 404, {"error": "not found"})
        if method == "DELETE":
            fake.contacts.remove(contact)
            return reply(msg, 204)
        fake.patches.append({"id": id_, **j})
        contact.update(j)
        return reply(msg, 200, contact)
    if route == "events":
        fake.events.append(j)
        if j.get("to", {}).get("anyone"):
            if fake.anyone_sent:
                return reply(msg, 429, {"error": "too many, try again later", "code": "too_many", "retry_after": 600})
            fake.anyone_sent = True
        return reply(msg, 202, {})
    if route == "devices":
        if method == "POST":
            device = {"id": "d%d" % fake.next_id, "name": j["name"], "capabilities": j["capabilities"],
                      "last_seen_at": None}
            fake.next_id += 1
            if j.get("kind") in COMPUTERS:
                # A computer signs in as its person: no token.
                # Like the server: «от кого угодно» is not set yet, and the list says false.
                device.update(kind=j["kind"], requested_capabilities=["receive"], accept_anyone=False)
                fake.devices.append(device)
                return reply(msg, 201, {"device": device})
            fake.devices.append(device)
            return reply(msg, 201, {"device": device, "token": "dev_" + "x" * 40})
        return reply(msg, 200, {"devices": fake.devices})
    if route.startswith("devices/"):
        id_, _, rest = route.split("/", 1)[1].partition("/")
        device = next((d for d in fake.devices if d["id"] == id_), None)
        if device is None:
            return reply(msg, 404, {"error": "not found"})
        if rest == "token" and method == "POST":
            return reply(msg, 200, {"token": "dev_" + "y" * 40})
        if method == "PATCH":
            fake.patches.append({"id": id_, **j})
            device.update(j)
            return reply(msg, 200, device)
        fake.devices.remove(device)
        fake.deleted.append(id_)
        return reply(msg, 204)
    return reply(msg, 404, {"error": "not found"})


def on_request(server, msg, path, query):
    try:
        handle(server, msg, path, query)
    except Exception as error:  # noqa: BLE001
        reply(msg, 500, {"error": repr(error)})


def on_stream(server, msg, path, query):
    """A computer's socket names its device: one that is not a computer of the account is 400."""
    device = dict(urllib.parse.parse_qsl(msg.get_uri().get_query() or "")).get("device")
    if device is not None and not any(d["id"] == device and d.get("kind") in COMPUTERS for d in fake.devices):
        msg.set_status(400, None)
        return
    fake.stream_devices.append(device or "")


def on_socket(server, msg, path, conn):
    fake.sockets.append(conn)
    conn.send_text(json.dumps({"type": "ready"}))


def demo_devices():
    """One of each kind, as Android's Demo.kt (for screenshots: --devices)."""
    import datetime
    now = datetime.datetime.now(datetime.timezone.utc)

    def at(hours):
        return (now + datetime.timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    receive = ["receive"]
    quiet = {"from": "23:00", "to": "08:00", "tz": "Europe/Lisbon"}
    return [
        {"id": "a1", "kind": "android", "name": "Android", "capabilities": receive, "requested_capabilities": receive,
         "accept_anyone": True, "last_seen_at": at(-0.02)},
        {"id": "a2", "kind": "ios", "name": "iPhone", "capabilities": receive, "requested_capabilities": receive,
         "accept_anyone": True, "quiet_hours": quiet, "paused_until": at(4), "last_seen_at": at(-2)},
        {"id": "a3", "kind": "linux", "name": "Этот компьютер", "capabilities": receive, "requested_capabilities": receive,
         "accept_anyone": True, "online": True, "last_seen_at": at(0)},
        {"id": "a4", "kind": "windows", "name": "Рабочий ноутбук", "capabilities": receive,
         "requested_capabilities": receive, "last_seen_at": at(-24)},
        {"id": "a5", "kind": "telegram", "name": "Telegram", "capabilities": [], "requested_capabilities": receive,
         "accept_anyone": True, "blocked": True},
        {"id": "d1", "kind": "wearos", "name": "Galaxy Watch", "capabilities": ["receive", "send"],
         "requested_capabilities": ["receive", "send"], "book": "close", "last_seen_at": at(-0.1)},
        {"id": "d2", "kind": "lamp", "name": "Котик на полке", "capabilities": receive, "requested_capabilities": receive,
         "online": True, "accept_anyone": True, "quiet_hours": quiet},
        {"id": "d3", "kind": "custom", "name": "Кнопка на столе", "capabilities": ["send"], "last_seen_at": at(-0.1)},
    ]


def make_server(port):
    server = Soup.Server()
    server.add_early_handler("/v1/stream", on_stream)
    server.add_websocket_handler("/v1/stream", None, None, on_socket)
    server.add_handler(None, on_request)
    server.listen_local(port, Soup.ServerListenOptions.IPV4_ONLY)
    return server


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    server = make_server(port)
    if "--devices" in sys.argv:
        fake.devices[:] = demo_devices()
    if "--seed" in sys.argv:
        fake.seed(["Мама", "Папа", "Аня", "Миша", "Бабушка", "Катя", "Дима", "Лена", "Серёжа"])
    print("listening on", port, flush=True)
    GLib.MainLoop().run()
