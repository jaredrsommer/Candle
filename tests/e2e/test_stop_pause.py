"""Stop, Pause, homing and alarms of the shop view, without the view itself.

The controller is called through the shop_action tool. What happened is judged
by the simulated machine: where it is, and the bytes and lines it received.

Run: python3 -m unittest tests/e2e/test_stop_pause.py
"""

import os
import re
import tempfile
import time
import unittest

from harness import G54, G55, JOBS, Candle, ToolError, file_lines

HOLD, RESUME, RESET, JOG_CANCEL = ord("!"), ord("~"), 0x18, 0x85
SLOW = 2        # times real speed: time to press a button in the middle of a move
REAL = 1        # braking from a rapid takes 2 seconds
G92_NOTICE = "Temporary zero (G92) was cleared. Check zero before starting."


def job_path(name):
    return os.path.join(JOBS, name)


class ShopTest(unittest.TestCase):
    def candle(self, job="small.nc", prepare=True, speed=10, **options):
        candle = Candle(job=job, **options)
        candle.__enter__()
        self.addCleanup(candle.__exit__, None, None, None)
        if prepare:
            candle.prepare()
        candle.sim({"speed": speed})
        candle.shop("activate")
        return candle

    def job(self, *lines):
        """A job file of its own for one test."""
        with tempfile.NamedTemporaryFile("w", suffix=".nc", delete=False) as f:
            f.write("\n".join(lines) + "\n")
        self.addCleanup(os.remove, f.name)
        return f.name

    # --- the machine

    def mpos(self, candle):
        return candle.sim({"get": "mpos"})["mpos"]

    def wpos(self, candle):
        return [m - o for m, o in zip(self.mpos(candle), candle.sim({"get": "wco"})["wco"])]

    def marks(self, candle):
        return candle.sim({"get": "marks"})["marks"]

    def bytes(self, candle):
        return [b for b, _ in self.marks(candle)]

    def assertPos(self, actual, expected, places=3):
        for a, e in zip(actual, expected):
            self.assertAlmostEqual(a, e, places=places, msg=f"{actual} != {expected}")

    def screen(self, candle, name, timeout=10):
        return candle.wait(lambda: (lambda s: s["screen"] == name and s)(candle.shop_state()),
                           timeout, f"the screen to be {name}")

    def cutting(self, candle, x=3.0):
        """Wait until the tool cuts along X, some way past the corner."""
        def there():
            work = self.wpos(candle)
            return candle.sim({"get": "state"})["state"] == "Run" and work[2] < 0 and work[0] > x
        candle.wait(there, 30, "the cut along X")

    def assertStoppedCleanly(self, candle, since, homed=True, also=()):
        """Stopped by a hold and then a reset; nothing of the job came later."""
        state = self.screen(candle, "Stopped")
        marks = self.marks(candle)[since:]
        sent = [b for b, _ in marks if b in (HOLD, RESET, RESUME)]
        self.assertEqual(sent, [HOLD, RESET])
        self.assertNotIn("ALARM", candle._log("sim"))
        self.assertEqual(state["homed"], homed)
        self.assertEqual(state["alarm"], 0)
        self.assertNothingSentAfterStop(candle, marks[0][1], also)
        self.assertMachineOff(candle)
        return state

    def assertNothingSentAfterStop(self, candle, count, also=()):
        # give anything that still wants to go out the time to do so
        time.sleep(1.5)
        late = [line for line in candle.received()[count:]
                if not re.fullmatch(r"\$[$#G]|S\d+", line) and line not in also]
        self.assertEqual(late, [])

    def assertMachineOff(self, candle):
        self.assertEqual(candle.sim({"get": "state"})["state"], "Idle")
        self.assertEqual(candle.sim({"get": "spindle"})["spindle"], 0)
        self.assertIn(" M5 ", candle.tool("grbl_query", command="$G"))

    def assertNewJobRuns(self, candle, job="small.nc", also=()):
        candle.sim({"speed": 10})
        candle.load(job)
        candle.shop("start")
        candle.wait(candle.message_boxes, 30, "the new job to finish")
        self.assertEqual(candle.program_lines(also=also), file_lines(job_path(job)))
        candle.dismiss()


