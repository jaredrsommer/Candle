"""Jogging, zeroing, go to zero and raise Z of the shop view, without the view itself.

The controller is called through the shop_action tool. What happened is judged
by the simulated machine: where it is, and the bytes and lines it received.
The simulated machine homes to 4, 4, -4; travel is 300, 200, 80 mm.

Run: python3 tests/e2e/run_parallel.py test_jog_zero
"""

import re
import time
import unittest

from harness import G54, G55
from test_stop_pause import (JOG_CANCEL, REAL, RESET, SLOW, ShopTest, install_with_plugin,
                             job_path)
from xinput import XInput

HOLD = 0
SLOWLY, MEDIUM, FAST = 0, 1, 2


class JogTest(ShopTest):
    def ready(self, step=HOLD, speed=REAL, at="X150 Y100 Z-40", jog_speed=FAST, **options):
        """Homed, away from the ends of travel, and the shop view open."""
        candle = self.candle(speed=100, **options)
        self.go(candle, at)
        candle.shop("setStep", value=step)
        candle.shop("setJogSpeed", value=jog_speed)
        candle.sim({"speed": speed})
        return candle

    def go(self, candle, where):
        candle.tool("gcode_send", command="G53 G0 " + where, waitMs=0)
        want = {word[0]: float(word[1:]) for word in where.split()}
        candle.wait(lambda: all(abs(self.at(candle, a) - v) < 0.001 for a, v in want.items()),
                    20, where)
        self.free(candle)

    def at(self, candle, axis):
        return self.mpos(candle)["XYZ".index(axis)]

    def sim_state(self, candle):
        return candle.sim({"get": "state"})["state"]

    def free(self, candle):
        """The machine is at rest, and Candle knows from a report of now."""
        candle.wait(lambda: self.sim_state(candle) == "Idle", 30, "the machine to be at rest")
        time.sleep(0.2)
        candle.wait(lambda: candle.state()["device"] == "Idle", what="a report")

    def busy(self, candle):
        """The controller reads no further line until go_on(), however long that takes."""
        candle.sim({"speed": 0})
        candle.tool("gcode_send", command="G4 P0.1", waitMs=0)

    def go_on(self, candle):
        candle.sim({"speed": REAL})

    def push(self, candle, **direction):
        candle.shop("jogStart", **direction)

    def let_go(self, candle):
        candle.shop("jogEnd")

    def held(self, candle, **direction):
        """Push for a Hold jog and wait until it is under way."""
        jogs = len(self.jogs(candle))
        self.push(candle, **direction)
        candle.wait(lambda: len(self.jogs(candle)) > jogs, what="the jog line")
        candle.wait(lambda: candle.state()["device"] == "Jog", what="a report of the jog")
        return jogs + 1

    def cancels(self, candle):
        return self.bytes(candle).count(JOG_CANCEL)

    def assertCancelled(self, candle, before):
        candle.wait(lambda: self.cancels(candle) > before, 1, "the jog cancel")

    def lose_connection(self, candle):
        """And wait for the new one, with the reset that Candle sends then."""
        resets = self.bytes(candle).count(RESET)
        candle.sim({"disconnect": True})
        candle.wait(lambda: candle.shop_state()["screen"] == "Disconnected", what="the loss")
        candle.wait(lambda: self.bytes(candle).count(RESET) > resets, 15, "the reset")
        # an alarm if the jog still braked when the reset came
        candle.wait(lambda: candle.shop_state()["screen"] in ("Locked", "Alarm"), what="an answer")

    def unlock(self, candle):
        candle.shop("unlock")
        self.screen(candle, "Ready")

    def assertAtRest(self, candle, jogs, seconds=0.7, timeout=5):
        """No more jog lines, and the machine stands still."""
        candle.wait(lambda: self.sim_state(candle) in ("Idle", "Alarm"), timeout, "the jog to end")
        where = self.mpos(candle)
        time.sleep(seconds)
        self.assertEqual(self.jogs(candle)[jogs:], [])
        self.assertIn(self.sim_state(candle), ("Idle", "Alarm"))
        self.assertPos(self.mpos(candle), where)

    def assertJogs(self, candle, line=r"\$J=G21G91X\S+", **direction):
        """A fresh press jogs."""
        candle.sim({"speed": REAL})
        jogs = self.held(candle, **(direction or {"x": 1}))
        self.assertRegex(self.jogs(candle)[-1], line)
        self.let_go(candle)
        self.assertAtRest(candle, jogs)


