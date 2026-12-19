"""Run under xvfb-run on machines without a display."""
import os
import unittest
from unittest.mock import Mock

from lovearound.api import Contact
from lovearound.model import AppModel
from lovearound.settings import DEFAULTS


@unittest.skipUnless(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"), "needs GTK display")
class PopupTest(unittest.TestCase):
    def test_every_other_contact_can_receive_a_heart(self):
        from lovearound.ui.popup import MainView

        model = AppModel(auth=Mock(), settings=dict(DEFAULTS, lastSent={"29": 1}))
        model.contacts = [Contact(str(i), f"Name {i:02}") for i in range(30)]
        model.contacts.append(Contact("close", "Close", close=True))
        model.send = Mock()
        view = MainView(model, Mock())
        self.addCleanup(view.destroy)
        view._fill_list()
        for row in view.list.get_children():
            self.assertTrue(row.get_visible())
            row.clicked()
        self.assertEqual([call.args[0].id for call in model.send.call_args_list],
                         ["29"] + [str(i) for i in range(29)])
        view.search.set_text("Name")
        view._fill_list()
        self.assertEqual(len(view.list.get_children()), 30)
        self.assertFalse(view.heading.get_visible())

    def test_sent_row_stays_put_until_reopening(self):
        from lovearound.ui.popup import MainView

        model = AppModel(auth=Mock(), settings=dict(DEFAULTS, lastSent={}))
        model.contacts = [Contact(str(i), f"Name {i:02}") for i in range(30)]
        view = MainView(model, Mock())
        self.addCleanup(view.destroy)

        def send(contact):
            model.sent = contact.id
            model.settings["lastSent"] = {contact.id: 1}
            view._fill_list()

        model.send = Mock(side_effect=send)
        view._fill_list()
        for _ in range(2):
            view.list.get_children()[14].clicked()
            self.assertEqual(model.sent, "14")
            self.assertTrue(view.list.get_children()[14].get_style_context().has_class("sent"))
        view.reset()
        view._fill_list()
        self.assertTrue(view.list.get_children()[0].get_style_context().has_class("sent"))