class Stop(ShopTest):
    end = {"useEndCommands": True, "endCommands": "G0 Z7"}

    def test_mid_cut(self):
        candle = self.candle(speed=SLOW, settings=self.end)
        candle.shop("start")
        self.screen(candle, "Cutting")
        self.cutting(candle)
        since = len(self.marks(candle))
        candle.shop("stop")
        self.assertStoppedCleanly(candle, since)
        where = self.mpos(candle)
        x = where[0] - G54[0]
        self.assertTrue(3 < x < 39, x)                  # not run to its end
        self.assertPos(where[1:], (G54[1], G54[2] - 1))
        shown = candle.state()["mpos"]
        self.assertPos([shown[a] for a in "xyz"], where)
        # the lines of the job so far, and only those
        sent = candle.program_lines()
        self.assertEqual(sent, file_lines(job_path("small.nc"))[:len(sent)])
        self.assertEqual(candle.state()["sender"], "Stopped")

        self.assertNewJobRuns(candle, also=("G0 Z7",))
        candle.wait(lambda: abs(self.wpos(candle)[2] - 7) < 0.001, what="the end command")

    def test_before_the_file_is_sent_completely(self):
        lines = ["G21 G90", "G0 Z5", "M3 S1001 (on)", "G1 Z-1 F600"]
        lines += [f"G1 X{x} F400 (a comment to fill the buffer)" for x in range(1, 60)]
        candle = self.candle(job=self.job(*lines), speed=SLOW)
        candle.shop("start")
        self.cutting(candle)
        since = len(self.marks(candle))
        self.assertLess(len(candle.program_lines()), len(lines))
        candle.shop("stop")
        self.assertStoppedCleanly(candle, since)
        self.assertLess(len(candle.program_lines()), len(lines))
        self.assertNewJobRuns(candle)

    def test_last_buffered_moves(self):
        lines = ["G21 G90", "G0 Z5", "G0 X0 Y0", "M3 S1001 (on)", "G1 Z-1 F600",
                 "G1 X30 F400", "G1 Y20", "G1 X0"]
        candle = self.candle(job=self.job(*lines), speed=SLOW, settings=self.end)
        candle.shop("start")
        self.cutting(candle)
        candle.wait(lambda: candle.state()["sender"] == "Stopping", what="the last line")
        self.assertEqual(candle.program_lines(), lines)
        since = len(self.marks(candle))
        candle.shop("stop")
        self.assertStoppedCleanly(candle, since)
        self.assertLess(self.wpos(candle)[1], 1)        # never got to Y20
        self.assertEqual(candle.message_boxes(), [])
        self.assertNewJobRuns(candle, also=("G0 Z7",))

    def test_pressed_twice(self):
        candle = self.candle(speed=SLOW)
        candle.shop("start")
        self.cutting(candle)
        since = len(self.marks(candle))
        candle.shop("stop")
        candle.shop("stop")
        self.assertStoppedCleanly(candle, since)
        # and once more at rest: another reset, and nothing is lost
        candle.shop("stop")
        candle.shop("stop")
        state = self.screen(candle, "Stopped")
        self.assertTrue(state["homed"])
        self.assertNotIn("ALARM", candle._log("sim"))
        self.assertNewJobRuns(candle)

    def test_while_paused(self):
        candle = self.candle(speed=SLOW)
        candle.shop("start")
        self.cutting(candle)
        candle.shop("pause")
        self.screen(candle, "Paused")
        self.assertGreater(candle.sim({"get": "spindle"})["spindle"], 0)
        where = self.mpos(candle)
        since = self.marks(candle)[-1][1]
        candle.shop("stop")
        self.assertTrue(self.screen(candle, "Stopped")["homed"])
        self.assertNotIn(RESUME, self.bytes(candle))
        self.assertPos(self.mpos(candle), where)
        self.assertNothingSentAfterStop(candle, since)
        self.assertMachineOff(candle)
        self.assertNotIn("ALARM", candle._log("sim"))
        self.assertNewJobRuns(candle)

    def rapid(self):
        return self.job("G21 G90", "G0 Z5", "G0 X0 Y0", "G0 X200 (far)", "G0 X0 (back)",
                        "G0 X200 (again)", "G0 X0 (home)")

    def in_rapid(self, candle):
        candle.wait(lambda: self.wpos(candle)[0] > 60, 30, "the middle of the rapid")

    def test_while_pausing(self):
        candle = self.candle(job=self.rapid(), speed=REAL)
        candle.shop("start")
        self.in_rapid(candle)
        since = len(self.marks(candle))
        candle.shop("pause")
        self.screen(candle, "Pausing")
        candle.shop("stop")
        self.assertEqual(candle.shop_state()["screen"], "Stopping")
        self.assertStoppedCleanly(candle, since)
        self.assertLess(self.wpos(candle)[0], 199)
        self.assertNewJobRuns(candle)

    def test_the_wait_for_a_long_braking_distance(self):
        candle = self.candle(job=self.rapid(), speed=REAL, sim_args=("--set", "120=6"))
        candle.shop("start")
        self.in_rapid(candle)
        since, pressed = len(self.marks(candle)), time.monotonic()
        candle.shop("stop")
        self.screen(candle, "Stopping")
        self.assertStoppedCleanly(candle, since)
        self.assertGreater(time.monotonic() - pressed, 2)

    def test_with_answers_still_on_their_way(self):
        lines = ["G21 G90", "G0 Z5", "G0 X0 Y0", "M3 S1001 (on)", "G1 Z-1 F600"]
        lines += [f"G1 X{x / 10} F900 (a comment to fill the buffer)" for x in range(1, 300)]
        candle = self.candle(job=self.job(*lines), speed=REAL)
        candle.sim({"lag": 0.4})
        candle.shop("start")
        self.cutting(candle, 1)
        since = len(self.marks(candle))
        candle.shop("stop")
        self.assertStoppedCleanly(candle, since)

    def test_commands_during_a_stop(self):
        candle = self.candle(job=self.rapid(), speed=REAL)
        candle.shop("start")
        self.in_rapid(candle)
        since = len(self.marks(candle))
        candle.shop("stop")
        candle.tool("gcode_send", command="G0 X33", waitMs=0)
        self.assertEqual(candle.shop_state()["screen"], "Stopping")
        candle.click("cmdHold")                 # someone releases the hold
        self.screen(candle, "Stopped")
        self.assertTrue(candle.shop_state()["homed"])
        self.assertNotIn("ALARM", candle._log("sim"))
        self.assertNothingSentAfterStop(candle, self.marks(candle)[since][1])

    def test_at_rest_turns_the_spindle_off(self):
        candle = self.candle()
        candle.tool("gcode_send", command="M3 S500")
        candle.wait(lambda: candle.sim({"get": "spindle"})["spindle"] == 500, what="the spindle")
        before = self.mpos(candle)
        candle.shop("stop")
        self.assertTrue(self.screen(candle, "Stopped")["homed"])
        self.assertMachineOff(candle)
        self.assertPos(self.mpos(candle), before)
        self.assertNotIn("ALARM", candle._log("sim"))

    def test_right_after_a_command_was_sent(self):
        # Candle still believes the machine is idle
        candle = self.candle()
        since = len(self.marks(candle))
        candle.tool("gcode_send", command="G1 X50 F300", waitMs=0)
        candle.shop("stop")
        self.assertStoppedCleanly(candle, since, also=("G1 X50 F300",))

    def test_right_after_start(self):
        candle = self.candle()
        candle.shop("start")
        candle.shop("stop")
        state = self.screen(candle, "Stopped")
        self.assertTrue(state["homed"])
        self.assertNotIn("ALARM", candle._log("sim"))
        self.assertMachineOff(candle)
        self.assertNewJobRuns(candle)

    def test_jog(self):
        candle = self.candle(speed=SLOW)
        resets = self.bytes(candle).count(RESET)
        start = self.mpos(candle)[0]
        candle.tool("jog", axis="x", distance=200, feed=1000, waitMs=0)
        self.screen(candle, "Jogging")
        candle.wait(lambda: self.mpos(candle)[0] > start + 5, what="the jog to move")
        candle.shop("stop")
        state = self.screen(candle, "Stopped")
        self.assertTrue(state["homed"])
        self.assertIn(JOG_CANCEL, self.bytes(candle))
        self.assertEqual(self.bytes(candle).count(RESET), resets)
        self.assertEqual(candle.sim({"get": "state"})["state"], "Idle")
        self.assertLess(self.mpos(candle)[0], start + 150)
        self.assertNewJobRuns(candle)

    def test_jog_lines_that_wait(self):
        # more than Grbl's planner holds, and more in Candle's own queue
        candle = self.candle(speed=SLOW)
        start = self.mpos(candle)[0]
        candle.tool("gcode_send", commands=["$J=G91X5F600"] * 30, waitMs=0)
        candle.wait(lambda: self.mpos(candle)[0] > start + 1, what="the jog to move")
        candle.shop("stop")
        self.screen(candle, "Stopped")
        where = self.mpos(candle)
        time.sleep(1)
        self.assertPos(self.mpos(candle), where)
        self.assertEqual(candle.sim({"get": "state"})["state"], "Idle")
        self.assertLess(where[0], start + 60)
        self.assertTrue(candle.shop_state()["homed"])

    def test_jog_with_the_spindle_on(self):
        candle = self.candle(speed=SLOW)
        candle.tool("gcode_send", command="M3 S500")
        candle.wait(lambda: "FS:0,500" in candle.state()["statusLine"], what="the spindle")
        candle.tool("jog", axis="x", distance=200, feed=1000, waitMs=0)
        self.screen(candle, "Jogging")
        candle.shop("stop")
        self.assertTrue(self.screen(candle, "Stopped")["homed"])
        self.assertMachineOff(candle)
        self.assertNotIn("ALARM", candle._log("sim"))

    # "jogStep" 0 is Candle's "Continuously": jogs as long as a button is held
    held = {"jogStep": 0, "jogFeed": 3}

    def jogs(self, candle):
        return [line for line in candle.received() if line.startswith("$J")]

    def holding_x(self):
        candle = self.candle(speed=REAL, settings=self.held)
        start = self.mpos(candle)[0]
        candle.press("cmdXPlus")
        candle.wait(lambda: self.mpos(candle)[0] > start + 5, what="the jog to move")
        return candle

    def assertStaysPut(self, candle, jogs):
        self.assertTrue(self.screen(candle, "Stopped")["homed"])
        where = self.mpos(candle)
        time.sleep(1.5)
        self.assertPos(self.mpos(candle), where)
        self.assertEqual(len(self.jogs(candle)), jogs)

    def test_jog_with_the_button_still_held(self):
        candle = self.holding_x()
        candle.shop("stop")
        self.assertStaysPut(candle, 1)
        candle.release("cmdXPlus")
        self.assertStaysPut(candle, 1)      # and not back again
        candle.press("cmdYPlus")            # the next press jogs as ever
        candle.wait(lambda: len(self.jogs(candle)) == 2, what="the jog")
        self.assertRegex(self.jogs(candle)[1], r"X0\.000Y\d")
        candle.release("cmdYPlus")

    def test_jog_while_it_changes_direction(self):
        candle = self.holding_x()
        cancels = self.bytes(candle).count(JOG_CANCEL)
        candle.release("cmdXPlus")
        candle.press("cmdYPlus")
        # Candle waits for the first jog to end, to start the second
        candle.wait(lambda: self.bytes(candle).count(JOG_CANCEL) > cancels, what="the cancel")
        self.assertEqual(candle.sim({"get": "state"})["state"], "Jog")
        candle.shop("stop")
        self.assertStaysPut(candle, 1)
        candle.release("cmdYPlus")
        self.assertStaysPut(candle, 1)

    def test_in_check_mode(self):
        candle = self.candle()
        candle.click("cmdCheck")
        candle.wait(lambda: candle.state()["device"] == "Check", what="check mode")
        candle.shop("stop")
        self.assertTrue(self.screen(candle, "Stopped")["homed"])
        self.assertMachineOff(candle)
        self.assertFalse([l for l in candle.received() if "G92" in l])

    def test_homing(self):
        candle = self.candle(speed=SLOW)
        self.assertTrue(candle.shop_state()["homed"])
        candle.tool("gcode_send", command="G0 X250", waitMs=0)
        candle.wait(lambda: self.mpos(candle)[0] > 200 and candle.state()["device"] == "Idle",
                    30, "a place far from home")
        since = len(self.marks(candle))
        candle.shop("home")
        self.screen(candle, "Homing")
        candle.wait(lambda: candle.sim({"get": "state"})["state"] == "Home", what="homing")
        candle.shop("stop")
        state = self.screen(candle, "Alarm")
        self.assertEqual(self.bytes(candle)[since:], [RESET])   # at once
        self.assertEqual(state["alarm"], 6)
        self.assertFalse(state["homed"])
        self.assertEqual(candle.sim({"get": "spindle"})["spindle"], 0)

        candle.shop("home")
        self.assertTrue(self.screen(candle, "Ready", 20)["homed"])
        self.assertNewJobRuns(candle, also=("$H",))

    def test_silent_controller(self):
        candle = self.candle(speed=SLOW)
        candle.shop("start")
        self.cutting(candle)
        candle.sim({"mute": True})
        since, pressed = len(self.marks(candle)), time.monotonic()
        candle.shop("stop")
        candle.wait(lambda: RESET in self.bytes(candle)[since:], what="the reset")
        self.assertTrue(1.8 < time.monotonic() - pressed < 4)
        self.assertEqual(self.bytes(candle)[since:], [HOLD, RESET])
        count = self.marks(candle)[since][1]
        state = candle.shop_state()
        self.assertFalse(state["homed"])
        self.assertEqual(state["screen"], "Stopping")   # nobody knows
        self.assertNothingSentAfterStop(candle, count)
        self.assertEqual(candle.sim({"get": "spindle"})["spindle"], 0)

        # Stop still works, and finds the machine back
        candle.sim({"mute": False})
        time.sleep(1)
        candle.shop("stop")
        self.assertFalse(self.screen(candle, "Locked")["homed"])
        candle.shop("home")
        self.screen(candle, "Ready", 20)
        self.assertNewJobRuns(candle, also=("$H",))

    def test_after_a_limit_alarm(self):
        candle = self.candle(speed=SLOW)
        candle.shop("start")
        self.cutting(candle)
        candle.sim({"alarm": 1})
        self.screen(candle, "Alarm")
        resets = self.bytes(candle).count(RESET)
        candle.shop("stop")
        candle.wait(lambda: self.bytes(candle).count(RESET) == resets + 1, what="the reset")
        candle.wait(lambda: candle.state()["device"] == "Alarm", what="an answer")
        self.assertEqual(self.screen(candle, "Alarm")["alarm"], 1)

    def test_during_a_tool_change(self):
        candle = self.candle(job="toolchange.nc", sim_args=("--accept-m6",), settings={
            "toolChangePause": True, "toolChangeUseCommands": True,
            "toolChangeUseCommandsConfirm": False, "toolChangeCommands": "G0 Z9"})
        candle.shop("start")
        candle.wait(candle.message_boxes, 30, "the tool change message")
        candle.dismiss()
        self.screen(candle, "ChangingTool")
        candle.wait(lambda: "G0 Z9" in candle.received(), what="the tool change commands")
        since = len(self.marks(candle))
        candle.shop("stop")
        self.assertStoppedCleanly(candle, since)
        self.assertNewJobRuns(candle)

    def test_with_the_tool_change_message_open(self):
        candle = self.candle(job="toolchange.nc", sim_args=("--accept-m6",), settings={
            "toolChangePause": True, "toolChangeUseCommands": True,
            "toolChangeUseCommandsConfirm": False, "toolChangeCommands": "G0 Z9"})
        candle.shop("start")
        candle.wait(candle.message_boxes, 30, "the tool change message")
        since = len(self.marks(candle))
        candle.shop("stop")
        candle.wait(lambda: candle.state()["sender"] == "Stopped", what="the end of the job")
        candle.dismiss()
        self.assertStoppedCleanly(candle, since)
        self.assertEqual(candle.state()["sender"], "Stopped")
        self.assertNewJobRuns(candle)

    def test_with_the_error_message_open(self):
        candle = self.candle(job=self.job("G21 G90", "G0 X5", "G0 X6", "G5 X9"),
                             settings=self.end)
        candle.shop("start")
        candle.wait(candle.message_boxes, 30, "the error message")
        count = len(candle.received())
        candle.shop("stop")
        candle.wait(lambda: candle.state()["sender"] == "Stopped", what="the end of the job")
        candle.dismiss("Ignore")
        self.assertTrue(self.screen(candle, "Stopped")["homed"])
        self.assertNothingSentAfterStop(candle, count)
        self.assertEqual(candle.message_boxes(), [])    # no "Job done"
        self.assertMachineOff(candle)
        self.assertNewJobRuns(candle, also=("G0 Z7",))


