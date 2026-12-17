"""Sign-in, the API, the stream and the menu against tests/fake_server.py."""
import collections
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.parse
import urllib.request

from lovearound import config, signinbox, tray
from lovearound.api import APIError
from lovearound.auth import Auth, AuthError, MemoryStore, Session
from lovearound.http import Unreachable
from lovearound.model import AppModel
from lovearound.settings import Settings
from tests import until

HERE = os.path.dirname(os.path.abspath(__file__))


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class FakeOverlay:
    def __init__(self):
        self.played = []

    def play(self, color, emoji, count, calm, incoming=False):
        self.played.append((color, incoming))


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        port = free_port()
        cls.base = "http://127.0.0.1:%d" % port
        cls.server = subprocess.Popen([sys.executable, os.path.join(HERE, "fake_server.py"), str(port), "--seed"],
                                      stdout=subprocess.PIPE, text=True)
        cls.server.stdout.readline()
        cls.saved = config.API_BASE, config.FIREBASE_TOKEN
        config.API_BASE = cls.base
        config.FIREBASE_TOKEN = cls.base + "/token"

    @classmethod
    def tearDownClass(cls):
        cls.server.terminate()
        cls.server.wait()
        config.API_BASE, config.FIREBASE_TOKEN = cls.saved

    def state(self):
        with urllib.request.urlopen(self.base + "/test/state") as r:
            return json.load(r)

    def push_signal(self):
        urllib.request.urlopen(urllib.request.Request(self.base + "/test/signal", data=b"{}")).close()

    # ---- sign-in ------------------------------------------------------------------

    def test_dead_refresh_token_ends_session(self):
        auth = Auth(MemoryStore(Session("uid", "me@example.com", "bad-token")))
        with self.assertRaises(AuthError) as error:
            auth.token()
        self.assertTrue(error.exception.ends_session)

    def test_sign_in_callback_needs_our_state(self):
        auth = Auth(MemoryStore())
        url = auth.sign_in_url()
        # «Открыть ещё раз» opens the same page: a tab already open still signs in.
        self.assertEqual(auth.sign_in_url(), url)
        query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
        state = query["state"]
        sealed = signinbox.seal(query["key"], state, {"uid": "u", "email": "g@example.com", "rt": "refresh-1"})
        with self.assertRaises(AuthError):
            auth.complete_sign_in("lovearound://signin?state=OTHER&uid=u&email=e&rt=refresh-1")
        # Sealed with the state as associated data: another state doesn't open it.
        with self.assertRaises(AuthError):
            auth.complete_sign_in("lovearound://signin?" + urllib.parse.urlencode(
                {"state": state, **signinbox.seal(query["key"], "OTHER", {"uid": "u", "rt": "r"})}))
        # Sealed to someone else's key.
        with self.assertRaises(AuthError):
            auth.complete_sign_in("lovearound://signin?" + urllib.parse.urlencode(
                {"state": state, **signinbox.seal(signinbox.SignInKey().public, state, {"uid": "u", "rt": "r"})}))
        self.assertIsNone(auth.session)
        auth.complete_sign_in("lovearound://signin?" + urllib.parse.urlencode({"state": state, **sealed}))
        self.assertEqual(auth.session.email, "g@example.com")
        # Used once.
        with self.assertRaises(AuthError):
            auth.complete_sign_in("lovearound://signin?" + urllib.parse.urlencode({"state": state, **sealed}))

    def test_sign_in_callback_from_the_old_site(self):
        auth = Auth(MemoryStore())
        state = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(auth.sign_in_url()).query))["state"]
        auth.complete_sign_in("needed://signin?state=%s&uid=u&email=g@example.com&rt=refresh-1" % state)
        self.assertEqual(auth.session.email, "g@example.com")

    def test_the_same_sign_in_link_twice_is_no_error(self):
        # The browser may hand the link over again (the page's redirect, then
        # its "back" button): signed in by the first, the second says nothing.
        with tempfile.TemporaryDirectory() as tmp:
            m = AppModel(Auth(MemoryStore()), Settings(os.path.join(tmp, "settings.json")))
            m.overlay = FakeOverlay()
            m.open_uri = lambda uri: None
            m.sign_in_in_browser()
            query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(m.auth.sign_in_url()).query))
            link = "lovearound://signin?" + urllib.parse.urlencode(
                {"state": query["state"], **signinbox.seal(query["key"], query["state"], {"uid": "uid", "rt": "refresh-1"})})
            m.handle(link)
            m.handle(link)
            self.assertTrue(until(lambda: m.signed_in and not m.waiting_for_browser))
            self.assertTrue(until(lambda: m.online))
            m.handle(link)
            self.assertFalse(until(lambda: m.problem, timeout=1))
            self.assertTrue(m.signed_in)
            m.stream.stop()

    # ---- the app ------------------------------------------------------------------

    def test_model_menu_send_and_receive(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = Settings(os.path.join(tmp, "settings.json"))
            m = AppModel(Auth(MemoryStore(Session("uid", "me@example.com", "refresh-1"))), settings)
            m.overlay = FakeOverlay()
            m.start()
            # Online on the socket of this computer's device, made at the first load.
            self.assertTrue(until(lambda: m.online and m.contacts and settings["device"]
                                  and self.state()["stream_devices"][-1] == settings["device"]["id"]))
            self.assertEqual(m.invite_url, "https://lovearound.me/i/GSSV7-A33HN")
            # Each contact's own link comes along, for passing them on; old ones have none.
            self.assertEqual(m.contacts[0].invite_url, "https://lovearound.me/i/QK4TR-7ZPMA")
            self.assertIsNone(next(c for c in m.contacts if c.label == "Серёжа").invite_url)

            actions = {k: (lambda: None) for k in ("popup", "book", "add", "updates", "quit", "settings", "toggle",
                                                    "report", "copy-report", "log-folder")}
            keys = [item.key for item in tray.menu_items(m, actions)]
            self.assertIn("anyone", keys)
            # Five close and four others: a short book fits whole.
            self.assertEqual(sum(k.startswith("c:") for k in keys), 5 + 4)
            self.assertNotIn("book-all", keys)

            papa = next(c for c in m.contacts if c.label == "Папа")
            m.send(papa)
            self.assertTrue(until(lambda: {"type": "signal", "to": {"contact": papa.id}} in self.state()["events"]))
            # The sender sees the glow in the contact's color, not as an incoming one.
            self.assertEqual(m.overlay.played[-1], (m.color_for(papa).color, False))
            self.assertIn("Папа — улетело ♥", [i.label for i in tray.menu_items(m, actions)])

            # Incoming: in the user's own color.
            m.overlay.played.clear()
            self.push_signal()
            self.assertTrue(until(lambda: m.overlay.played))
            self.assertEqual(m.overlay.played, [(m.signal_color, True)])

            # Paused: nothing shows.
            m.overlay.played.clear()
            m.pause("hour")
            self.push_signal()
            until(lambda: False, timeout=0.5)
            self.assertEqual(m.overlay.played, [])
            m.resume()
            m.stream.stop()

    def test_contact_colors_are_kept_on_the_server(self):
        with tempfile.TemporaryDirectory() as tmp:
            m = AppModel(Auth(MemoryStore(Session("uid", "me@example.com", "refresh-1"))), Settings(os.path.join(tmp, "settings.json")))
            m.overlay = FakeOverlay()
            m.start()
            self.assertTrue(until(lambda: m.online and len(m.contacts) > 2))
            # Read from the contact, not from the place in the list.
            second = m.contacts[1]
            self.assertEqual(m.color_index(second), second.color)
            # A new one starts in a color nobody has yet, and the server gets it.
            used = {c.color for c in m.contacts}
            color = m.free_color
            self.assertTrue(len(used) >= 12 or color not in used)
            added = []
            m.add_contact("QK4TR7ZPMA", "Новый", color, False, added.append, self.fail)
            self.assertTrue(until(lambda: added))
            self.assertEqual(added[0].color, color)
            self.assertEqual(next(c for c in self.state()["contacts"] if c["id"] == added[0].id)["color"], color)
            # A rename alone sends no color; a repaint sends only the color.
            id_, label, was = second.id, second.label, second.color
            now = (was + 1) % 12
            done = []
            m.update_contact(m.contact(id_), "Другое имя", was, done.append)
            self.assertTrue(until(lambda: len(done) == 1))
            m.update_contact(m.contact(id_), "Другое имя", now, done.append)
            self.assertTrue(until(lambda: len(done) == 2))
            patches = [p for p in self.state()["patches"] if p["id"] == id_]
            self.assertEqual(patches[-2:], [{"id": id_, "label": "Другое имя"}, {"id": id_, "color": now}])
            self.assertEqual(m.contact(id_).color, now)
            # Nothing about contacts' colors stays on this computer.
            self.assertNotIn("contactColors", Settings(os.path.join(tmp, "settings.json")).values)
            # The book as it was, for the other tests.
            m.update_contact(m.contact(id_), label, was, done.append)
            m.remove(added[0], done.append, self.fail)
            self.assertTrue(until(lambda: len(done) == 4))
            m.stream.stop()

    def test_this_computer_is_a_device(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = Settings(os.path.join(tmp, "settings.json"))
            settings["receiveHere"] = False
            m = AppModel(Auth(MemoryStore(Session("uid", "me@example.com", "refresh-1"))), settings)
            m.overlay = FakeOverlay()
            m.start()
            # The first load makes the device, and the socket opens again as the device's.
            self.assertTrue(until(lambda: m.online and settings["device"]))
            mine = settings["device"]
            self.assertEqual(mine["uid"], "uid")
            device = next(d for d in self.state()["devices"] if d["id"] == mine["id"])
            self.assertEqual((device["kind"], device["capabilities"], device["accept_anyone"]), ("linux", [], True), device)
            # The first load after does not take the unset «от кого угодно» for an off one.
            m.reload()
            until(lambda: False, timeout=0.5)
            self.assertTrue(m.get("acceptAnyone"))
            self.assertTrue(until(lambda: self.state()["stream_devices"][-1] == mine["id"] and m.online))
            # The switches change the device.
            m.set("acceptAnyone", False)
            self.assertTrue(until(lambda: {"id": mine["id"], "accept_anyone": False} in self.state()["patches"]))
            # Another app switched it on: this one shows it at the next load.
            urllib.request.urlopen(urllib.request.Request(self.base + "/test/change-device",
                                                          data=json.dumps({"id": mine["id"], "capabilities": ["receive"]}).encode())).close()
            m.reload()
            self.assertTrue(until(lambda: m.get("receiveHere")))
            # Removed from another app: made again at the next connect.
            urllib.request.urlopen(urllib.request.Request(self.base + "/test/forget-device",
                                                          data=json.dumps({"id": mine["id"]}).encode())).close()
            self.assertTrue(until(lambda: settings["device"] and settings["device"]["id"] != mine["id"] and m.online, timeout=10))
            again = settings["device"]["id"]
            self.assertTrue(until(lambda: self.state()["stream_devices"][-1] == again))
            # Signing out here takes it away.
            m.sign_out_here()
            self.assertTrue(until(lambda: again in self.state()["deleted"]))
            self.assertTrue(until(lambda: not m.signed_in))
            self.assertIsNone(settings["device"])

    def test_a_refused_signal_to_anyone_counts_down_exactly(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = Settings(os.path.join(tmp, "settings.json"))
            m = AppModel(Auth(MemoryStore(Session("uid", "me@example.com", "refresh-1"))), settings)
            m.overlay = FakeOverlay()
            m.signed_in = True
            m.send_to_anyone()
            self.assertTrue(until(lambda: settings["anyoneSentAt"] is not None))
            m.anyone.clear()
            m.send_to_anyone()
            self.assertTrue(until(lambda: settings["anyoneSentAt"] is not None))
            # The fake server says 600 s are left of its hour.
            self.assertAlmostEqual(m.anyone_wait(), 10, delta=1)

    def push_limits(self, message):
        urllib.request.urlopen(urllib.request.Request(self.base + "/test/send", data=message.encode())).close()

    def test_the_hour_of_anyone_comes_over_the_socket(self):
        with tempfile.TemporaryDirectory() as tmp:
            m = AppModel(Auth(MemoryStore(Session("uid", "me@example.com", "refresh-1"))), Settings(os.path.join(tmp, "settings.json")))
            m.overlay = FakeOverlay()
            m.start()
            self.assertTrue(until(lambda: m.online and m.settings["device"] and self.state()["stream_devices"][-1] == m.settings["device"]["id"]))
            changes = []
            m.connect("changed", lambda _: changes.append(m.anyone_wait()))

            def label():
                return next(i for i in tray.menu_items(m, collections.defaultdict(str)) if i.key == "anyone").label

            # One went from another device: the menu says when, and not «Улетело».
            self.push_limits('{"type": "limits", "anyone_in": 3540}')
            self.assertTrue(until(lambda: 59 in changes))
            self.assertEqual(label(), "Кому-нибудь — через 59 мин")
            self.push_limits('{"type": "limits", "anyone_in": 3600}')
            self.assertTrue(until(lambda: 60 in changes))
            self.assertEqual(label(), "Кому-нибудь — через 60 мин")
            for bad in ('{"type": "limits"}', '{"type": "limits", "anyone_in": "0"}', '{"type": "limits", "anyone_in": -1}'):
                self.push_limits(bad)
            until(lambda: False, timeout=0.3)
            self.assertEqual(m.anyone_wait(), 60)
            self.push_limits('{"type": "limits", "anyone_in": 0}')
            self.assertTrue(until(lambda: m.anyone_wait() is None))
            self.assertEqual(label(), "Кому-нибудь на свете")

            # `limits` while a send is on its way; then the answer, or none.
            answer, result = threading.Event(), []

            def signal_anyone():
                answer.wait(5)
                if result:
                    raise result[0]
            m.api.signal_anyone = signal_anyone
            result.append(Unreachable("no network"))
            m.send_to_anyone()
            self.push_limits('{"type": "limits", "anyone_in": 1800}')
            self.assertTrue(until(lambda: m.anyone_wait() == 30))
            answer.set()
            self.assertTrue(until(lambda: not m.anyone_sending))
            self.assertEqual((m.anyone_wait(), m.anyone_just_sent()), (30, False))

            self.push_limits('{"type": "limits", "anyone_in": 0}')
            self.assertTrue(until(lambda: m.anyone_wait() is None))
            answer.clear()
            result.clear()
            m.send_to_anyone()
            self.push_limits('{"type": "limits", "anyone_in": 3600}')
            self.assertTrue(until(lambda: m.anyone_wait() == 60))
            self.assertEqual(label(), "Кому-нибудь — через 60 мин")
            answer.set()
            self.assertTrue(until(lambda: label() == "Улетело кому-то ♥"))
            # The socket was open before the answer: it can't shorten the hour.
            self.push_limits('{"type": "limits", "anyone_in": 0}')
            until(lambda: False, timeout=0.3)
            self.assertEqual(m.anyone_wait(), 60)

            # Signed out with an answer still on its way: nothing is left of the hour.
            m.anyone.clear()
            answer.clear()
            m.send_to_anyone()
            m.sign_out()
            answer.set()
            until(lambda: False, timeout=0.3)
            self.assertEqual((m.anyone_wait(), m.anyone_just_sent(), m.anyone_sending), (None, False, False))
            self.assertIsNone(m.settings["anyoneSentAt"])

    def test_api_errors(self):
        from lovearound.api import API
        api = API(Auth(MemoryStore(Session("uid", "me@example.com", "refresh-1"))))
        with self.assertRaises(APIError) as missing:
            api.update_contact("nobody", label="x")
        self.assertEqual(str(missing.exception), "Не нашли")
        device, token = api.add_device("Лампа", ["signal"])
        self.assertTrue(token.startswith("dev_"))
        self.assertIn(device.id, [d.id for d in api.devices()])
        api.delete_device(device.id)

    def test_change_device(self):
        from lovearound.api import API
        api = API(Auth(MemoryStore(Session("uid", "me@example.com", "refresh-1"))))
        device, _ = api.add_device("Лампа", ["receive"])
        changed = api.change_device(device.id, {"name": "Котик", "quiet_hours": {"from": "23:00", "to": "08:00", "tz": "UTC"}})
        self.assertEqual((changed.name, changed.quiet_hours["from"]), ("Котик", "23:00"))
        self.assertEqual(api.change_device(device.id, {"quiet_hours": None}).quiet_hours, None)
        self.assertTrue(api.new_device_token(device.id).startswith("dev_"))
        api.delete_device(device.id)


if __name__ == "__main__":
    unittest.main()