class Steps(JogTest):
    def tapped(self, speed, lag):
        """Two steps of 1 mm under way: more are not queued."""
        candle = self.ready(step=1, shop=True)
        candle.sim({"speed": speed, "lag": lag})
        for _ in range(2):
            candle.click("shopJogXPlus")
        candle.wait(lambda: len(self.jogs(candle)) == 2, what="both steps")
        return candle

    def test_a_tap_right_after_the_last_step(self):
        """The machine stands, but the last report is from before that."""
        candle = self.tapped(REAL, 0.2)
        seen = 0
        for _ in range(4):
            jogs = len(self.jogs(candle))
            candle.wait(lambda: self.sim_state(candle) == "Idle" and self.at(candle, "X") == 150 + jogs,
                        what="the steps")
            late, tapped = candle.state()["device"] == "Jog", time.monotonic()
            candle.click("shopJogXPlus")
            candle.wait(lambda: candle.state()["device"] == "Idle" or len(self.jogs(candle)) > jogs, what="a report")
            # after half a second the tap is dropped, which passes on a busy computer
            soon = time.monotonic() - tapped < 0.4
            time.sleep(0.5)
            if late and soon:
                self.assertEqual(len(self.jogs(candle)), jogs + 1)
                seen += 1
        self.assertGreater(seen, 0, "no such tap")
        jogs = len(self.jogs(candle))
        self.assertAtRest(candle, jogs)
        self.assertPos(self.mpos(candle), (150 + jogs, 100, -40))

    def test_taps_while_it_moves_are_not_queued(self):
        candle = self.tapped(0.01, 0)      # not over before the last tap, however slow that is
        for _ in range(5):
            time.sleep(0.15)
            candle.click("shopJogXPlus")
        self.assertEqual(self.sim_state(candle), "Jog")
        candle.sim({"speed": REAL})
        self.assertAtRest(candle, 2)
        self.assertPos(self.mpos(candle), (152, 100, -40))

    def test_a_tap_that_waits_is_dropped_by_a_stop_and_by_time(self):
        for end in "stop", "time":
            with self.subTest(end):
                candle = self.tapped(REAL, 0.3)
                candle.wait(lambda: self.at(candle, "X") == 152 and self.sim_state(candle) == "Idle", what="the steps")
                if end == "time":
                    candle.sim({"mute": True})
                candle.click("shopJogXPlus")
                if end == "stop":
                    candle.shop("stop")
                time.sleep(1)
                candle.sim({"mute": False, "lag": 0})
                time.sleep(1)
                self.assertAtRest(candle, 2)

    def test_each_step_size(self):
        candle = self.ready(speed=10)
        for step in (0.01, 0.1, 1, 10):
            for axis, sign in ("X", 1), ("Y", -1), ("Z", 1):
                with self.subTest(step=step, axis=axis):
                    candle.shop("setStep", value=step)
                    before = self.at(candle, axis)
                    self.push(candle, **{axis.lower(): sign})
                    self.let_go(candle)             # a step goes on
                    candle.wait(lambda: abs(self.at(candle, axis) - before - sign * step) < 1e-6,
                                what="the step")
                    self.free(candle)
        self.assertEqual(self.jogs(candle)[:4], [
            "$J=G21G91X0.01F1300", "$J=G21G91Y-0.01F1300", "$J=G21G91Z0.01F400",
            "$J=G21G91X0.1F1300"])
        self.assertEqual(len(self.jogs(candle)), 12)

    def test_speeds(self):
        # $110 and $111 are 1300, and $112 is 500 or, in the second machine, 250
        for sim_args, z in ((), 400), (("--set", "112=250"), 250):
            candle = self.ready(step=1, speed=50, sim_args=sim_args)
            for speed, xy in (SLOWLY, 100), (MEDIUM, 500), (FAST, 1300):
                candle.shop("setJogSpeed", value=speed)
                for way, line, most in (({"x": 1}, "X1F", xy), ({"y": -1}, "Y-1F", xy),
                                        ({"z": 1}, "Z1F", min(xy, z)),
                                        ({"x": -1, "z": -1}, "X-1Z-1F", min(xy, z))):
                    self.push(candle, **way)
                    candle.wait(lambda: self.jogs(candle)
                                and self.jogs(candle)[-1] == f"$J=G21G91{line}{most}",
                                what=f"{line}{most}")
                    self.let_go(candle)
                    self.free(candle)

    def test_clipped_at_the_end_of_travel(self):
        candle = self.ready(step=10, speed=20, at="X295 Y100 Z-40")
        self.push(candle, x=1)
        candle.wait(lambda: abs(self.at(candle, "X") - 299) < 1e-6, what="1 mm before the end")
        self.free(candle)
        self.push(candle, x=1)                      # nothing left
        self.push(candle, x=1, y=1)
        self.assertAtRest(candle, 1)
        self.push(candle, x=-1)
        candle.wait(lambda: abs(self.at(candle, "X") - 289) < 1e-6, what="the way back")

    def test_clipped_by_where_the_step_before_ends(self):
        candle = self.ready(step=10, at="X280 Y100 Z-40")
        self.push(candle, x=1)
        self.push(candle, x=1)
        candle.wait(lambda: len(self.jogs(candle)) == 2, what="both steps")
        candle.sim({"speed": 20})
        self.assertEqual([re.sub("F.*", "", line) for line in self.jogs(candle)],
                         ["$J=G21G91X10", "$J=G21G91X9"])
        self.free(candle)
        self.assertAlmostEqual(self.at(candle, "X"), 299)

    def test_not_clipped_before_homing(self):
        candle = self.candle(prepare=False)
        candle.shop("unlock")
        self.screen(candle, "Ready")
        self.assertFalse(candle.shop_state()["limitsKnown"])
        candle.shop("setStep", value=10)
        self.push(candle, x=-1)                     # it stands at 0
        candle.wait(lambda: self.jogs(candle), what="the jog")
        self.assertRegex(self.jogs(candle)[0], r"X-10F")

    def test_the_other_side_of_zero(self):
        candle = self.ready(step=10, speed=20, at="X-295 Y-100 Z-40", home_sign=(-1, -1, -1))
        self.push(candle, x=-1)
        candle.wait(lambda: abs(self.at(candle, "X") + 299) < 1e-6, what="1 mm before the end")

    def test_a_damaged_position_is_not_counted_from(self):
        # as 0 that would leave room for all of the 10 mm
        candle = self.ready(step=10, at="X295 Y100 Z-40")
        candle.sim({"damage": "position"})
        time.sleep(0.3)
        self.push(candle, x=1)
        candle.wait(lambda: self.jogs(candle), what="the step")
        self.assertEqual(self.jogs(candle), ["$J=G21G91X4F1300"])

    def test_waits_while_the_travel_is_being_changed(self):
        candle = self.ready(step=10)
        self.busy(candle)
        candle.tool("gcode_send", command="$130=155", waitMs=0)
        candle.wait(lambda: "$130=155" in candle.received(), what="the setting")
        self.push(candle, x=1)
        candle.shop("goToXY0")
        candle.shop("raiseZ")
        time.sleep(0.5)
        self.assertEqual(self.jogs(candle), [])
        candle.sim({"speed": 20})
        candle.wait(lambda: self.jogs(candle), what="the step")
        self.assertEqual(self.jogs(candle), ["$J=G21G91X4F1300"])

    def test_rapid_clicking_does_not_pile_up(self):
        candle = self.ready(step=10, jog_speed=SLOWLY)      # 6 s for each
        for _ in range(12):
            self.push(candle, x=1)
            self.let_go(candle)
        self.assertEqual(self.sim_state(candle), "Jog")     # still the first ones
        self.assertEqual(len(self.jogs(candle)), 2)
        candle.sim({"speed": 20})
        self.assertAtRest(candle, 2)
        self.assertAlmostEqual(self.at(candle, "X"), 170)
        self.push(candle, x=1)                      # counts from rest again
        candle.wait(lambda: abs(self.at(candle, "X") - 180) < 1e-6, what="the next step")

    def test_nonsense_is_ignored(self):
        candle = self.ready(step=1, speed=20)
        candle.shop("setStep", value=-1)
        candle.shop("setJogSpeed", value=3)
        candle.shop("setJogSpeed", value=-1)
        self.push(candle)
        state = candle.shop_state()
        self.assertEqual((state["jogStep"], state["jogSpeed"]), (1, FAST))
        self.assertAtRest(candle, 0)