class Offsets(ShopTest):
    def test_stop_keeps_the_coordinate_system(self):
        candle = self.candle(job="g55.nc", speed=SLOW)
        candle.shop("start")
        self.cutting(candle)
        since = len(self.marks(candle))
        candle.shop("stop")
        state = self.assertStoppedCleanly(candle, since, also=("G55",))
        self.assertEqual(state["coordinateSystem"], "G55")
        self.assertEqual(state["notice"], "")
        where = self.mpos(candle)
        self.assertPos(candle.sim({"get": "wco"})["wco"], G55)
        self.assertPos([state["work"][a] for a in "xyz"], [m - o for m, o in zip(where, G55)])
        self.assertEqual(candle.received().count("G55"), 1)
        self.assertIn(" G55 ", candle.tool("grbl_query", command="$G"))

    def test_stop_right_after_the_coordinate_system_was_selected(self):
        # sooner than Candle's own $G, sent once a second, can tell
        candle = self.candle(job=self.job("G21 G90 G57", "G1 X50 F300 (cut)"), speed=SLOW)
        candle.shop("start")
        candle.wait(lambda: candle.sim({"get": "state"})["state"] == "Run", what="the move")
        candle.shop("stop")
        self.assertEqual(self.screen(candle, "Stopped")["coordinateSystem"], "G57")
        candle.wait(lambda: candle.received().count("G57") == 1, what="G57")

    def test_stop_says_that_g92_was_lost(self):
        candle = self.candle(speed=SLOW)
        candle.tool("gcode_send", command="G92 X0 Y0", waitMs=500)
        self.assertEqual(candle.shop_state()["notice"], "")
        candle.tool("gcode_send", command="G1 X50 F300", waitMs=0)
        candle.wait(lambda: candle.sim({"get": "state"})["state"] == "Run", what="the move")
        candle.shop("stop")
        self.assertEqual(self.screen(candle, "Stopped")["notice"], G92_NOTICE)
        self.assertPos(candle.sim({"get": "wco"})["wco"], G54)
        self.assertFalse([l for l in candle.received() if "G92" in l and l != "G92 X0 Y0"])
        candle.load("small.nc")
        candle.shop("start")
        self.assertEqual(self.screen(candle, "Cutting")["notice"], "")


