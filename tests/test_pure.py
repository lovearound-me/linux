"""What needs no display and no server: links, pauses, the effect, the icons."""
import datetime
import random
import time
import types
import unittest

import cairo

from lovearound import effect, i18n, icons, model, palette, signinbox, update

i18n.set_language("ru")


class InviteTest(unittest.TestCase):
    def test_links_and_codes(self):
        for text in ("GSSV7-A33HN", "gssv7a33hn", " https://lovearound.me/i/GSSV7-A33HN ",
                     "lovearound://add/GSSV7-A33HN", "needed://add/GSSV7-A33HN", "https://lovearound.me/i/GSSV7-A33HN?from=mail#x"):
            self.assertIsNotNone(model.invite_id(text), text)
            self.assertEqual(model.bare(model.invite_id(text)), "GSSV7A33HN")

    def test_typos(self):
        # Too short, too long, and the letters the server never uses.
        for text in ("", None, "GSSV7-A33H", "GSSV7-A33HNN", "GSSV0-A33HN", "GSSV7-A33HL", "https://lovearound.me/"):
            self.assertIsNone(model.invite_id(text), text)


class WordsTest(unittest.TestCase):
    def test_people_count(self):
        self.assertEqual(model.people_count(1), "1 человек")
        self.assertEqual(model.people_count(2), "2 человека")
        self.assertEqual(model.people_count(5), "5 человек")
        self.assertEqual(model.people_count(12), "12 человек")
        self.assertEqual(model.people_count(23), "23 человека")

    def test_gaps(self):
        self.assertEqual(model.gap_index(1), 0)
        self.assertEqual(model.gap_index(17), model.GAPS.index(15))
        self.assertEqual(model.gap_title(5), "5 с")
        self.assertEqual(model.gap_title(900), "15 мин")
        self.assertEqual(model.gap_title(3600), "1 ч")


class PauseTest(unittest.TestCase):
    def test_until_morning(self):
        night = datetime.datetime(2026, 10, 30, 23, 15)
        self.assertEqual(model.until_morning(night), datetime.datetime(2026, 10, 31, 8, 0))
        early = datetime.datetime(2026, 10, 30, 6, 0)
        self.assertEqual(model.until_morning(early), datetime.datetime(2026, 10, 30, 8, 0))
        eight = datetime.datetime(2026, 10, 30, 8, 0)
        self.assertEqual(model.until_morning(eight), datetime.datetime(2026, 10, 31, 8, 0))


