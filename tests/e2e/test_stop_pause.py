"""Stop, Pause, homing and alarms of the shop view, without the view itself.

The controller is called through the shop_action tool. What happened is judged
by the simulated machine: where it is, and the bytes and lines it received.

Run: python3 -m unittest discover tests/e2e -p test_stop_pause.py
"""

import functools
import os
import re
import shutil
import signal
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
    def candle(self, job="small.nc", prepare=True, speed=10, active=True, **options):
        candle = Candle(job=job, **options)
        candle.__enter__()
        self.addCleanup(candle.__exit__, None, None, None)
        if prepare:
            candle.prepare()
        candle.sim({"speed": speed})
        if active:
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

    def jogs(self, candle):
        return [line for line in candle.received() if line.startswith("$J")]

    def assertMachineOff(self, candle):
        self.assertEqual(candle.sim({"get": "state"})["state"], "Idle")
        self.assertEqual(candle.sim({"get": "spindle"})["spindle"], 0)
        self.assertIn(" M5 ", candle.tool("grbl_query", command="$G"))

    def finished(self, candle, timeout=30):
        """The shop view says that the job is done, without a message box."""
        candle.wait(lambda: candle.shop_state()["message"].startswith("Job done."), timeout,
                    "the job to finish")
        self.assertEqual(candle.message_boxes(), [])

    def panel(self, candle, name, timeout=30):
        """Wait for something that is said or asked over the 3D view."""
        return candle.wait(lambda: (lambda s: s["panel"] == name and s)(candle.shop_state()),
                           timeout, f"the panel {name!r}")

    def assertNewJobRuns(self, candle, job="small.nc", also=()):
        candle.sim({"speed": 10})
        candle.load(job)
        candle.shop("start")
        self.finished(candle)
        self.assertEqual(candle.program_lines(also=also), file_lines(job_path(job)))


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

    def test_while_candle_is_busy(self):
        """Drawing may take seconds. Meanwhile Candle reads no report, which does not mean
        that the machine sent none."""
        candle = self.candle(speed=SLOW)
        for _ in range(3):
            candle.shop("start")
            self.cutting(candle)
            since = len(self.marks(candle))
            candle.sim({"speed": 0})            # it brakes only when Candle is busy
            candle.shop("stop")
            candle.wait(lambda: HOLD in self.bytes(candle)[since:], what="the hold")
            candle._candle.send_signal(signal.SIGSTOP)
            try:
                candle.sim({"speed": SLOW})
                time.sleep(3)
            finally:
                candle._candle.send_signal(signal.SIGCONT)
            self.assertStoppedCleanly(candle, since)
            candle.wait(lambda: "start" in candle.shop_state()["may"], what="start")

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
        self.assertEqual(candle.shop_state()["message"], "")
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
        self.finished(candle)

    def test_during_a_tool_change(self):
        candle = self.candle(job="toolchange.nc", sim_args=("--accept-m6",), settings={
            "toolChangePause": True, "toolChangeUseCommands": True,
            "toolChangeUseCommandsConfirm": False, "toolChangeCommands": "G0 Z9"})
        candle.shop("start")
        self.screen(candle, "ChangingTool")
        candle.wait(lambda: "G0 Z9" in candle.received(), what="the tool change commands")
        since = len(self.marks(candle))
        candle.shop("stop")
        self.assertStoppedCleanly(candle, since)
        self.assertNewJobRuns(candle)

    def test_while_it_asks_for_the_tool_change_commands(self):
        candle = self.candle(job="toolchange.nc", sim_args=("--accept-m6",), settings={
            "toolChangePause": True, "toolChangeUseCommands": True,
            "toolChangeUseCommandsConfirm": True, "toolChangeCommands": "G0 Z9"})
        candle.shop("start")
        self.panel(candle, "ToolCommands")
        since = len(self.marks(candle))
        candle.shop("stop")
        self.assertStoppedCleanly(candle, since)
        self.assertNotIn("G0 Z9", candle.received())
        self.assertEqual(candle.state()["sender"], "Stopped")
        self.assertNewJobRuns(candle)

    def test_with_the_error_message_open(self):
        candle = self.candle(job=self.job("G21 G90", "G0 X5", "G0 X6", "G5 X9"),
                             settings=self.end)
        candle.shop("start")
        self.panel(candle, "Error")
        count = len(candle.received())
        candle.shop("stop")
        self.assertTrue(self.screen(candle, "Stopped")["homed"])
        self.assertNothingSentAfterStop(candle, count)
        self.assertEqual(candle.shop_state()["message"], "")    # no "Job done"
        self.assertMachineOff(candle)
        self.assertNewJobRuns(candle, also=("G0 Z7",))


