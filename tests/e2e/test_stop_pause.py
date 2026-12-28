"""Stop, Pause, homing and alarms of the shop view, without the view itself.

The controller is called through the shop_action tool. What happened is judged
by the simulated machine: where it is, and the bytes and lines it received.

Run: python3 -m unittest discover tests/e2e -p test_stop_pause.py
"""

import functools
import os
import re
import shutil
import tempfile
import time
import unittest

from harness import (DEFAULT_BINARY, G54, G55, JOBS, SOURCES, Candle, ToolError, file_lines,
                     stale_source)
from xinput import JOG_KEYS, XInput

HOLD, RESUME, RESET, JOG_CANCEL = ord("!"), ord("~"), 0x18, 0x85
SLOW = 2        # times real speed: time to press a button in the middle of a move
REAL = 1        # braking from a rapid takes 2 seconds
G92_NOTICE = "Temporary zero (G92) was cleared. Check zero before starting."


def job_path(name):
    return os.path.join(JOBS, name)


# Runs what is in a text field, like a user command button does. The rest of a
# plugin (createPanelWidget and so on) is optional.
PLUGIN = """
script.importExtension("qt.core");
script.importExtension("qt.gui");
script.importExtension("qt.widgets");
var window, text, button, handler;
function init() {}
function createWindowWidget()
{
    window = new QWidget(); var layout = new QVBoxLayout(window);
    text = new QPlainTextEdit(); text.objectName = "txtTestScript";
    button = new QPushButton("Run"); button.objectName = "cmdTestScript";
    layout.addWidget(text, 0, 0); layout.addWidget(button, 0, 0);
    button.clicked.connect(function() { eval(text.plainText); });
    window.show();
}
"""