class Pause(ShopTest):
    def finish(self, candle, job):
        """Resume, and see the job through to its end."""
        candle.shop("resume")
        candle.sim({"speed": 10})
        candle.wait(candle.message_boxes, 30, "the job to finish")
        self.assertIn("Job done", candle.message_boxes()[0]["text"])
        self.assertEqual(candle.sim({"get": "state"})["state"], "Idle")
        self.assertEqual(candle.program_lines(), file_lines(job_path(job)))
        candle.dismiss()
        state = self.screen(candle, "Ready")
        self.assertTrue(state["homed"])
        self.assertNotIn(RESET, self.bytes(candle)[1:])     # only the one on connecting

    def paused(self, candle):
        candle.shop("pause")
        self.screen(candle, "Paused")
        where, count = self.mpos(candle), len(candle.received())
        time.sleep(1)
        self.assertEqual(candle.sim({"get": "state"})["state"], "Hold:0")
        self.assertPos(self.mpos(candle), where)
        self.assertEqual(len(candle.received()), count)     # sending stopped too
        return where

    def test_mid_cut(self):
        candle = self.candle(speed=SLOW)
        candle.shop("start")
        self.cutting(candle)
        sender = candle.state()["sender"]
        self.paused(candle)
        self.assertEqual(candle.state()["sender"], sender)
        self.assertGreater(candle.sim({"get": "spindle"})["spindle"], 0)
        self.finish(candle, "small.nc")
        self.assertPos(self.mpos(candle), (G54[0], G54[1], G54[2] + 5))

    def test_with_most_of_the_file_still_to_send(self):
        lines = ["G21 G90", "G0 Z5", "G0 X0 Y0", "M3 S1001 (on)", "G1 Z-1 F600"]
        lines += [f"G1 X{x} F900 (a comment to fill the buffer)" for x in range(1, 50)]
        job = self.job(*lines, "M5 (off)")
        candle = self.candle(job=job, speed=SLOW)
        candle.shop("start")
        for x in (3, 12):                                   # twice
            self.cutting(candle, x)
            self.paused(candle)
            self.assertLess(len(candle.program_lines()), len(lines))
            candle.shop("resume")
        self.cutting(candle, 20)
        self.paused(candle)
        self.finish(candle, job)
        self.assertPos(self.wpos(candle), (49, 0, -1))
        self.assertEqual(candle.sim({"get": "overflows"})["overflows"], 0)

    def last_move(self, *end):
        job = self.job("G21 G90", "G0 Z5", "G0 X0 Y0", "G1 Z-1 F600", "G1 X20 F400", *end)
        candle = self.candle(job=job, speed=SLOW)
        candle.shop("start")
        self.cutting(candle)
        candle.wait(lambda: len(candle.program_lines()) == 5 + len(end), what="every line")
        self.paused(candle)
        self.assertEqual(candle.message_boxes(), [])
        self.finish(candle, job)
        self.assertPos(self.wpos(candle), (20, 0, -1))

    def test_last_move(self):
        self.last_move()

    def test_last_move_before_m30(self):
        self.last_move("M30")

    def test_at_the_very_end_of_the_last_move(self):
        # a hold takes effect with nothing left to move, or just too late
        job = self.job("G21 G90", "G1 X10 F600")
        for left in (0.5, 0.1):
            candle = self.candle(job=job)
            candle.shop("start")
            candle.wait(lambda: self.wpos(candle)[0] > 10 - left, 30, "nearly the end")
            candle.shop("pause")
            time.sleep(0.7)
            if candle.shop_state()["screen"] == "Paused":
                self.finish(candle, job)
            else:
                candle.wait(candle.message_boxes, 5, "the job to finish")
            self.assertPos(self.wpos(candle)[:1], (10,))

    def test_nothing_is_sent_for_answers_still_on_their_way(self):
        lines = ["G21 G90", "G0 Z5", "G0 X0 Y0", "G1 Z-1 F600"]
        lines += [f"G1 X{x / 10} F900 (a comment to fill the buffer)" for x in range(1, 300)]
        job = self.job(*lines)
        candle = self.candle(job=job, speed=REAL)
        candle.sim({"lag": 0.4})
        candle.shop("start")
        self.cutting(candle, 1)
        since = len(self.marks(candle))
        candle.shop("pause")
        self.screen(candle, "Paused")
        time.sleep(0.5)
        (byte, count), = self.marks(candle)[since:]
        self.assertEqual(byte, HOLD)
        late = [line for line in candle.received()[count:] if line in lines]
        self.assertEqual(late, [])
        candle.sim({"lag": 0})
        self.finish(candle, job)

    def test_held_when_the_last_move_is_over_already(self):
        # Candle learns of the end only after it has sent the hold
        job = self.job("G21 G90", "G1 X10 F600")
        candle = self.candle(job=job, speed=REAL)
        candle.sim({"lag": 0.6})
        candle.shop("start")
        candle.wait(lambda: candle.sim({"get": "reported"})["reported"] == "Run", 30, "the move")
        candle.wait(lambda: candle.sim({"get": "reported"})["reported"] == "Idle", what="rest")
        candle.shop("pause")
        self.assertEqual(candle.shop_state()["screen"], "Pausing")
        self.screen(candle, "Paused")
        self.assertEqual(candle.message_boxes(), [])
        self.finish(candle, job)

    def test_a_job_without_moves_ends(self):
        candle = self.candle(job=self.job("G21 G90 (nothing else)"))
        candle.shop("start")
        candle.wait(candle.message_boxes, 5, "the job to finish")

    def test_a_short_job_is_not_done_before_the_machine_is(self):
        # every line is answered before Candle hears of the first move
        job = self.job("G21 G90", "G1 X30 F400")
        candle = self.candle(job=job, speed=SLOW)
        candle.shop("start")
        candle.wait(lambda: self.wpos(candle)[0] > 3, what="the move")
        self.assertEqual(candle.message_boxes(), [])
        self.paused(candle)
        self.finish(candle, job)
        self.assertPos(self.wpos(candle)[:1], (30,))

    def test_released_with_the_classic_hold_button(self):
        candle = self.candle(speed=SLOW)
        candle.shop("start")
        self.cutting(candle)
        self.paused(candle)
        candle.click("cmdHold")
        self.screen(candle, "Cutting")
        self.finish(candle, "small.nc")

    def test_leaving_the_shop_view_while_paused(self):
        candle = self.candle(speed=SLOW)
        candle.shop("start")
        self.cutting(candle)
        self.paused(candle)
        candle.shop("deactivate")
        candle.click("cmdHold")
        candle.sim({"speed": 10})
        candle.wait(candle.message_boxes, 30, "the job to finish")
        self.assertEqual(candle.program_lines(), file_lines(job_path("small.nc")))

    def test_nothing_to_pause_or_resume(self):
        candle = self.candle()
        before = self.bytes(candle)
        candle.shop("pause")
        candle.shop("resume")
        self.assertEqual(self.bytes(candle), before)
        self.assertEqual(candle.shop_state()["screen"], "Ready")