class Jogs(ShopTest):
    """The classic jog buttons and keys while the shop view is open, and after it.

    Open, they send nothing. Closed again, only a fresh press jogs.
    """

    KEYS = {"cmdXPlus": "KP_6", "cmdXMinus": "KP_4", "cmdYPlus": "KP_8", "cmdYMinus": "KP_2"}
    CONTINUOUS = 0
    STEP = 6            # 100 mm
    LET_GO = 3          # seconds without a key event, and Candle takes none for held

    # What happens between opening the shop view and letting go of the button or key
    STEPS = {"close": ("close",),
             "focus_click_close": ("focus", "click", "close"),
             "focus_key_close": ("focus", "other_key", "close"),
             "close_focus_click": ("close", "focus", "click"),
             "close_focus_key": ("close", "focus", "other_key")}

    def jogging(self, mode, keys=False, active=False, speed=SLOW, **options):
        candle = self.candle(settings={"jogStep": mode, "jogFeed": 3, "shortcuts": JOG_KEYS},
                             active=active, **options)
        self.to_the_middle(candle)
        candle.sim({"speed": speed})
        self.x = XInput(candle)
        self.addCleanup(self.x.__exit__)
        self.x.focus()
        self.x.key("Num_Lock", True)
        self.x.key("Num_Lock", False)
        self.keys = keys
        if keys:
            self.tick(candle)
            time.sleep(0.3)
        return candle

    def to_the_middle(self, candle):
        """Away from the ends of travel."""
        candle.tool("gcode_send", command="G53 G0 X150 Y100", waitMs=0)
        candle.wait(lambda: self.mpos(candle)[:2] == [150, 100], what="the middle")

    def tick(self, candle):
        candle.tool("ui_set", objectName="chkKeyboardControl", value=True)

    def ticked(self, candle):
        return candle._widget("chkKeyboardControl")["checked"]

    def push(self, candle, button):
        if self.keys:
            self.x.key(self.KEYS[button], True)
        else:
            self.x.point(button)
            self.x.button(True)

    def let_go(self, button):
        if self.keys:
            self.x.key(self.KEYS[button], False)
        else:
            self.x.button(False)

    def at_rest(self, candle):
        candle.wait(lambda: candle.sim({"get": "state"})["state"] == "Idle", 10, "the jog to end")

    def hold(self, candle, button="cmdXPlus"):
        jogs = len(self.jogs(candle))
        self.push(candle, button)
        candle.wait(lambda: len(self.jogs(candle)) > jogs, what="the jog line")
        candle.wait(lambda: candle.state()["device"] == "Jog", what="a report")
        return jogs + 1

    def assertNoJog(self, candle, jogs, seconds=0.5):
        time.sleep(seconds)
        self.assertEqual(self.jogs(candle)[jogs:], [])
        self.at_rest(candle)
        where = self.mpos(candle)
        time.sleep(0.1)
        self.assertPos(self.mpos(candle), where)

    def assertFreshPressJogs(self, candle, jogs, button="cmdXMinus", way=r"X-\d\S*Y0\.000"):
        """One jog the right way, which ends with the release (a step: by itself)."""
        self.assertNoJog(candle, jogs)
        if self.keys:
            time.sleep(self.LET_GO)
        self.hold(candle, button)
        self.assertRegex(self.jogs(candle)[jogs], way)
        self.let_go(button)
        self.assertNoJog(candle, jogs + 1)

    def still_held(self, button="cmdXPlus", real=False):
        """What a button or key that stays down goes on doing."""
        if not self.keys:
            # Within the button first: outside Candle may start to drag the panel
            for dx in (5, 0, 60, 0):
                self.x.point(button, dx=dx)
                time.sleep(0.1)
        elif real:
            time.sleep(3)
        else:
            for gap in (0.3, 0.01, 0.3):        # Qt takes most of these for real presses
                self.x.repeat(self.KEYS[button], gap)

    def step(self, candle, name):
        if name == "close":
            candle.shop("deactivate")
        elif name == "focus":
            self.x.focus_elsewhere()
            time.sleep(0.5)
            self.x.focus()
        elif name == "other_key" or not self.keys:      # the mouse button is down already
            self.x.key("Shift", True)
            self.x.key("Shift", False)
        else:
            self.x.point("txtConsole")
            self.x.button(True)
            self.x.button(False)

    def held_through(self, mode, keys, how, steps, real=False):
        """Held since before the shop view was opened, and let go after it was closed."""
        candle = self.jogging(mode, keys)
        if not real:
            self.x.no_repeats()
        jogs = self.hold(candle)
        candle.shop("activate")
        if how == "stop":
            candle.shop("stop")
            self.screen(candle, "Stopped")
        elif how == "alarm":
            candle.sim({"alarm": 1})
            self.screen(candle, "Alarm")
            candle.shop("unlock")
            self.screen(candle, "Ready")
        for step in steps:
            self.step(candle, step)
            if real:
                self.still_held(real=True)
                self.assertNoJog(candle, jogs)
        self.still_held(real=real)
        self.assertNoJog(candle, jogs)
        if keys:
            self.tick(candle)
            self.still_held(real=real)
            self.assertNoJog(candle, jogs)
        self.let_go("cmdXPlus")
        self.assertNoJog(candle, jogs, 1)       # nor back the other way
        candle.sim({"speed": 10})
        self.assertFreshPressJogs(candle, jogs)
        self.assertFreshPressJogs(candle, jogs + 1, "cmdXPlus", r"X\d\S*Y0\.000")

    # --- while the shop view is open

    def pressed_while_open(self, mode, keys):
        candle = self.jogging(mode, keys, active=True)
        self.x.no_repeats()
        for end in ("release", "stop", "cmdStop", "close"):
            self.push(candle, "cmdXPlus")
            self.still_held()
            self.assertNoJog(candle, 0)
            if end == "stop":
                candle.shop("stop")
                self.screen(candle, "Stopped")
            elif end == "cmdStop":
                candle.click("cmdStop")
            elif end == "close":
                candle.shop("deactivate")
            self.still_held()
            self.assertNoJog(candle, 0)
            self.let_go("cmdXPlus")
            self.assertNoJog(candle, 0)
        if keys:
            self.tick(candle)
        self.assertFreshPressJogs(candle, 0)

    def test_step_changed_while_open(self):
        # the buttons are down and the other way of jogging starts to look at them
        for mode, other in ((self.CONTINUOUS, "10"), (self.STEP, "Continuously")):
            with self.subTest(mode):
                candle = self.jogging(mode, active=True)
                self.push(candle, "cmdXPlus")
                candle.tool("ui_set", objectName="cboJogStep", value=other)
                self.assertNoJog(candle, 0)
                candle.shop("deactivate")
                self.assertNoJog(candle, 0)
                self.let_go("cmdXPlus")
                self.assertFreshPressJogs(candle, 0)

    # --- opening it while a jog is under way

    def test_two_keys_held_through(self):
        for mode in (self.CONTINUOUS, self.STEP):
            with self.subTest(mode):
                candle = self.jogging(mode, keys=True)
                self.x.no_repeats()
                self.hold(candle)
                self.push(candle, "cmdYPlus")
                candle.wait(lambda: len(self.jogs(candle)) == 2, what="the second jog")
                candle.shop("activate")
                self.assertNoJog(candle, 2)
                candle.shop("deactivate")
                self.tick(candle)
                for button in ("cmdXPlus", "cmdYPlus"):
                    self.let_go(button)
                    self.assertNoJog(candle, 2)
                self.assertFreshPressJogs(candle, 2)

    def test_a_long_time_in_another_window(self):
        # which gets the repeats of the held key, so Candle hears nothing of it
        for mode in (self.CONTINUOUS, self.STEP):
            with self.subTest(mode):
                candle = self.jogging(mode, keys=True)
                self.hold(candle)
                candle.shop("activate")
                candle.shop("deactivate")
                self.tick(candle)
                self.x.focus_elsewhere()
                time.sleep(self.LET_GO + 1)
                self.x.focus()
                self.assertNoJog(candle, 1, self.LET_GO + 1)
                self.let_go("cmdXPlus")
                self.assertNoJog(candle, 1)
                self.assertFreshPressJogs(candle, 1)

    def test_opened_after_a_step_was_let_go(self):
        # nothing is held any more, but the machine still moves
        candle = self.jogging(self.STEP)
        self.hold(candle)
        self.let_go("cmdXPlus")
        candle.shop("activate")
        self.assertNoJog(candle, 1)
        self.assertLess(self.mpos(candle)[0], 240)      # and not 250
        candle.shop("deactivate")
        self.assertFreshPressJogs(candle, 1)

    def test_opened_before_the_controller_read_the_jog(self):
        # a jog cancel overtakes the lines that wait to be read
        for mode, held in ((self.CONTINUOUS, True), (self.STEP, True), (self.STEP, False)):
            with self.subTest(mode=mode, held=held):
                candle = self.jogging(mode)
                candle.tool("gcode_send", command="G4 P4", waitMs=0)
                self.push(candle, "cmdXPlus")
                candle.wait(lambda: self.jogs(candle), what="the jog line")
                if not held:
                    self.let_go("cmdXPlus")
                self.assertEqual(candle.sim({"get": "state"})["state"], "Idle")
                candle.shop("activate")
                time.sleep(2.5)                     # the G4 is over
                self.assertNoJog(candle, 1)
                self.assertLess(self.mpos(candle)[0], 200)

    def test_opened_with_steps_in_the_queue(self):
        candle = self.jogging(5)            # 10 mm
        candle.tool("gcode_send", command="G4 P10", waitMs=0)
        for _ in range(8):                  # more than the controller has room for
            candle.press("cmdXPlus")
            candle.release("cmdXPlus")
        jogs = len(self.jogs(candle))
        self.assertLess(jogs, 8)
        candle.shop("activate")
        time.sleep(5.5)                     # the G4 is over
        self.assertNoJog(candle, jogs)
        self.assertLess(self.mpos(candle)[0], 200)
        self.assertNewJobRuns(candle, also=self.jogs(candle))

    def test_opened_while_it_changes_direction(self):
        # Candle waits for the first jog to end, to start the second
        for closed in (False, True):
            with self.subTest(closed=closed):
                candle = self.jogging(self.CONTINUOUS)
                candle.press("cmdXPlus")
                candle.wait(lambda: self.jogs(candle), what="the jog")
                candle.wait(lambda: candle.state()["device"] == "Jog", what="a report")
                cancels = self.bytes(candle).count(JOG_CANCEL)
                candle.sim({"lag": 0.5})
                candle.release("cmdXPlus")
                candle.press("cmdYPlus")
                candle.wait(lambda: self.bytes(candle).count(JOG_CANCEL) > cancels,
                            what="the cancel")
                candle.shop("activate")
                if closed:
                    candle.shop("deactivate")
                time.sleep(1)
                candle.sim({"lag": 0})
                self.assertNoJog(candle, 1, 1)
                if not closed:
                    candle.shop("deactivate")
                self.assertFreshPressJogs(candle, 1)

    def test_stop_right_after_opening(self):
        for mode in (self.CONTINUOUS, self.STEP):
            with self.subTest(mode):
                candle = self.jogging(mode)
                self.hold(candle)
                candle.shop("activate")
                candle.shop("stop")
                self.assertTrue(self.screen(candle, "Stopped")["homed"])
                self.assertNoJog(candle, 1)
                self.assertLess(self.mpos(candle)[0], 240)
                self.let_go("cmdXPlus")
                self.assertNoJog(candle, 1)
                self.assertNewJobRuns(candle, also=self.jogs(candle))

    def test_opened_after_an_alarm_during_a_jog(self):
        # the first with a jog line that the controller never answers
        for unread in (True, False):
            with self.subTest(unread=unread):
                candle = self.jogging(self.CONTINUOUS)
                if unread:
                    candle.tool("gcode_send", command="G4 P4", waitMs=0)
                    self.push(candle, "cmdXPlus")
                    candle.wait(lambda: self.jogs(candle), what="the jog line")
                else:
                    self.hold(candle)
                candle.sim({"alarm": 1})
                candle.wait(lambda: candle.shop_state()["alarm"] == 1, what="the alarm")
                jogs = len(self.jogs(candle))
                candle.shop("activate")
                self.screen(candle, "Alarm")
                candle.shop("unlock")
                self.screen(candle, "Ready")
                time.sleep(0.5)
                cancels = self.bytes(candle).count(JOG_CANCEL)
                self.assertNoJog(candle, jogs, 1)
                self.assertEqual(self.bytes(candle).count(JOG_CANCEL), cancels)     # it is over
                candle.shop("deactivate")
                self.let_go("cmdXPlus")
                self.assertFreshPressJogs(candle, jogs)

    # --- keyboard control

    def test_keyboard_control_stays_off(self):
        candle = self.jogging(self.CONTINUOUS, keys=True)
        candle.shop("activate")
        self.assertFalse(self.ticked(candle))
        self.tick(candle)
        self.assertFalse(self.ticked(candle))
        self.assertNewJobRuns(candle)           # Candle restores it after a job
        self.x.focus()                          # was in the message box
        self.assertFalse(self.ticked(candle))
        self.to_the_middle(candle)
        candle.sim({"speed": SLOW})
        candle.shop("deactivate")
        self.assertFalse(self.ticked(candle))
        self.x.key("KP_6", True)
        self.x.key("KP_6", False)
        self.assertNoJog(candle, 0)
        self.assertFalse(self.ticked(candle))
        self.tick(candle)
        self.assertTrue(self.ticked(candle))
        self.assertFreshPressJogs(candle, 0)
        self.hold(candle)                       # and from then on without a wait
        self.let_go("cmdXPlus")
        self.assertNoJog(candle, 2)

    def test_opened_during_a_job_of_the_classic_view(self):
        for closed in (False, True):
            with self.subTest(closed=closed):
                candle = self.jogging(self.CONTINUOUS, keys=True)
                candle.click("cmdFileSend")
                candle.shop("activate")
                if closed:
                    candle.shop("deactivate")
                self.assertNotEqual(candle.state()["sender"], "Stopped")
                candle.sim({"speed": 10})
                if closed:
                    candle.wait(candle.message_boxes, 30, "the job to finish")
                    candle.dismiss()            # Candle switches it on again here
                else:
                    self.finished(candle)
                self.assertFalse(self.ticked(candle))
                if not closed:
                    candle.shop("deactivate")
                    self.assertFalse(self.ticked(candle))

    def saved_keyboard_control(self, candle):
        """Close Candle as the user does, and look into its settings."""
        candle.trigger("actFileExit")
        candle._candle.wait(10)
        with open(os.path.join(candle.dir, "xdg_config_home", "Candle", "Candle.conf"),
                  encoding="latin-1") as f:
            text = re.sub(r"\\(?:x([0-9a-f]{1,2})|(.))",
                          lambda m: chr(int(m[1], 16)) if m[1] else {"0": "\0"}.get(m[2], m[2]),
                          f.read())
        values = re.findall("keyboardControl".encode("utf-16-be").decode("latin-1")
                            + "\0\0\0\1\0(.)", text, re.S)      # a QVariant of a bool
        self.assertEqual(len(values), 1)
        return values[0] == "\1"

    def test_the_choice_for_the_next_start_is_kept(self):
        def nothing(candle): pass

        def close(candle): candle.shop("deactivate")

        def untick(candle):
            close(candle)
            self.tick(candle)
            candle.tool("ui_set", objectName="chkKeyboardControl", value=False)

        for before, then, saved in ((True, nothing, True), (True, close, True),
                                    (True, untick, False), (False, nothing, False),
                                    (False, self.tick, False)):
            with self.subTest(before=before, then=then.__name__):
                candle = self.jogging(self.CONTINUOUS, keys=before)
                candle.shop("activate")
                then(candle)
                self.assertEqual(self.saved_keyboard_control(candle), saved)

    def test_the_choice_is_kept_after_an_alarm_during_a_job(self):
        # opening the view ends the job, and then Candle would switch it on again
        for before in (True, False):
            with self.subTest(before=before):
                candle = self.jogging(self.CONTINUOUS, keys=before)
                candle.click("cmdFileSend")
                candle.wait(lambda: candle.sim({"get": "state"})["state"] == "Run", what="the job")
                candle.sim({"alarm": 1})
                candle.wait(lambda: candle.shop_state()["alarm"] == 1, what="the alarm")
                self.assertNotEqual(candle.state()["sender"], "Stopped")
                candle.shop("activate")
                self.screen(candle, "Alarm")
                self.assertEqual(candle.state()["sender"], "Stopped")
                self.assertFalse(self.ticked(candle))
                self.assertEqual(self.saved_keyboard_control(candle), before)

    def test_the_space_bar_held_on_a_jog_button(self):
        candle = self.jogging(self.CONTINUOUS)
        self.x.no_repeats()
        for _ in range(2):                      # folds the panel and unfolds it
            self.x.point("grpJog", corner=(8, 8))
            self.x.button(True)
            self.x.button(False)
            time.sleep(0.3)
        for _ in range(2):
            self.x.key("Tab", True)
            self.x.key("Tab", False)
        self.x.key("space", True)
        candle.wait(lambda: self.jogs(candle), what="the jog")
        self.assertRegex(self.jogs(candle)[0], r"X\d\S*Y0\.000")
        candle.shop("activate")
        self.x.repeat("space", 0.3)
        self.assertNoJog(candle, 1)
        candle.shop("deactivate")
        for gap in (0.3, 0.01, 0.3):
            self.x.repeat("space", gap)
            self.assertNoJog(candle, 1)
        self.x.key("space", False)
        self.assertNoJog(candle, 1, self.LET_GO)
        time.sleep(1)       # Qt takes a release and a press that it reads together for a repeat
        self.x.key("space", True)
        candle.wait(lambda: len(self.jogs(candle)) == 2, what="a jog")
        self.x.key("space", False)
        self.assertNoJog(candle, 2)

    # --- the shop view was never opened

    def test_the_classic_view_is_left_as_it_was(self):
        # its own Stop and a release start a jog the other way; not decided yet
        candle = self.jogging(self.CONTINUOUS)
        self.hold(candle)
        candle.click("cmdStop")
        self.assertNoJog(candle, 1)
        self.let_go("cmdXPlus")
        candle.wait(lambda: len(self.jogs(candle)) == 2, what="the jog back")
        self.assertRegex(self.jogs(candle)[1], r"X-\d\S*Y0\.000")

    def test_a_held_key_in_the_classic_view(self):
        # jogs as soon as keyboard control is on, and is not waited for
        candle = self.jogging(self.STEP)
        self.keys = True
        self.x.no_repeats()
        self.x.key("KP_6", True)
        self.assertNoJog(candle, 0)
        self.tick(candle)
        self.x.repeat("KP_6", 0.3)
        candle.wait(lambda: self.jogs(candle), what="the jog")

    def test_two_steps_and_a_release(self):
        # a release steps what is left
        candle = self.jogging(4)                # 5 mm
        candle.press("cmdXPlus")
        candle.press("cmdYPlus")
        candle.release("cmdXPlus")
        candle.wait(lambda: len(self.jogs(candle)) == 3, what="the third step")
        candle.release("cmdYPlus")
        time.sleep(0.5)
        self.assertEqual([re.sub("Z.*", "", l) for l in self.jogs(candle)], [
            "$J=G21G91X5.000Y0.000", "$J=G21G91X5.000Y5.000", "$J=G21G91X0.000Y5.000"])


