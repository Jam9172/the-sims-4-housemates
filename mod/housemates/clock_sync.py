"""One clock for two games. The host's clock is the real one.

Speed: the joiner asks, the host decides, and the host's answer is what counts.
Time: the host says what time it is once a second, and the joiner says it is still there. The joiner never jumps or
goes backwards (that would break its timers); it runs up to half faster or
slower until it matches, and a good deal more than that if it is hours away.
"""
PAUSED, NORMAL, SPEED3, STARTUP, SUPER_SPEED3 = 0, 1, 3, 4, 5
SECONDS_BETWEEN_TIMES = 1.0
CATCH_UP_SECONDS = 1.5
MAX_NUDGE = 0.5
FAR_FASTEST, FAR_SLOWEST = 3.0, 0.1     # after a long loading screen in one of the games
LOST_AFTER_SECONDS = 5.0
TOO_FAR_TICKS = 2 * 60 * 60 * 25   # two Sim hours; a Sim second is 25 ticks


def plain_speed(speed):
    """What to tell the other side. None for the loading speed, which is nobody's choice."""
    speed = int(speed)
    if speed == STARTUP:
        return None
    return SPEED3 if speed == SUPER_SPEED3 else speed


class ClockSync(object):
    def __init__(self, role, send):
        self.role, self.send = role, send
        self.linked = False
        self.nudge = 1.0
        self.difference = None      # host minus joiner, in clock ticks
        self.too_far = False
        self._applying = False
        self._next_time = 0.0
        self._last_heard = None

    # hooks -----------------------------------------------------------------
    def speed_changed(self, clock):
        if self._applying or not self.linked:
            return
        speed = plain_speed(clock.clock_speed)
        if speed is None:
            return
        if self.role == 'host':
            self._send_time(clock)
        else:
            self.send({'t': 'want_speed', 'speed': speed})

    def tick(self, clock, now):
        if not self.linked:
            return
        if now >= self._next_time:
            self._next_time = now + SECONDS_BETWEEN_TIMES
            if self.role == 'host':
                self._send_time(clock)
            else:
                self.send({'t': 'here'})
        # The courier reports a dropped connection, but the courier itself can die too.
        if self._last_heard is None:
            self._last_heard = now
        if now - self._last_heard > LOST_AFTER_SECONDS:
            self._lost(clock)

    # messages --------------------------------------------------------------
    def receive(self, clock, message):
        kind = message.get('t')
        if kind == 'link':
            self.linked = bool(message.get('up'))
            self._last_heard = None
            self._next_time = 0.0
            if not self.linked:
                self._lost(clock)
            return
        self.linked = True      # hearing from them again is as good as a new connection
        self._last_heard = None
        if kind == 'want_speed' and self.role == 'host':
            self._set_speed(clock, message.get('speed'))
            self._send_time(clock)
        elif kind == 'time' and self.role == 'join':
            self._set_speed(clock, message.get('speed'))
            self._steer(clock, message.get('ticks'))

    # helpers ---------------------------------------------------------------
    def _send_time(self, clock):
        speed = plain_speed(clock.clock_speed)
        if speed is not None:
            self.send({'t': 'time', 'speed': speed, 'ticks': int(clock.now().absolute_ticks())})

    def _set_speed(self, clock, speed):
        if type(speed) is not int or not PAUSED <= speed <= SPEED3:
            return
        if plain_speed(clock.clock_speed) in (speed, None):
            return
        from clock import ClockSpeedMode, GameSpeedChangeSource
        self._applying = True
        try:
            clock.set_clock_speed(ClockSpeedMode(speed), source=GameSpeedChangeSource.GAMEPLAY,
                                  reason='Housemates', immediate=True)
        finally:
            self._applying = False

    def _steer(self, clock, ticks):
        if type(ticks) is not int or not 0 <= ticks < 1 << 53:
            return
        self.difference = ticks - int(clock.now().absolute_ticks())
        self.too_far = abs(self.difference) > TOO_FAR_TICKS
        self.nudge = 1.0
        scale = clock.current_clock_speed_scale()
        if not scale:
            return
        wanted = self.difference / (CATCH_UP_SECONDS * 1000.0 * scale)
        slowest, fastest = 1.0 - MAX_NUDGE, 1.0 + MAX_NUDGE
        if self.too_far:
            slowest = FAR_SLOWEST
            if plain_speed(clock.clock_speed) == NORMAL:    # the faster speeds are work enough for the computer
                fastest = FAR_FASTEST
        self.nudge = max(slowest, min(fastest, 1.0 + wanted))

    def _lost(self, clock):
        """Pause when the other player drops, so nobody's evening runs on without them."""
        self.linked = False
        self.nudge = 1.0
        self._set_speed(clock, PAUSED)