class Alarms(ShopTest):
    def alarmed(self, code=1, **options):
        candle = self.candle(speed=SLOW, **options)
        candle.shop("start")
        self.cutting(candle)
        candle.sim({"alarm": code})
        state = self.screen(candle, "Alarm")
        self.assertEqual(state["alarm"], code)
        self.assertFalse(state["homed"])
        self.assertEqual(candle.state()["sender"], "Stopped")
        return candle

    def test_a_limit_alarm_and_home(self):
        candle = self.alarmed()
        count = len(candle.received())
        time.sleep(2.5)                                     # silence changes nothing
        self.assertEqual(candle.shop_state()["screen"], "Alarm")
        self.assertFalse(set(candle.received()[count:]) - {"$G", "S1001"})
        since = len(self.marks(candle))
        candle.shop("home")
        state = self.screen(candle, "Ready", 20)
        self.assertTrue(state["homed"])
        self.assertEqual(state["alarm"], 0)
        (reset, before), = self.marks(candle)[since:]
        self.assertEqual(reset, RESET)
        self.assertNotIn("$H", candle.received()[count:before])
        self.assertIn("$H", candle.received()[before:])
        self.assertNewJobRuns(candle, also=("$H",))

    def test_a_limit_alarm_and_unlock(self):
        candle = self.alarmed()
        since = len(self.marks(candle))
        candle.shop("unlock")
        state = self.screen(candle, "Ready")
        self.assertFalse(state["homed"])
        self.assertTrue(state["unlocked"])
        (reset, before), = self.marks(candle)[since:]
        self.assertEqual(reset, RESET)
        self.assertIn("$X", candle.received()[before:])
        self.assertNewJobRuns(candle, also=("$X",))

    def test_an_alarm_while_paused(self):
        candle = self.candle(speed=SLOW)
        candle.shop("start")
        self.cutting(candle)
        candle.shop("pause")
        self.screen(candle, "Paused")
        candle.sim({"alarm": 1})
        self.screen(candle, "Alarm")
        candle.shop("home")
        self.screen(candle, "Ready", 20)
        self.assertNewJobRuns(candle, also=("$H",))

    def test_an_alarm_while_a_jog_button_is_held(self):
        candle = self.candle(settings=Stop.held)
        candle.press("cmdXPlus")
        candle.wait(lambda: candle.state()["device"] == "Jog", what="the jog")
        candle.sim({"alarm": 1})
        self.screen(candle, "Alarm")
        candle.release("cmdXPlus")
        candle.shop("home")
        self.screen(candle, "Ready", 20)
        where = self.mpos(candle)
        time.sleep(1)
        self.assertPos(self.mpos(candle), where)
        self.assertEqual(len([l for l in candle.received() if l.startswith("$J")]), 1)

    def test_an_alarm_that_restarts_the_controller(self):
        candle = self.alarmed(9)
        since = len(self.marks(candle))
        candle.shop("home")
        self.assertTrue(self.screen(candle, "Ready", 20)["homed"])
        self.assertEqual(self.marks(candle)[since:], [])    # no reset needed

    def test_a_real_limit(self):
        candle = self.candle(job="outside.nc")
        candle.shop("start")
        self.assertEqual(self.screen(candle, "Alarm", 60)["alarm"], 1)
        candle.shop("home")
        self.screen(candle, "Ready", 20)
        self.assertNewJobRuns(candle, also=("$H",))