def _add_jog_tests():
    def add(name, method, *args, **options):
        def test(self):
            getattr(self, method)(*args, **options)
        test.__name__ = f"test_{name}"
        setattr(Jogs, test.__name__, test)

    for mode_name, mode in (("continuous", Jogs.CONTINUOUS), ("step", Jogs.STEP)):
        for keys in (False, True):
            name = f"{mode_name}_{'keys' if keys else 'mouse'}"
            add(f"{name}_pressed_while_open", "pressed_while_open", mode, keys)
            for order, steps in Jogs.STEPS.items():
                for how in ("open", "stop", "alarm"):
                    add(f"{name}_held_{how}_{order}", "held_through", mode, keys, how, steps)
        for order, steps in Jogs.STEPS.items():     # as the X server itself repeats
            add(f"{mode_name}_repeats_held_stop_{order}", "held_through", mode, True, "stop",
                steps, real=True)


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

    def test_stop_in_the_error_message(self):
        candle = self.candle(job=self.job("G21 G90 G55", "G0 X5", "G0 X6", "G5 X9"))
        candle.shop("start")
        self.panel(candle, "Error")
        candle.wait(lambda: candle.sim({"get": "state"})["state"] == "Hold:0", what="the hold")
        resumes = self.bytes(candle).count(RESUME)
        candle.shop("stop")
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
        self.finished(candle)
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
        self.finished(candle, 90)
        self.assertEqual(candle.sim({"get": "state"})["state"], "Idle")
        self.assertEqual(candle.program_lines(), file_lines(job_path(job)))
        state = self.screen(candle, "Ready")
        self.assertTrue(state["homed"])
        self.assertNotIn(RESET, self.bytes(candle)[1:])     # only the one on connecting

    def paused(self, candle):
        candle.shop("pause")
        self.screen(candle, "Paused")
        where, count, sent = self.mpos(candle), len(candle.received()), len(candle.program_lines())
        time.sleep(1)
        self.assertEqual(candle.sim({"get": "state"})["state"], "Hold:0")
        self.assertPos(self.mpos(candle), where)
        # sending stopped too, but for Candle's own $G
        self.assertEqual(len(candle.program_lines()), sent, f"received since then: {candle.received()[count:]}")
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
        self.assertEqual(candle.shop_state()["message"], "")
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
                self.finished(candle, 5)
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
        self.assertEqual(candle.shop_state()["message"], "")
        self.finish(candle, job)

    def test_a_job_without_moves_ends(self):
        candle = self.candle(job=self.job("G21 G90 (nothing else)"))
        candle.shop("start")
        self.finished(candle, 5)

    def test_a_short_job_is_not_done_before_the_machine_is(self):
        # every line is answered before Candle hears of the first move
        job = self.job("G21 G90", "G1 X30 F400")
        candle = self.candle(job=job, speed=SLOW)
        candle.shop("start")
        candle.wait(lambda: self.wpos(candle)[0] > 3, what="the move")
        self.assertEqual(candle.shop_state()["message"], "")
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