class Hold(JogTest):
    def test_stops_on_release(self):
        candle = self.ready()
        self.held(candle, x=1)
        self.assertEqual(self.jogs(candle), ["$J=G21G91X149F1300"])     # what is left of 300
        cancels = self.cancels(candle)
        released = self.at(candle, "X")
        self.let_go(candle)
        self.assertCancelled(candle, cancels)
        self.assertAtRest(candle, 1)
        # From there: on a busy computer the report of the jog may take seconds. 24 mm to brake
        self.assertLess(self.at(candle, "X") - released, 50)
        self.assertJogs(candle, x=-1, line=r"\$J=G21G91X-\d")

    def test_cancelled_without_waiting_for_a_report(self):
        candle = self.ready()
        self.held(candle, x=1)
        candle.sim({"mute": True})
        time.sleep(0.2)
        cancels = self.cancels(candle)
        self.let_go(candle)
        self.assertCancelled(candle, cancels)
        self.assertAtRest(candle, 1)

    def test_a_tap(self):
        candle = self.ready()
        for _ in range(5):
            jogs = len(self.jogs(candle))
            self.push(candle, x=1)
            self.let_go(candle)
            candle.wait(lambda: len(self.jogs(candle)) > jogs, what="the jog line")
            candle.wait(lambda: self.sim_state(candle) == "Idle", 1, "the jog to end")
            self.assertAtRest(candle, jogs + 1)
        self.assertLess(self.at(candle, "X"), 200)

    def test_let_go_before_the_controller_read_the_jog(self):
        # one jog cancel overtakes the line
        candle = self.ready()
        self.busy(candle)
        self.push(candle, x=1)
        candle.wait(lambda: self.jogs(candle), what="the jog line")
        self.assertEqual(self.sim_state(candle), "Idle")
        cancels = self.cancels(candle)
        self.let_go(candle)
        self.assertCancelled(candle, cancels)
        self.go_on(candle)
        candle.wait(lambda: self.at(candle, "X") > 150, 3, "the jog to be read")
        self.assertAtRest(candle, 1)
        self.assertLess(self.at(candle, "X"), 180)

    def full(self, candle):
        """The controller has no room for another line until go_on()."""
        self.busy(candle)
        for _ in range(4):
            candle.tool("gcode_send", command="G4 P0.01 (" + 40 * "x" + ")", waitMs=0)

    def test_a_jog_in_candles_queue_is_never_sent(self):
        for step in (HOLD, 10):
            with self.subTest(step=step):
                candle = self.ready(step=step)
                self.full(candle)
                self.push(candle, x=1)
                self.assertEqual(self.jogs(candle), [])
                self.let_go(candle)
                self.go_on(candle)
                time.sleep(1)
                self.assertAtRest(candle, 0)
                self.assertPos(self.mpos(candle), (150, 100, -40))

    def test_a_jog_in_candles_queue_is_sent_while_held(self):
        # so that the test above tests something
        candle = self.ready()
        self.full(candle)
        self.push(candle, x=1)
        self.go_on(candle)
        candle.wait(lambda: self.jogs(candle), what="the jog line")
        self.let_go(candle)
        self.assertAtRest(candle, 1)

    def test_step_and_speed_changed_while_held(self):
        for action, value in ("setStep", 10), ("setStep", 0.01), ("setJogSpeed", SLOWLY):
            with self.subTest(action=action, value=value):
                candle = self.ready()
                self.held(candle, x=1)
                candle.shop(action, value=value)
                self.let_go(candle)
                self.assertAtRest(candle, 1)
                self.assertLess(self.at(candle, "X"), 200)

    def test_ended_with_rare_reports(self):
        # as while a message box is open. Then the controller asks for them itself
        candle = self.ready(settings={"queryStateTime": 4000})
        time.sleep(4.5)                             # a report of now
        self.busy(candle)
        self.push(candle, x=1)
        candle.wait(lambda: self.jogs(candle), what="the jog line")
        self.let_go(candle)
        self.go_on(candle)
        candle.wait(lambda: self.at(candle, "X") > 150, 3, "the jog to be read")
        candle.wait(lambda: self.sim_state(candle) == "Idle", 2, "the jog to end")

    def test_let_go_while_the_reports_are_damaged(self):
        for unread in False, True:
            for end in "jogEnd", "deactivate":
                with self.subTest(unread=unread, end=end):
                    candle = self.ready()
                    if unread:
                        self.busy(candle)
                        self.push(candle, x=1)
                        candle.wait(lambda: self.jogs(candle), what="the jog line")
                    else:
                        self.held(candle, x=1)
                    candle.sim({"damage": True})
                    candle.wait(lambda: candle.state()["device"] == "Unknown", what="such a report")
                    cancels = self.cancels(candle)
                    candle.shop(end)
                    # and again until a report can be read
                    candle.wait(lambda: self.cancels(candle) > cancels + 5, 2, "more of them")
                    if unread:
                        self.go_on(candle)
                        candle.wait(lambda: self.at(candle, "X") > 150, 3, "the jog to be read")
                    # From here: how far it came before depends on the computer. Braking takes 23 mm
                    where = self.at(candle, "X")
                    self.assertAtRest(candle, 1)
                    self.assertLess(self.at(candle, "X"), where + 50)
                    candle.sim({"damage": False})
                    candle.shop("activate")
                    self.free(candle)
                    self.assertJogs(candle)

    def test_home_does_not_come_between(self):
        # before a report shows the jog; while it runs the screen refuses as well
        for queued in False, True:
            with self.subTest(queued=queued):
                candle = self.ready()
                if queued:
                    self.full(candle)
                else:
                    self.busy(candle)
                self.push(candle, x=1)
                if not queued:
                    candle.wait(lambda: self.jogs(candle), what="the jog line")
                self.assertEqual(candle.shop_state()["screen"], "Ready")
                homings = candle.received().count("$H")
                candle.shop("home")
                self.assertNotEqual(candle.shop_state()["screen"], "Homing")
                self.let_go(candle)
                self.go_on(candle)
                time.sleep(1)
                self.assertAtRest(candle, 0 if queued else 1)
                self.assertLess(self.at(candle, "X"), 180)
                self.assertEqual(candle.received().count("$H"), homings)
                candle.shop("home")
                self.assertEqual(candle.shop_state()["screen"], "Homing")

    def test_no_job_starts_behind_a_jog(self):
        candle = self.ready()
        self.busy(candle)
        self.push(candle, x=1)
        candle.shop("start")
        self.assertEqual(candle.state()["sender"], "Stopped")
        self.let_go(candle)
        self.go_on(candle)
        time.sleep(1)
        self.assertAtRest(candle, 1)
        self.assertEqual(candle.program_lines(also=(re.compile(r"\$J.*|G4.*|G53.*"),)), [])

    def test_no_job_starts_while_a_button_is_held(self):
        # at the end of travel, where nothing moves any more
        candle = self.ready(speed=20, at="X290 Y100 Z-40")
        self.push(candle, x=1)
        candle.wait(lambda: abs(self.at(candle, "X") - 299) < 1e-6, what="the end of travel")
        self.free(candle)
        candle.shop("start")
        self.assertEqual(candle.state()["sender"], "Stopped")
        self.let_go(candle)
        self.free(candle)
        candle.shop("start")
        self.assertNotEqual(candle.state()["sender"], "Stopped")

    def test_not_before_homing(self):
        # as far as in the classic view: the longest axis of the direction
        candle = self.candle(prepare=False, speed=REAL)
        candle.shop("unlock")
        self.screen(candle, "Ready")
        candle.shop("setStep", value=HOLD)
        self.held(candle, x=1)
        self.assertRegex(self.jogs(candle)[0], r"X300F")
        self.let_go(candle)
        self.assertAtRest(candle, 1)

    def test_at_the_end_of_travel(self):
        candle = self.ready(at="X299 Y100 Z-40")
        self.push(candle, x=1)
        self.let_go(candle)
        self.assertAtRest(candle, 0)
        self.assertJogs(candle, x=-1, line=r"\$J=G21G91X-298F")

    def test_after_a_step_it_waits_for_the_end(self):
        candle = self.ready(step=1, jog_speed=SLOWLY)
        self.push(candle, x=1)
        self.let_go(candle)
        candle.shop("setStep", value=HOLD)
        self.push(candle, x=1)
        candle.wait(lambda: len(self.jogs(candle)) == 2, what="the Hold jog")
        self.assertEqual(self.jogs(candle)[1], "$J=G21G91X148F100")
        self.let_go(candle)
        self.assertAtRest(candle, 2)


