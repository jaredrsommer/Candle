"""GRBL 1.1 behaviour model used by `firmwaresim.py --model`.

Pure: no threads, sockets or clocks. Bytes go in through feed(), time only
passes in step(dt), and both return the lines GRBL would send. Behaviour follows
the GRBL 1.1 wiki ("Interface", "Commands") and source (gnea/grbl: protocol.c,
system.c, gcode.c, motion_control.c, limits.c, serial.c, report.c, main.c).

M6 is refused as stock GRBL does, unless accept_m6 is set.

Simplified: no look-ahead (every move starts and ends at rest), arcs run as a
straight move at their arc length, G38 probes always succeed at the target, and
travel is -travel..0 or 0..travel depending on the homing direction.
"""

import math
import re

BANNER = "Grbl 1.1f ['$' for help]"
MSG_UNLOCK = "[MSG:'$H'|'$X' to unlock]"

RX_BUFFER_SIZE = 128
PLANNER_SIZE = 15
LINE_SIZE = 80
EPS = 1e-9

# GRBL error codes used here.
ERR_LETTER, ERR_NUMBER, ERR_STATEMENT, ERR_NEGATIVE, ERR_NO_HOMING = 1, 2, 3, 4, 5
ERR_IDLE, ERR_LOCKED, ERR_LINE_LENGTH, ERR_TRAVEL, ERR_JOG = 8, 9, 11, 15, 16
ERR_UNSUPPORTED, ERR_MODAL_GROUP, ERR_NO_FEED, ERR_NOT_INTEGER = 20, 21, 22, 23
ERR_AXIS_CONFLICT, ERR_REPEATED, ERR_NO_AXES, ERR_NO_VALUE = 24, 25, 26, 28
ERR_COORD_SYSTEM, ERR_G53, ERR_G80, ERR_NO_PLANE_AXES, ERR_TARGET = 29, 30, 31, 32, 33
ERR_ARC_RADIUS, ERR_NO_OFFSETS, ERR_UNUSED, ERR_TLO_AXIS = 34, 35, 36, 37

# Results of a line that is not answered yet.
WAIT = "wait"    # not executed, try again when the machine has moved on
BUSY = "busy"    # running; "ok" follows when it finishes
SILENT = "silent"

NUMBER = re.compile(r"[+-]?(\d+(\.\d*)?|\.\d+)")

G_GROUPS = {code: group for group, codes in {
    "motion": (0, 1, 2, 3, 38.2, 38.3, 38.4, 38.5, 80),
    "nonmodal": (4, 10, 28, 28.1, 30, 30.1, 53, 92, 92.1),
    "plane": (17, 18, 19), "units": (20, 21), "distance": (90, 91), "arc": (91.1,),
    "feedmode": (94,), "cutter": (40,), "tlo": (43.1, 49),
    "coords": (54, 55, 56, 57, 58, 59), "path": (61,),
}.items() for code in codes}
M_GROUPS = {0: "flow", 1: "flow", 2: "flow", 30: "flow", 3: "spindle", 4: "spindle",
            5: "spindle", 6: "tool", 7: "coolant", 8: "coolant", 9: "coolant"}

PLANES = {17: (0, 1, 2), 18: (2, 0, 1), 19: (1, 2, 0)}

# Real-time override bytes: (which override, new value from the old one).
OVERRIDES = {
    0x90: ("f", lambda v: 100), 0x91: ("f", lambda v: v + 10), 0x92: ("f", lambda v: v - 10),
    0x93: ("f", lambda v: v + 1), 0x94: ("f", lambda v: v - 1),
    0x95: ("r", lambda v: 100), 0x96: ("r", lambda v: 50), 0x97: ("r", lambda v: 25),
    0x99: ("s", lambda v: 100), 0x9A: ("s", lambda v: v + 10), 0x9B: ("s", lambda v: v - 10),
    0x9C: ("s", lambda v: v + 1), 0x9D: ("s", lambda v: v - 1),
}


class BufferOverflow(Exception):
    """The sender put more unanswered bytes on the wire than GRBL can hold.

    The byte that did not fit is lost. `replies` holds what feed() had already
    produced, `rest` the bytes it had not read yet.
    """

    def __init__(self, message, replies, rest):
        super().__init__(message)
        self.replies, self.rest = replies, rest