class EffectTest(unittest.TestCase):
    def test_glow_flashes_and_ends_dark(self):
        self.assertAlmostEqual(effect.glow_alpha(0, False), 0)
        self.assertAlmostEqual(effect.glow_alpha(effect.GLOW_DURATION, False), 0)
        peak = max(effect.glow_alpha(t / 100, False) for t in range(int(effect.GLOW_DURATION * 100)))
        self.assertGreater(peak, 0.95)
        # Calm: one soft swell, never the full flash.
        calm = max(effect.glow_alpha(t / 100, True) for t in range(int(effect.GLOW_DURATION * 100)))
        self.assertLess(calm, 0.75)

    def test_particles(self):
        fx = effect.Effect(0xE86A9A, "warm", 30, False, 1920, 1080, random.Random(1))
        self.assertEqual(len(fx.particles), 30)
        self.assertGreaterEqual(fx.duration, effect.GLOW_DURATION)
        for p in fx.particles:
            self.assertIsNone(p.at(p.delay - 0.01))
            x, y, alpha, scale, angle = p.at(p.delay + 0.001)
            # Starts below the bottom edge, ends risen and gone.
            self.assertGreater(y, 1080)
            last = p.at(p.delay + p.duration * 0.99999)
            self.assertLess(last[1], 1080 - p.rise + 1)
            self.assertAlmostEqual(last[2], 0, places=3)
            self.assertIsNone(p.at(p.end + 0.01))
        self.assertEqual(effect.Effect(0, "warm", 30, True, 100, 100).particles, [])

    def test_draw_paints_the_edges_only(self):
        width, height = 400, 300
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
        cr = cairo.Context(surface)
        effect.draw_glow(cr, width, height, 0xE86A9A, 1.0)
        surface.flush()
        data = surface.get_data()
        stride = surface.get_stride()

        def alpha(x, y):
            return data[y * stride + x * 4 + 3]
        self.assertGreater(alpha(0, height // 2), 200)
        self.assertGreater(alpha(width // 2, 0), 200)
        self.assertEqual(alpha(width // 2, height // 2), 0)


class ProviderTest(unittest.TestCase):
    def test_provider_comes_from_the_id_token(self):
        import base64
        import json
        from lovearound.auth import Auth, MemoryStore, Session

        def token(claims):
            payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
            return "header.%s.signature" % payload

        auth = Auth(MemoryStore(Session("uid", "x@privaterelay.appleid.com", "rt")))
        self.assertIsNone(auth.provider)
        auth._id_token = token({"firebase": {"sign_in_provider": "apple.com"}})
        self.assertEqual(auth.provider, "apple.com")
        for broken in ("id-token", token({}), token({"firebase": "x"}), "a.!!!.b"):
            auth._id_token = broken
            self.assertIsNone(auth.provider)


class IconsTest(unittest.TestCase):
    def test_argb_unpremultiplied(self):
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 2, 1)
        cr = cairo.Context(surface)
        cr.set_source_rgba(1, 0, 0, 0.5)
        cr.paint()
        surface.flush()
        out = icons.argb_bytes(surface)
        self.assertEqual(len(out), 8)
        a, r, g, b = out[:4]
        self.assertIn(a, (127, 128))
        self.assertGreater(r, 250)
        self.assertEqual((g, b), (0, 0))

    def test_icons_draw(self):
        for px in (16, 22, 32, 48):
            self.assertEqual(icons.tray_surface(px).get_width(), px)
        self.assertTrue(icons.dot_png(palette.at(0), "М").startswith(b"\x89PNG"))
        self.assertTrue(icons.star_png(on=False).startswith(b"\x89PNG"))
        self.assertTrue(icons.update_png().startswith(b"\x89PNG"))
        for px in (16, 22, 64):
            plain, marked = (icons.argb_bytes(icons.tray_surface(px, update=u)) for u in (False, True))
            self.assertNotEqual(plain, marked)
            # The mark sits in the lower right corner and leaves the top of the heart alone.
            top = px * 4 * int(px * 0.4)
            self.assertEqual(plain[:top], marked[:top])
        self.assertEqual(icons.app_icon(64).get_width(), 64)

    def test_sign_in_marks_draw(self):
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 24, 24)
        cr = cairo.Context(surface)
        icons.apple_path(cr, 0, 0, 24)
        x1, y1, x2, y2 = cr.fill_extents()
        # The whole logo, inside its box.
        self.assertGreater(y2 - y1, 18)
        self.assertTrue(0 < x1 < x2 < 24 and 0 < y1 < y2 < 24)
        for mark in (icons.mail_mark, icons.arrow_mark):
            cr.new_path()
            mark(cr, 0, 0, 24)
            self.assertGreater(cr.stroke_extents()[2], 15)
        icons.google_mark(cr, 12, 12, 20)


if __name__ == "__main__":
    unittest.main()


class SignInBoxTest(unittest.TestCase):
    # Sealed by the site's own code (site/src/signin/index.html, run in Node)
    # to this test-only key; the Mac and Windows tests open the same box.
    VECTOR = {
        "private_hex": "4c2a58504a9ae04a67d8f4ea50fd1f79943658449178467b6854456604816a29",
        "state": "TEST-STATE-0001",
        "epk": "BPGVN5XMnukYvRdgRHgIG9npiQ9dDmJh93RUP-HARwZY8WpuEJ0p3M1s40BK0zyhmSBi_bC_d9PggnPnV9SvmUE",
        "box": "nJB8DhyMR8ozaHyBDHHt6iXCFnYqjbcs-b39tBZVSjYV8CoVjf6xMtk5VXeXAoSYb895DC4vCFBw1KgUPaM6chi1kCMRjCSuwqvWHBb-ls8bxc1ElvhJIBo3iPUIuV35",
    }

    def key(self):
        from cryptography.hazmat.primitives.asymmetric import ec
        key = signinbox.SignInKey()
        key._private = ec.derive_private_key(int(self.VECTOR["private_hex"], 16), ec.SECP256R1())
        return key

    def test_opens_what_the_site_sealed(self):
        v = self.VECTOR
        self.assertEqual(self.key().open(v["epk"], v["box"], v["state"]),
                         {"uid": "uid-42", "email": "hleb@example.com", "rt": "AMf-refresh-token"})

    def test_rejects_another_state_or_a_changed_box(self):
        v = self.VECTOR
        with self.assertRaises(ValueError):
            self.key().open(v["epk"], v["box"], "OTHER")
        flipped = v["box"][:20] + ("A" if v["box"][20] != "A" else "B") + v["box"][21:]
        with self.assertRaises(ValueError):
            self.key().open(v["epk"], flipped, v["state"])
        with self.assertRaises(ValueError):
            signinbox.SignInKey().open(v["epk"], v["box"], v["state"])

    def test_round_trip(self):
        key = signinbox.SignInKey()
        self.assertEqual(len(key.public), 87)
        sealed = signinbox.seal(key.public, "S", {"uid": "u", "rt": "r"})
        self.assertEqual(key.open(sealed["epk"], sealed["box"], "S"), {"uid": "u", "rt": "r"})


class TrayUpdateTest(unittest.TestCase):
    """A release to install shows at the bottom of the heart's menu, signed in or out."""

    def items(self, update):
        from lovearound import tray
        actions = {k: (lambda: None) for k in ("popup", "updates", "update", "report", "copy-report",
                                                "log-folder", "quit")}
        return {i.key: i for i in tray.menu_items(types.SimpleNamespace(signed_in=False), actions, update)}

    def test_the_menu_offers_a_release_in_place_of_the_check(self):
        for update in (None, ("idle", None), ("checking", None), ("latest", None), ("check-failed", None)):
            items = self.items(update)
            self.assertIn("updates", items, update)
            self.assertNotIn("update", items, update)
        for state in ("available", "install-failed"):
            items = self.items((state, "0.2.11"))
            self.assertNotIn("updates", items)
            self.assertEqual(items["update"].label, "Обновить до 0.2.11")
            self.assertTrue(items["update"].enabled)
            self.assertTrue(items["update"].icon)
        installing = self.items(("installing", "0.2.11"))["update"]
        self.assertEqual(installing.label, "Обновляю…")
        self.assertFalse(installing.enabled)


class TrayRegistrationTest(unittest.TestCase):
    """The watcher dropping our item while we're alive makes us register again."""

    def test_registers_again_when_dropped(self):
        from gi.repository import GLib
        from lovearound import tray

        class Connection:
            calls = []

            def get_unique_name(self):
                return ":1.109"

            def call(self, *args):
                self.calls.append(args[3])

        class Model:
            pass

        t = tray.Tray(Model(), {})
        c = Connection()
        t.registered = True
        t._unregistered(c, None, None, None, None, GLib.Variant("(s)", ("org.kde.Other-1-1",)))
        self.assertTrue(t.registered)
        t._unregistered(c, None, None, None, None, GLib.Variant("(s)", (":1.109@/StatusNotifierItem",)))
        self.assertFalse(t.registered)
        context = GLib.MainContext.default()
        end = time.monotonic() + 2
        while not c.calls and time.monotonic() < end:
            context.iteration(False)
            time.sleep(0.01)
        self.assertEqual(c.calls, ["RegisterStatusNotifierItem"])


class KeyringPlanTest(unittest.TestCase):
    def test_signed_out_never_prompts(self):
        from lovearound.auth import load_plan
        self.assertEqual(load_plan("none", locked=True), "skip")
        self.assertEqual(load_plan("signedOut", locked=True), "skip")

    def test_a_stored_or_unknown_session_unlocks(self):
        from lovearound.auth import load_plan
        self.assertEqual(load_plan("stored", locked=True), "unlock")
        self.assertEqual(load_plan(None, locked=True), "unlock")

    def test_a_pending_sign_out_deletes_instead_of_loading(self):
        from lovearound.auth import load_plan
        self.assertEqual(load_plan("signedOut", locked=False), "delete")

    def test_an_unlocked_keyring_is_looked_up(self):
        from lovearound.auth import load_plan
        for flag in (None, "none", "stored"):
            self.assertEqual(load_plan(flag, locked=False), "lookup")


class SignOutTest(unittest.TestCase):
    def test_signing_out_twice_clears_the_store_once(self):
        from lovearound.auth import Auth, MemoryStore, Session

        class CountingStore(MemoryStore):
            clears = 0

            def clear(self):
                self.clears += 1
                super().clear()

        store = CountingStore(Session("uid", "me@example.com", "rt"))
        auth = Auth(store)
        auth.sign_out()
        auth.sign_out()
        self.assertEqual(store.clears, 1)


class SecretStoreSaveTest(unittest.TestCase):
    def store(self, flag, result):
        from lovearound.auth import SecretStore

        class FakeSecret:
            COLLECTION_DEFAULT = "default"

            @staticmethod
            def password_store_sync(*args):
                return result

        store = SecretStore.__new__(SecretStore)
        store.settings = {"keyringSession": flag}
        store.available = True
        store.Secret = FakeSecret
        store.schema = None
        return store

    def test_a_failed_save_keeps_a_pending_sign_out(self):
        from lovearound.auth import Session
        store = self.store("signedOut", False)
        store.save(Session("uid", "me@example.com", "rt"))
        self.assertEqual(store.settings["keyringSession"], "signedOut")

    def test_a_save_marks_the_session_stored(self):
        from lovearound.auth import Session
        store = self.store("signedOut", True)
        store.save(Session("uid", "me@example.com", "rt"))
        self.assertEqual(store.settings["keyringSession"], "stored")


class UpdateTest(unittest.TestCase):
    def test_newer(self):
        self.assertTrue(update.newer("0.2.10", "0.2.9"))
        self.assertTrue(update.newer("0.3.0", "0.2.99"))
        self.assertTrue(update.newer("0.2.9.1", "0.2.9"))
        self.assertFalse(update.newer("0.2.9", "0.2.9"))
        self.assertFalse(update.newer("0.2.8", "0.2.9"))

    def test_dev_or_garbage_is_never_updated(self):
        self.assertFalse(update.newer("0.2.10", "dev"))
        self.assertFalse(update.newer("", "0.2.9"))
        self.assertFalse(update.newer("<html>", "0.2.9"))
        self.assertFalse(update.newer("0.2.10\n0.2.11", "0.2.9"))


class DeviceKindsTest(unittest.TestCase):
    """The kinds of device as every app shows them (Android's DeviceKinds.kt, the web's device-kinds.js)."""

    NOW = datetime.datetime(2026, 12, 10, 12, 0, tzinfo=datetime.timezone.utc)

    @staticmethod
    def device(kind, **more):
        from lovearound.api import Device
        return Device.from_json({"id": "x", "kind": kind, "name": "Name", "capabilities": ["receive"], **more})

    def status(self, d):
        from lovearound import device_kinds as k
        return k.status_line(d, self.NOW, hhmm=lambda t: t.strftime("%H:%M"), ago=lambda t: "AGO")

    def test_kinds(self):
        from lovearound import device_kinds as k
        self.assertEqual(k.kind_info("ios"), ("apps", "phone", "iPhone"))
        self.assertEqual(k.kind_info("android"), ("apps", "phone", "Телефон Android"))
        self.assertEqual(k.kind_info("macos"), ("apps", "laptop", "Mac"))
        self.assertEqual(k.kind_info("linux"), ("apps", "monitor", "Linux"))
        self.assertEqual(k.kind_info("telegram"), ("apps", "telegram", "Telegram"))
        self.assertEqual(k.kind_info("wearos"), ("things", "watch", "Часы Wear OS"))
        self.assertEqual(k.kind_info("custom"), ("things", "cpu", "Своя плата"))
        self.assertEqual(k.kind_info("fridge"), ("things", "chip", "Устройство"))
        self.assertEqual(k.kind_info(None), ("things", "chip", "Устройство"))

    def test_this_device(self):
        from lovearound import device_kinds as k
        mine = self.device("linux", online=True)
        self.assertEqual(k.status_line(mine, self.NOW, hhmm=str, ago=str, own="x"), ("это устройство", "ok"))
        self.assertEqual(k.status_line(mine, self.NOW, hhmm=str, ago=str, own="y"), ("в сети", "ok"))
        # Its own card has no removal: it would come back at the next connect.
        self.assertIsNone(k.removal(mine, own="x"))
        self.assertEqual(k.removal(mine, own="y"), "hide")
        self.assertEqual(k.removal(mine), "hide")

    def test_phone_pause(self):
        self.assertEqual(self.status(self.device("ios", paused_until="2026-12-10T18:00:00Z")), ("на паузе до 18:00", None))
        self.assertEqual(self.status(self.device("ios", paused_until="2026-12-10T08:00:00Z")), ("принимает", None))
        self.assertEqual(self.status(self.device("android", paused_until="soon")), ("принимает", None))
        self.assertEqual(self.status(self.device("android", capabilities=[])), ("не принимает", None))

    def test_telegram_blocked(self):
        self.assertEqual(self.status(self.device("telegram", capabilities=[], blocked=True)),
                         ("Не принимает: бот заблокирован", "danger"))
        self.assertEqual(self.status(self.device("telegram")), ("принимает", None))

    def test_online_or_seen(self):
        self.assertEqual(self.status(self.device("macos", online=True)), ("в сети", "ok"))
        self.assertEqual(self.status(self.device("windows", last_seen_at="2026-12-09T12:00:00Z")), ("был в сети AGO", None))
        self.assertEqual(self.status(self.device("linux")), ("ещё не подключался", None))
        self.assertEqual(self.status(self.device("lamp", online=True)), ("в сети", "ok"))
        self.assertEqual(self.status(self.device("watchos", capabilities=["receive", "send"], online=True)),
                         ("принимает и отправляет", None))

    def test_sections(self):
        from lovearound import device_kinds as k
        apps = ["receive", "who", "name"]
        for kind in ("ios", "macos", "telegram"):
            self.assertEqual(k.sections(self.device(kind)), apps, kind)
        self.assertEqual(k.sections(self.device("wearos", requested_capabilities=["receive", "send"])),
                         ["who", "book", "does", "name"])
        self.assertEqual(k.sections(self.device("custom")), ["who", "does", "name", "token"])

    def test_removal_and_groups(self):
        from lovearound import device_kinds as k
        self.assertEqual([k.removal(self.device(kind)) for kind in ("ios", "macos", "telegram", "lamp", "watchos")],
                         ["hide", "hide", "unlink", "disconnect", "disconnect"])
        lamp, board, mac = self.device("lamp"), self.device("custom"), self.device("macos")
        self.assertEqual(k.groups([lamp, board]), [("things", [lamp, board])])
        self.assertEqual(k.groups([lamp, mac]), [("apps", [mac]), ("things", [lamp])])


class TooManyTest(unittest.TestCase):
    """A 429 says when to try again by the server's retry_after (seconds)."""

    def test_words(self):
        from lovearound.api import too_many_key
        self.assertEqual(too_many_key(1), "Слишком много попыток, попробуй через минуту")
        self.assertEqual(too_many_key(90), "Слишком много попыток, попробуй через минуту")
        self.assertEqual(too_many_key(91), "Слишком много попыток, попробуй через несколько минут")
        self.assertEqual(too_many_key(1200), "Слишком много попыток, попробуй через несколько минут")
        self.assertEqual(too_many_key(1201), "Слишком много попыток, попробуй через час")
        self.assertEqual(too_many_key(None), "Слишком много попыток, попробуй через час")

    def test_error_text(self):
        from lovearound.api import APIError
        self.assertEqual(str(APIError(429, "too_many", retry_after=30)), "Слишком много попыток, попробуй через минуту")
        self.assertEqual(str(APIError(429, "too_many")), "Слишком много попыток, попробуй через час")

    def test_device_codes(self):
        from lovearound.api import APIError
        self.assertEqual(str(APIError(409, "no_token")), "Подключи заново по коду")
        self.assertEqual(str(APIError(409, "too_many_devices")), "Устройств уже много, отключи лишние")


class AnyoneWaitTest(unittest.TestCase):
    """The hour of signals to anyone: what the server's words do to it, in whatever order they come."""

    def setUp(self):
        # Since the computer started, and on the wall: only the second one jumps.
        self.now, self.wall = 1000.0, 1790000000.0
        self.settings = {"anyoneSentAt": None}
        self.wait = self.process()

    def process(self):
        from lovearound.anyone_wait import AnyoneWait
        return AnyoneWait(self.settings, lambda: self.now, lambda: self.wall)

    def run_for(self, seconds):
        self.now += seconds
        self.wall += seconds

    def test_only_whole_seconds_within_the_hour_are_read(self):
        import json
        from lovearound.anyone_wait import limits_seconds

        def read(value):
            return limits_seconds(json.loads('{"type": "limits", "anyone_in": %s}' % value))
        self.assertEqual([read("3540"), read("0"), read("3600")], [3540, 0, 3600])
        for bad in ('"0"', "null", "true", "false", "0.5", "-1", "3601", "1e99", "{}", "[0]"):
            self.assertIsNone(read(bad), bad)
        self.assertIsNone(limits_seconds({"type": "limits"}))

    def test_the_servers_seconds_replace_what_was_known(self):
        for seconds, minutes in ((3540, 59), (61, 2), (0, None)):
            self.wait.told(seconds, self.now)
            self.assertEqual(self.wait.minutes(), minutes)

    def test_it_counts_down_to_nothing(self):
        self.wait.told(120, self.now)
        self.run_for(60)
        self.assertEqual(self.wait.minutes(), 1)
        self.run_for(60)
        self.assertIsNone(self.wait.minutes())

    def test_the_clock_on_the_wall_changes_nothing_while_the_app_runs(self):
        self.wait.told(1800, self.now)
        self.wall += 5 * 3600
        self.assertEqual(self.wait.minutes(), 30)
        self.wall -= 30 * 3600
        self.assertEqual(self.wait.minutes(), 30)

    def test_the_next_start_goes_on_from_the_saved_time(self):
        self.wait.told(1800, self.now)
        self.run_for(600)
        self.now = 5.0  # the computer was restarted
        self.assertEqual(self.process().minutes(), 20)
        self.wall -= 30 * 3600
        self.assertEqual(self.process().minutes(), 60)  # an hour at most
        self.wait.told(0, self.now)
        self.assertIsNone(self.process().minutes())

    def test_the_time_an_older_version_saved_counts(self):
        self.settings["anyoneSentAt"] = self.wall - 50 * 60
        self.assertEqual(self.process().minutes(), 10)
        self.assertFalse(self.process().just_sent())

    def test_accepted_is_a_whole_hour_and_flew_from_here(self):
        self.wait.accepted(self.now)
        self.assertEqual(self.wait.minutes(), 60)
        self.run_for(119)
        self.assertTrue(self.wait.just_sent())
        self.run_for(1)
        self.assertFalse(self.wait.just_sent())

    def test_a_signal_from_elsewhere_did_not_fly_from_here(self):
        self.wait.told(3600, self.now)
        self.assertEqual((self.wait.minutes(), self.wait.just_sent()), (60, False))
        for seconds in (3600, None):
            self.wait.refused(seconds)
            self.assertFalse(self.wait.just_sent())

    def test_a_late_answer_does_not_begin_the_hour_again(self):
        started = self.now
        self.run_for(1)
        self.wait.told(3600, started - 5)
        self.run_for(59)
        self.wait.accepted(started)
        self.run_for(1)
        self.assertEqual((self.wait.minutes(), self.wait.just_sent()), (59, True))

    def test_an_old_zero_during_the_send_gives_way_to_the_answer(self):
        self.wait.told(0, self.now - 1)
        self.wait.accepted(self.now)
        self.assertEqual(self.wait.minutes(), 60)

    def test_an_old_zero_after_the_answer_is_not_taken(self):
        opened = self.now
        self.run_for(1)
        self.wait.accepted(self.now)
        self.run_for(1)
        self.wait.told(0, opened)
        self.assertEqual(self.wait.minutes(), 60)

    def test_a_socket_opened_after_the_answer_is_believed(self):
        self.wait.accepted(self.now)
        self.run_for(60)
        self.wait.told(0, self.now)
        self.assertIsNone(self.wait.minutes())

    def test_refused_waits_what_the_server_says_within_the_hour(self):
        self.wait.refused(25 * 60)
        self.assertEqual(self.wait.minutes(), 25)
        self.wait.told(0, self.now - 1)
        self.assertEqual(self.wait.minutes(), 25)
        self.wait.clear()
        self.wait.refused(9000)
        self.assertEqual(self.wait.minutes(), 60)

    def test_refused_without_a_time(self):
        self.wait.refused(None)
        self.assertEqual(self.wait.minutes(), 60)
        self.wait.told(1200, self.now - 1)
        self.wait.refused(None)
        self.assertEqual(self.wait.minutes(), 20)

    def test_a_late_refusal_does_not_shorten_a_newer_hour(self):
        self.wait.told(3600, self.now - 5)
        self.wait.refused(1)
        self.assertEqual(self.wait.minutes(), 60)

    def test_signed_out_nothing_is_left(self):
        self.wait.accepted(self.now)
        self.wait.clear()
        self.assertEqual((self.wait.minutes(), self.wait.just_sent(), self.process().minutes()), (None, False, None))
        self.wait.told(600, self.now - 1)  # not even for a socket opened before
        self.assertEqual(self.wait.minutes(), 10)