class Waiting(JogTest):
    """A press while the jog before is still ending."""

    def ending(self, candle, **press):
        """Let go of X+ before the controller has read it, and push again.

        It reads it after go_on(), so until then the new press cannot be sent.
        """
        self.busy(candle)
        self.push(candle, x=1)
        candle.wait(lambda: self.jogs(candle), what="the jog line")
        self.let_go(candle)
        self.push(candle, **press)
        self.assertEqual(len(self.jogs(candle)), 1)         # not yet

    def test_goes_out_when_the_old_one_is_over(self):
        candle = self.ready()
        self.ending(candle, y=1)
        self.go_on(candle)
        candle.wait(lambda: len(self.jogs(candle)) == 2, what="the new jog")
        self.assertRegex(self.jogs(candle)[1], r"G91Y\d")
        candle.wait(lambda: self.at(candle, "Y") > 102, what="the new jog to go on")
        x = self.at(candle, "X")
        time.sleep(0.5)
        self.assertEqual(self.sim_state(candle), "Jog")     # nor cancelled with the old one
        self.assertEqual(self.at(candle, "X"), x)
        self.let_go(candle)
        self.assertAtRest(candle, 2)

    def test_a_step_waits_as_well(self):
        candle = self.ready()
        self.busy(candle)
        self.push(candle, x=1)
        self.let_go(candle)
        candle.shop("setStep", value=1)
        self.push(candle, y=1)
        self.go_on(candle)
        candle.wait(lambda: abs(self.at(candle, "Y") - 101) < 1e-6, what="the step")

    def test_let_go_before(self):
        candle = self.ready()
        self.ending(candle, y=1)
        self.let_go(candle)
        self.go_on(candle)
        time.sleep(1)
        self.assertAtRest(candle, 1)
        self.assertEqual(self.at(candle, "Y"), 100)

    def test_ended_by_something_else(self):
        def alarm(candle):
            candle.sim({"alarm": 1})
            self.screen(candle, "Alarm")
            candle.shop("unlock")

        def disconnect(candle):
            self.lose_connection(candle)
            self.unlock(candle)

        def deactivate(candle):
            candle.shop("deactivate")
            time.sleep(1.5)
            candle.shop("activate")

        for end in (lambda candle: candle.shop("stop"), alarm, disconnect, deactivate):
            with self.subTest(getattr(end, "__name__")):
                candle = self.ready()
                self.ending(candle, y=1)
                end(candle)
                self.assertEqual(len(self.jogs(candle)), 1)     # it was still waiting then
                self.go_on(candle)
                time.sleep(1.5)
                candle.wait(lambda: candle.shop_state()["screen"] in ("Ready", "Stopped"), 20,
                            "the machine to be ready")
                self.assertAtRest(candle, 1)        # with the button still down
                self.assertEqual(self.at(candle, "Y"), 100)
                self.let_go(candle)
                self.assertAtRest(candle, 1)
                self.assertJogs(candle)

    def test_ended_by_homing(self):
        candle = self.ready()
        candle.sim({"lag": 0.5})
        candle.tool("gcode_send", command="G10 L2 P6 X1", waitMs=0)
        self.push(candle, y=1)                      # waits for the answer
        candle.shop("home")
        candle.sim({"lag": 0})
        self.assertEqual(candle.shop_state()["screen"], "Homing")
        time.sleep(1)
        candle.sim({"speed": 20})
        candle.wait(lambda: candle.shop_state()["screen"] != "Homing", 30, "homing to end")
        self.free(candle)
        self.assertAtRest(candle, 0, 1)