class Homed(ShopTest):
    def homed(self, candle):
        return candle.shop_state()["homed"]

    def test_from_connecting_to_homed(self):
        candle = self.candle(prepare=False)
        state = self.screen(candle, "Locked")
        self.assertFalse(state["homed"] or state["unlocked"])
        candle.shop("start")                                # not from here
        candle.shop("home")
        self.screen(candle, "Homing")
        self.assertTrue(self.screen(candle, "Ready", 20)["homed"])
        self.assertEqual(candle.program_lines(also=("$H",)), [])

    def test_unlocked_is_not_homed(self):
        candle = self.candle(prepare=False)
        candle.shop("unlock")
        state = self.screen(candle, "Ready")
        self.assertTrue(state["unlocked"])
        self.assertFalse(state["homed"])

    def test_never_locked_without_homing_switches(self):
        candle = self.candle(prepare=False, sim_args=("--set", "22=0"))
        self.assertFalse(self.screen(candle, "Ready")["homed"])
        candle.shop("home")                                 # answered error:5
        candle.wait(lambda: "$H" in candle.received(), what="$H")
        self.assertFalse(self.screen(candle, "Ready")["homed"])

    def test_tracked_while_the_classic_view_is_in_use(self):
        with Candle() as candle:
            self.assertFalse(self.homed(candle))
            candle.home()
            self.assertTrue(self.homed(candle))
            candle.click("cmdReset")                        # at rest: nothing lost
            candle.wait(lambda: candle.received().count("$$") > 2, what="the reset")
            self.assertTrue(self.homed(candle))
            candle.tool("gcode_send", command="G1 X100 F600", waitMs=0)
            candle.wait(lambda: candle.state()["device"] == "Run", what="the move")
            candle.click("cmdReset")
            candle.wait(lambda: not self.homed(candle), what="homed to be cleared")

    def test_a_reset_just_after_a_spindle_speed(self):
        # which Candle sends by itself, with the machine at rest
        with Candle() as candle:
            candle.home()
            candle.wait(lambda: candle.received()[-1] != "$#", what="the timer")
            candle.sim({"mute": True})      # no status report in between
            count = len(candle.received())
            candle.tool("gcode_send", command="S500", waitMs=0)
            candle.wait(lambda: "S500" in candle.received()[count:], what="S500")
            candle.click("cmdReset")
            self.assertTrue(self.homed(candle))

    def test_an_alarm_clears_it(self):
        with Candle() as candle:
            candle.home()
            candle.sim({"alarm": 1})
            candle.wait(lambda: not self.homed(candle), what="homed to be cleared")

    def test_a_restart_nobody_asked_for_clears_it(self):
        candle = self.candle(speed=SLOW)
        candle.sim({"restart": True})
        state = self.screen(candle, "Locked")
        self.assertFalse(state["homed"])

        candle.shop("home")
        self.screen(candle, "Ready", 20)
        candle.load("small.nc")
        candle.shop("start")
        self.screen(candle, "Cutting")
        candle.sim({"restart": True})
        self.screen(candle, "Locked")
        self.assertEqual(candle.state()["sender"], "Stopped")


