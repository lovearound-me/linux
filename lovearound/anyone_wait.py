"""The hour between signals to anyone: how long until this account's next one.
The server says it on the socket (`limits`) and in its answers to a send, and
these come in any order."""
import time

HOUR = 3600


def boottime():
    """Seconds since the computer started, sleep included: setting the time doesn't move it."""
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def limits_seconds(msg):
    """`anyone_in` of the socket's `limits`. None for anything but whole
    seconds within the hour: what is known stays."""
    seconds = msg.get("anyone_in")
    return seconds if type(seconds) is int and 0 <= seconds <= HOUR else None


class AnyoneWait:
    """Counted by a clock that only runs forward; saved by the clock on the
    wall, for the next start of the app."""

    def __init__(self, settings, clock=boottime, wall=time.time):
        self.settings, self.clock, self.wall = settings, clock, wall
        # When the next one can go, by `clock`; None: now, as far as is known.
        self.until = None
        # When the server last answered a send: a socket opened before that
        # may still bring older news.
        self.answered_at = None
        # When one last went from this computer, for "Улетело".
        self.flew_at = None
        sent_at = settings["anyoneSentAt"]
        if sent_at is not None and sent_at + HOUR > wall():
            # Over an hour: the clock was set back since.
            self.until = clock() + min(sent_at + HOUR - wall(), HOUR)

    def minutes(self):
        """Whole minutes until the next signal to anyone, or None if it can go now."""
        left = min((self.until or 0) - self.clock(), HOUR)
        return -int(-left // 60) if left > 0 else None

    def just_sent(self):
        """"Улетело" only right after: later in the hour it would be stale. And
        only for one sent from this computer."""
        return self.flew_at is not None and self.clock() - self.flew_at < 120

    def told(self, seconds, opened_at):
        """The socket's `limits`: replaces what was known. Only a socket opened
        before the last answer to a send can't shorten the wait: what it says
        may have been true before that send."""
        until = self.clock() + seconds
        older = self.answered_at is not None and opened_at <= self.answered_at
        if not older or until > (self.until or 0):
            self._set(until)

    def accepted(self, started_at):
        """202 to a send begun at `started_at`: the hour began somewhere between
        then and now. If `limits` has already said when, that stays."""
        self.answered_at = self.flew_at = self.clock()
        if (self.until or 0) < started_at + HOUR:
            self._set(self.clock() + HOUR)

    def refused(self, retry_after):
        """429: one went from elsewhere this hour. Never shortens a wait that
        `limits` brought while the answer was on its way. Without a time in it,
        a whole hour, unless something better is known."""
        if retry_after is None:
            if self.minutes() is None:
                self._set(self.clock() + HOUR)
            return
        self.answered_at = self.clock()
        until = self.clock() + min(max(retry_after, 0), HOUR)
        if until > (self.until or 0):
            self._set(until)

    def clear(self):
        """Signed out: the next account has its own hour."""
        self.answered_at = self.flew_at = None
        self._set(None)

    def _set(self, until):
        left = until - self.clock() if until is not None else 0
        self.until = until if left > 0 else None
        # Kept as when the last one went, as every version has.
        self.settings["anyoneSentAt"] = self.wall() + left - HOUR if left > 0 else None