class Direction(JogTest):
    """Another direction without a release between."""

    def test_the_old_one_ends_and_the_new_one_follows(self):
        candle = self.ready()
        self.held(candle, x=1)
        cancels = self.cancels(candle)
        self.push(candle, x=-1)
        self.assertCancelled(candle, cancels)
        candle.wait(lambda: len(self.jogs(candle)) == 2, what="the new jog")
        self.assertRegex(self.jogs(candle)[1], r"X-\d")
        x = self.at(candle, "X")
        candle.wait(lambda: self.at(candle, "X") < x - 1, what="the way back")
        self.let_go(candle)
        self.assertAtRest(candle, 2)

    def test_let_go_while_the_old_one_ends(self):
        candle = self.ready()
        self.held(candle, x=1)
        candle.sim({"lag": 0.5})
        self.push(candle, y=1)
        self.let_go(candle)
        time.sleep(1.2)
        candle.sim({"lag": 0})
        self.assertAtRest(candle, 1)
        self.assertLess(self.at(candle, "X"), 200)

    def test_one_that_cannot_go_there(self):
        # Y is at its end: the old one must not carry on instead
        for direction in {"y": 1}, {}:
            with self.subTest(direction):
                candle = self.ready(at="X150 Y199 Z-40")
                self.held(candle, x=1)
                self.push(candle, **direction)
                self.assertAtRest(candle, 1)
                self.assertLess(self.at(candle, "X"), 200)
                self.let_go(candle)
                self.assertAtRest(candle, 1)

    def test_pushed_twice(self):
        # a release got lost
        candle = self.ready()
        self.held(candle, x=1)
        self.push(candle, x=1)
        candle.wait(lambda: len(self.jogs(candle)) == 2, what="the new jog")
        self.let_go(candle)
        self.assertAtRest(candle, 2)


class Ended(JogTest):
    """What ends a Hold jog with the button still down."""

    def ends(self, how, homed=True, after=lambda candle: None, **options):
        candle = self.ready(**options)
        jogs = self.held(candle, x=1)
        how(candle)
        self.assertAtRest(candle, jogs)
        self.assertLess(self.at(candle, "X"), 200)
        after(candle)
        self.assertAtRest(candle, jogs, 1)          # still held
        self.let_go(candle)
        self.assertAtRest(candle, jogs)
        self.assertEqual(candle.shop_state()["homed"], homed)
        self.assertJogs(candle)
        return candle

    def test_stop(self):
        self.ends(lambda candle: candle.shop("stop"),
                  after=lambda candle: self.screen(candle, "Stopped"))

    def test_alarm(self):
        def unlock(candle):
            self.screen(candle, "Alarm")
            self.unlock(candle)
        self.ends(lambda candle: candle.sim({"alarm": 1}), False, unlock)

    def test_deactivated(self):
        self.ends(lambda candle: candle.shop("deactivate"),
                  after=lambda candle: candle.shop("activate"))

    def test_a_step_is_ended_by_deactivation_too(self):
        candle = self.ready(step=10, jog_speed=SLOWLY)
        self.push(candle, x=1)
        candle.wait(lambda: self.at(candle, "X") > 150, what="the step")
        candle.shop("deactivate")
        self.assertAtRest(candle, 1, timeout=2)
        self.assertLess(self.at(candle, "X"), 155)

    def test_the_connection_is_lost(self):
        def unlock(candle):
            # by a jog cancel, and not by the reset that follows
            self.assertIn(JOG_CANCEL, self.bytes(candle))
            self.assertNotIn("ALARM:3", candle._log("sim"))
            self.unlock(candle)
        # brakes within the second that Candle waits before the reset
        self.ends(self.lose_connection, False, unlock, sim_args=("--set", "120=100"))

    def test_a_press_while_disconnected(self):
        candle = self.ready()
        resets = self.bytes(candle).count(RESET)
        candle.sim({"disconnect": True})
        candle.wait(lambda: candle.shop_state()["screen"] == "Disconnected", what="the loss")
        self.push(candle, x=1)
        candle.wait(lambda: self.bytes(candle).count(RESET) > resets, 15, "the reset")
        self.screen(candle, "Locked")
        self.unlock(candle)
        self.assertAtRest(candle, 0)

    def test_the_window_is_hidden_or_minimized(self):
        for call in "hide()", "showMinimized()":
            with self.subTest(call):
                self.ends(lambda candle: self.run_script(candle, f"app.window.{call};"),
                          binary=install_with_plugin())

    def test_the_keyboard_goes_to_another_window(self):
        candle = self.ready()
        x = XInput(candle)
        self.addCleanup(x.__exit__)
        x.focus()
        self.held(candle, x=1)
        x.focus_elsewhere()
        self.assertAtRest(candle, 1)
        self.assertLess(self.at(candle, "X"), 200)
        x.focus()
        self.assertAtRest(candle, 1)
        # getting the keyboard with the click that jogs does not end it
        x.focus_elsewhere()
        time.sleep(0.3)
        self.held(candle, x=1)
        x.focus()
        time.sleep(0.5)
        self.assertEqual(self.sim_state(candle), "Jog")
        self.let_go(candle)
        self.assertAtRest(candle, 2)

    def test_candle_is_closed(self):
        for unread in False, True:
            with self.subTest(unread=unread):
                candle = self.ready()
                if unread:
                    self.busy(candle)
                    self.push(candle, x=1)
                    candle.wait(lambda: self.jogs(candle), what="the jog line")
                else:
                    self.held(candle, x=1)
                candle.trigger("actFileExit")
                self.go_on(candle)
                candle._candle.wait(10)
                time.sleep(1)                       # the G4 is over
                self.assertEqual(self.sim_state(candle), "Idle")
                self.assertLess(self.at(candle, "X"), 200)