class Disconnects(ShopTest):
    def reconnected(self, candle):
        """The job is over and nothing of it is sent on the new connection."""
        self.screen(candle, "Disconnected")
        self.assertFalse(candle.shop_state()["homed"])
        self.assertEqual(candle.state()["sender"], "Stopped")
        count = len(candle.received())
        resets = self.bytes(candle).count(RESET)
        candle.wait(lambda: candle.state()["connected"], 15, "the connection")
        candle.wait(lambda: self.bytes(candle).count(RESET) > resets, 15, "the reset")
        candle.wait(lambda: candle.state()["device"] in ("Alarm", "Idle"), what="an answer")
        self.assertFalse(candle.shop_state()["homed"])
        self.assertNothingSentAfterStop(candle, count)
        self.assertEqual(candle.state()["sender"], "Stopped")
        self.assertIn(candle.shop_state()["screen"], ("Alarm", "Locked"))
        candle.shop("home")
        self.screen(candle, "Ready", 20)
        self.assertNewJobRuns(candle, also=("$H",))

    def start(self):
        candle = self.candle(job=self.job(
            "G21 G90", "G0 Z5", "G0 X0 Y0", "G0 X200 (far)", "G0 X0 (back)"), speed=REAL)
        candle.shop("start")
        candle.wait(lambda: self.wpos(candle)[0] > 60, 30, "the middle of the rapid")
        return candle

    def test_while_pausing(self):
        candle = self.start()
        candle.shop("pause")
        self.screen(candle, "Pausing")
        candle.sim({"disconnect": True})
        self.reconnected(candle)

    def test_while_stopping(self):
        candle = self.start()
        candle.shop("stop")
        self.screen(candle, "Stopping")
        candle.sim({"disconnect": True})
        self.reconnected(candle)

    def test_while_cutting(self):
        candle = self.start()
        candle.sim({"disconnect": True})
        self.reconnected(candle)


class Permission(unittest.TestCase):
    def test_actions_need_the_motion_permission(self):
        with Candle(allow_motion=False) as candle:
            marks = candle.sim({"get": "marks"})["marks"]
            for action in ("activate", "unlock", "home", "start", "stop"):
                with self.assertRaisesRegex(ToolError, "--mcp-allow-motion"):
                    candle.shop(action)
            self.assertFalse(candle.shop_state()["homed"])  # reading is allowed
            self.assertEqual(candle.sim({"get": "marks"})["marks"], marks)
            self.assertFalse({"$X", "$H"} & set(candle.received()))

    def test_nothing_happens_until_it_is_active(self):
        with Candle() as candle:
            marks = candle.sim({"get": "marks"})["marks"]
            for action in ("unlock", "home", "start", "pause", "resume", "stop"):
                with self.assertRaisesRegex(ToolError, "not active"):
                    candle.shop(action)
            with self.assertRaisesRegex(ToolError, "Unknown action"):
                candle.shop("dance")
            self.assertEqual(candle.sim({"get": "marks"})["marks"], marks)
            self.assertFalse({"$X", "$H"} & set(candle.received()))


if __name__ == "__main__":
    unittest.main()
