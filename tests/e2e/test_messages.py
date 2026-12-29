"""The shop view during a job: its layout, and what it says over the 3D view instead of
message boxes. None of that may keep Stop from working.

Run: python3 tests/e2e/run_parallel.py test_messages
"""

import re
import time
import unittest

from harness import G54, file_lines
from test_stop_pause import HOLD, REAL, RESET, RESUME, SLOW, job_path
from test_view import JOGS, MACHINE, SIZES, SPEEDS, STEPS, ZEROS, ViewTest

SETUP = [*JOGS, *ZEROS, "shopGoXY", *STEPS, *SPEEDS]
CUTTING = ["shopBigPercent", "shopTimeLeft", "shopLine"]
ALWAYS = [name for name in MACHINE if name not in SETUP]
REFUSED = "Fit not checked: a line was refused"
ASK = {"toolChangePause": True, "toolChangeUseCommands": True,
       "toolChangeUseCommandsConfirm": True, "toolChangeCommands": "G0 Z9"}


class MessageTest(ViewTest):
    def start(self, job, speed=10, **options):
        candle = self.view(job=job, **options)
        self.assertMain(candle, candle.text("shopMain"))
        candle.sim({"speed": speed})
        candle.click("shopMain")
        return candle

    def seen(self, candle):
        return {n["name"] for n in self.view_nodes(candle) if n.get("visible", True)}

    def held(self, candle):
        candle.wait(lambda: candle.sim({"get": "state"})["state"] == "Hold:0", what="the hold")

    def error(self, job="error.nc", **options):
        candle = self.start(job, **options)
        self.panel(candle, "Error")
        self.assertEqual(candle.message_boxes(), [])
        return candle

    def assertStopWorks(self, candle, name="shopStop", also=()):
        """By a real click. Returns how long the reset took."""
        x = self.xinput(candle)
        self.assertEnabled(candle, name, True)
        x.point(name)
        since = len(self.marks(candle))
        x.button(True)
        clicked = time.monotonic()
        x.button(False)
        self.assertStoppedCleanly(candle, since, also=also)
        self.assertEqual(candle.shop_state()["panel"], "")
        self.assertEqual(candle.message_boxes(), [])
        return candle.sim({"get": "times"})["times"][since:][1][1] - clicked

    def assertGoneBy(self, candle, sent, name=""):
        """The panel is gone, and since the bytes counted before nothing let the machine go."""
        self.panel(candle, name, 5)
        self.assertNotIn(RESUME, self.bytes(candle)[sent:])