class Zero(JogTest):
    def test_the_active_system(self):
        candle = self.ready(speed=20)
        for system, p in ("G54", 1), ("G55", 2), ("G59", 6):
            with self.subTest(system):
                candle.tool("gcode_send", command=system, waitMs=0)
                candle.wait(lambda: candle.shop_state()["coordinateSystem"] == system, what=system)
                since = len(candle.received())
                candle.shop("zero", axes="X0 Y0")
                candle.wait(lambda: self.wpos(candle)[:2] == [0, 0], what="the zero")
                self.assertIn(f"G10 L20 P{p} X0 Y0", candle.received()[since:])
                candle.shop("zero", axes="Z0")
                candle.wait(lambda: self.wpos(candle) == [0, 0, 0], what="the zero")
        self.assertPos(self.mpos(candle), (150, 100, -40))

    def test_one_right_after_the_other(self):
        candle = self.ready(speed=20)
        for axis in "XYZ":
            candle.shop("zero", axes=axis + "0")
        candle.wait(lambda: self.wpos(candle) == [0, 0, 0], what="all three")

    def test_not_while_another_system_is_being_chosen(self):
        candle = self.ready()
        self.busy(candle)
        candle.tool("gcode_send", command="G55", waitMs=0)
        candle.shop("zero", axes="X0")
        self.go_on(candle)
        time.sleep(1)
        self.assertFalse([l for l in candle.received() if l.startswith("G10 L20")])

    def test_only_zeros(self):
        candle = self.ready()
        for axes in "", "X5", "X0 G0 Y5", "X0\nG0 X5", "A0":
            candle.shop("zero", axes=axes)
        time.sleep(0.3)
        self.assertFalse([l for l in candle.received() if l.startswith("G10 L20")])