class Move:
    def __init__(self, start, end, kind, feed, length, rate, accel):
        self.start, self.end = start, end
        self.kind = kind          # "rapid", "feed", "jog" or "probe"
        self.feed = feed          # programmed, mm/s
        self.length = length      # path length, mm
        self.rate = rate          # axis limit along the path, mm/s
        self.accel = accel        # mm/s^2
        self.limit = None         # distance at which a limit switch is hit

    def point(self, s):
        f = s / self.length
        return [a + (b - a) * f for a, b in zip(self.start, self.end)]


def xyz(values):
    return ",".join(f"{v + 0.0:.3f}" for v in values)


class CardLine(str):
    """A line of a job on the SD card: nobody gets an answer to it."""


class GrblModel:
    def __init__(self, settings, home_sign=(-1, -1, -1), accept_m6=False):
        self.wco_every = 1          # reports; 10 to 30 in Grbl
        self.settings = {int(k): str(v) for k, v in settings.items()}
        self._defaults = dict(self.settings)
        self.home_sign = tuple(home_sign)
        self.accept_m6 = accept_m6
        self.mpos = [0.0, 0.0, 0.0]
        self.received = []
        self.discarded = []  # text a reset threw away before it was a line
        self.marks = []      # [real-time byte, lines received before it]
        self.reported = None  # the state in the last status report
        self._partial = bytearray()
        self.error_on = None
        self._coords = [[0.0, 0.0, 0.0] for _ in range(6)]
        self._g28 = [0.0, 0.0, 0.0]
        self._g30 = [0.0, 0.0, 0.0]
        self._alarm = bool(self._setting(22))
        self._door = False          # open
        self._out = []
        self._reset()

    def _setting(self, n):
        return float(self.settings[n])

    # --- public interface -------------------------------------------------

    def feed(self, data):
        self._out = []
        self._rebooted = False
        for i, b in enumerate(data):
            if b >= 0x80 or b in b"?!~\x18":
                self._realtime(b)
            elif self._rx_used() >= RX_BUFFER_SIZE:
                raise BufferOverflow(f"more than {RX_BUFFER_SIZE} unanswered bytes",
                                     self._out, data[i + 1:])
            elif b not in b"\r\n":
                self._partial.append(b)
            else:
                line = self._partial.decode("ascii")
                self._partial.clear()
                self.received.append(line)
                self._rx.append(line)
                self._pump()
            if self._rebooted:      # re-initialising clears the receive buffer
                rest = bytes(c for c in data[i + 1:] if c < 0x80 and c not in b"?!~\x18")
                self.discarded += [t.decode("ascii") for t in rest.splitlines() if t]
                break
        return self._out

    def step(self, dt):
        self._out = []
        self._pump()
        self._stop_reached()
        while dt > EPS and not self._critical:
            if self._busy == "home" or (self._busy == "dwell" and not self._stopping):
                used = min(dt, self._timer)
                self._timer -= used
                dt -= used
                if self._timer <= EPS:
                    self._timer_done()
            elif self._planner and not self._held():
                dt = self._advance(dt)
                self._settle()
            else:
                break
            self._pump()
            self._stop_reached()
        return self._out

    def trigger_alarm(self, n):
        """Raise ALARM:n as if the machine had caused it."""
        self._out = []
        if self._critical:
            return self._out
        if n in (1, 2):
            self._critical_alarm(n)
            return self._out
        self._out.append(f"ALARM:{n}")
        self._alarm = True
        if n in (4, 5):           # probe failures: no reset, the line completes
            self._stop_dead()
            self._waiting_jog = None
            if self._busy:
                self._busy = None
                self._finish()
            self._pump()
        else:                     # abort and homing failures come with a reset
            self._reset()
            self._out += [BANNER, MSG_UNLOCK]
        return self._out

    def set_door(self, is_open):
        """The switch of the safety door. Closed again, "~" goes on."""
        self._out = []
        self._door = is_open
        if is_open:
            self._open_door()
        return self._out

    def run_from_card(self, name, lines):
        """As some firmware can. It says so in its status reports."""
        self._out = []
        self._card = (name, [CardLine(line) for line in lines], len(lines))
        self._pump()
        return self._out

    def restart(self):
        """Lose power and start again; the machine stays where it is."""
        self._out = []
        self._alarm = bool(self._setting(22))
        self._reset()
        self.mpos = [0.0, 0.0, 0.0]     # Grbl counts from where it woke up
        self._pos = self.mpos[:]
        self._out.append(BANNER)
        if self._alarm:
            self._out.append(MSG_UNLOCK)
        return self._out

    @property
    def state(self):
        if self._busy == "home":
            return "Home"
        if self._sleeping:
            return "Sleep"
        if self._alarm:
            return "Alarm"
        if self._check:
            return "Check"
        if self._stopping == "door":
            return "Door:2" if not self._held() else "Door:1" if self._door else "Door:0"
        if self._stopping in ("hold", "soft"):
            return "Hold:0" if self._held() else "Hold:1"
        if self._planner:
            return "Jog" if self._planner[0].kind == "jog" else "Run"
        return "Idle"

    @property
    def spindle(self):
        """Actual spindle output in rpm."""
        laser_hold = self._setting(32) and self._stopping == "hold" and self._held()
        door = self._stopping == "door" and self._held()
        if (self._critical or self._spindle_mode == 5 or self._spindle_stopped or door
                or laser_hold or not self._speed):
            return 0.0
        rpm = self._speed * self._ov["s"] / 100
        return max(self._setting(31), min(self._setting(30), rpm))

    def wco(self):
        offset = [c + g for c, g in zip(self._coords[self._coord - 54], self._g92)]
        offset[2] += self._tlo
        return offset

    # --- machine state ----------------------------------------------------

    def _reset(self):
        """Soft reset. Position, stored offsets and the alarm lock survive."""
        self._motion, self._coord, self._plane = 0, 54, 17
        self._units, self._distance = 21, 90
        self._spindle_mode, self._coolant = 5, set()
        self._feed, self._speed, self._tool = 0.0, 0.0, 0
        self._g92, self._tlo = [0.0, 0.0, 0.0], 0.0
        self._wco_wait, self._wco_reported = 0, None
        self._prb, self._probed = [0.0, 0.0, 0.0], 0
        self._ov = {"f": 100, "r": 100, "s": 100}
        if self._partial:
            self.discarded.append(self._partial.decode("ascii", "replace"))
        self._rx, self._partial = [], bytearray()
        self._busy, self._timer, self._flow = None, 0.0, None
        self._waiting_jog = None   # (target, feed) resolved before the wait
        self._dwelled = self._check = self._critical = False
        self._rebooted = True
        self._spindle_stopped = self._report_due = False
        self._card, self._sleeping = None, False
        self._stop_dead()
        if self._door and not self._alarm:
            self._stopping = "door"

    def _stop_dead(self):
        self._planner = []
        self._s = self._v = 0.0
        self._stopping = None          # "hold", "cancel", "soft" or "door"
        self._halting = False          # a stop asked of queued moves, until step()
        self._pos = self.mpos[:]       # parser position, machine coordinates

    def _held(self):
        return self._stopping is not None and self._v == 0 and not self._halting

    def _stop(self, how):
        """Start a hold, jog cancel or soft limit stop."""
        self._stopping = how
        self._halting = bool(self._planner)

    def _open_door(self):
        if self._alarm or self._check or self._sleeping or self._busy == "home":
            return
        jogging = self._planner and self._planner[0].kind == "jog"
        if jogging:                     # that one is not taken up again
            self._planner = self._planner[:1]
            self._planner[0].cancelled = True
        self._stop("door")

    def _stop_reached(self):
        """Time is passing: let a requested stop complete if nothing moves."""
        if self._halting:
            self._halting = False
            self._settle()
            self._pump()

    def _rx_used(self):
        return len(self._partial) + sum(len(line) + 1 for line in self._rx)

    def _critical_alarm(self, n):
        self._stop_dead()
        self._busy = None
        self._alarm = self._critical = True
        self._out += [f"ALARM:{n}", "[MSG:Reset to continue]"]

    def _travel(self, axis):
        travel = self._setting(130 + axis)
        return (-travel, 0.0) if self.home_sign[axis] < 0 else (0.0, travel)

    def _outside(self, point):
        return any(not lo - 1e-6 <= p <= hi + 1e-6
                   for p, (lo, hi) in zip(point, map(self._travel, range(3))))

    # --- real-time commands -----------------------------------------------

    def _realtime(self, b):
        if b != ord("?"):
            self.marks.append([b, len(self.received)])
        if b == 0x18:
            self._soft_reset()
        elif b == ord("?") and self._sleeping:
            self._report()
        elif self._critical or self._sleeping:
            return
        elif b == ord("?"):
            if self._busy == "home":    # answered when homing has finished
                self._report_due = True
            else:
                self._report()
        elif b == ord("!"):
            if not (self._alarm or self._check or self._stopping or self._busy == "home"):
                jogging = self._planner and self._planner[0].kind == "jog"
                self._stop("cancel" if jogging else "hold")
        elif b == ord("~"):
            if self._stopping == "door" and self._held() and not self._door:
                if self._planner and getattr(self._planner[0], "cancelled", False):
                    self._stop_dead()
                self._stopping = None
                self._pump()
            elif self._stopping == "hold" and self._held():
                self._stopping = None
                self._spindle_stopped = False
                self._pump()
        elif b == 0x85:
            if self.state == "Jog" and not self._stopping:
                self._stop("cancel")
        elif b == 0x84:
            self._open_door()
        elif b == 0x9E:
            if self.state == "Hold:0" and self._spindle_mode != 5:
                self._spindle_stopped = not self._spindle_stopped
        elif b == 0xA0:
            if not (self._alarm or self._check):
                self._coolant ^= {8}
        elif b in OVERRIDES:
            key, change = OVERRIDES[b]
            low = 25 if key == "r" else 10
            self._ov[key] = max(low, min(200, change(self._ov[key])))

    def _soft_reset(self):
        homing = self._busy == "home"
        self._alarm = self._alarm or self._sleeping
        moving = bool(self._planner) and not self._held()
        if homing or moving:            # position may be lost
            self._out.append("ALARM:6" if homing else "ALARM:3")
            self._alarm = True
        self._reset()
        self._out.append(BANNER)
        if self._alarm:
            self._out.append(MSG_UNLOCK)

    def _report(self):
        self.reported = self.state
        # Like Grbl: when it changed, and otherwise in every so many reports
        self._wco_wait -= 1
        wco = ""
        if self._wco_wait <= 0 or self.wco() != self._wco_reported:
            wco, self._wco_wait, self._wco_reported = f"|WCO:{xyz(self.wco())}", self.wco_every, self.wco()
        accessories = ("S" if self._spindle_mode == 3 else "C") if self.spindle else ""
        accessories += ("F" if 8 in self._coolant else "") + ("M" if 7 in self._coolant else "")
        self._out.append(
            f"<{self.state}|MPos:{xyz(self.mpos)}"
            f"|Bf:{PLANNER_SIZE - len(self._planner)},{RX_BUFFER_SIZE - self._rx_used()}"
            f"|FS:{self._v * 60:.0f},{self.spindle:.0f}{wco}"
            f"|Ov:{self._ov['f']},{self._ov['r']},{self._ov['s']}"
            + (f"|A:{accessories}" if accessories else "")
            + (f"|SD:{100 - 100 * len(self._card[1]) / self._card[2]:.2f},{self._card[0]}"
               if self._card else "") + ">")

    # --- motion -----------------------------------------------------------

    def _add_move(self, end, kind, arc=None, feed=None):
        start = self._pos
        self._pos = end[:]
        delta = [b - a for a, b in zip(start, end)]
        if arc:
            length, axes = arc
            shares = [1.0 if i in axes else 0.0 for i in range(3)]
        else:
            length = math.sqrt(sum(d * d for d in delta))
            shares = [abs(d) / length if length else 0.0 for d in delta]
        if length < 1e-6:
            return
        rate = min(self._setting(110 + i) / 60 / u for i, u in enumerate(shares) if u)
        accel = min(self._setting(120 + i) / u for i, u in enumerate(shares) if u)
        feed = self._feed if feed is None else feed   # $J leaves the modal feed
        move = Move(start[:], end[:], kind, feed / 60, length, rate, accel)
        if self._setting(21):
            hits = []
            for i, d in enumerate(delta):
                lo, hi = self._travel(i)
                bound = hi if d > 0 else lo
                if d and (end[i] - bound) * d > 0 and abs(end[i] - bound) > 1e-6:
                    hits.append(max(0.0, (bound - start[i]) / d) * length)
            move.limit = min(hits, default=None)
        self._planner.append(move)

    def _top_speed(self, move):
        if move.kind == "rapid":
            return move.rate * self._ov["r"] / 100
        override = self._ov["f"] if move.kind == "feed" else 100
        return min(move.rate, move.feed * override / 100)

    def _advance(self, dt):
        """Run the current move for up to dt seconds; return the unused time."""
        move = self._planner[0]
        a = move.accel
        while dt > EPS:
            v, rem = self._v, move.length - self._s
            if rem <= EPS or (self._stopping and v <= 0):
                break
            braking = v * v / (2 * a) >= rem - EPS and v > 0
            top = self._top_speed(move)
            if braking:                          # land exactly on the end point
                acc = -v * v / (2 * rem)
                span = -v / acc
            elif self._stopping:
                acc, span = -a, v / a
            elif v > top + EPS:                  # feed override turned down
                acc, span = -a, (v - top) / a
            else:
                peak = min(top, math.sqrt(a * rem + v * v / 2))
                if v < peak - EPS:
                    acc, span = a, (peak - v) / a
                else:                            # cruise up to the braking point
                    acc, span = 0.0, (rem - v * v / (2 * a)) / v
            t = min(dt, span)
            dt -= t
            self._s += v * t + acc * t * t / 2
            self._v = v + acc * t
            if self._v < 1e-7:
                self._v = 0.0
            if move.limit is not None and self._s >= move.limit - EPS:
                self.mpos = move.point(move.limit)
                self._critical_alarm(1)
                return 0.0
            self.mpos = move.point(min(self._s, move.length))
        if move.length - self._s <= 1e-6:
            self.mpos = move.end[:]
            self._planner.pop(0)
            self._s = self._v = 0.0
        return dt

    def _settle(self):
        """Act on a cancel or soft limit once the machine has stopped."""
        if self._held() and self._stopping == "cancel":
            self._stop_dead()
        elif self._held() and self._stopping == "soft":
            self._critical_alarm(2)

    # --- line execution ---------------------------------------------------

    def _answer(self, text):
        if not isinstance(self._rx.pop(0), CardLine):
            self._out.append(text)

    def _finish(self):
        self._answer("ok")

    def _timer_done(self):
        if self._busy == "dwell":
            self._busy, self._dwelled = None, True     # run the rest of the line
            return
        self.mpos = [s * self._setting(27) for s in self.home_sign]
        self._pos = self.mpos[:]
        if self._report_due:
            self._report_due = False
            self._report()
        self._busy = None
        self._finish()

    def _pump(self):
        """Execute buffered lines until one has to wait."""
        while not self._critical:
            if self._busy == "probe" and not self._planner:
                self._prb, self._probed = self.mpos[:], 1
                self._out.append(f"[PRB:{xyz(self._prb)}:1]")
                self._busy = None
                self._finish()
            elif self._busy == "flow" and not self._planner and not self._stopping:
                if self._flow == 0:                    # M0: hold until "~"
                    self._busy, self._stopping = "pause", "hold"
                else:
                    self._program_end()
                    self._busy = None
                    self._finish()
            elif self._busy == "pause" and not self._stopping:
                self._busy = None
                self._finish()
            elif self._busy or self._stopping or self._sleeping:
                return
            elif not self._rx:
                if self._card and self._card[1] and len(self._planner) < PLANNER_SIZE:
                    self._rx.append(self._card[1].pop(0))
                    continue
                if self._card and not self._card[1] and not self._planner:
                    self._card = None
                return
            elif self._waiting_jog:     # already parsed: queue it as it was
                if len(self._planner) >= PLANNER_SIZE:
                    return
                target, feed = self._waiting_jog
                self._waiting_jog = None
                self._add_move(target, "jog", feed=feed)
                self._finish()
            else:
                result = self._execute(self._rx[0])
                if result in (WAIT, SILENT):
                    return
                if result == BUSY:
                    continue
                self._answer(f"error:{result}" if result else "ok")

    def _execute(self, raw):
        if self.error_on is not None and self.error_on in raw:
            self.error_on = None
            return ERR_UNSUPPORTED
        line = re.sub(r"\([^)]*\)?|;.*|[\x00-\x20/]", "", raw).upper()
        if len(line) >= LINE_SIZE:
            return ERR_LINE_LENGTH
        if not line:
            return 0
        if line[0] == "$":
            return self._system(line)
        if self._alarm or self.state == "Jog":
            return ERR_LOCKED
        return self._gcode(line)

    def _system(self, line):
        out = self._out
        if line == "$":
            out.append("[HLP:$$ $# $G $I $N $x=val $Nx=line $J=line $SLP $C $X $H ~ ! ? ctrl-x]")
            return 0
        command = line[1]
        if command == "J":
            if self.state not in ("Idle", "Jog"):
                return ERR_IDLE
            if line[2:3] != "=":
                return ERR_STATEMENT
            return self._gcode(line[3:], jog=True)
        if command in "$GCX":
            if len(line) > 2:
                return ERR_STATEMENT
            if command == "$":
                if self.state == "Run":
                    return ERR_IDLE
                out += [f"${n}={self.settings[n]}" for n in sorted(self.settings)]
            elif command == "G":
                out.append(
                    f"[GC:G{self._motion:g} G{self._coord} G{self._plane} G{self._units}"
                    f" G{self._distance} G94 M{self._spindle_mode}"
                    + ("".join(f" M{m}" for m in sorted(self._coolant)) or " M9")
                    + f" T{self._tool} F{self._feed:.0f} S{self._speed:.0f}]")
            elif command == "X":
                if self._alarm:
                    out.append("[MSG:Caution: Unlocked]")
                    self._alarm = False
            elif self._check:                   # leaving check mode resets
                out.append("[MSG:Disabled]")
                self._finish()
                self._reset()
                out.append(BANNER)
                return SILENT
            elif self.state != "Idle":
                return ERR_IDLE
            else:
                self._check = True
                out.append("[MSG:Enabled]")
            return 0
        if self.state not in ("Idle", "Alarm"):
            return ERR_IDLE
        if line == "$SLP":
            out.append("[MSG:Sleeping]")
            self._finish()
            self._stop_dead()
            self._spindle_mode, self._coolant = 5, set()
            self._sleeping = True
            return SILENT
        if line == "$#":
            names = [f"G{n}" for n in range(54, 60)] + ["G28", "G30", "G92"]
            values = self._coords + [self._g28, self._g30, self._g92]
            out += [f"[{n}:{xyz(v)}]" for n, v in zip(names, values)]
            out += [f"[TLO:{self._tlo:.3f}]", f"[PRB:{xyz(self._prb)}:{self._probed}]"]
        elif line == "$I":
            out += ["[VER:1.1f.20170801:]", f"[OPT:V,{PLANNER_SIZE},{RX_BUFFER_SIZE}]"]
        elif line == "$N":
            out += ["$N0=", "$N1="]
        elif line == "$H":
            if not self._setting(22):
                return ERR_NO_HOMING
            self._alarm = False
            distance = max(abs(s * self._setting(27) - p)
                           for s, p in zip(self.home_sign, self.mpos))
            self._busy, self._timer = "home", 1.0 + distance / (self._setting(25) / 60)
            return BUSY
        elif line in ("$RST=$", "$RST=*"):      # of the rest only the settings are modelled
            self.settings = dict(self._defaults)
            out += ["[MSG:Restoring defaults]", "ok"]
            self._reset()
            out.append(BANNER)
            return SILENT
        elif command.isdigit() and re.fullmatch(r"\$\d+=\d+(\.\d*)?", line):
            number, value = line[1:].split("=")
            if int(number) not in self.settings:
                return ERR_STATEMENT
            self.settings[int(number)] = value
        elif command == "H" or not NUMBER.match(line, 2 if command == "N" else 1):
            return ERR_STATEMENT if command in "HS" else ERR_NUMBER
        else:
            return ERR_STATEMENT
        return 0

    def _gcode(self, line, jog=False):
        # Parse the words.
        g, m, words = {}, {}, {}
        axis_command = None
        pos = 0
        while pos < len(line):
            letter = line[pos]
            if not "A" <= letter <= "Z":
                return ERR_LETTER
            match = NUMBER.match(line, pos + 1)
            if not match:
                return ERR_NUMBER
            value, pos = float(match.group()), match.end()
            whole, fraction = int(value), round(100 * (value - int(value)))
            if letter == "G":
                for wanted, name in (((10, 28, 30, 92), "nonmodal"), ((0, 1, 2, 3, 38), "motion"),
                                     ((43, 49), "tlo")):
                    if whole in wanted and not (name == "nonmodal" and fraction):
                        if axis_command:
                            return ERR_AXIS_CONFLICT
                        axis_command = name
                code = round(value, 2)
                group = G_GROUPS.get(code)
                if group is None:
                    return ERR_NOT_INTEGER if fraction and whole in G_GROUPS else ERR_UNSUPPORTED
                if group in g:
                    return ERR_MODAL_GROUP
                g[group] = int(code) if code == int(code) else code
            elif letter == "M":
                if fraction:
                    return ERR_NOT_INTEGER
                group = M_GROUPS.get(whole)
                if group is None or (whole == 6 and not self.accept_m6):
                    return ERR_UNSUPPORTED
                if group in m:
                    return ERR_MODAL_GROUP
                m[group] = whole
            else:
                if letter not in "FIJKLNPRSTXYZ":
                    return ERR_UNSUPPORTED
                if letter in words:
                    return ERR_REPEATED
                if letter in "FNPST" and value < 0:
                    return ERR_NEGATIVE
                words[letter] = value

        # Check them against the modal state.
        motion = g.get("motion", 1 if jog else self._motion)
        nonmodal = g.get("nonmodal")
        units = g.get("units", self._units)
        scale = 25.4 if units == 20 else 1.0
        distance = g.get("distance", self._distance)
        plane = g.get("plane", self._plane)
        coord = g.get("coords", self._coord)
        axes = {i: words[c] * scale for i, c in enumerate("XYZ") if c in words}
        if axes and not axis_command:
            axis_command = "motion"
        if jog and "F" not in words:
            return ERR_NO_FEED
        feed = words["F"] * scale if "F" in words else self._feed
        used = {"N", "F"} if jog else {"N", "F", "S", "T"}
        if axis_command:
            used |= set("XYZ")

        if nonmodal == 4:
            if "P" not in words:
                return ERR_NO_VALUE
            used.add("P")
        elif nonmodal == 10:
            if not axes:
                return ERR_NO_AXES
            if "L" not in words or "P" not in words:
                return ERR_NO_VALUE
            if int(words["L"]) not in (2, 20):
                return ERR_UNSUPPORTED
            if int(words["P"]) > 6:
                return ERR_COORD_SYSTEM
            used |= {"L", "P"}
        elif nonmodal == 92 and not axes:
            return ERR_NO_AXES
        elif nonmodal == 53 and motion not in (0, 1):
            return ERR_G53
        if g.get("tlo") == 43.1 and set(axes) != {2}:
            return ERR_TLO_AXIS

        offset = [c + o for c, o in zip(self._coords[coord - 54], self._g92)]
        offset[2] += self._tlo
        target = self._pos[:]
        for i, value in axes.items():
            if nonmodal == 53:
                target[i] = value
            elif distance == 90:
                target[i] = value + offset[i]
            else:
                target[i] += value

        arc = None
        probe = False
        if motion == 80:
            if axes:
                return ERR_G80
        elif axis_command == "motion":
            if motion != 0 and not feed:
                return ERR_NO_FEED
            probe = 38 <= motion < 39
            if motion in (2, 3):
                if not axes:
                    return ERR_NO_AXES
                if not set(axes) & set(PLANES[plane][:2]):
                    return ERR_NO_PLANE_AXES
                arc = self._arc(target, words, scale, plane, motion == 2)
                if isinstance(arc, int):
                    return arc
                used |= set("R" if "R" in words else "IJK")
            elif probe:
                if not axes:
                    return ERR_NO_AXES
                if target == self._pos:
                    return ERR_TARGET
            elif not axes:
                axis_command = None
        if set(words) - used:
            return ERR_UNUSED

        if jog:
            if m or set(g) - {"distance", "units", "nonmodal"} or nonmodal not in (None, 53):
                return ERR_JOG
            if self._setting(20) and self._outside(target):
                return ERR_TRAVEL
            if len(self._planner) >= PLANNER_SIZE:
                self._waiting_jog = target, feed
                return WAIT
            self._add_move(target, "jog", feed=feed)
            return 0

        # Wait for whatever GRBL would wait for.
        moves = []
        if nonmodal in (28, 30):
            home = self._g28 if nonmodal == 28 else self._g30
            if axes:
                moves.append((target, "rapid"))
                moves.append(([home[i] if i in axes else target[i] for i in range(3)], "rapid"))
            else:
                moves.append((home[:], "rapid"))
        elif axis_command == "motion" and motion != 80:
            kind = "probe" if probe else "rapid" if motion == 0 else "feed"
            moves.append((target, kind))

        spindle_mode = m.get("spindle", self._spindle_mode)
        speed = words.get("S", self._speed)
        coolant = self._coolant
        if m.get("coolant") == 9:
            coolant = set()
        elif "coolant" in m:
            coolant = coolant | {m["coolant"]}
        flow = m.get("flow") if m.get("flow") != 1 else None
        # In laser mode a power change on a cutting move does not stop motion.
        cutting = self._setting(32) and moves and motion in (1, 2, 3)
        sync = (nonmodal in (4, 10, 28.1, 30.1, 92, 92.1) or probe or flow is not None
                or "tlo" in g or coord != self._coord or coolant != self._coolant
                or spindle_mode != self._spindle_mode
                or (speed != self._speed and spindle_mode != 5 and not cutting))
        if sync and self._planner:
            return WAIT
        if self._setting(20) and any(self._outside(p) for p, _ in moves):
            self._stop("soft")             # stop first, then alarm
            self._settle()
            return SILENT
        if len(self._planner) + len(moves) > PLANNER_SIZE:
            return WAIT
        if nonmodal == 4 and not self._dwelled and not self._check:
            self._busy, self._timer = "dwell", words["P"]
            return BUSY
        self._dwelled = False

        # Execute.
        self._feed, self._speed = feed, speed
        self._tool = int(words.get("T", self._tool))
        self._spindle_mode, self._coolant = spindle_mode, coolant
        self._plane, self._units, self._distance = plane, units, distance
        self._coord, self._motion = coord, motion
        if "tlo" in g:
            self._tlo = axes[2] if g["tlo"] == 43.1 else 0.0
        offsets = self._coords[coord - 54]
        work_zero = [self._g92[0], self._g92[1], self._g92[2] + self._tlo]
        if nonmodal == 10:
            stored = self._coords[int(words["P"] or coord - 53) - 1]
            for i, value in axes.items():
                stored[i] = value if words["L"] == 2 else self._pos[i] - work_zero[i] - value
        elif nonmodal == 28.1:
            self._g28 = self._pos[:]
        elif nonmodal == 30.1:
            self._g30 = self._pos[:]
        elif nonmodal == 92:
            for i, value in axes.items():
                self._g92[i] = self._pos[i] - offsets[i] - value - (self._tlo if i == 2 else 0)
        elif nonmodal == 92.1:
            self._g92 = [0.0, 0.0, 0.0]

        for end, kind in moves:
            if self._check:
                self._pos = end[:]
            else:
                self._add_move(end, kind, arc)
        if probe and not self._check:
            self._busy = "probe"
            return BUSY
        if flow is not None:
            if not self._check:
                self._busy, self._flow = "flow", flow
                return BUSY
            if flow:
                self._program_end()
        return 0

    def _program_end(self):
        self._motion, self._plane, self._distance, self._coord = 1, 17, 90, 54
        self._spindle_mode, self._coolant = 5, set()
        self._ov = {"f": 100, "r": 100, "s": 100}
        self._out.append("[MSG:Pgm End]")

    def _arc(self, target, words, scale, plane, clockwise):
        """Return (arc length, plane axes), or a GRBL error code."""
        a0, a1, linear = PLANES[plane]
        x, y = target[a0] - self._pos[a0], target[a1] - self._pos[a1]
        if "R" in words:
            r = words["R"] * scale
            if target == self._pos:
                return ERR_TARGET
            h = 4 * r * r - x * x - y * y
            if h < 0:
                return ERR_ARC_RADIUS
            h = -math.sqrt(h) / math.hypot(x, y)
            if not clockwise:
                h = -h
            if r < 0:
                h = -h
            i, j = 0.5 * (x - y * h), 0.5 * (y + x * h)
        else:
            names = "IJK"
            if names[a0] not in words and names[a1] not in words:
                return ERR_NO_OFFSETS
            i, j = words.get(names[a0], 0) * scale, words.get(names[a1], 0) * scale
            radius, end_radius = math.hypot(i, j), math.hypot(x - i, y - j)
            error = abs(end_radius - radius)
            if error > 0.005 and (error > 0.5 or error > 0.001 * radius):
                return ERR_TARGET
        angle = math.atan2(-i * (y - j) + j * (x - i), -i * (x - i) - j * (y - j))
        if clockwise and angle >= -5e-7:
            angle -= 2 * math.pi
        elif not clockwise and angle <= 5e-7:
            angle += 2 * math.pi
        rise = target[linear] - self._pos[linear]
        length = math.hypot(angle * math.hypot(i, j), rise)
        return length, (a0, a1, linear) if rise else (a0, a1)