@functools.lru_cache(None)
def install_with_plugin():
    """A copy of the Candle under test that has the plugin above as well."""
    binary = os.path.realpath(os.environ.get("CANDLE_BIN") or DEFAULT_BINARY)
    if binary == os.path.realpath(DEFAULT_BINARY):
        newer = stale_source(binary, SOURCES)
        if newer and os.environ.get("CANDLE_E2E_ALLOW_STALE") != "1":
            raise RuntimeError(f"{binary} is older than {newer}")
    folder = tempfile.mkdtemp(prefix="candle-plugin-")
    unittest.addModuleCleanup(shutil.rmtree, folder, ignore_errors=True)
    unittest.addModuleCleanup(install_with_plugin.cache_clear)
    source = os.path.dirname(binary)
    plugins = os.path.join(folder, "candleplugins")
    os.mkdir(plugins)
    shutil.copy2(binary, folder)
    for name in os.listdir(source):
        if name not in ("candleplugins", os.path.basename(binary)):
            os.symlink(os.path.join(source, name), os.path.join(folder, name))
    for name in os.listdir(os.path.join(source, "candleplugins")):
        os.symlink(os.path.join(source, "candleplugins", name), os.path.join(plugins, name))
    os.mkdir(os.path.join(plugins, "test"))
    with open(os.path.join(plugins, "test", "config.ini"), "w") as f:
        f.write('[General]\ntitle="Test"\nname="TestPlugin"\n')
    with open(os.path.join(plugins, "test", "script.js"), "w") as f:
        f.write(PLUGIN)
    return os.path.join(folder, os.path.basename(binary))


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

    def scripted(self, **options):
        return self.candle(binary=install_with_plugin(), **options)

    def run_script(self, candle, script, text="txtTestScript", button="cmdTestScript"):
        """Run a script from a plugin's button."""
        candle.tool("ui_set", objectName=text, value=script)
        candle.click(button)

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

    # "jogStep" 0 is Candle's "Continuously": jogs as long as a button is held
    held = {"jogStep": 0, "jogFeed": 3}

    def jogs(self, candle):
        return [line for line in candle.received() if line.startswith("$J")]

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

    def test_jog_right_after_the_spindle_was_switched_on(self):
        # sooner than a status report can tell
        for line in ("M3 S500", "g90m03s500", "G1 F500 M4 S500", "(on) M 3 S500"):
            with self.subTest(line):
                candle = self.candle(speed=SLOW)
                candle.sim({"lag": 0.4})
                candle.tool("gcode_send", commands=[line, "$J=G91X100F1000"], waitMs=0)
                candle.wait(lambda: candle.sim({"get": "state"})["state"] == "Jog", what="the jog")
                candle.shop("stop")
                self.assertTrue(self.screen(candle, "Stopped")["homed"])
                candle.sim({"lag": 0})
                self.assertMachineOff(candle)

    def test_jog_after_a_script_switched_the_spindle_on(self):
        # the second one goes past Candle's list of commands
        for send in ("sendCommands('M3 S500')", "sendRuntimeCommand('m3 s500\\n')"):
            with self.subTest(send):
                candle = self.scripted(speed=SLOW)
                candle.sim({"lag": 0.4})
                self.run_script(candle, f"app.device.{send};"
                                        "app.device.sendCommand('$J=G91X100F1000');")
                candle.wait(lambda: candle.sim({"get": "state"})["state"] == "Jog", what="the jog")
                self.assertEqual(candle.sim({"get": "spindle"})["spindle"], 500)
                candle.shop("stop")
                self.assertTrue(self.screen(candle, "Stopped")["homed"])
                candle.sim({"lag": 0})
                self.assertMachineOff(candle)

    def test_jog_before_a_report_after_the_spindle_was_switched_on(self):
        candle = self.candle(speed=SLOW, settings={"queryStateTime": 1500})
        for _ in range(5):
            time.sleep(1.6)
            candle.tool("gcode_send", commands=["M3 S500", "$J=G91X100F1000"], waitMs=100)
            since = len(self.marks(candle))
            told = "FS:0,0" not in candle.state()["statusLine"]
            candle.shop("stop")
            self.screen(candle, "Stopped", 20)
            self.assertEqual(self.bytes(candle)[since:][:1], [JOG_CANCEL])
            self.assertMachineOff(candle)
            if not told:
                return
        self.fail("there was always a report in between")

    def test_jog_with_a_spindle_that_reports_no_speed(self):
        candle = self.candle(speed=SLOW)
        candle.tool("gcode_send", command="M3 S0")      # on, at a speed of 0
        time.sleep(1.5)
        resets = self.bytes(candle).count(RESET)
        candle.tool("jog", axis="x", distance=200, feed=1000, waitMs=0)
        self.screen(candle, "Jogging")
        candle.shop("stop")
        self.screen(candle, "Stopped")
        self.assertEqual(self.bytes(candle).count(RESET), resets + 1)
        self.assertMachineOff(candle)

    def test_jog_after_the_spindle_was_switched_off(self):
        # known to be off: no reset is needed
        candle = self.candle(speed=SLOW)
        candle.tool("gcode_send", commands=["M3 S500", "M5"], waitMs=500)
        resets = self.bytes(candle).count(RESET)
        candle.tool("jog", axis="x", distance=200, feed=1000, waitMs=0)
        self.screen(candle, "Jogging")
        candle.shop("stop")
        self.screen(candle, "Stopped")
        self.assertEqual(self.bytes(candle).count(RESET), resets)

    def step_jogs(self, stop=lambda candle: candle.shop("stop"), then="Stopped"):
        """Two directions held in step mode when the machine is stopped."""
        candle = self.candle(speed=SLOW, settings={"jogStep": 4, "jogFeed": 3})   # 5 mm
        candle.press("cmdXPlus")
        candle.press("cmdYPlus")
        candle.wait(lambda: len(self.jogs(candle)) == 2, what="the jogs")
        stop(candle)
        self.screen(candle, then)
        return candle, len(self.jogs(candle)), self.mpos(candle)

    def assertJogsAgain(self, candle, jogs, where):
        """Nothing until now; the next press of a button jogs as ever."""
        time.sleep(1)
        self.assertEqual(len(self.jogs(candle)), jogs, self.jogs(candle))
        self.assertPos(self.mpos(candle), where)
        candle.press("cmdXPlus")
        candle.wait(lambda: len(self.jogs(candle)) == jogs + 1, what="a jog")
        self.assertRegex(self.jogs(candle)[-1], r"X[1-9]\S*Y0\.000")
        candle.release("cmdXPlus")

    def test_step_jog_with_two_buttons_still_held(self):
        candle, jogs, where = self.step_jogs()
        candle.release("cmdXPlus")
        candle.release("cmdYPlus")
        self.assertJogsAgain(candle, jogs, where)

    def test_a_fresh_press_with_a_stopped_button_still_held(self):
        candle, jogs, _ = self.step_jogs()
        candle.release("cmdXPlus")
        candle.press("cmdXPlus")
        candle.wait(lambda: len(self.jogs(candle)) == jogs + 1, what="a jog")
        self.assertRegex(self.jogs(candle)[-1], r"X5\.000Y0\.000")     # only what was pressed
        candle.release("cmdXPlus")
        candle.release("cmdYPlus")
        time.sleep(1)
        self.assertEqual(len(self.jogs(candle)), jogs + 1)

    def test_step_changed_while_the_buttons_are_held(self):
        candle, jogs, where = self.step_jogs()
        candle.tool("ui_set", objectName="cboJogStep", value="Continuously")
        time.sleep(0.5)
        candle.release("cmdXPlus")
        time.sleep(0.5)
        candle.release("cmdYPlus")
        self.assertJogsAgain(candle, jogs, where)

        candle = self.holding_x()               # and the other way round
        candle.press("cmdYPlus")
        candle.shop("stop")
        self.screen(candle, "Stopped")
        jogs, where = len(self.jogs(candle)), self.mpos(candle)
        candle.tool("ui_set", objectName="cboJogStep", value="10")
        candle.release("cmdXPlus")
        candle.release("cmdYPlus")
        self.assertJogsAgain(candle, jogs, where)

    def test_step_jog_and_an_alarm(self):
        candle, jogs, _ = self.step_jogs(lambda candle: candle.sim({"alarm": 1}), "Alarm")
        candle.shop("home")
        self.screen(candle, "Ready", 20)
        where = self.mpos(candle)
        candle.release("cmdXPlus")
        candle.release("cmdYPlus")
        self.assertJogsAgain(candle, jogs, where)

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

    def test_with_the_send_from_line_dialog_open(self):
        # it offers "M3 S..." and a move to the selected line
        candle = self.candle(speed=SLOW, settings={"autoLine": True, "autoScroll": True})
        candle.shop("start")
        self.cutting(candle)
        candle.shop("stop")                     # leaves a line of the cut selected
        self.screen(candle, "Stopped")
        candle.sim({"speed": 10})
        candle.click("cmdFileSendFromLine")
        candle.wait(lambda: "QInputDialog" in candle.tool("ui_tree"), what="the dialog")
        candle.shop("stop")
        self.screen(candle, "Stopped")
        count = len(candle.received())
        candle.tool("ui_click", text="OK")
        self.assertNothingSentAfterStop(candle, count, also=("$$",))
        self.assertEqual(candle.state()["sender"], "Stopped")
        candle.click("cmdFileSendFromLine")     # and again, for real
        candle.wait(lambda: "QInputDialog" in candle.tool("ui_tree"), what="the dialog")
        candle.tool("ui_click", text="OK")
        candle.wait(candle.message_boxes, 30, "the job to finish")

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