class GoTo(JogTest):
    """G54 is at 20, 20, -20 of the machine."""

    def path(self, candle, until, timeout=30):
        points = []

        def there():
            points.append(self.mpos(candle))
            return until(points[-1])
        candle.wait(there, timeout, "the end of the way")
        return points

    def at_zero(self, point):
        return abs(point[0] - G54[0]) < 1e-6 and abs(point[1] - G54[1]) < 1e-6

    def test_z_first(self):
        candle = self.ready(speed=5)
        candle.shop("goToXY0")
        points = self.path(candle, self.at_zero)
        for x, y, z in points:
            if (x, y) != (150, 100):
                self.assertAlmostEqual(z, G54[2] + 5)
        self.assertTrue(any(-40 < z < -15 for _, _, z in points), points)
        self.assertEqual(self.jogs(candle), ["$J=G21G90G53Z-15F400", "$J=G21G90X0Y0F1300"])
        # no modal state was changed
        self.assertIn("G54 G17 G21 G90", candle.tool("grbl_query", command="$G"))

    def test_never_lower(self):
        candle = self.ready(speed=20, at="X150 Y100 Z-6")
        candle.shop("goToXY0")
        self.path(candle, self.at_zero)
        self.assertEqual(self.jogs(candle), ["$J=G21G90X0Y0F1300"])
        self.assertAlmostEqual(self.at(candle, "Z"), -6)

    def test_not_into_the_top(self):
        for start, line in (-40, ["$J=G21G90G53Z-1F400"]), (-0.5, []):
            with self.subTest(start=start):
                candle = self.ready(speed=20, at=f"X150 Y100 Z{start}")
                candle.set_offset(20, 20, -3)
                self.free(candle)
                candle.shop("goToXY0")
                self.path(candle, self.at_zero)
                self.assertEqual(self.jogs(candle), line + ["$J=G21G90X0Y0F1300"])

    def test_in_g55(self):
        candle = self.ready(speed=20)
        candle.tool("gcode_send", command="G55", waitMs=0)
        candle.wait(lambda: candle.shop_state()["coordinateSystem"] == "G55", what="G55")
        self.free(candle)
        candle.shop("goToXY0")
        self.path(candle, lambda p: abs(p[0] - G55[0]) + abs(p[1] - G55[1]) < 1e-6)

    def test_not_if_z_was_not_raised(self):
        # refused, or stopped on its way
        candle = self.ready()
        candle.sim({"error_on": "G53Z"})
        candle.shop("goToXY0")
        candle.wait(lambda: self.jogs(candle), what="the first jog")
        self.assertAtRest(candle, 1)
        candle.shop("goToXY0")
        candle.wait(lambda: self.at(candle, "Z") > -39, what="Z on its way")
        candle.click("cmdStop")                 # sends a jog cancel
        self.assertAtRest(candle, 2)
        self.assertEqual(self.mpos(candle)[:2], [150, 100])

    def test_stopped_on_the_way(self):
        for z in True, False:
            with self.subTest(z=z):
                candle = self.ready()
                candle.shop("goToXY0")
                candle.wait(lambda: self.at(candle, "Z") > -39, what="Z on its way")
                if not z:
                    candle.sim({"speed": 20})
                    candle.wait(lambda: self.at(candle, "X") < 149, what="X on its way")
                    candle.sim({"speed": REAL})
                candle.shop("stop")
                self.screen(candle, "Stopped")
                self.assertAtRest(candle, 1 if z else 2)
                self.assertGreater(self.at(candle, "X"), G54[0] + 1)

    def test_goes_on_when_no_press_is_let_go(self):
        # a button that is disabled or hidden calls jogEnd() too
        candle = self.ready()
        candle.shop("goToXY0")
        candle.wait(lambda: self.at(candle, "Z") > -39, what="Z on its way")
        self.let_go(candle)
        candle.sim({"speed": 20})
        candle.wait(lambda: self.at(candle, "X") < 149, what="X on its way")
        candle.sim({"speed": REAL})
        self.let_go(candle)
        candle.sim({"speed": 20})
        self.path(candle, lambda p: self.at_zero(p), 10)
        self.assertEqual(len(self.jogs(candle)), 2)

    def test_ended_by_a_press_or_deactivation(self):
        def press(candle):
            self.push(candle, y=1)
            self.let_go(candle)

        for z in True, False:
            for end in press, lambda candle: candle.shop("deactivate"):
                with self.subTest(z=z, end=end.__name__):
                    candle = self.ready(at="X150 Y100 Z-40" if z else "X150 Y100 Z-5")
                    candle.shop("goToXY0")
                    axis, start = ("Z", -40) if z else ("X", 150)
                    candle.wait(lambda: abs(self.at(candle, axis) - start) > 1, what="the way")
                    end(candle)
                    self.assertAtRest(candle, 1, timeout=2)
                    self.assertFalse(self.at_zero(self.mpos(candle)))
                    if z:
                        self.assertLess(self.at(candle, "Z"), -16)

    def test_a_damaged_report_does_not_hide_it_from_a_press(self):
        candle = self.ready(at="X150 Y100 Z-5")
        candle.shop("goToXY0")
        candle.wait(lambda: self.at(candle, "X") < 149, what="X on its way")
        candle.sim({"damage": True})
        candle.wait(lambda: candle.state()["device"] == "Unknown", what="such a report")
        candle.sim({"damage": False})
        candle.wait(lambda: candle.state()["device"] == "Jog", what="a good one")
        self.push(candle, y=1)
        self.let_go(candle)
        self.assertAtRest(candle, 1, timeout=3)
        self.assertGreater(self.at(candle, "X"), 100)

    def test_not_right_after_a_zero(self):
        # how high is safe is known with the next report
        candle = self.ready()
        candle.sim({"lag": 0.3})
        candle.shop("zero", axes="X0 Y0 Z0")
        candle.shop("goToXY0")
        self.assertAtRest(candle, 0)

    def test_a_step_ends_it_and_counts_from_there(self):
        # and not from where the step before ended: that one would be cut to 9
        candle = self.ready(step=10, speed=20, at="X280 Y100 Z-5")
        self.push(candle, x=1)
        self.let_go(candle)
        candle.wait(lambda: abs(self.at(candle, "X") - 290) < 1e-6, what="the step")
        self.free(candle)
        candle.sim({"speed": REAL})
        candle.shop("goToXY0")
        candle.wait(lambda: self.at(candle, "X") < 288, what="X on its way")
        self.push(candle, x=1)
        candle.wait(lambda: len(self.jogs(candle)) == 3, 3, "the new step")
        self.let_go(candle)
        self.assertEqual(self.jogs(candle)[2], "$J=G21G91X10F1300")
        self.assertAtRest(candle, 3)
        self.assertGreater(self.at(candle, "X"), 250)

    def test_a_zero_out_of_reach(self):
        # 1 mm is kept clear, as by every jog
        for x, y, reached in ((1, 1, True), (299, 199, True), (0, 0, False), (0.98, 20, False),
                              (20, 0.98, False), (299.02, 20, False), (20, 199.02, False),
                              (320, 20, False)):
            with self.subTest(x=x, y=y):
                candle = self.ready(speed=20, at="X150 Y100 Z-5")
                candle.set_offset(x, y, -20)
                self.free(candle)
                candle.shop("goToXY0")
                if reached:
                    self.path(candle, lambda p: abs(p[0] - x) + abs(p[1] - y) < 0.001, 10)
                else:
                    self.assertAtRest(candle, 0)

    def test_raise_z(self):
        candle = self.ready(speed=20)
        candle.shop("raiseZ")
        candle.wait(lambda: abs(self.at(candle, "Z") + 30) < 1e-6, what="Z")
        self.assertEqual(self.jogs(candle), ["$J=G21G91Z10F400"])
        self.go(candle, "Z-5")
        candle.shop("raiseZ")
        candle.wait(lambda: abs(self.at(candle, "Z") + 1) < 1e-6, what="Z")
        self.assertEqual(self.jogs(candle)[1:], ["$J=G21G91Z4F400"])
        self.free(candle)
        candle.shop("raiseZ")
        self.assertAtRest(candle, 2)

    def test_raise_z_after_a_stop(self):
        candle = self.candle(speed=SLOW)
        candle.shop("start")
        self.cutting(candle)
        candle.shop("stop")
        self.screen(candle, "Stopped")
        before = self.at(candle, "Z")
        candle.sim({"speed": 10})
        candle.shop("raiseZ")
        candle.wait(lambda: abs(self.at(candle, "Z") - before - 10) < 1e-6, what="Z")

    def test_not_before_homing(self):
        candle = self.candle(prepare=False)
        candle.shop("unlock")
        self.screen(candle, "Ready")
        candle.shop("goToXY0")
        candle.shop("raiseZ")
        self.assertAtRest(candle, 0)

    def test_not_with_an_unknown_size(self):
        candle = self.candle(sim_args=("--set", "131=0"))
        state = candle.shop_state()
        self.assertTrue(state["homed"])
        self.assertFalse(state["limitsKnown"])
        self.free(candle)
        candle.shop("goToXY0")
        candle.shop("raiseZ")
        self.assertAtRest(candle, 0)