class Cutting(MessageTest):
    def test_the_bar_on_the_screen(self):
        """Filled up to the percentage that is shown, without holes."""
        lines = [f"G1 X{i % 100} Y{i // 100} F1000" for i in range(10000)]
        lines[8500:8500] = ["M0"]
        candle = self.view(job=self.job("G21 G90", "G0 X0 Y0 Z5", "G1 Z-1 F500", *lines), speed=1000)
        x = self.xinput(candle)
        x.resize(1280, 800)
        time.sleep(1)
        candle.click("shopMain")
        candle.wait(lambda: candle.shop_state()["panel"] == "Waiting", 150, "the pause")
        left, y, width, height = {n["name"]: n["rect"] for n in self.view_nodes(candle)}["shopProgress"]
        done = candle.shop_state()["line"] / candle.shop_state()["lines"]
        row = lambda: "".join("#" if c == 0xf0b64a else "." for c in x.screen_row(left, y + height // 2, width))
        try:
            candle.wait(lambda: row().rstrip(".").count("#") == len(row().rstrip(".")) > 0, 5, "the bar")
        except AssertionError:
            self.fail(f"{done:.0%}: {row()}")
        self.assertAlmostEqual(row().count("#") / width, done, delta=0.02)

    def test_layout(self):
        candle = self.view(speed=SLOW)
        self.assertMain(candle, "Start")
        self.assertFalse(set(CUTTING) & self.seen(candle))
        rects = {n["name"]: n["rect"] for n in self.view_nodes(candle)}
        same = [f"shop{what}{axis}" for what in ("Axis", "Work") for axis in "XYZ"]
        for button in None, "shopMain":                 # cutting, and then paused
            candle.click("shopMain")
            self.cutting(candle) if button is None else self.screen(candle, "Paused")
            self.assertGone(candle, SETUP)
            self.assertLessEqual({*CUTTING, *same}, self.seen(candle))
            now = {n["name"]: n["rect"] for n in self.view_nodes(candle)}
            for name in same + ALWAYS:
                self.assertEqual(now[name], rects[name], name)
        lines = len(file_lines(job_path("small.nc")))
        self.assertRegex(candle.text("shopBigPercent"), r"^\d\d%$")
        self.assertEqual(candle.text("shopBigPercent"), candle.text("shopPercent"))
        self.assertRegex(candle.text("shopTimeLeft"), " left$")
        self.assertRegex(candle.text("shopLine"), rf"^Line [1-9]\d* of {lines}$")
        candle.click("shopStop")
        self.screen(candle, "Stopped")
        self.assertFalse(set(CUTTING) & self.seen(candle))
        self.assertLessEqual({*SETUP, "shopRaiseZ"}, self.seen(candle))
        self.assertEnabled(candle, ["shopRaiseZ", *JOGS, *ZEROS], True)

    def left(self, candle):
        h, m, s = candle.shop_state()["remaining"].split(":")
        return int(h) * 3600 + int(m) * 60 + int(s)

    def test_the_time_left(self):
        """It is that of the lines that are left: neither waiting nor a slow machine counts as done."""
        candle = self.view(job=self.job("G21 G90", "G0 X0 Y0 Z0", "G1 X100 F600", "M0", "G1 X0 F600", "G1 X100 F600"), speed=10)
        self.assertMain(candle, "Start")
        candle.wait(lambda: 30 <= self.left(candle) <= 36, what="the time for all")
        candle.click("shopMain")
        self.panel(candle, "Waiting")
        for _ in range(2):
            self.assertTrue(20 <= self.left(candle) <= 24, self.left(candle))
            time.sleep(4)
        # As fast as the feed is now
        candle.click("shopFeedMinus")
        candle.wait(lambda: 22 <= self.left(candle) <= 27, what="the time at 90 %")
        self.assertMain(candle, "Resume")
        candle.click("shopMain")
        self.finished(candle)

    def test_the_time_left_with_slow_axes(self):
        """10 steps of 10 mm, each speeding up and braking: 2 s along the slow axis, 0.6 s along another."""
        for slow, axis, seconds in ((120, "X", 20), (121, "Y", 20), (122, "Z", 20), (122, "X", 6)):
            with self.subTest(slow=slow, axis=axis):
                sets = [f"{n}={10 if n == slow else 100}" for n in (120, 121, 122)] + ["110=9000", "111=9000", "112=9000"]
                moves = [f"G1 {axis}{10 * (i % 2)} F9000" for i in range(1, 11)]
                candle = self.view(job=self.job("G21 G90", "G0 X0 Y0 Z0", *moves),
                                   sim_args=[a for s in sets for a in ("--set", s)])
                self.assertMain(candle, "Start")
                candle.wait(lambda: candle.shop_state()["remaining"], what="the time")
                time.sleep(1)
                self.assertAlmostEqual(self.left(candle), seconds, delta=2)
                candle.click("shopFeedMinus")       # the classic view reckons it anew then
                time.sleep(1.5)
                self.assertAlmostEqual(self.left(candle), seconds, delta=2)
            self.doCleanups()

    def test_an_alarm_shows_the_setup_layout(self):
        candle = self.start("small.nc", SLOW)
        self.cutting(candle)
        candle.sim({"alarm": 1})
        self.panel(candle, "Alarm")
        self.assertLessEqual({*SETUP, "shopPanelHome", "shopPanelUnlock"}, self.seen(candle))
        self.assertIn("limit switch", candle.text("shopPanelText"))
        candle.click("shopPanelUnlock")
        self.assertMain(candle, "Start", state="Ready")
        self.assertFalse(candle.visible("shopPanel"))

    def test_home_from_the_alarm_panel(self):
        candle = self.view()
        candle.sim({"alarm": 9})
        self.panel(candle, "Alarm")
        candle.click("shopPanelHome")
        self.assertTrue(self.screen(candle, "Ready", 30)["homed"])

    def test_a_move_that_is_no_job(self):
        candle = self.view(speed=SLOW)
        self.assertMain(candle, "Start")
        candle.tool("gcode_send", command="G53 G1 X200 F900", waitMs=0)
        self.screen(candle, "Cutting")
        self.assertFalse(set(CUTTING) & self.seen(candle))


class Errors(MessageTest):
    def test_skip_line_and_resume(self):
        candle = self.error(speed=0.5)      # or the last move is over before the hold comes
        self.held(candle)
        self.assertEqual(candle.text("shopState"), "Error")
        self.assertEqual(candle.text("shopPanelTitle"), "The controller rejected line 5.")
        self.assertIn("G5 X5 Y5\nerror:20, ", candle.text("shopPanelText"))
        self.assertEqual(candle.text("shopPanelSkip"), "Skip line and resume")
        self.assertMain(candle, "Resume", False)        # that is not what it does
        self.assertGone(candle, SETUP)
        time.sleep(1)
        self.assertNotIn(RESUME, self.bytes(candle))
        self.assertEqual(candle.sim({"get": "state"})["state"], "Hold:0")
        candle.sim({"speed": 0.1})
        self.assertEnabled(candle, "shopPanelSkip", True)
        candle.click("shopPanelSkip")
        self.assertMain(candle, "Pause", state="Cutting")
        self.assertFalse(candle.visible("shopPanel"))
        self.assertEqual(candle.text("shopFit"), REFUSED)
        candle.sim({"speed": 10})
        self.finished(candle)
        self.assertEqual(candle.program_lines(), file_lines(job_path("error.nc")))
        self.assertEqual(self.bytes(candle).count(RESUME), 1)
        self.assertPos(self.wpos(candle), (10, 0, 5))

    def test_the_door_is_open(self):
        """Grbl takes no release then, so there is nothing to skip with."""
        candle = self.error(speed=0.5)
        self.held(candle)
        candle.sim({"door": True})
        candle.wait(lambda: candle.text("shopState") == "Door open", what="the open door")
        time.sleep(2.5)         # after 2 s without a hold it may be skipped
        self.assertEnabled(candle, "shopPanelSkip", False)
        self.assertNotIn(RESUME, self.bytes(candle))
        self.assertEqual(candle.shop_state()["panel"], "Error")
        candle.sim({"door": False, "speed": 10})
        self.assertEnabled(candle, "shopPanelSkip", True, 1.5)
        candle.click("shopPanelSkip")
        self.finished(candle)
        self.assertEqual(self.bytes(candle).count(RESUME), 1)
        self.assertEqual(candle.program_lines(), file_lines(job_path("error.nc")))

    def test_no_fit_is_claimed_after_that(self):
        candle = self.view(speed=SLOW)
        self.assertMain(candle, "Start")
        candle.wait(lambda: candle.text("shopFit").startswith("Fits, "), what="the fit")
        candle.sim({"error_on": "G1 Y20"})
        candle.click("shopMain")
        self.panel(candle, "Error")
        self.assertEnabled(candle, "shopPanelSkip", True)
        candle.click("shopPanelSkip")
        candle.sim({"error_on": None})
        self.cutting(candle)
        self.assertEqual(candle.text("shopFit"), REFUSED)
        candle.sim({"speed": 20})
        self.finished(candle)
        # that was this job
        candle.wait(lambda: candle.text("shopFit").startswith("Fits, "), what="the fit")

    def test_stop(self):
        for name in "shopPanelStop", "shopStop":
            with self.subTest(name):
                candle = self.error()
                self.held(candle)
                self.assertLess(self.assertStopWorks(candle, name), 1)
                self.assertNewJobRuns(candle)

    def test_stop_while_it_brakes(self):
        job = self.job("G21 G90", "G0 X200", "G5 X9", "G1 X5 F500")
        candle = self.view(job=job, speed=REAL)
        self.assertMain(candle, "Start")
        candle.click("shopMain")
        self.panel(candle, "Error")
        self.assertLess(self.assertStopWorks(candle), 4)

    def test_skip_waits_for_the_hold(self):
        # Grbl takes no resume before that, and the job would hang. The refused line follows only
        # when the late answers make room for it: in the middle of a long move, and
        # 2 mm/s^2 brake for longer than it takes to stop the clock
        filler = "(" + "x" * 100 + ")"
        job = self.job("G21 G90", "G1 X200 F1000", filler, "G5 X9", "G1 X205")
        candle = self.view(job=job, speed=REAL, sim_args=("--set", "120=2"))
        self.assertMain(candle, "Start")
        candle.sim({"lag": 1})
        candle.click("shopMain")
        self.panel(candle, "Error")
        candle.wait(lambda: candle.sim({"get": "state"})["state"] == "Hold:1", what="the braking")
        candle.sim({"speed": 0.01})
        candle.sim({"lag": 0})
        candle.wait(lambda: candle.shop_state()["screen"] == "Pausing", what="a report of it")
        time.sleep(1.5)                                 # and many more of them
        self.assertEqual(candle.sim({"get": "state"})["state"], "Hold:1")
        self.assertEnabled(candle, "shopPanelSkip", False)
        candle.shop("skip")
        time.sleep(0.3)
        self.assertEqual(candle.shop_state()["panel"], "Error")
        self.assertNotIn(RESUME, self.bytes(candle))
        self.assertGreater(self.wpos(candle)[0], -15.5)
        self.assertLess(self.wpos(candle)[0], 190)
        candle.sim({"speed": 100})
        self.held(candle)
        self.assertEnabled(candle, "shopPanelSkip", True)
        candle.click("shopPanelSkip")
        self.finished(candle)
        self.assertPos(self.wpos(candle)[:1], (205,))

    def test_skip_waits_for_a_report_of_the_hold(self):
        """Those that were under way when the hold was sent say nothing about it."""
        job = self.job("G21 G90", *[f"G1 X{x} F600" for x in range(10, 200, 10)], "G5 X9", "G1 X205")
        candle = self.start(job, 5)
        self.screen(candle, "Cutting")
        candle.sim({"lag": 1})
        self.panel(candle, "Error", 60)
        until = time.monotonic() + 1.2      # after 2 s it may be skipped without a hold
        while time.monotonic() < until:
            state = candle.shop_state()
            if "skip" in state["may"]:
                self.assertEqual(state["screen"], "Paused")
        candle.sim({"lag": 0})
        self.held(candle)
        self.assertEnabled(candle, "shopPanelSkip", True)

    def test_one_after_the_other(self):
        lines = ["G21 G90 G17", "G5 X1", "G5 X2", "G5 X3", "G5 X4", "G1 X20 F600"]
        lines += [f"G4 P0.01 (a comment to fill the buffer {i})" for i in range(9)] + ["G5 X6", "G1 X10"]
        job = self.job(*lines)
        candle = self.error(job)
        candle.wait(lambda: candle.shop_state()["errors"].count("error") == 4, what="all four")
        self.assertEqual(candle.text("shopPanelTitle"), "The controller rejected 4 lines.")
        self.assertIn("Line 2: G5 X1\nerror:20", candle.text("shopPanelText"))
        self.assertIn("And 1 more", candle.text("shopPanelText"))
        self.assertEqual(candle.text("shopPanelSkip"), "Skip lines and resume")
        # the panel names three of them, the console all
        console = candle.tool("console_tail", lines=30)
        for number, line in enumerate(lines[1:5], 2):
            self.assertIn(f"{number}: {line} < error:20", console)
        self.assertEnabled(candle, "shopPanelSkip", True)
        candle.click("shopPanelSkip")
        candle.wait(lambda: "line 16" in candle.text("shopPanelTitle"), 30, "the second one")
        self.assertEnabled(candle, "shopPanelSkip", True)
        candle.click("shopPanelSkip")
        self.finished(candle)
        self.assertEqual(candle.program_lines(), lines)

    def test_stop_at_the_second_one(self):
        candle = self.error(self.job("G21 G90", "G5 X1", *[f"G1 X{x} F900" for x in range(1, 40)],
                                     "G5 X2", "G1 X5"), speed=20)
        self.assertEnabled(candle, "shopPanelSkip", True)
        candle.click("shopPanelSkip")
        candle.wait(lambda: "line 42" in candle.text("shopPanelTitle"), 30, "the second one")
        self.held(candle)
        self.assertLess(self.assertStopWorks(candle), 1)

    def test_the_classic_view_asks_instead(self):
        for button in "Ignore", "Abort":
            with self.subTest(button):
                candle = self.error()
                self.held(candle)
                candle.click("shopClassic")
                box, = candle.wait(candle.message_boxes, 5, "the box")
                self.assertIn("G5 X5 Y5 < error:20", box["text"])
                self.assertNotIn(RESUME, self.bytes(candle))
                resets = self.bytes(candle).count(RESET)
                candle.dismiss(button)
                if button == "Ignore":
                    candle.wait(candle.message_boxes, 30, "the job to finish")
                    self.assertIn("Job done", candle.message_boxes()[0]["text"])
                    self.assertEqual(candle.program_lines(), file_lines(job_path("error.nc")))
                else:
                    candle.wait(lambda: self.bytes(candle).count(RESET) > resets, what="the reset")
                    self.assertEqual(candle.state()["sender"], "Stopped")

    def test_ended_by_something_else(self):
        ends = {
            "disconnect": lambda c: c.sim({"disconnect": True}),
            "alarm": lambda c: c.sim({"alarm": 9}),
            "restart": lambda c: c.sim({"restart": True}),
            "reset": lambda c: c.click("cmdReset"),
        }
        for name, end in ends.items():
            with self.subTest(name):
                candle = self.error()
                self.held(candle)
                since, where = len(self.bytes(candle)), self.mpos(candle)
                asked = candle.received().count("$#")
                end(candle)
                self.assertGoneBy(candle, since, "Alarm" if name == "alarm" else "")
                candle.wait(lambda: candle.state()["connected"], 20, "the connection")
                if name == "disconnect":
                    # Candle resets a controller that was connected, which ends a Home before that
                    candle.wait(lambda: candle.received().count("$#") > asked, 20, "Candle to be ready again")
                candle.wait(lambda: "home" in candle.shop_state()["may"], 20, "Home")
                self.assertEqual(candle.state()["sender"], "Stopped")
                if name != "restart":           # that puts it at 0
                    self.assertPos(self.mpos(candle), where)
                candle.shop("home")
                self.assertTrue(self.screen(candle, "Ready", 30)["homed"])
                candle.wait(lambda: "start" in candle.shop_state()["may"], 20, "Start")
                self.assertNewJobRuns(candle)

    def test_no_key_answers_it(self):
        candle = self.error()
        self.held(candle)
        x = self.xinput(candle)
        since = len(self.bytes(candle))
        for name in "", "shopPanelSkip":
            if name:
                self.tab_to(candle, x, name)
            for key in "Return", "KP_Enter", "space", "Escape":
                x.key(key, True)
                x.key(key, False)
        time.sleep(0.5)
        self.assertEqual(self.bytes(candle)[since:], [])
        self.assertEqual(candle.shop_state()["panel"], "Error")

    def tab_to(self, candle, x, name):
        for _ in range(60):
            if candle._widget(name).get("focus"):
                return
            x.key("Tab", True)
            x.key("Tab", False)
            time.sleep(0.05)
        self.fail(f"Tab does not reach {name}")

    def test_not_for_a_line_that_is_not_the_jobs(self):
        candle = self.view()
        candle.tool("gcode_send", command="G5 X1", waitMs=300)
        self.assertEqual(candle.shop_state()["panel"], "")
        self.assertNotIn(HOLD, self.bytes(candle))
        candle.wait(lambda: candle.text("shopFit").startswith("Fits, "), what="the fit")

    def test_the_console_beside_it(self):
        candle = self.error()
        x = self.xinput(candle)
        for size in SIZES[:2]:
            x.resize(*size)
            self.assertEnabled(candle, "shopPanelConsole", True)
            x.click("shopPanelConsole")
            candle.wait(lambda: candle.visible("txtConsole"), what="the console")
            rects = self.assertLaidOut(candle, *size, [
                *ALWAYS, "shopPanelSkip", "shopPanelStop", "shopPanelConsole"])
            _, top, _, high = rects["shopPanelSkip"]
            console = {n["name"]: n["rect"] for n in self.view_nodes(candle)}["shopConsoleFrame"]
            self.assertGreaterEqual(console[1], top + high)
            self.assertGreater(console[3], 150)
            candle.click("shopConsole")


class ToolChange(MessageTest):
    ACCEPT = {"sim_args": ("--accept-m6",)}

    def test_the_prompt(self):
        candle = self.start("toolchange.nc", settings={"toolChangePause": True}, **self.ACCEPT)
        self.panel(candle, "ToolChange")
        self.assertMain(candle, "Resume", state="Changing tool")
        self.assertEnabled(candle, [*JOGS, *ZEROS], True)
        self.assertLessEqual({*SETUP}, self.seen(candle))
        self.assertLess(self.assertStopWorks(candle), 1)

    def door(self, candle, is_open):
        candle.sim({"door": is_open})
        state = "Door:1" if is_open else "Door:0"
        candle.wait(lambda: candle.sim({"get": "state"})["state"] == state, what=state)
        candle.wait(lambda: f"<{state}|" in candle.state()["statusLine"], what=f"a report of {state}")

    def double_click(self, candle):
        x = self.xinput(candle)
        x.point("shopMain")
        for down in True, False, True, False:
            x.button(down)
            time.sleep(0.05)

    def releases(self, candle, spindle=""):
        """A double click on Resume only lets the machine go. The job still waits."""
        text = candle.text("shopPanelText")
        self.assertNotIn("Jog and zero work", text)
        self.assertIn("Press Resume to release it", text)
        self.assertEqual(candle.text("shopPanelSpindle") if spindle else candle.visible("shopPanelSpindle"),
                         spindle or False)
        self.assertEnabled(candle, "shopMain", True)
        sent, lines = len(self.bytes(candle)), len(candle.program_lines())
        self.double_click(candle)
        candle.wait(lambda: candle.sim({"get": "state"})["state"] == "Idle", what="the release")
        self.assertEnabled(candle, [*JOGS, *ZEROS], True)
        time.sleep(0.5)
        self.assertEqual(self.bytes(candle)[sent:], [RESUME])
        self.assertEqual(candle.state()["sender"], "ChangingTool")
        self.assertEqual(candle.shop_state()["panel"], "ToolChange")
        self.assertIn("Jog and zero work meanwhile", candle.text("shopPanelText"))
        self.assertEqual(len(candle.program_lines()), lines)

    def test_the_door_during_it(self):
        """Resume lets the machine go first, and the new tool can still be zeroed."""
        candle = self.start("toolchange.nc", settings={"toolChangePause": True}, **self.ACCEPT)
        self.panel(candle, "ToolChange")
        self.assertEnabled(candle, ["shopMain", *JOGS], True)
        for _ in range(2):              # also opened again after the release
            self.door(candle, True)
            self.assertEqual(candle.text("shopState"), "Door open")
            self.assertNotIn("Jog and zero work", candle.text("shopPanelText"))
            self.assertIn("Close the door", candle.text("shopPanelText"))
            self.assertEnabled(candle, ["shopMain", *JOGS, *ZEROS], False)
            self.door(candle, False)
            self.releases(candle)
        self.assertEnabled(candle, "shopMain", True)
        sent = len(self.bytes(candle))
        candle.click("shopMain")
        self.finished(candle)
        self.assertNotIn(RESUME, self.bytes(candle)[sent:])
        self.assertEqual(candle.program_lines(), file_lines(job_path("toolchange.nc")))

    def test_the_door_with_the_spindle_on(self):
        """Grbl switches it on again when it is let go."""
        candle = self.start(self.job("G21 G90", "M3 S1001 (on)", "M6 T2", "G1 X5 F600"),
                            settings={"toolChangePause": True}, **self.ACCEPT)
        self.panel(candle, "ToolChange")
        candle.wait(lambda: candle.visible("shopPanelSpindle"), what="the line about the spindle")
        self.assertEqual(candle.text("shopPanelSpindle"), "The spindle is on.")
        self.door(candle, True)
        self.assertEqual(candle.sim({"get": "spindle"})["spindle"], 0)
        self.assertEqual(candle.text("shopPanelSpindle"), "The spindle starts again with Resume.")
        # All of it is in sight, in one line: it was cut off after "again"
        self.xinput(candle).resize(1024, 768)
        candle.wait(lambda: self.nodes(candle)["shopView"]["rect"][2] == 1024, what="the size")
        width = self.nodes(candle)["shopPanelSpindle"]["rect"][2]
        self.assertTrue(400 < width < 545, width)
        self.door(candle, False)
        self.releases(candle, "The spindle starts again with Resume.")
        self.assertGreater(candle.sim({"get": "spindle"})["spindle"], 0)
        candle.wait(lambda: candle.text("shopPanelSpindle") == "The spindle is on.", what="that it is on")

    def test_the_door_during_the_commands(self):
        """The commands of the settings are finished first. Then the job goes on, or waits."""
        for pause in False, True:
            with self.subTest(pause=pause):
                candle = self.start("toolchange.nc", speed=1, settings={
                    "toolChangePause": pause, "toolChangeUseCommands": True, "toolChangeUseCommandsConfirm": False,
                    "toolChangeCommands": "G4 P0.01\nG1 Z9 F100\nG1 Z8\nG4 P0.01"}, **self.ACCEPT)
                candle.wait(lambda: "G1 Z8" in candle.received(), 30, "the commands")
                self.door(candle, True)
                self.assertNotIn("resume", candle.shop_state()["may"])
                self.door(candle, False)
                self.assertEnabled(candle, "shopMain", True)
                lines, sent = len(candle.received()), len(self.bytes(candle))
                self.double_click(candle)
                candle.wait(lambda: candle.sim({"get": "state"})["state"] == "Run", what="the release")
                self.assertEqual(candle.state()["sender"], "ChangingTool")
                self.assertEqual(self.bytes(candle)[sent:], [RESUME])
                time.sleep(1.3)
                self.assertNotIn("resume", candle.shop_state()["may"])      # they are not over
                self.assertNotIn("M3 S1001 (spindle on)", candle.received()[lines:])
                candle.sim({"speed": 20})
                if pause:
                    self.panel(candle, "ToolChange")
                    self.assertEnabled(candle, "shopMain", True)
                    candle.click("shopMain")
                self.finished(candle)

    def test_the_prompt_stays_during_a_jog(self):
        candle = self.start("toolchange.nc", settings={"toolChangePause": True}, **self.ACCEPT)
        self.panel(candle, "ToolChange")
        self.free(candle)
        self.assertMain(candle, "Resume")
        candle.click("shopStep10")
        candle.sim({"speed": 0.05})
        candle.click("shopJogZPlus")
        candle.wait(lambda: candle.state()["device"] == "Jog", what="the jog")
        for _ in range(5):
            self.assertEqual(candle.shop_state()["panel"], "ToolChange")
            self.assertEqual((candle.text("shopMain"), candle.enabled("shopMain")), ("Resume", False))
            self.assertLessEqual({*SETUP}, self.seen(candle))
            time.sleep(0.1)
        candle.sim({"speed": 10})
        self.free(candle)
        self.assertMain(candle, "Resume")
        candle.click("shopMain")
        self.finished(candle)

    def test_a_message_does_not_cover_it(self):
        job = self.job("G21 G90", *[f"G1 X{x} F600" for x in range(1, 41)], "M6 T2", "G1 X5 F600")
        candle = self.start(job, SLOW, settings={"toolChangePause": True}, **self.ACCEPT)
        self.screen(candle, "Cutting")
        candle.trigger("actFileExit")
        self.panel(candle, "Message")
        candle.sim({"speed": 20})
        self.panel(candle, "ToolChange")

    def test_a_controller_that_refuses_it(self):
        candle = self.start("toolchange.nc", settings={"toolChangePause": True})
        self.panel(candle, "Error")
        self.assertEqual(candle.text("shopPanelTitle"), "The controller rejected line 7.")
        self.assertEnabled(candle, "shopPanelSkip", True)
        candle.click("shopPanelSkip")
        self.panel(candle, "ToolChange")
        self.assertEnabled(candle, ["shopMain", "shopZeroZ", *JOGS], True)
        z = self.at(candle, "Z")
        candle.click("shopStep10")
        candle.click("shopJogZPlus")
        candle.wait(lambda: abs(self.at(candle, "Z") - z - 10) < 1e-6, what="the step")
        self.free(candle)
        self.assertEnabled(candle, "shopMain", True)
        candle.click("shopMain")
        self.finished(candle)
        self.assertEqual(candle.program_lines(also=(re.compile(r"\$J=.*"),)),
                         file_lines(job_path("toolchange.nc")))

    def test_a_late_answer_does_not_hide_it(self):
        """Candle's own $G, answered while it asks about the refused M6."""
        for pause in True, False:
            with self.subTest(pause=pause):
                candle = self.view(job=self.job("G21 G90", "M6 T2", "G1 X5 F600"), settings={"toolChangePause": pause})
                self.assertMain(candle, "Start")
                # It is sent every second, and Grbl reads it only before the hold
                candle.sim({"lag": 1.5})
                candle.click("shopMain")
                self.panel(candle, "Error")
                self.assertEnabled(candle, "shopPanelSkip", True)
                time.sleep(2)
                lines = candle.received()               # with one sent after the M6
                self.assertIn("$G", lines[lines.index("M6 T2"):])
                self.assertEqual(candle.shop_state()["panel"], "Error")
                candle.sim({"lag": 0})
                candle.click("shopPanelSkip")
                if pause:
                    self.panel(candle, "ToolChange")
                    self.assertEnabled(candle, "shopMain", True)
                    candle.click("shopMain")
                self.finished(candle)
                self.assertPos(self.wpos(candle)[:1], (5,))

    def test_without_a_pause(self):
        for options in {}, self.ACCEPT:
            with self.subTest(options):
                candle = self.start("toolchange.nc", settings={"toolChangePause": False}, **options)
                if not options:
                    self.panel(candle, "Error")
                    self.assertEnabled(candle, "shopPanelSkip", True)
                    candle.click("shopPanelSkip")
                self.finished(candle)
                self.assertEqual(candle.program_lines(), file_lines(job_path("toolchange.nc")))

    def test_the_commands_are_asked_for(self):
        for button, sent in ("shopPanelSend", True), ("shopPanelDontSend", False):
            with self.subTest(button):
                candle = self.start("toolchange.nc", settings=ASK, **self.ACCEPT)
                self.panel(candle, "ToolCommands")
                self.assertEqual(candle.message_boxes(), [])
                self.assertEnabled(candle, ["shopMain", *JOGS, *ZEROS], False)
                self.assertNotIn("G0 Z9", candle.received())
                candle.click(button)
                self.panel(candle, "ToolChange")
                self.assertEnabled(candle, "shopMain", True)
                self.assertEqual("G0 Z9" in candle.received(), sent)
                candle.click("shopMain")
                self.finished(candle)

    def test_the_classic_view_asks_for_the_commands_instead(self):
        candle = self.start("toolchange.nc", settings=ASK, **self.ACCEPT)
        self.panel(candle, "ToolCommands")
        candle.click("shopClassic")
        # both that the classic view shows at an M6
        box, = candle.wait(candle.message_boxes, 5, "the box")
        self.assertIn("Change tool and press 'Pause'", box["text"])
        self.assertNotIn("G0 Z9", candle.received())
        candle.dismiss()
        candle.wait(lambda: "M6 command" in "".join(b["text"] for b in candle.message_boxes()), 5, "the question")
        candle.dismiss("Yes")
        candle.wait(lambda: "G0 Z9" in candle.received(), what="the commands")
        self.assertEqual(candle.state()["sender"], "ChangingTool")
        candle.trigger("actViewShop")
        self.panel(candle, "ToolChange")

    def test_an_m0_in_the_commands(self):
        """It waits like one of the program, and the tool change goes on after it."""
        for pause in True, False:
            with self.subTest(pause=pause):
                candle = self.start(self.job("G21 G90", "M3 S1001 (on)", "M6 T2", "G1 X5 F500"), settings={
                    "toolChangePause": pause, "toolChangeUseCommands": True, "toolChangeUseCommandsConfirm": False,
                    "toolChangeCommands": "M0 (take the bit out)\nG0 Z9\nM0 (put the new one in)\nG0 Z10"}, **self.ACCEPT)
                for number, (comment, z) in enumerate((("take the bit out", 9), ("put the new one in", 10))):
                    candle.wait(lambda: comment in candle.text("shopPanelText"), what=comment)
                    self.assertEqual(candle.shop_state()["panel"], "Waiting")
                    self.assertEqual(candle.text("shopPanelTitle"), "The tool change commands wait for you.")
                    self.assertEqual(candle.text("shopPanelSpindle"), "The spindle is on.")
                    self.assertMain(candle, "Resume", state="Waiting")
                    self.assertEqual(self.bytes(candle).count(RESUME), number)
                    self.assertNotIn("G1 X5 F500", candle.received())
                    candle.click("shopMain")
                    candle.wait(lambda: abs(self.wpos(candle)[2] - z) < 0.001, what="the move after it")
                if pause:
                    self.panel(candle, "ToolChange")
                    self.assertNotIn("G1 X5 F500", candle.received())
                    self.assertMain(candle, "Resume", state="Changing tool")
                    candle.click("shopMain")
                self.finished(candle)
                self.assertPos(self.wpos(candle)[:1], (5,))
            self.doCleanups()       # one Candle at a time

    def test_ended_while_it_asks(self):
        for end in {"disconnect": True}, {"alarm": 9}:
            with self.subTest(end):
                candle = self.start("toolchange.nc", settings=ASK, **self.ACCEPT)
                self.panel(candle, "ToolCommands")
                candle.sim(end)
                candle.wait(lambda: candle.shop_state()["panel"] != "ToolCommands", what="its end")
                time.sleep(1)
                self.assertEqual(candle.state()["sender"], "Stopped")
                self.assertNotIn("G0 Z9", candle.received())

    def test_both_questions_at_once(self):
        # the M6 was sent before the error came
        job = self.job("G21 G90", "G5 X1", "M6 T2", "G1 X5 F500")
        for stop in False, True:
            with self.subTest(stop=stop):
                candle = self.start(job, settings=ASK, **self.ACCEPT)
                self.panel(candle, "Error")
                candle.wait(lambda: "M6 T2" in candle.received(), what="M6")
                time.sleep(0.5)
                if stop:
                    self.assertLess(self.assertStopWorks(candle), 1)
                    self.assertNotIn("G0 Z9", candle.received())
                    continue
                self.assertEnabled(candle, "shopPanelSkip", True)
                candle.click("shopPanelSkip")
                self.panel(candle, "ToolCommands")
                candle.click("shopPanelDontSend")
                self.panel(candle, "ToolChange")
                self.assertEnabled(candle, "shopMain", True)
                candle.click("shopMain")
                self.finished(candle)
                self.assertPos(self.wpos(candle)[:1], (5,))


class Waiting(MessageTest):
    """M0 in the program, as in the owner's file: M5 before it and M3 after it."""

    LINES = ["G21 G90 G17 G94", "G0 Z5", "G0 X0 Y0", "M3 S1001 (on)", "G1 Z-1 F600", "G1 X30 F400",
             "G0 Z3", "M5 (off)", "G0 X0", "(pull the fan off)", "M0", "M3 S1002 (on)", "G1 X20 F400", "M30"]

    def waiting(self, speed=20):
        candle = self.start(self.job(*self.LINES), speed)
        state = self.panel(candle, "Waiting")
        self.assertEqual(state["screen"], "Paused")
        return candle

    def test_it_says_so_and_resume_goes_on(self):
        candle = self.waiting()
        self.assertEqual(candle.text("shopState"), "Waiting")
        self.assertIn("line 11", candle.text("shopPanelTitle"))
        self.assertEqual(candle.sim({"get": "spindle"})["spindle"], 0)
        self.assertGone(candle, SETUP)                  # Grbl would take none of it
        time.sleep(1)
        self.assertEqual(candle.sim({"get": "state"})["state"], "Hold:0")
        self.assertMain(candle, "Resume")
        candle.click("shopMain")
        self.finished(candle)
        self.assertEqual(self.bytes(candle).count(RESUME), 1)
        self.assertNotIn(HOLD, self.bytes(candle))
        self.assertEqual(candle.program_lines(), self.LINES)

    def test_the_door_at_it(self):
        """The release passes the M0, too: it says so, and what the spindle does then."""
        lines = ["G21 G90", "M3 S1001 (on)", "M0", "G1 X9 F600"]
        candle = self.start(self.job(*lines), 20)
        self.panel(candle, "Waiting")
        candle.sim({"door": True})
        candle.wait(lambda: candle.text("shopState") == "Door open", what="the open door")
        self.assertNotIn("resume", candle.shop_state()["may"])
        candle.sim({"door": False})
        self.panel(candle, "Waiting")
        self.assertEqual(candle.text("shopPanelSpindle"), "The spindle starts again with Resume.")
        self.assertMain(candle, "Resume")
        candle.click("shopMain")
        self.finished(candle)
        self.assertEqual(self.bytes(candle).count(RESUME), 1)

    def test_a_pause_is_not_that(self):
        candle = self.start(self.job(*self.LINES), SLOW)
        self.cutting(candle)
        candle.click("shopMain")
        self.screen(candle, "Paused")
        self.assertEqual(candle.text("shopState"), "Paused")
        self.assertEqual(candle.shop_state()["panel"], "")
        candle.sim({"speed": 20})
        candle.click("shopMain")
        self.panel(candle, "Waiting")
        self.assertMain(candle, "Resume")
        candle.click("shopMain")
        self.finished(candle)

    def test_a_message_does_not_cover_it(self):
        candle = self.start(self.job(*self.LINES), SLOW)
        self.screen(candle, "Cutting")
        candle.trigger("actFileExit")
        self.panel(candle, "Message")
        candle.sim({"speed": 20})
        self.panel(candle, "Waiting")

    def test_a_pause_pressed_when_it_was_reached(self):
        """The report of the M0 was under way: Resume must not pass it unseen."""
        candle = self.view(job=self.job("G21 G90", "G1 X20 F600", "M5 (off)", "M0", "M3 S1002 (on)", "G1 X30 F600"))
        self.assertMain(candle, "Start")
        candle.sim({"speed": 5})
        candle.click("shopMain")
        self.screen(candle, "Cutting")
        candle.sim({"lag": 1})
        self.held(candle)
        self.assertIn("pause", candle.shop_state()["may"])
        candle.shop("pause")
        candle.wait(lambda: HOLD in self.bytes(candle), what="the pause")
        candle.sim({"lag": 0})
        candle.wait(lambda: "resume" in candle.shop_state()["may"], what="Resume")
        self.assertEqual(candle.shop_state()["panel"], "Waiting")
        self.assertEqual(candle.text("shopState"), "Waiting")
        self.assertIn("line 4", candle.text("shopPanelTitle"))
        self.assertMain(candle, "Resume")
        candle.click("shopMain")
        self.finished(candle)
        self.assertPos(self.wpos(candle)[:1], (30,))

    def test_a_second_resume_does_not_pass_it(self):
        """After a pause: reports from before the release still say "Hold" for a while."""
        # G4 is answered only after the move, so the pause is not at the M0 yet
        candle = self.start(self.job("G21 G90", "G1 X100 F600", "G4 P0.1", "M0", "M3 S1002 (on)", "G1 X30 F600"), SLOW)
        candle.wait(lambda: candle.state()["device"] == "Run", what="the move")
        candle.shop("pause")
        self.screen(candle, "Paused")
        self.assertEqual(candle.shop_state()["panel"], "")
        candle.sim({"lag": 0.6})
        time.sleep(1)
        candle.sim({"speed": 100})
        candle.shop("resume")
        until = time.monotonic() + 1.5
        while time.monotonic() < until:
            state = candle.shop_state()
            if "resume" in state["may"] and state["panel"] != "Waiting":
                candle.shop("resume")
        candle.sim({"lag": 0})
        self.assertWaits(candle, 4)
        self.assertEqual(self.bytes(candle).count(RESUME), 1)

    def clicks(self, candle, lag, *gaps):
        """Real clicks on the main button, with every answer late."""
        x = self.xinput(candle)
        x.point("shopMain")
        candle.sim({"lag": lag})
        time.sleep(max(0.3, 2 * lag))           # until all that comes is late
        self.assertEnabled(candle, "shopMain", True)
        for gap in (0, *gaps):
            time.sleep(gap)
            x.button(True)
            x.button(False)
        time.sleep(0.5)
        candle.sim({"lag": 0})

    # the delay of the answers, and the time between the clicks
    DOUBLE = (0, 0.15), (0.05, 0.15), (0.05, 0.3), (0.1, 0.2), (0.1, 0.3), (0.2, 0.25), (0.3, 0.2), (0.3, 0.3)

    def held_before_it(self):
        """The first Resume finishes a move of a few ms, and the M0 holds again."""
        candle = self.skipped("G1 X-14 F600", "G5 X1", "M0", "M3 S1002 (on)", "G1 X30 F300", speed=0.1)
        self.assertWaits(candle, 4)
        self.assertLess(self.wpos(candle)[0], -14.1)
        candle.sim({"speed": 10})
        return candle

    def test_a_double_click_with_a_move_before_it(self):
        """The first click releases that move. Reports still say that the M0 waits."""
        for lag, gap in self.DOUBLE:
            with self.subTest(lag=lag, gap=gap):
                candle = self.held_before_it()
                self.clicks(candle, lag, gap)
                self.assertWaits(candle, 4)
                self.assertEqual(self.bytes(candle).count(RESUME), 1)
                self.assertLess(self.wpos(candle)[0], -13.99)
            self.doCleanups()       # one Candle at a time

    def test_a_double_click_with_another_one_after_it(self):
        for lag, gap in self.DOUBLE:
            with self.subTest(lag=lag, gap=gap):
                candle = self.skipped("G5 X1", "M0 (a)", "M0 (b)", "M3 S1002 (on)", "G1 X30 F300")
                self.assertWaits(candle, 3)
                self.clicks(candle, lag, gap)
                self.assertWaits(candle, 4)
                self.assertEqual(self.bytes(candle).count(RESUME), 1)
                candle.sim({"speed": 10})
                candle.click("shopMain")
                self.finished(candle)
            self.doCleanups()       # one Candle at a time

    def test_clicks_while_the_answers_take_long(self):
        for start in (self.held_before_it,
                      lambda: self.skipped("G5 X1", "M0", "M0", "M3 S1002 (on)", "G1 X30 F300")):
            with self.subTest(start):
                candle = start()
                self.panel(candle, "Waiting")
                self.clicks(candle, 1.5, *[0.3] * 7)
                self.assertWaits(candle, 4)
                self.assertEqual(self.bytes(candle).count(RESUME), 1)
                self.assertLess(self.assertStopWorks(candle), 1)
            self.doCleanups()       # one Candle at a time

    def test_resume_comes_back_after_lost_reports(self):
        candle = self.start(self.job("G21 G90", "M0", "M0", "M0", "G1 X5 F600"))
        self.panel(candle, "Waiting")
        for line in 2, 3, 4:
            self.assertMain(candle, "Resume", state="Waiting")
            self.assertIn(f"line {line}", candle.text("shopPanelTitle"))
            candle.sim({"mute": True})
            candle.wait(lambda: "resume" not in candle.shop_state()["may"],
                        what="it to notice")
            time.sleep(1.5)
            candle.sim({"mute": False})
            candle.wait(lambda: "resume" in candle.shop_state()["may"], 5, "Resume")
            candle.click("shopMain")
        self.finished(candle)

    def test_it_does_not_say_so_after_the_release(self):
        candle = self.waiting()
        self.assertMain(candle, "Resume", state="Waiting")
        candle.sim({"speed": 1})
        candle.sim({"lag": 1.2})
        time.sleep(2.5)
        candle.click("shopMain")
        until = time.monotonic() + 3
        while time.monotonic() < until:
            state = candle.shop_state()
            self.assertEqual(state["panel"], "")
            self.assertNotIn("resume", state["may"])
            self.assertIn("stop", state["may"])
        candle.sim({"lag": 0})
        candle.sim({"speed": 20})
        self.finished(candle)

    def test_stop_right_after_the_release(self):
        candle = self.waiting()
        self.assertMain(candle, "Resume", state="Waiting")
        candle.sim({"speed": 1})
        candle.sim({"lag": 0.3})
        time.sleep(0.7)
        candle.click("shopMain")
        self.assertStopWorks(candle)
        candle.sim({"lag": 0})
        self.assertNewJobRuns(candle)

    def test_a_click_just_as_it_appears(self):
        """That was meant for Pause, which is at the same place."""
        candle = self.view(job=self.job(*self.LINES))
        self.assertMain(candle, "Start")
        x = self.xinput(candle)
        x.point("shopMain")
        candle.sim({"speed": 20})
        candle.click("shopMain")
        self.panel(candle, "Waiting")
        for _ in range(2):
            x.button(True)
            x.button(False)
            time.sleep(0.2)
        self.assertNotIn(RESUME, self.bytes(candle))
        self.assertMain(candle, "Resume", state="Waiting")
        x.button(True)
        x.button(False)
        self.finished(candle)

    def test_it_says_that_the_spindle_is_on(self):
        for lines, there in ((["M3 S1001 (on)", "(look at it)", "M0"], True), (["M3 S1001 (on)", "M5 (off)", "M0"], False),
                             (["M0"], False)):
            with self.subTest(lines):
                candle = self.start(self.job("G21 G90", *lines, "M3 S1002 (on)", "G1 X5 F600"))
                self.panel(candle, "Waiting")
                self.assertMain(candle, "Resume", state="Waiting")
                self.assertEqual(candle.sim({"get": "spindle"})["spindle"] > 0, there)
                self.assertEqual("shopPanelSpindle" in self.seen(candle), there)
                self.assertNotIn("spindle", candle.text("shopPanelText"))
                if there:
                    self.assertEqual(candle.text("shopPanelSpindle"), "The spindle is on.")
                    # Above what the program says, which may be wrong about it
                    rects = {n["name"]: n["rect"] for n in self.view_nodes(candle)}
                    title, spindle, text = (rects[f"shopPanel{n}"] for n in ("Title", "Spindle", "Text"))
                    self.assertLessEqual(title[1] + title[3], spindle[1])
                    self.assertLessEqual(spindle[1] + spindle[3], text[1])
                    self.assertIn("look at it", candle.text("shopPanelText"))
                candle.click("shopMain")
                self.finished(candle)
            self.doCleanups()       # one Candle at a time

    # --- a line refused before it

    def skipped(self, *lines, speed=1):
        """The refused line in front of the M0 has been skipped."""
        candle = self.start(self.job("G21 G90", *lines), speed)
        self.panel(candle, "Error")
        self.held(candle)
        self.assertEnabled(candle, "shopPanelSkip", True)
        candle.click("shopPanelSkip")
        return candle

    def assertWaits(self, candle, line):
        self.panel(candle, "Waiting", 5)
        # what is seen follows within 0.1 s
        candle.wait(lambda: f"line {line}" in candle.text("shopPanelTitle"), 2, f"line {line} in the title")
        self.assertMain(candle, "Resume", state="Waiting")
        time.sleep(0.5)
        self.assertEqual(candle.shop_state()["panel"], "Waiting")
        self.assertEqual(candle.sim({"get": "state"})["state"], "Hold:0")
        self.assertEqual(candle.sim({"get": "spindle"})["spindle"], 0)

    def test_skip_does_not_pass_it(self):
        # nothing moves, so the machine is at the M0 already
        candle = self.skipped("G5 X1", "M0", "M3 S1002 (on)", "G1 X30 F600")
        self.assertWaits(candle, 3)
        self.assertNotIn(RESUME, self.bytes(candle))
        candle.sim({"speed": 10})
        candle.click("shopMain")
        self.finished(candle)
        self.assertEqual(self.bytes(candle).count(RESUME), 1)
        self.assertPos(self.wpos(candle)[:1], (30,))

    def test_skip_with_a_move_before_it(self):
        # held on the way to it: that is finished by the first Resume, and then it is reached
        candle = self.skipped("G1 X10 F600", "G5 X1", "M0", "M3 S1002 (on)", "G1 X30 F600")
        self.assertWaits(candle, 4)
        self.assertLess(self.wpos(candle)[0], 10)
        self.assertIn("waits here again", candle.text("shopPanelText"))
        candle.sim({"speed": 10})
        candle.click("shopMain")
        candle.wait(lambda: abs(self.wpos(candle)[0] - 10) < 1e-6, what="the move")
        candle.wait(lambda: "again" not in candle.text("shopPanelText"), what="the text")
        self.assertWaits(candle, 4)
        candle.click("shopMain")
        self.finished(candle)
        self.assertPos(self.wpos(candle)[:1], (30,))

    def test_refused_lines_before_and_after_it(self):
        candle = self.skipped("G5 X1", "M0", "G5 X2", "M0", "M3 S1002 (on)", "G1 X30 F600")
        self.assertWaits(candle, 3)
        candle.click("shopMain")
        self.panel(candle, "Error", 5)
        self.assertIn("line 4", candle.text("shopPanelTitle"))
        self.assertEqual(candle.sim({"get": "spindle"})["spindle"], 0)
        self.assertEnabled(candle, "shopPanelSkip", True)
        candle.click("shopPanelSkip")
        self.assertWaits(candle, 5)
        candle.sim({"speed": 10})
        candle.click("shopMain")
        self.finished(candle)

    def test_stop_after_a_skip(self):
        candle = self.skipped("G5 X1", "M0", "M3 S1002 (on)", "G1 X30 F600")
        self.assertWaits(candle, 3)
        self.assertLess(self.assertStopWorks(candle), 1)
        self.assertNewJobRuns(candle)

    def test_the_classic_view_releases_it_as_ever(self):
        candle = self.start(self.job("G21 G90", "G5 X1", "M0", "G1 X30 F600"))
        self.panel(candle, "Error")
        self.held(candle)
        candle.click("shopClassic")
        candle.wait(candle.message_boxes, 5, "the box")
        self.assertNotIn(RESUME, self.bytes(candle))
        candle.dismiss("Ignore")
        candle.wait(candle.message_boxes, 30, "the job to finish")
        self.assertEqual(self.bytes(candle).count(RESUME), 1)

    # --- what it is for

    def test_its_comment(self):
        long = "pull the fan off the collet nut and do not move the machine " * 8
        cases = {
            "on its line": (["(not this)", "M0 (put the clamp on)"], ["put the clamp on"], ["not this"]),
            "after a semicolon": (["M0 ; turn it over"], ["turn it over"], []),
            "before it": (["(far)", "G4 P0.01", "(PAUSE: the fan)", "(then resume)", "M0"],
                          ["PAUSE: the fan", "then resume"], ["far"]),
            "of another line": (["G4 P0.01 (a dwell)", "M0"], [], ["a dwell"]),
            "no rich text": (["(<b>now</b> &amp; here)", "M0"], ["<b>now</b> &amp; here"], []),
            "many lines": ([f"(line {i})" for i in range(9)] + ["M0"], ["\u2026 line 6\nline 7\nline 8"], ["line 5"]),
            "long": ([f"({long[i:i + 100]})" for i in range(0, 300, 100)] + ["M0"], ["\u2026"], []),
            "one long word": (["(" + "W" * 110 + ")", "M0"], ["W" * 30], []),
            "none": (["M0"], [], []),
        }
        for name, (lines, there, gone) in cases.items():
            with self.subTest(name):
                candle = self.start(self.job("G21 G90 G17", *lines, "G4 P0.02"))
                self.panel(candle, "Waiting")
                text = candle.text("shopPanelText")
                for words in there:
                    self.assertIn(words, text)
                for words in gone:
                    self.assertNotIn(words, text)
                self.assertIn("Press Resume to go on.", text)
                self.assertLess(len(text), 400)
                x = self.xinput(candle)
                x.resize(1024, 768)
                candle.wait(lambda: self.view_nodes(candle)[0]["rect"][2:] == [1024, 768], what="the size")
                rects = self.assertLaidOut(candle, 1024, 768, ALWAYS)
                panel = {n["name"]: n["rect"] for n in self.view_nodes(candle)}["shopPanel"]
                self.assertLessEqual(panel[0] + panel[2], 1024 - 20)
                self.assertLess(panel[3], 230)
                self.assertMain(candle, "Resume")
                candle.click("shopMain")
                self.finished(candle)
                self.assertEqual(candle.program_lines()[1:-1], lines)
            self.doCleanups()       # one Candle at a time

    def test_stop(self):
        candle = self.waiting()
        self.assertLess(self.assertStopWorks(candle), 1)
        self.assertNewJobRuns(candle)


class SameLines(MessageTest):
    """Both views send the same lines of a program, whatever happens on the way."""

    CASES = {
        "small.nc": {}, "g55.nc": {}, "outside.nc": {}, "error.nc": {}, "toolchange.nc": {},
        "M6 accepted, with a pause": {"job": "toolchange.nc", "settings": {"toolChangePause": True},
                                      "sim_args": ("--accept-m6",)},
        "M6 accepted, with commands": {"job": "toolchange.nc", "sim_args": ("--accept-m6",), "settings": {
            "toolChangePause": False, "toolChangeUseCommands": True, "toolChangeUseCommandsConfirm": False,
            "toolChangeCommands": "G0 Z9"}},
    }

    def lines(self, shop, name, job=None, **options):
        candle = self.candle(shop=shop, active=False, job=job or name, speed=20, **options)
        candle.wait(lambda: candle.enabled("shopMain" if shop else "cmdFileSend"), what="the button")
        candle.click("shopMain" if shop else "cmdFileSend")
        candle.wait(lambda: candle.state()["sender"] != "Stopped", what="the job")
        deadline = time.monotonic() + 60
        # After an alarm the classic view goes on waiting for answers
        while not {candle.state()["sender"], candle.sim({"get": "state"})["state"]} & {"Stopped", "Alarm"} \
                and time.monotonic() < deadline:
            if shop:
                if candle.visible("shopPanelSkip") and candle.enabled("shopPanelSkip"):
                    candle.click("shopPanelSkip")
                elif candle.shop_state()["panel"] == "ToolChange" and candle.enabled("shopMain"):
                    candle.click("shopMain")
            elif candle.message_boxes():
                box = candle.message_boxes()[0]
                candle.dismiss("Ignore" if "Error" in box["text"] else None)
            elif candle.state()["sender"] == "ChangingTool" and options.get("settings", {}).get("toolChangePause") \
                    and candle.enabled("cmdFilePause"):
                candle.click("cmdFilePause")
            time.sleep(0.1)
        self.assertLess(time.monotonic(), deadline)
        return candle.program_lines(also=("G0 Z9",))

    def test_each_job(self):
        for name, options in self.CASES.items():
            with self.subTest(name):
                classic, shop = (self.lines(view, name, **options) for view in (False, True))
                whole = file_lines(job_path(options.get("job", name)))
                self.assertEqual(shop, classic)
                self.assertEqual(shop, whole)
            self.doCleanups()       # one Candle at a time


class JobDone(MessageTest):
    def done(self, candle):
        candle.click("shopMain")
        self.finished(candle)

    def test_it_blocks_nothing(self):
        candle = self.view()
        self.assertMain(candle, "Start")
        self.done(candle)
        self.assertEqual(candle.text("shopPanelTitle"), "Job done.")
        self.assertRegex(candle.text("shopPanelText"), r"^Time elapsed: 00:0\d:\d\d$")
        self.assertMain(candle, "Start", state="Ready")
        # reports still come
        candle.tool("gcode_send", command="G0 X7", waitMs=0)
        candle.wait(lambda: candle.text("shopWorkX") == "7.000", what="the position")
        self.assertTrue(candle.visible("shopPanel"))
        self.xinput(candle).click("shopStop")
        self.screen(candle, "Stopped")
        self.assertFalse(candle.visible("shopPanel"))

    def test_it_goes_away(self):
        candle = self.view(speed=20)
        self.assertMain(candle, "Start")
        nexts = {
            "OK": lambda: candle.click("shopPanelClose"),
            "zero": lambda: candle.click("shopZeroZ"),
            "jog": lambda: candle.click("shopJogZPlus"),
            "go to": lambda: candle.click("shopGoXY"),
            "home": lambda: candle.shop("home"),
            "open": lambda: candle.load("small.nc"),
            "start": lambda: candle.shop("start"),
            "other view": lambda: candle.click("shopClassic"),
        }
        for name, action in nexts.items():
            with self.subTest(name):
                self.done(candle)
                candle.wait(lambda: {"start", "zero", "goToXY0"} <= set(candle.shop_state()["may"]),
                            what="rest")
                action()
                candle.wait(lambda: not candle.shop_state()["message"], 3, "it to go")
                if name == "start":
                    self.finished(candle)
                    candle.click("shopPanelClose")
                if name != "other view":
                    self.screen(candle, "Ready", 30)
                    self.assertMain(candle, candle.text("shopMain"))
                    self.free(candle)


class ViewButtons(MessageTest):
    NAMES = "cmdTop", "cmdIsometric", "cmdFront", "cmdLeft", "cmdPerspective", "cmdFit"

    def tops(self, candle):
        nodes = {n["name"]: n["rect"] for n in self.view_nodes(candle)}
        bottom = sum(nodes["shopPanel"][1::2]) if candle.visible("shopPanel") else 0
        for name in self.NAMES:
            self.assertGreater(nodes[name][1], bottom, name)
        return [nodes[name][1] for name in self.NAMES]

    def test_they_are_below_the_panel(self):
        candle = self.view(speed=20)
        x = self.xinput(candle)
        self.assertMain(candle, "Start")
        before = self.tops(candle)
        candle.click("shopMain")
        self.finished(candle)
        self.assertNotEqual(self.tops(candle), before)
        x.resize(1024, 768)
        candle.wait(lambda: self.view_nodes(candle)[0]["rect"][2:] == [1024, 768], what="the size")
        self.tops(candle)
        candle.click("shopPanelClose")
        candle.wait(lambda: not candle.visible("shopPanel"), what="it to go")
        self.assertEqual(self.tops(candle), before)


class Closing(MessageTest):
    def test_not_during_a_job(self):
        candle = self.start("small.nc", SLOW)
        self.cutting(candle)
        candle.trigger("actFileExit")
        self.panel(candle, "Message")
        self.assertEqual(candle.message_boxes(), [])
        self.assertIn("Press Stop", candle.text("shopPanelText"))
        self.assertEqual(candle.shop_state()["screen"], "Cutting")
        self.assertLess(self.assertStopWorks(candle), 3)
        candle.trigger("actFileExit")
        self.assertEqual(candle._candle.wait(20), 0)

    def test_not_while_it_asks(self):
        candle = self.error()
        self.held(candle)
        candle.trigger("actFileExit")
        time.sleep(0.5)
        self.assertEqual(candle.shop_state()["panel"], "Error")
        self.assertLess(self.assertStopWorks(candle), 1)
        candle.trigger("actFileExit")
        self.assertEqual(candle._candle.wait(20), 0)


class TwoFiles(MessageTest):
    """How the owner works: rough with one bit, change it, zero only Z, finish."""

    def step(self, candle, x, name):
        """10 mm by a real click, and wait until it is there."""
        way = 10 if name.endswith("Plus") else -10
        self.assertEnabled(candle, name, True)
        before = self.at(candle, name[7])
        x.click(name)
        candle.wait(lambda: abs(self.at(candle, name[7]) - before - way) < 1e-6, what=name)
        self.free(candle)

    def rough(self, candle):
        """The first job, from power on. Returns its zeros."""
        x = self.xinput(candle)
        self.assertMain(candle, "Home", state="Locked")
        x.click("shopMain")
        self.assertMain(candle, "Start anyway", state="Ready", timeout=30)
        for name, count in ("shopJogXPlus", 2), ("shopJogYPlus", 3), ("shopJogZMinus", 3):
            candle.click("shopStep10")
            for _ in range(count):
                self.step(candle, x, name)
        self.assertEnabled(candle, "shopZeroXY", True)
        x.click("shopZeroXY")
        self.free(candle)
        self.assertEnabled(candle, "shopZeroZ", True)
        x.click("shopZeroZ")
        candle.wait(lambda: self.wpos(candle) == [0, 0, 0], what="the zeros")
        zeros = candle.sim({"get": "wco"})["wco"]
        self.assertMain(candle, "Start")
        x.click("shopMain")
        self.finished(candle)
        return x, zeros

    def finish(self, candle, x, zeros):
        """The second job, with nothing but a new Z zero."""
        self.assertEqual(candle.sim({"get": "wco"})["wco"], zeros)
        self.step(candle, x, "shopJogZPlus")
        candle.load("small.nc")
        self.assertEqual(candle.sim({"get": "wco"})["wco"], zeros)
        for _ in range(2):
            self.step(candle, x, "shopJogZMinus")
        height = self.mpos(candle)[2]
        self.assertNotEqual(height, zeros[2])
        self.assertEnabled(candle, "shopZeroZ", True)
        x.click("shopZeroZ")
        now = [*zeros[:2], height]
        candle.wait(lambda: candle.sim({"get": "wco"})["wco"] == now, what="the new Z")
        self.assertMain(candle, "Start")
        x.click("shopMain")
        self.finished(candle)
        self.assertEqual(candle.sim({"get": "wco"})["wco"], now)
        self.assertPos(self.mpos(candle), (now[0], now[1], now[2] + 5))
        self.assertEqual({line for line in candle.received() if line.startswith("G10")},
                         {"G10 L20 P1 X0 Y0", "G10 L20 P1 Z0"})

    def test_rough_then_finish_keeps_zero(self):
        candle = self.view(prepare=False)
        self.finish(candle, *self.rough(candle))

    def home_again(self, candle):
        self.assertMain(candle, "Home", state="Locked", timeout=20)
        self.assertEnabled(candle, "shopMain", True)
        candle.click("shopMain")
        self.assertTrue(self.screen(candle, "Ready", 30)["homed"])
        # up is as far as it goes now
        self.assertEnabled(candle, "shopJogZMinus", True)
        candle.click("shopStep10")
        self.step(candle, self.xinput(candle), "shopJogZMinus")

    def test_with_a_reconnect_and_homing_between(self):
        candle = self.view(prepare=False)
        x, zeros = self.rough(candle)
        asked = candle.received().count("$#")
        candle.sim({"disconnect": True})
        candle.wait(lambda: candle.received().count("$#") > asked, 20, "Candle to be ready again")
        self.home_again(candle)
        self.finish(candle, x, zeros)

    def test_with_a_restart_of_candle_between(self):
        candle = self.view(prepare=False)
        x, zeros = self.rough(candle)
        candle.restart()
        self.home_again(candle)
        self.finish(candle, self.xinput(candle), zeros)

    def test_with_a_stop_between(self):
        candle = self.view(prepare=False)
        x, zeros = self.rough(candle)
        candle.sim({"speed": SLOW})
        self.assertMain(candle, "Start")
        x.click("shopMain")
        self.cutting(candle)
        x.click("shopStop")
        self.screen(candle, "Stopped")
        candle.sim({"speed": 10})
        candle.click("shopStep10")
        self.assertEnabled(candle, "shopJogZPlus", True)
        self.finish(candle, x, zeros)


class Picture(MessageTest):
    def picture(self, candle):
        return candle.shop_state()["picture"]

    def boxes(self, candle, count):
        """Those of the job and the outline, when the picture shows both completely."""
        def fitted():
            picture = self.picture(candle)
            good = len(picture["boxes"]) == count and all(
                l >= 0 and t >= 0 and r <= picture["width"] and b <= picture["height"]
                for l, t, r, b in picture["boxes"])
            return good and picture
        picture = candle.wait(fitted, 5, "the whole picture")
        # and not as a dot in the middle
        l, t, r, b = (f(box[i] for box in picture["boxes"]) for i, f in enumerate((min, min, max, max)))
        self.assertGreater(max((r - l) / picture["width"], (b - t) / picture["height"]), 0.5)
        return picture["boxes"]

    def test_the_whole_job_and_the_machine(self):
        candle = self.view(prepare=False, job="outside.nc")
        x = self.xinput(candle)
        for size in SIZES:
            x.resize(*size)
            candle.wait(lambda: self.view_nodes(candle)[0]["rect"][2:] == [*size], what="the size")
            candle.load("outside.nc")
            self.boxes(candle, 1)
        candle.prepare()
        for size in SIZES:
            x.resize(*size)
            candle.wait(lambda: self.view_nodes(candle)[0]["rect"][2:] == [*size], what="the size")
            self.boxes(candle, 2)

    def drag(self, candle, x):
        x.point("glwVisualizer", corner=(100, 200))
        x.button(True)
        for dx in 110, 130, 160:
            x.point("glwVisualizer", corner=(dx, 260))
        x.button(False)
        candle.wait(lambda: candle.shop_state()["picture"], what="it")
        time.sleep(0.3)

    def test_it_stays_when_the_user_turned_it(self):
        candle = self.view()
        x = self.xinput(candle)
        before = self.boxes(candle, 2)[0]
        self.drag(candle, x)
        turned = self.picture(candle)["boxes"][0]
        self.assertNotEqual(turned, before)
        size = self.picture(candle)["width"]
        candle.set_offset(100, 60, -20)
        time.sleep(0.5)
        self.assertEqual(self.picture(candle)["boxes"][0], turned)
        self.assertEqual(self.picture(candle)["width"], size)
        # another file is shown completely, from the same side
        candle.load("outside.nc")
        self.boxes(candle, 2)
        # and "Fit" gives it back
        self.drag(candle, x)
        candle.click("cmdFit")
        self.boxes(candle, 2)

    def test_it_stays_during_a_job(self):
        candle = self.view(speed=SLOW)
        self.assertMain(candle, "Start")
        before = self.boxes(candle, 2)
        candle.click("shopMain")
        self.cutting(candle)
        candle.wait(lambda: self.picture(candle)["boxes"] == before, 1, "the same picture")
        time.sleep(0.5)
        self.assertEqual(self.picture(candle)["boxes"], before)


if __name__ == "__main__":
    unittest.main()