class Jogs(ShopTest):
    """After a stop of any kind only a fresh press of a button or key jogs."""

    KEYS = {"cmdXPlus": "KP_6", "cmdXMinus": "KP_4", "cmdYPlus": "KP_8", "cmdYMinus": "KP_2"}
    HELD = {"one": ("cmdXPlus",), "two": ("cmdXPlus", "cmdYPlus"),
            "opposite": ("cmdYPlus", "cmdYMinus")}
    CONTINUOUS = 0
    STEP = 6            # 100 mm

    def jogging(self, mode, keys=False, active=True, speed=SLOW, **options):
        candle = self.candle(settings={"jogStep": mode, "jogFeed": 3, "shortcuts": JOG_KEYS},
                             **options)
        # away from the ends of travel
        candle.tool("gcode_send", command="G53 G0 X150 Y100", waitMs=0)
        candle.wait(lambda: self.mpos(candle)[:2] == [150, 100], what="the middle")
        candle.sim({"speed": speed})
        if not active:
            candle.shop("deactivate")
        self.x = XInput(candle)
        self.addCleanup(self.x.__exit__)
        self.x.focus()
        self.x.key("Num_Lock", True)
        self.x.key("Num_Lock", False)
        self.keys = keys
        if keys:
            candle.tool("ui_set", objectName="chkKeyboardControl", value=True)
            candle.wait(lambda: candle._widget("chkKeyboardControl")["checked"], what="the keys")
            time.sleep(0.3)
        return candle

    def push(self, candle, button):
        if self.keys:
            self.x.key(self.KEYS[button], True)
        else:
            candle.press(button)

    def let_go(self, candle, button):
        if self.keys:
            self.x.key(self.KEYS[button], False)
        else:
            candle.release(button)

    def at_rest(self, candle):
        candle.wait(lambda: candle.sim({"get": "state"})["state"] == "Idle", 20, "the jog to end")

    def hold(self, candle, *buttons):
        """Press them one after the other, each when the machine has reacted to the last."""
        continuous = candle.text("cboJogStep") == "Continuously"
        for number, button in enumerate(buttons, 1):
            self.push(candle, button)
            if {"cmdYPlus", "cmdYMinus"} <= set(buttons[:number]):  # adds up to nothing
                candle.wait(lambda: not continuous or candle.sim(
                    {"get": "state"})["state"] == "Idle", what="the jog to end")
                time.sleep(0.5)
            else:
                candle.wait(lambda: len(self.jogs(candle)) == number, what="the jog line")
        candle.wait(lambda: candle.state()["device"] == candle.sim({"get": "state"})["state"],
                    what="a report")
        return len(self.jogs(candle))

    def assertNoJog(self, candle, jogs, seconds=0.5):
        time.sleep(seconds)
        self.assertEqual(self.jogs(candle)[jogs:], [])

    def assertFreshPressJogs(self, candle, jogs, button="cmdXMinus", way=r"X-\d\S*Y0\.000"):
        self.assertNoJog(candle, jogs)
        self.at_rest(candle)
        self.push(candle, button)
        candle.wait(lambda: len(self.jogs(candle)) > jogs, what="a jog")
        self.assertRegex(self.jogs(candle)[jogs], way)
        candle.wait(lambda: candle.sim({"get": "state"})["state"] == "Jog", what="the jog")
        self.let_go(candle, button)
        time.sleep(0.5)
        self.assertEqual(len(self.jogs(candle)), jogs + 1)

    def ended(self, mode, held, keys, how):
        candle = self.jogging(mode, keys)
        jogs = self.hold(candle, *self.HELD[held])
        self.assertGreater(jogs, 0)
        buttons = list(self.HELD[held])

        def stop():
            candle.shop("stop")
            self.screen(candle, "Stopped")

        def classic_stop():
            candle.click("cmdStop")
            self.at_rest(candle)

        def alarm():
            candle.sim({"alarm": 1})
            self.screen(candle, "Alarm")

        first, *more = {"stop": (stop,), "alarm": (alarm,), "classic": (classic_stop,),
                        "classic_stop": (classic_stop, stop),
                        "stop_classic": (stop, classic_stop)}[how]
        first()
        self.assertNoJog(candle, jogs)
        for button in buttons:
            self.let_go(candle, button)
            self.assertNoJog(candle, jogs)
        for action in more:
            action()
            self.assertNoJog(candle, jogs)
        if how == "alarm":
            candle.shop("unlock")
            self.screen(candle, "Ready")
        self.assertFreshPressJogs(candle, jogs)

    # --- the jog buttons and Candle's own Stop

    def test_classic_stop_and_a_fresh_press_at_once(self):
        for mode in (self.CONTINUOUS, self.STEP):
            with self.subTest(mode):
                candle = self.jogging(mode)
                jogs = self.hold(candle, "cmdXPlus")
                candle.click("cmdStop")
                candle.release("cmdXPlus")
                candle.press("cmdXMinus")
                candle.wait(lambda: len(self.jogs(candle)) > jogs, what="a jog")
                self.assertRegex(self.jogs(candle)[jogs], r"X-\d\S*Y0\.000")
                time.sleep(1)
                self.assertEqual(candle.sim({"get": "state"})["state"], "Jog")  # goes on
                candle.release("cmdXMinus")

    def test_classic_stop_before_the_controller_read_the_jog(self):
        # a jog cancel overtakes the lines that wait to be read
        candle = self.jogging(self.CONTINUOUS)
        candle.tool("gcode_send", command="G4 P1", waitMs=0)
        candle.press("cmdXPlus")
        candle.wait(lambda: self.state_of_jog(candle), what="the jog line")
        candle.click("cmdStop")
        candle.release("cmdXPlus")
        time.sleep(1.5)
        self.at_rest(candle)
        where = self.mpos(candle)
        time.sleep(0.5)
        self.assertPos(self.mpos(candle), where)
        self.assertLess(where[0], 200)      # and not 300, the end of travel

    def state_of_jog(self, candle):
        return "$J=" in candle.text("txtConsole") or self.jogs(candle)

    def test_released_while_it_changes_direction(self):
        candle = self.jogging(self.CONTINUOUS)
        jogs = self.hold(candle, "cmdXPlus")
        cancels = self.bytes(candle).count(JOG_CANCEL)
        candle.sim({"lag": 0.5})            # Candle waits that long for the jog to end
        candle.release("cmdXPlus")
        candle.press("cmdYPlus")
        candle.wait(lambda: self.bytes(candle).count(JOG_CANCEL) > cancels, what="the cancel")
        candle.release("cmdYPlus")
        time.sleep(1)
        candle.sim({"lag": 0})
        self.assertNoJog(candle, jogs, 1)
        self.assertFreshPressJogs(candle, jogs)

    def test_sliding_off_the_button_and_back_is_no_fresh_press(self):
        for mode in (self.CONTINUOUS, self.STEP):
            for stop in ("shop", "cmdStop"):
                with self.subTest(mode=mode, stop=stop):
                    candle = self.jogging(mode)
                    self.x.point("cmdXPlus")
                    self.x.button(True)
                    candle.wait(lambda: self.jogs(candle), what="the jog")
                    if stop == "shop":
                        candle.shop("stop")
                        self.screen(candle, "Stopped")
                    else:
                        candle.click("cmdStop")
                    self.x.point("cmdXPlus", dx=300)
                    time.sleep(0.2)
                    self.x.point("cmdXPlus")
                    self.assertNoJog(candle, 1)
                    self.x.button(False)
                    self.assertNoJog(candle, 1)
                    self.x.button(True)
                    candle.wait(lambda: len(self.jogs(candle)) == 2, what="the next jog")
                    self.x.button(False)

    def test_a_repeating_key_is_no_fresh_press(self):
        for mode in (self.CONTINUOUS, self.STEP):
            with self.subTest(mode):
                candle = self.jogging(mode, keys=True)
                self.x.no_repeats()
                jogs = self.hold(candle, "cmdXPlus")
                self.x.repeat("KP_6", 0.01)
                if mode == self.STEP:
                    self.assertNoJog(candle, jogs)  # held all the time: one step
                time.sleep(1)
                self.assertEqual(candle.sim({"get": "state"})["state"], "Jog")
                jogs = len(self.jogs(candle))
                candle.shop("stop")
                self.screen(candle, "Stopped")
                self.x.repeat("KP_6", 0.3)
                self.x.repeat("KP_6", 0.01)
                self.assertNoJog(candle, jogs)
                self.x.key("KP_6", False)
                self.assertFreshPressJogs(candle, jogs)

    def test_a_held_key_after_the_window_lost_the_keyboard(self):
        for mode, stop in ((self.CONTINUOUS, True), (self.CONTINUOUS, False),
                           (self.STEP, True), (self.STEP, False)):
            with self.subTest(mode=mode, stop=stop):
                candle = self.jogging(mode, keys=True)
                self.x.no_repeats()
                jogs = self.hold(candle, "cmdXPlus")
                if stop:
                    candle.shop("stop")
                    self.screen(candle, "Stopped")
                self.x.focus_elsewhere()
                time.sleep(0.5)
                self.at_rest(candle)
                self.x.focus()
                for gap in (0.3, 0.01, 1, 0.3):     # Qt takes most of these for real
                    self.x.repeat("KP_6", gap)
                    self.assertNoJog(candle, jogs)
                self.x.key("KP_6", False)
                self.assertNoJog(candle, jogs)
                self.assertFreshPressJogs(candle, jogs, "cmdXPlus", r"X\d\S*Y0\.000")

    def test_a_held_key_after_deactivation(self):
        candle = self.jogging(self.CONTINUOUS, keys=True)
        self.x.no_repeats()
        jogs = self.hold(candle, "cmdXPlus")
        candle.shop("stop")
        self.screen(candle, "Stopped")
        candle.shop("deactivate")
        for gap in (0.3, 0.01, 0.3):
            self.x.repeat("KP_6", gap)
            self.assertNoJog(candle, jogs)
        self.x.key("KP_6", False)
        self.assertFreshPressJogs(candle, jogs)     # as the classic view does it

    def test_a_key_held_since_before_the_deactivation(self):
        candle = self.jogging(self.CONTINUOUS, keys=True)
        self.x.no_repeats()
        jogs = self.hold(candle, "cmdXPlus")
        candle.shop("deactivate")
        self.x.focus_elsewhere()
        time.sleep(0.5)
        self.at_rest(candle)
        self.x.focus()
        for gap in (0.3, 0.01, 0.3):
            self.x.repeat("KP_6", gap)
            self.assertNoJog(candle, jogs)
        self.x.key("KP_6", False)
        self.assertFreshPressJogs(candle, jogs)

    def test_a_key_that_is_down_when_the_window_gets_the_keyboard(self):
        # its repeat may come without the key going up before, as on Windows
        candle = self.jogging(self.CONTINUOUS, keys=True)
        self.x.no_repeats()
        self.x.focus_elsewhere()
        time.sleep(0.3)
        self.x.focus(settle=0.1)
        self.x.repeat("KP_6", 0.3, down_only=True)
        self.assertNoJog(candle, 0, 1)
        self.x.key("KP_6", True)
        self.x.key("KP_6", False)
        time.sleep(0.5)
        self.assertFreshPressJogs(candle, len(self.jogs(candle)), "cmdXPlus", r"X\d\S*Y0\.000")

    def test_a_key_that_was_up_too_shortly(self):
        candle = self.jogging(self.CONTINUOUS, keys=True)
        self.x.no_repeats()
        jogs = self.hold(candle, "cmdXPlus")
        candle.shop("stop")
        self.screen(candle, "Stopped")
        self.x.repeat("KP_6", 0.3, up=5)
        self.assertNoJog(candle, jogs)
        self.x.repeat("KP_6", 0.3, up=60)       # nobody types faster
        candle.wait(lambda: len(self.jogs(candle)) == jogs + 1, what="the jog")

    def right_click(self):
        self.x.button(True, 3)
        self.x.button(False, 3)
        time.sleep(0.3)

    def test_a_right_click_after_a_stop_is_no_fresh_press(self):
        candle = self.jogging(self.CONTINUOUS)
        self.x.point("cmdXPlus")
        self.x.button(True)
        candle.wait(lambda: self.jogs(candle), what="the jog")
        candle.shop("stop")
        self.screen(candle, "Stopped")
        self.right_click()
        self.x.point("cmdXPlus", dx=300)
        time.sleep(0.3)
        self.x.point("cmdXPlus")
        self.assertNoJog(candle, 1)
        self.x.button(False)
        self.x.button(True)
        candle.wait(lambda: len(self.jogs(candle)) == 2, what="the next jog")
        self.x.button(False)

    def test_a_right_click_does_not_let_go(self):
        candle = self.jogging(self.CONTINUOUS)
        self.x.point("cmdXPlus")
        self.x.button(True)
        candle.wait(lambda: self.jogs(candle), what="the jog")
        self.right_click()
        candle.shop("deactivate")
        time.sleep(0.5)
        self.x.button(False)
        self.at_rest(candle)
        self.assertNoJog(candle, 1)

    # --- a release that never comes

    def missed(self, mode, lose, back):
        """The key is let go where Candle does not see it."""
        candle = self.jogging(mode, keys=True)
        jogs = self.hold(candle, "cmdXPlus")
        self.assertEqual(jogs, 1)
        lose(candle)
        candle.wait(lambda: candle.sim({"get": "state"})["state"] == "Idle", 3, "the jog to end")
        self.x.key("KP_6", False)
        self.assertNoJog(candle, 1)
        back(candle)
        self.assertFreshPressJogs(candle, 1)
        self.at_rest(candle)
        # the lost one works as well
        self.assertFreshPressJogs(candle, 2, "cmdXPlus", r"X\d\S*Y0\.000")

    def test_the_window_loses_the_keyboard(self):
        for mode in (self.CONTINUOUS, self.STEP):
            with self.subTest(mode):
                self.missed(mode, lambda candle: self.x.focus_elsewhere(),
                            lambda candle: self.x.focus())

    def test_after_a_stop_the_window_loses_the_keyboard(self):
        def lose(candle):
            candle.shop("stop")
            self.screen(candle, "Stopped")
            self.x.focus_elsewhere()
            time.sleep(0.3)
        self.missed(self.CONTINUOUS, lose, lambda candle: self.x.focus())

    def test_keyboard_control_is_switched_off(self):
        def switch(on):
            return lambda candle: candle.tool("ui_set", objectName="chkKeyboardControl", value=on)
        for mode in (self.CONTINUOUS, self.STEP):
            with self.subTest(mode):
                self.missed(mode, switch(False), switch(True))

    def test_the_button_is_hidden(self):
        def show(on):
            def fold(candle):           # with the check box in the title of the panel
                self.x.point("grpJog", corner=(8, 8))
                self.x.button(True)
                self.x.button(False)
                candle.wait(lambda: candle._widget("widgetJog").get("visible", True) == on,
                            what="the panel to fold")
            return fold
        for mode in (self.CONTINUOUS, self.STEP):
            with self.subTest(mode):
                self.missed(mode, show(False), show(True))

    def test_the_button_is_disabled(self):
        job = self.job("(nothing)")
        for keys in (False, True):
            with self.subTest(keys=keys):
                candle = self.jogging(self.CONTINUOUS, keys, job=job)
                self.hold(candle, "cmdXPlus")
                candle.click("cmdFileSend")
                self.at_rest(candle)
                self.assertNoJog(candle, 1)

    # --- changing between the views

    def test_activated_with_a_jog_left_over(self):
        # the classic view jogs with nothing held after its Stop and a release
        candle = self.jogging(self.CONTINUOUS, active=False)
        self.hold(candle, "cmdXPlus")
        candle.click("cmdStop")
        self.at_rest(candle)
        candle.release("cmdXPlus")
        candle.wait(lambda: len(self.jogs(candle)) == 2, what="the jog back")
        candle.shop("activate")
        candle.wait(lambda: candle.sim({"get": "state"})["state"] == "Idle", 3, "the jog to end")
        self.assertFreshPressJogs(candle, 2)

    def test_activated_while_a_button_is_held(self):
        for stop in (False, True):
            with self.subTest(stop=stop):
                candle = self.jogging(self.CONTINUOUS, active=False)
                self.hold(candle, "cmdXPlus")
                candle.shop("activate")
                self.at_rest(candle)
                if stop:
                    candle.shop("stop")
                    self.screen(candle, "Stopped")
                candle.release("cmdXPlus")
                self.assertFreshPressJogs(candle, 1)

    def test_deactivated_while_a_stopped_button_is_held(self):
        for mode in (self.CONTINUOUS, self.STEP):
            with self.subTest(mode):
                candle = self.jogging(mode)
                self.hold(candle, "cmdXPlus", "cmdYPlus")
                jogs = len(self.jogs(candle))
                candle.shop("stop")
                self.screen(candle, "Stopped")
                candle.shop("deactivate")
                self.assertNoJog(candle, jogs)
                candle.release("cmdXPlus")
                self.assertNoJog(candle, jogs)
                candle.release("cmdYPlus")
                self.assertFreshPressJogs(candle, jogs)

    def test_deactivated_while_it_changes_direction(self):
        for held in (False, True):
            with self.subTest(held=held):
                candle = self.jogging(self.CONTINUOUS)
                jogs = self.hold(candle, "cmdXPlus")
                cancels = self.bytes(candle).count(JOG_CANCEL)
                candle.sim({"lag": 0.5})        # Candle waits that long for the jog to end
                candle.release("cmdXPlus")
                candle.press("cmdYPlus")
                candle.wait(lambda: self.bytes(candle).count(JOG_CANCEL) > cancels,
                            what="the cancel")
                if not held:
                    candle.release("cmdYPlus")
                candle.shop("deactivate")
                time.sleep(1)
                candle.sim({"lag": 0})
                if held:
                    candle.wait(lambda: len(self.jogs(candle)) == jogs + 1, what="the jog")
                    self.assertRegex(self.jogs(candle)[jogs], r"X0\.000Y\d")
                    candle.release("cmdYPlus")
                    self.at_rest(candle)
                    jogs += 1
                self.assertNoJog(candle, jogs, 1)

    def test_the_classic_view_is_left_as_it_was(self):
        # its own Stop and a release start a jog the other way; not decided yet
        candle = self.jogging(self.CONTINUOUS, active=False)
        self.hold(candle, "cmdXPlus")
        candle.click("cmdStop")
        self.at_rest(candle)
        self.assertNoJog(candle, 1)
        candle.release("cmdXPlus")
        candle.wait(lambda: len(self.jogs(candle)) == 2, what="the jog back")
        self.assertRegex(self.jogs(candle)[1], r"X-\d\S*Y0\.000")

    def test_two_steps_and_a_release(self):
        # unchanged while the shop view is active: a release steps what is left
        for active in (False, True):
            with self.subTest(active=active):
                candle = self.jogging(4, active=active)     # 5 mm
                self.hold(candle, "cmdXPlus", "cmdYPlus")
                candle.release("cmdXPlus")
                candle.wait(lambda: len(self.jogs(candle)) == 3, what="the third step")
                candle.release("cmdYPlus")
                time.sleep(0.5)
                self.assertEqual([re.sub("Z.*", "", l) for l in self.jogs(candle)], [
                    "$J=G21G91X5.000Y0.000", "$J=G21G91X5.000Y5.000", "$J=G21G91X0.000Y5.000"])