class Ignored(JogTest):
    def everything(self, candle):
        """Every action that would move or zero, with nothing sent for any."""
        count = len(candle.received())
        for step in HOLD, 1:
            candle.shop("setStep", value=step)
            self.push(candle, x=1)
            self.let_go(candle)
            self.push(candle, z=-1)         # and held
        candle.shop("zero", axes="X0 Y0")
        candle.shop("goToXY0")
        candle.shop("raiseZ")
        return count

    def assertNothing(self, candle, count):
        time.sleep(0.3)
        self.assertEqual([l for l in candle.received()[count:] if re.match(r"\$J|G10", l)], [])

    def test_while_cutting(self):
        candle = self.candle(speed=REAL)
        candle.shop("start")
        self.screen(candle, "Cutting")
        self.cutting(candle)
        self.assertNothing(candle, self.everything(candle))
        candle.shop("pause")
        self.screen(candle, "Paused")
        self.assertNothing(candle, self.everything(candle))
        candle.shop("resume")
        candle.sim({"speed": 20})
        self.finished(candle)
        self.assertEqual(candle.program_lines(), [
            line.strip() for line in open(job_path("small.nc")) if line.strip()])
        self.assertFalse(self.jogs(candle))     # the press that is still held

    def test_while_a_line_from_the_console_moves(self):
        candle = self.ready()
        candle.tool("gcode_send", command="G1 X50 F300", waitMs=0)
        self.assertNothing(candle, self.everything(candle))     # not even reported yet
        candle.wait(lambda: candle.state()["device"] == "Run", what="a report")
        self.assertNothing(candle, self.everything(candle))

    def test_a_press_that_waits_is_over_when_something_else_moves(self):
        candle = self.ready()
        candle.tool("gcode_send", command="G1 X120 F300", waitMs=0)
        self.push(candle, x=1)
        candle.wait(lambda: candle.state()["device"] == "Run", what="a report")
        candle.sim({"speed": 20})
        self.assertAtRest(candle, 0)

    def test_while_homing(self):
        candle = self.ready()
        candle.shop("home")
        self.screen(candle, "Homing")
        count = self.everything(candle)
        candle.sim({"speed": 20})
        self.screen(candle, "Ready", 20)
        self.assertNothing(candle, count)

    def test_in_an_alarm_and_locked(self):
        candle = self.candle(prepare=False)
        self.screen(candle, "Locked")
        self.assertNothing(candle, self.everything(candle))
        candle.sim({"alarm": 1})
        self.screen(candle, "Alarm")
        count = self.everything(candle)
        candle.shop("unlock")
        self.screen(candle, "Ready")
        self.assertNothing(candle, count)

    def test_while_stopping(self):
        candle = self.candle(speed=REAL)
        candle.shop("start")
        self.cutting(candle)
        candle.sim({"lag": 1})                  # makes it last some seconds
        candle.shop("stop")
        self.assertEqual(candle.shop_state()["screen"], "Stopping")
        count = self.everything(candle)
        self.assertEqual(candle.shop_state()["screen"], "Stopping")
        candle.sim({"lag": 0})
        self.screen(candle, "Stopped")
        self.assertNothing(candle, count)

    def test_right_after_a_reset(self):
        # Candle asks for the settings a second later, and Grbl would refuse some of that
        candle = self.ready()
        candle.sim({"lag": 0.4})
        candle.click("cmdReset")
        candle.wait(lambda: candle.state()["device"] == "Idle", what="a report")
        self.push(candle, x=1)      # one action only: there is but a second
        self.assertAtRest(candle, 0, 0.3)

    def test_while_not_active(self):
        candle = self.ready()
        candle.shop("deactivate")
        for action in "jogStart", "jogEnd", "zero", "goToXY0", "raiseZ":
            with self.assertRaisesRegex(Exception, "not active"):
                candle.shop(action)

    def test_zero_and_go_to_while_jogging(self):
        candle = self.ready()
        self.held(candle, x=1)
        count = len(candle.received())
        candle.shop("zero", axes="X0 Y0")
        candle.shop("goToXY0")
        candle.shop("raiseZ")
        self.assertNothing(candle, count)
        self.assertEqual(self.sim_state(candle), "Jog")
        self.let_go(candle)
        self.assertAtRest(candle, 1)


class Limits(JogTest):
    def test_known_only_while_homed(self):
        candle = self.candle(prepare=False)
        self.assertFalse(candle.shop_state()["limitsKnown"])
        candle.prepare()
        self.assertTrue(candle.shop_state()["limitsKnown"])
        candle.sim({"alarm": 9})
        self.screen(candle, "Alarm")
        self.assertFalse(candle.shop_state()["limitsKnown"])


if __name__ == "__main__":
    unittest.main()