class DoorAndSleep(ShopTest):
    """States that stock Grbl has, but most 3018 never show."""

    def cut(self, **options):
        candle = self.candle(speed=SLOW, shop=True, **options)
        candle.shop("start")
        self.cutting(candle)
        return candle

    def door(self, candle, is_open):
        candle.sim({"door": is_open})
        state = "Door:1" if is_open else "Door:0"
        candle.wait(lambda: candle.sim({"get": "state"})["state"] == state, what=state)
        time.sleep(0.5)         # for a report

    def test_the_door(self):
        candle = self.cut()
        self.door(candle, True)
        self.assertEqual(self.screen(candle, "Paused")["homed"], True)
        self.assertEqual(candle.text("shopState"), "Door open")
        self.assertNotIn("resume", candle.shop_state()["may"])      # Grbl ignores it
        candle.shop("resume")
        self.assertNotIn(RESUME, self.bytes(candle))
        self.door(candle, False)
        self.assertEqual(candle.text("shopState"), "Paused")
        self.assertEqual(candle.sim({"get": "state"})["state"], "Door:0")
        candle.shop("resume")
        self.screen(candle, "Cutting")
        candle.sim({"speed": 20})
        self.finished(candle)
        self.assertEqual(candle.program_lines(), file_lines(job_path("small.nc")))

    def test_stop_with_the_door_open(self):
        """The machine stands, so its position is not lost."""
        for still_open in True, False:
            with self.subTest(still_open=still_open):
                candle = self.cut()
                self.door(candle, True)
                if not still_open:
                    self.door(candle, False)
                since = len(self.marks(candle))
                candle.shop("stop")
                candle.wait(lambda: RESET in self.bytes(candle)[since:], 2, "the reset")
                if still_open:
                    self.door(candle, False)
                    candle.wait(lambda: "resume" in candle.shop_state()["may"], what="Resume")
                    candle.shop("resume")
                self.assertTrue(self.screen(candle, "Stopped")["homed"])
                self.assertEqual(candle.sim({"get": "state"})["state"], "Idle")
                self.assertNewJobRuns(candle)

    def test_stop_while_the_door_opens(self):
        candle = self.cut(sim_args=("--set", "120=2", "--set", "121=2"))
        since = len(self.marks(candle))
        candle.sim({"door": True})
        candle.shop("stop")
        candle.wait(lambda: RESET in self.bytes(candle)[since:], 15, "the reset")
        self.door(candle, False)
        candle.wait(lambda: "resume" in candle.shop_state()["may"], what="Resume")
        candle.shop("resume")
        self.assertTrue(self.screen(candle, "Stopped")["homed"])

    def test_sleep(self):
        candle = self.candle()
        candle.tool("gcode_send", command="$SLP", waitMs=0)
        self.assertFalse(self.screen(candle, "Locked")["homed"])
        candle.shop("home")
        self.assertTrue(self.screen(candle, "Ready", 20)["homed"])
        self.assertNewJobRuns(candle, also=("$H",))

    def test_laser_mode(self):
        candle = self.cut(sim_args=("--set", "32=1"))
        candle.shop("pause")
        self.screen(candle, "Paused")
        self.assertEqual(candle.sim({"get": "spindle"})["spindle"], 0)
        candle.shop("resume")
        self.screen(candle, "Cutting")
        candle.wait(lambda: candle.sim({"get": "state"})["state"] == "Run", what="the machine to go on")
        since = len(self.marks(candle))
        candle.shop("stop")
        self.assertStoppedCleanly(candle, since)
        self.assertNewJobRuns(candle)