def _add_jog_tests():
    for name, mode in (("continuous", Jogs.CONTINUOUS), ("step", Jogs.STEP)):
        for held in Jogs.HELD:
            for keys in (False, True):
                for how in ("stop", "alarm", "classic", "classic_stop", "stop_classic"):
                    def test(self, args=(mode, held, keys, how)):
                        self.ended(*args)
                    test.__name__ = f"test_{name}_{held}_{'keys' if keys else 'mouse'}_{how}"
                    setattr(Jogs, test.__name__, test)


_add_jog_tests()


class Scripts(ShopTest):
    """A script that is running when Stop is pressed sends nothing more."""
    first = """
        app.device.sendCommands("G21 G90\\nM3 S1000\\nG1 X60 F600\\nG4 P0.1");
        app.device.waitResponses();
        """
    rest = """
        app.device.sendCommand("M3 S900"); app.device.sendCommands("G1 X0 F601\\nG1 X1");
        app.device.sendCommands(["M4 S900", "G1 Y7"]); app.device.sendRuntimeCommand("~");
        app.device.sendRuntimeCommand("G1 X2 F602\\n"); app.device.restoreParserState();
        """

    def moving(self, script, **options):
        candle = self.scripted(speed=SLOW, **options)
        self.run_script(candle, script)
        candle.wait(lambda: self.wpos(candle)[0] > 5
                    and candle.sim({"get": "spindle"})["spindle"], what="the script's move")
        return candle

    def assertCutOff(self, candle, stop=lambda candle: candle.shop("stop"), then="Stopped",
                     wait=0):
        count, resumes = len(candle.received()), self.bytes(candle).count(RESUME)
        stop(candle)
        self.screen(candle, then)
        where = self.mpos(candle)
        time.sleep(wait)
        self.assertNothingSentAfterStop(candle, count, also=("$$",))
        self.assertEqual(self.bytes(candle).count(RESUME), resumes)
        self.assertPos(self.mpos(candle), where)
        self.assertEqual(candle.sim({"get": "spindle"})["spindle"], 0)

    def assertScriptsWork(self, candle):
        candle.sim({"speed": 10})
        self.run_script(candle, self.first + 'app.device.sendCommands("M5\\nG1 X7 F900");'
                        'for (var i = 0; i < 3; i++) app.device.waitResponses();'
                        'app.device.sendCommand("G1 Y3");')
        candle.wait(lambda: self.wpos(candle)[:2] == [7, 3], 20, "the new script")

    def test_waiting_for_its_moves(self):
        candle = self.moving(self.first + self.rest)
        self.assertCutOff(candle)
        self.assertScriptsWork(candle)
        self.assertNewJobRuns(candle, also=[
            l for l in candle.received() if not l.startswith(("$", "S"))])

    def test_from_the_script_panel(self):
        candle = self.scripted(speed=SLOW)
        self.run_script(candle, "app.window.dockScript.show(); app.window.dockScript.raise();")
        self.run_script(candle, self.first + self.rest, "txtScript", "cmdStart")
        candle.wait(lambda: self.wpos(candle)[0] > 5, what="the script's move")
        self.assertCutOff(candle)
        self.assertScriptsWork(candle)

    def test_a_handler_of_responses_goes_on_afterwards(self):
        # not running when Stop is pressed, and still there when it is over
        candle = self.moving("""
            handler = function(command, index, response) {
                if (command.indexOf("G4") < 0) return;
                for (var i = 0; i < 200000; i++) if (i % 100000 == 0) button.text = command + i;
            };
            app.device.responseReceived.connect(handler);""" + self.first + self.rest)
        self.assertCutOff(candle)
        candle.tool("gcode_send", command="G4 P0.01")
        candle.wait(lambda: "G4 P0.01100000" in candle.tool("ui_tree", filter="cmdTestScript"),
                    5, "the handler to end its loop")
        self.assertScriptsWork(candle)

    def test_that_catches_every_exception(self):
        guarded = "".join(f"try {{ {line}; }} catch (e) {{}}\n"
                          for line in self.rest.split(";") if line.strip())
        candle = self.moving(f"try {{ {self.first} }} catch (e) {{}} finally {{ {guarded} }}")
        self.assertCutOff(candle)
        self.assertScriptsWork(candle)

    def test_that_loops_forever(self):
        candle = self.moving("while (true) { try {" + self.first + "} catch (e) {}"
                             + "try {" + self.rest + "} catch (e) {} }")
        self.assertCutOff(candle)
        self.assertScriptsWork(candle)

    def test_that_waits_in_an_event_loop_of_its_own(self):
        # it has never called the device when Stop is pressed
        candle = self.scripted()
        candle.tool("gcode_send", command="G1 X100 F600", waitMs=0)
        self.run_script(candle, """
            script.importExtension("qt.core");
            for (var i = 0; i < 40; i++) {
                var loop = new QEventLoop(), timer = new QTimer();
                timer.singleShot = true; timer.timeout.connect(function() { loop.quit(); });
                timer.start(100); loop.exec();
            }""" + self.rest)
        time.sleep(1)
        self.assertCutOff(candle, wait=4)
        self.assertScriptsWork(candle)

    def test_with_a_silent_controller(self):
        candle = self.moving(self.first + self.rest)
        candle.sim({"mute": True})
        count, resets = len(candle.received()), self.bytes(candle).count(RESET)
        candle.shop("stop")
        candle.wait(lambda: self.bytes(candle).count(RESET) > resets, what="the reset")
        self.assertNothingSentAfterStop(candle, count)
        candle.sim({"mute": False})
        time.sleep(1)
        candle.shop("stop")
        self.screen(candle, "Locked")
        self.assertNothingSentAfterStop(candle, count, also=("$$",))
        candle.shop("home")
        self.screen(candle, "Ready", 20)
        self.assertScriptsWork(candle)

    def test_and_an_alarm(self):
        for code in (1, 9):                     # without and with a restart
            with self.subTest(code):
                candle = self.moving(self.first + self.rest)
                self.assertCutOff(candle, lambda candle: candle.sim({"alarm": code}), "Alarm")
                candle.shop("home")
                self.screen(candle, "Ready", 20)
                self.assertScriptsWork(candle)

    def test_and_a_reset_from_elsewhere(self):
        candle = self.moving(self.first + self.rest)
        self.assertCutOff(candle, lambda candle: candle.tool("motion_control", action="reset"),
                          "Alarm")           # reset while moving: alarm 3

    def test_started_while_stopping(self):
        candle = self.scripted(job=self.job("G21 G90", "G0 Z5", "G0 X0 Y0", "G0 X200 (far)"),
                             speed=REAL)
        candle.shop("start")
        candle.wait(lambda: self.wpos(candle)[0] > 60, 30, "the middle of the rapid")
        candle.shop("stop")
        count = len(candle.received())
        self.run_script(candle, """
            script.importExtension("qt.core");
            var end = new Date().getTime() + 5000;
            app.device.sendRuntimeCommand("~");
            while (new Date().getTime() < end) QCoreApplication.processEvents();
            """ + self.rest)
        self.screen(candle, "Stopped")
        time.sleep(4)
        self.assertNothingSentAfterStop(candle, count, also=("$$",))
        self.assertNotIn(RESUME, self.bytes(candle))
        self.assertScriptsWork(candle)

    def test_started_before_the_reset_is_answered(self):
        candle = self.scripted()
        candle.sim({"lag": 1})
        resets = self.bytes(candle).count(RESET)
        candle.shop("stop")
        candle.wait(lambda: self.bytes(candle).count(RESET) > resets, what="the reset")
        count = len(candle.received())
        self.run_script(candle, """
            script.importExtension("qt.core");
            var end = new Date().getTime() + 4000;
            while (new Date().getTime() < end) QCoreApplication.processEvents();
            """ + self.rest)
        time.sleep(0.5)
        self.assertNotEqual(candle.shop_state()["screen"], "Stopped")
        candle.sim({"lag": 0})
        self.screen(candle, "Stopped")
        time.sleep(3)
        self.assertNothingSentAfterStop(candle, count, also=("$$",))
        self.assertScriptsWork(candle)

    def test_a_script_inside_a_command(self):
        # it holds up the lines after it, and the start of the file
        wait = ("{script.importExtension('qt.core'); var end = new Date().getTime() + 5000;"
                "while (new Date().getTime() < end) QCoreApplication.processEvents(); '%s'}")
        for commands in (f"M3 S700\n{wait % 'G0 X50'}\nG0 X51",     # from the queue
                         f"{wait % 'G0 X50'}\nG0 X51", wait % ""):  # at once
            with self.subTest(commands):
                candle = self.candle(settings={"useStartCommands": True,
                                               "startCommands": commands})
                candle.click("cmdFileSend")     # shop_action would wait for the script
                candle.wait(lambda: candle.state()["sender"] == "Transferring", what="the start")
                if commands.startswith("M3"):
                    candle.wait(lambda: "M3 S700" in candle.received(), what="the command")
                since = len(self.marks(candle))
                candle.shop("stop")
                self.screen(candle, "Stopped")
                # The file may start before the script ends, when Candle's own $G
                # is answered. So count from the stop itself
                count = self.marks(candle)[since][1]
                time.sleep(5)
                self.assertNothingSentAfterStop(candle, count, also=("$$",))
                self.assertMachineOff(candle)
                # nor does a line wait in the queue for the next answer
                candle.tool("gcode_send", command="G4 P0.01")
                self.assertNothingSentAfterStop(candle, count, also=("$$", "G4 P0.01"))
                self.assertEqual(candle.state()["sender"], "Stopped")

    def test_nothing_changes_in_the_classic_view(self):
        candle = self.scripted(speed=SLOW)
        candle.shop("deactivate")
        self.run_script(candle, self.first + 'app.device.sendCommands("M5\\nG1 X7 F900");')
        candle.wait(lambda: self.wpos(candle)[0] > 5, what="the script's move")
        candle.click("cmdReset")
        candle.wait(lambda: "G1 X7 F900" in candle.received(), what="the rest of the script")


