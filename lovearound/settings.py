"""Local settings: the own color, the signal look, the pause. They never leave
this computer; each contact's color is kept on the server with the contact."""
import json
import os
import tempfile

from . import config, log

DEFAULTS = {
    "myColor": 1,
    "sound": False,
    "calm": False,
    "emojiCount": 40,
    "quietWhenPresenting": True,
    "minGap": 1,
    "acceptAnyone": True,
    # "Получать сердечки на этом компьютере": off, no signal shows here at all
    # and the stream asks for none to anyone; sending still works.
    "receiveHere": True,
    # "Кружки в меню": each circle with its name under it, not only on hover.
    "circleNames": False,
    "anyoneSentAt": None,
    # This computer's device on the server: {"uid", "id"}; None until it is made.
    "device": None,
    "lastSent": {},
    "pausedUntil": None,
    "autostartAdded": False,
    "reloginNoticeShown": False,
    "language": "",
    # auth.load_plan's flag; None is an install from before the flag existed.
    "keyringSession": None,
}


class Settings:
    def __init__(self, path=None):
        self.path = path or os.path.join(config.config_dir(), "settings.json")
        self.values = dict(DEFAULTS)
        # No settings file yet: the app's first launch here. Saved at once, so
        # the next launch isn't a first one too.
        self.first_launch = not os.path.exists(self.path)
        if self.first_launch:
            self.save()
        try:
            with open(self.path) as f:
                stored = json.load(f)
            if isinstance(stored, dict):
                self.values.update({k: v for k, v in stored.items() if k in DEFAULTS})
        except (OSError, ValueError) as error:
            log.warning("settings", "can't read %s, the defaults it is: %s" % (self.path, error))

    def __getitem__(self, key):
        return self.values[key]

    def get(self, key, default=None):
        return self.values.get(key, default)

    def __setitem__(self, key, value):
        self.values[key] = value
        self.save()

    def save(self):
        """Writes the file; when it can't (a read-only or foreign home), the
        values stay in memory and the app goes on."""
        folder = os.path.dirname(self.path)
        tmp = None
        try:
            os.makedirs(folder, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=folder, prefix=".settings-")
            with os.fdopen(fd, "w") as f:
                json.dump(self.values, f, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)
        except OSError as error:
            log.error("settings", "can't save %s: %s" % (self.path, error))
            if tmp:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