class SdCard(ShopTest):
    LINES = ["G21 G90", "G0 Z5", "M3 S1001", "G1 X60 F600", "M0", "G1 X0 F600"]

    def test_stop(self):
        """Also at an M0, which the shop view does not announce there."""
        candle = self.candle(speed=SLOW)
        for speed, state in (SLOW, "Run"), (20, "Hold:0"):
            candle.sim({"speed": speed})
            candle.sim({"card": self.LINES, "name": "small.nc"})
            candle.wait(lambda: candle.sim({"get": "state"})["state"] == state, what=state)
            time.sleep(0.5)
            self.assertEqual(self.screen(candle, "RunningFromSd")["may"][:1], ["stop"])
            since = len(self.marks(candle))
            candle.shop("stop")
            self.assertStoppedCleanly(candle, since)
        self.assertNewJobRuns(candle)


class BadLink(ShopTest):
    """A serial link that loses or changes bytes."""

    def test_stop_with_lost_answers(self):
        """The job stalls, as Candle waits for them."""
        candle = self.candle(job=self.job("G21 G90", *[f"G1 X{x % 40} F900" for x in range(300)]), speed=20)
        candle.shop("start")
        candle.wait(lambda: candle.shop_state()["line"] > 20, 30, "some lines")
        candle.sim({"lose": 40})
        candle.wait(lambda: candle.sim({"get": "state"})["state"] == "Idle", 20, "the stall")
        candle.sim({"lose": 0})
        since = len(self.marks(candle))
        candle.shop("stop")
        self.assertStoppedCleanly(candle, since)
        self.assertNewJobRuns(candle)

    def test_stop_with_noise(self):
        candle = self.candle(job=self.job("G21 G90", *[f"G1 X{x % 40} F{600 + x % 9}" for x in range(300)]), speed=20)
        for part in 0.001, 0.02:
            with self.subTest(part=part):
                candle.wait(lambda: "start" in candle.shop_state()["may"], what="Start")
                candle.shop("start")
                candle.sim({"garble": part})
                # or a line of the first ones was changed to one that is refused
                candle.wait(lambda: candle.shop_state()["line"] > 5 or candle.shop_state()["panel"], 30, "some lines")
                time.sleep(3)
                candle.wait(lambda: "stop" in candle.shop_state()["may"], what="Stop")
                candle.shop("stop")
                candle.wait(lambda: candle.sim({"get": "state"})["state"] in ("Idle", "Alarm"), 5, "the machine to stand")
                self.assertEqual(candle.sim({"get": "spindle"})["spindle"], 0)
                candle.sim({"garble": 0})
                if "stop" in candle.shop_state()["may"]:
                    time.sleep(2.5)
                    candle.shop("stop")         # should the answer to the reset have got lost
                candle.wait(lambda: "home" in candle.shop_state()["may"], 20, "Home")
                candle.shop("home")
                self.screen(candle, "Ready", 20)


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

    def test_it_says_that_the_machine_may_go_on(self):
        """It cuts what it has, and nobody can stop the spindle from here."""
        candle = self.candle(speed=SLOW, shop=True)
        candle.shop("start")
        self.cutting(candle)
        since = len(self.bytes(candle))
        candle.sim({"disconnect": True})
        candle.wait(lambda: candle.shop_state()["leftRunning"], 5, "the warning")
        candle.wait(lambda: "spindle may still turn" in candle.text("shopNotice"), 1, "its text")
        self.assertGreater(candle.sim({"get": "spindle"})["spindle"], 0)
        self.assertNotIn(RESET, self.bytes(candle)[since:])
        candle.wait(lambda: RESET in self.bytes(candle)[since:], 15, "the reset")
        candle.wait(lambda: not candle.shop_state()["leftRunning"], 2, "its end")
        # Nothing of that when nothing runs
        self.screen(candle, "Alarm")
        candle.shop("home")
        self.screen(candle, "Ready", 20)
        candle.wait(lambda: "start" in candle.shop_state()["may"], what="Start")
        candle.sim({"disconnect": True})
        self.screen(candle, "Disconnected")
        self.assertFalse(candle.shop_state()["leftRunning"])

    def test_it_says_so_without_a_job_and_a_spindle(self):
        def home(candle):
            candle.shop("home")

        def move(candle):
            candle.tool("gcode_send", command="G53 G1 X200 F900", waitMs=0)

        def card(candle):
            candle.sim({"card": ["G21 G90", "G1 X60 F600", "G1 X0 F600"], "name": "a.nc"})

        for start, state in (home, "Home"), (move, "Run"), (card, "Run"):
            with self.subTest(start.__name__):
                candle = self.candle(speed=0.1, shop=True)
                candle.wait(lambda: "home" in candle.shop_state()["may"], what="Home")
                start(candle)
                candle.wait(lambda: candle.sim({"get": "state"})["state"] == state, what=state)
                time.sleep(0.5)
                candle.sim({"disconnect": True})
                self.screen(candle, "Disconnected")
                self.assertTrue(candle.shop_state()["leftRunning"])
            self.doCleanups()

    def test_home_is_not_offered_until_candle_has_reset_the_controller(self):
        """That comes a second after the connection, and the request would be lost with it."""
        candle = self.candle()
        for _ in range(2):
            resets = self.bytes(candle).count(RESET)
            candle.sim({"disconnect": True})
            candle.wait(lambda: candle.shop_state()["screen"] == "Disconnected", what="the loss")
            candle.wait(lambda: "home" in candle.shop_state()["may"], 15, "Home")
            candle.shop("home")
            self.assertEqual(self.bytes(candle).count(RESET), resets + 1)
            candle.wait(lambda: candle.shop_state()["homed"], 20, "the homing")
            self.screen(candle, "Ready")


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