class Offsets(ShopTest):
    def back(self, candle, system="G55", timeout=20):
        """The coordinate system from before is active again, in the controller too."""
        state = candle.wait(lambda: (lambda s: s["screen"] in ("Ready", "Stopped") and s)(
            candle.shop_state()), timeout, "the machine to be ready")

        def active():
            try:
                return f" {system} " in candle.tool("grbl_query", command="$G")
            except ToolError:       # the reset is not answered yet
                return False
        candle.wait(active, 5, system)
        self.assertEqual(candle.shop_state()["coordinateSystem"], system)
        return state

    def in_g55(self, **options):
        candle = self.candle(speed=SLOW, **options)
        candle.tool("gcode_send", commands=["G55", "G92 X1"], waitMs=500)
        return candle

    def error_box(self):
        candle = self.candle(job=self.job("G21 G90 G55", "G0 X5", "G0 X6", "G5 X9"))
        candle.shop("start")
        candle.wait(candle.message_boxes, 30, "the error message")
        candle.wait(lambda: candle.sim({"get": "state"})["state"] == "Hold:0", what="the hold")
        return candle

    def test_abort_in_the_error_message(self):
        candle = self.error_box()
        resets = self.bytes(candle).count(RESET)
        candle.dismiss("Abort")
        candle.wait(lambda: self.bytes(candle).count(RESET) > resets, what="the reset")
        # Candle hears nothing while the box is open, so it may want homing
        candle.wait(lambda: candle.shop_state()["screen"] in ("Ready", "Locked"), what="an answer")
        candle.shop("unlock")
        self.back(candle)

    def test_stop_and_then_abort_in_the_error_message(self):
        for button in ("Abort", "Ignore"):
            with self.subTest(button):
                candle = self.error_box()
                resumes = self.bytes(candle).count(RESUME)
                candle.shop("stop")
                candle.wait(lambda: "G55" in candle.received(), what="G55")
                time.sleep(1)
                candle.dismiss(button)
                time.sleep(1)
                self.assertTrue(self.back(candle)["homed"])
                self.assertEqual(self.bytes(candle).count(RESUME), resumes)

    def test_reset_from_elsewhere(self):
        candle = self.in_g55()
        resets = self.bytes(candle).count(RESET)
        candle.click("cmdReset")
        candle.wait(lambda: self.bytes(candle).count(RESET) > resets, what="the reset")
        self.assertEqual(self.back(candle)["notice"], G92_NOTICE)

    def test_the_emergency_button(self):
        candle = self.in_g55(binary=install_with_plugin())
        candle.tool("gcode_send", command="G1 X50 F300", waitMs=0)
        candle.wait(lambda: candle.sim({"get": "state"})["state"] == "Run", what="the move")
        self.run_script(candle, "app.device.sendRuntimeCommand(String.fromCharCode(24));")
        candle.wait(lambda: not candle.shop_state()["homed"], what="the alarm")
        candle.shop("home")
        self.assertEqual(self.back(candle)["notice"], G92_NOTICE)

    def test_the_emergency_button_at_rest(self):
        candle = self.in_g55(binary=install_with_plugin())
        self.run_script(candle, "app.device.sendRuntimeCommand(String.fromCharCode(24));")
        # locked, unless the last reset is so recent that this could be its answer
        candle.wait(lambda: candle.shop_state()["notice"], what="the reset")
        candle.shop("unlock")
        self.assertEqual(self.back(candle)["notice"], G92_NOTICE)

    def test_a_restart_and_home(self):
        candle = self.in_g55()
        candle.sim({"restart": True})
        self.assertEqual(self.screen(candle, "Locked")["notice"], G92_NOTICE)
        candle.shop("home")
        self.back(candle)

    def test_a_restart_right_after_a_stop(self):
        candle = self.in_g55()
        candle.shop("stop")
        candle.wait(lambda: candle.received().count("G55") == 2, what="G55")
        candle.sim({"restart": True})
        self.assertFalse(self.screen(candle, "Locked")["homed"])
        candle.shop("unlock")
        self.back(candle)

    def test_a_new_connection(self):
        candle = self.in_g55()
        candle.sim({"disconnect": True})
        self.screen(candle, "Disconnected")
        candle.wait(lambda: candle.shop_state()["screen"] in ("Alarm", "Locked"), 20, "an answer")
        time.sleep(1.5)
        self.assertEqual(candle.shop_state()["notice"], G92_NOTICE)
        candle.shop("home")
        self.back(candle)

    def test_a_reset_before_the_coordinate_system_is_confirmed(self):
        candle = self.in_g55()
        candle.sim({"lag": 0.3})
        candle.shop("stop")
        candle.wait(lambda: candle.received().count("G55") == 2, what="G55")
        candle.click("cmdReset")
        candle.wait(lambda: self.bytes(candle).count(RESET) == 3, what="the reset")
        candle.sim({"lag": 0})
        self.back(candle)

    def test_refused(self):
        candle = self.in_g55()
        candle.sim({"error_on": "G55"})
        candle.shop("stop")
        state = self.screen(candle, "Stopped")
        self.assertEqual(state["coordinateSystem"], "G54")
        self.assertIn("The coordinate system is G54 now.", state["notice"])

    def restarted_in_g55(self, **options):
        candle = self.in_g55(**options)
        candle.sim({"restart": True})
        self.screen(candle, "Locked")
        time.sleep(3.5)             # Candle's own queries
        return candle, len(candle.received())

    def test_another_one_chosen_before_it_is_restored(self):
        for lines in (["$X", "G4 P1", "G56"], ["$X", "G4 P1", "g90 g56 (x)"],
                      ["$X"] + ["G4 P0.1 (" + "x" * 30 + ")"] * 8 + ["G56"]):     # in Candle's queue
            with self.subTest(lines[-1], count=len(lines)):
                candle, count = self.restarted_in_g55()
                candle.tool("gcode_send", commands=lines, waitMs=0)
                candle.wait(lambda: lines[-1] in candle.received()[count:], 15, "the last line")
                time.sleep(2.5)
                self.back(candle, "G56")
                self.assertNotIn("G55", candle.received()[count:])

    def test_another_one_chosen_while_it_is_restored(self):
        candle, count = self.restarted_in_g55()
        candle.sim({"lag": 0.5})
        candle.tool("gcode_send", command="$X", waitMs=0)
        candle.wait(lambda: "G55" in candle.received()[count:], what="G55")
        candle.tool("gcode_send", command="G56", waitMs=0)
        candle.sim({"lag": 0})
        time.sleep(2)
        self.back(candle, "G56")
        self.assertEqual(candle.received()[count:].count("G55"), 1)

    def test_another_one_chosen_by_a_script(self):
        # sendRuntimeCommand goes past Candle's lists
        candle, count = self.restarted_in_g55(binary=install_with_plugin())
        self.run_script(candle, "app.device.sendCommands('$X\\nG4 P1');"
                                "app.device.sendRuntimeCommand('G56\\n');")
        time.sleep(3)
        self.back(candle, "G56")
        self.assertNotIn("G55", candle.received()[count:])

    def test_another_one_chosen_and_then_a_stop(self):
        candle, count = self.restarted_in_g55()
        candle.tool("gcode_send", commands=["$X", "G4 P5", "G56"], waitMs=0)
        candle.wait(lambda: candle.shop_state()["screen"] != "Locked", 4, "$X")
        candle.shop("stop")                     # sent, but not read yet
        self.back(candle, "G56")
        self.assertNotIn("G55", candle.received()[count:])

    def test_another_one_refused(self):
        candle, _ = self.restarted_in_g55()
        candle.sim({"error_on": "G56"})
        candle.tool("gcode_send", commands=["$X", "G4 P1", "G56"], waitMs=0)
        self.back(candle)

    def test_check_mode_changes_nothing(self):
        candle = self.candle(job="g55.nc")
        candle.click("cmdCheck")
        candle.wait(lambda: candle.state()["device"] == "Check", what="check mode")
        candle.shop("start")
        candle.click("cmdFileSend")
        candle.wait(candle.message_boxes, 30, "the end of the check")
        candle.dismiss()
        candle.click("cmdCheck")
        self.back(candle, "G54")
        self.assertFalse([l for l in candle.received() if "G92" in l])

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
        candle = self.candle(settings=self.held)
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

    def test_leaving_check_mode_right_after_a_move(self):
        # which was only checked: the machine has not moved
        for active in (True, False):
            with self.subTest(active=active):
                candle = self.candle()
                if not active:
                    candle.shop("deactivate")
                candle.click("cmdCheck")
                candle.wait(lambda: candle.state()["device"] == "Check", what="check mode")
                candle.sim({"lag": 0.4})
                candle.tool("gcode_send", command="G1 X50 F300", waitMs=0)
                candle.click("cmdCheck")
                time.sleep(0.2)
                candle.sim({"lag": 0})
                candle.wait(lambda: candle.state()["device"] == "Idle", what="the reset")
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
