"""The classic window of the real program, against the simulated machine.

Run: python3 -m unittest discover tests/e2e   (needs a built Candle, see harness.py)
"""

import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import harness
from harness import (G54, G55, HOME_SIGN, JOBS, ROOT, Candle, ToolError, UnexpectedLines,
                     file_lines, judge_lines, stale_source)

sys.path.insert(0, os.path.join(ROOT, "tools"))

from firmwaresim import MODEL_SETTINGS  # noqa: E402
from grblmodel import GrblModel  # noqa: E402

RAPID_100 = 0x95


class Overrides(unittest.TestCase):
    def test_rapid_override_returns_to_100(self):
        # "rapidOverride" is the check box of the rapid override slider
        with Candle(settings={"rapidOverride": True}) as candle:
            def rapid():
                return candle.sim({"get": "ov"})["ov"]["r"]

            candle.trigger("actOverrideRapidMinus")
            candle.wait(lambda: rapid() == 50, what="rapid override 50%")

            candle.trigger("actOverrideRapidPlus")
            candle.wait(lambda: rapid() == 100, what="rapid override back at 100%")
            self.assertIn(RAPID_100, candle.sim({"get": "realtime"})["realtime"])
            candle.wait(lambda: "Ov:100,100,100" in candle.state()["statusLine"],
                        what="Candle to hear of 100%")


class Jobs(unittest.TestCase):
    def test_classic_job_completes(self):
        with Candle(job="small.nc") as candle:
            candle.prepare()
            candle.click("cmdFileSend")
            boxes = candle.wait(candle.message_boxes, 60, "the job to finish")

            self.assertIn("Job done", boxes[0]["text"])
            self.assertEqual(candle.program_lines(), file_lines(os.path.join(JOBS, "small.nc")))
            candle.dismiss()
            candle.wait(lambda: candle.state()["device"] == "Idle"
                        and candle.state()["sender"] == "Stopped", what="Candle to be idle")
            # ends at X0 Y0 Z5 of the work zero
            for actual, expected in zip(candle.sim({"get": "mpos"})["mpos"],
                                        (G54[0], G54[1], G54[2] + 5)):
                self.assertAlmostEqual(actual, expected, places=3)
            self.assertEqual(candle.sim({"get": "overflows"})["overflows"], 0)

    def test_commands_candle_sends_for_a_button_are_not_taken_for_the_job(self):
        with Candle(job="small.nc") as candle:
            candle.prepare()
            candle.click("cmdFileSend")
            candle.wait(candle.message_boxes, 60, "the job to finish")
            candle.dismiss()
            candle.wait(lambda: candle.enabled("cmdSpindle"), what="the spindle button")
            candle.program_lines()  # nothing wrong so far

            candle.click("cmdSpindle")
            candle.wait(lambda: any(l.startswith("M3 ") for l in candle.received()[-3:]),
                        what="M3")
            candle.click("cmdSpindle")
            candle.wait(lambda: "M5" in candle.received(), what="M5")
            with self.assertRaisesRegex(UnexpectedLines, "'M3 S.*'M5'"):
                candle.program_lines()
            # declared, the same lines pass
            self.assertEqual(
                candle.program_lines(also=(re.compile(r"M3 S\d+"), "M5")),
                file_lines(os.path.join(JOBS, "small.nc")))


class ProgramLines(unittest.TestCase):
    """What program_lines() lets through, on made-up traffic."""

    job = file_lines(os.path.join(JOBS, "small.nc"))
    queries = ["$G", "$$", "$#", "S1001"]

    def judge(self, received, discarded=(), declared=(), also=()):
        return judge_lines(received, discarded, self.job, declared, also)

    def assertRefused(self, line, received, **options):
        with self.assertRaisesRegex(UnexpectedLines, re.escape(repr(line))):
            self.judge(received, **options)

    def test_the_job_among_candles_queries(self):
        received = self.queries + self.job[:3] + ["$G"] + self.job[3:] + ["S1001"]
        self.assertEqual(self.judge(received), self.job)

    def test_a_foreign_line_is_refused(self):
        for line in ("G0 X400", "G1 X40 F999", "$J=G91X1F100", "M5", "M3 S1001", "M2",
                     "$H", "$X", "G21G92X0Y0Z0", "G90", "S100 G0 X1"):
            self.assertRefused(line, self.job[:5] + [line] + self.job[5:])

    def test_a_wrong_line_is_not_a_clean_prefix(self):
        self.assertRefused("G1 Z-10 F200", self.job[:5] + ["G1 Z-10 F200"])

    def test_missing_duplicated_and_reordered_lines_show_in_the_result(self):
        job = self.job
        for received in (job[:4] + job[5:], job[:5] + job[4:],
                         job[:4] + [job[5], job[4]] + job[6:]):
            result = self.judge(received)
            self.assertEqual(result, received)
            self.assertNotEqual(result, job)

    def test_a_declared_line_passes_once_per_declaration(self):
        self.assertEqual(self.judge(["$H"] + self.job, declared=["$H"]), self.job)
        self.assertRefused("$H", ["$H", "$H"], declared=["$H"])

    def test_also_takes_texts_and_patterns(self):
        received = ["M2", "M2", "$J=G91X1F100"] + self.job
        also = ("M2", re.compile(r"\$J=.*"))
        self.assertEqual(self.judge(received, also=also), self.job)

    def test_a_line_cut_off_by_a_reset(self):
        # the beginning of a job line: the reset caught it on its way
        self.assertEqual(self.judge(self.job[:5], discarded=[self.job[5][:4], "$"]),
                         self.job[:5])
        self.assertRefused("G0 X4", self.job[:5], discarded=["G0 X4"])

    def test_the_jobs_cannot_be_mistaken_for_candles_own_lines(self):
        for name in os.listdir(JOBS):
            harness.check_job(file_lines(os.path.join(JOBS, name)))
        for line in ("$G", "$#", "$$", "S1000", "M5", "M3 S1000", "M2", "G90", "$H"):
            with self.assertRaisesRegex(ValueError, re.escape(repr(line))):
                harness.check_job(["G0 Z5", line])

    def test_load_refuses_such_a_job(self):
        with tempfile.NamedTemporaryFile("w", suffix=".nc") as f:
            f.write("G0 Z5\nM5\n")
            f.flush()
            with self.assertRaisesRegex(ValueError, "'M5'"):
                Candle().load(f.name)


class Cleanup(unittest.TestCase):
    """Shutting down goes on past a step that fails or is interrupted."""

    def candle(self, failing):
        candle = Candle()
        candle.dir = tempfile.mkdtemp(prefix="candle-e2e-")
        self.addCleanup(shutil.rmtree, candle.dir, True)
        sleep = [sys.executable, "-c", "import time; time.sleep(60)"]
        candle._sim, candle._xvfb = (subprocess.Popen(sleep) for _ in range(2))
        for process in (candle._sim, candle._xvfb):
            self.addCleanup(process.wait)
            self.addCleanup(process.kill)
        candle._candle = subprocess.Popen(sleep)
        self.addCleanup(candle._candle.wait)
        self.addCleanup(candle._candle.kill)
        # asking the first process to end goes wrong
        candle._candle.terminate = mock.Mock(side_effect=failing)
        return candle

    def check(self, failing, expected):
        candle = self.candle(failing)
        with self.assertRaises(expected), mock.patch("sys.stderr"):
            candle._close(failed=False)
        for process in (candle._candle, candle._sim, candle._xvfb):
            self.assertIsNotNone(process.poll())
        self.assertFalse(os.path.exists(candle.dir))

    def test_after_an_error(self):
        self.check(OSError("no"), OSError)

    def test_after_ctrl_c(self):
        self.check(KeyboardInterrupt, KeyboardInterrupt)


class Staleness(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root)
        self.src = os.path.join(self.root, "src")
        self.install = os.path.join(self.root, "install")
        self.write("src/candle/main.cpp", 100)
        self.write("src/candleplugins/a/script.js", 150)
        self.write("install/candle", 200)
        self.write("install/candleplugins/a/script.js", 150)

    def write(self, name, when):
        path = os.path.join(self.root, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, "a").close()
        os.utime(path, (when, when))
        return path

    def stale(self):
        return stale_source(os.path.join(self.install, "candle"), self.src)

    def test_up_to_date(self):
        self.write("src/candle/translations/candle_de.ts", 900)  # not compiled
        self.assertIsNone(self.stale())

    def test_a_newer_source(self):
        newer = self.write("src/candle/frmmain.cpp", 300)
        self.assertEqual(self.stale(), newer)
        self.write("install/lib/libcustomwidgets.so", 400)  # rebuilt since
        self.assertIsNone(self.stale())

    def test_a_plugin_that_was_not_installed(self):
        newer = self.write("src/candleplugins/a/script.js", 160)
        self.assertEqual(self.stale(), newer)

    def test_only_the_default_build_is_checked_and_it_can_be_overridden(self):
        newer = self.write("src/candle/frmmain.cpp", 300)
        binary = os.path.join(self.install, "candle")
        os.chmod(binary, 0o755)
        with mock.patch.object(harness, "SOURCES", self.src):
            with mock.patch.object(harness, "DEFAULT_BINARY", binary):
                with self.assertRaisesRegex(RuntimeError, re.escape(newer)):
                    Candle(binary=binary)._check_binary()
                with mock.patch.dict(os.environ, {"CANDLE_E2E_ALLOW_STALE": "1"}):
                    Candle(binary=binary)._check_binary()
            Candle(binary=binary)._check_binary()  # some other build


class PressAndRelease(unittest.TestCase):
    def test_a_button_is_held_until_released(self):
        with Candle() as candle:
            self.assertEqual(candle.text("txtStatus"), "Alarm")
            self.assertTrue(candle.enabled("cmdUnlock"))

            candle.press("cmdUnlock")
            candle.state()  # a round trip: the press has been handled
            self.assertNotIn("$X", candle.received())

            candle.release("cmdUnlock")
            candle.wait(lambda: "$X" in candle.received(), what="$X")
            candle.wait(lambda: candle.state()["device"] == "Idle", what="the unlock")

    def test_a_second_press_is_an_error(self):
        with Candle() as candle:
            candle.press("cmdUnlock")
            with self.assertRaisesRegex(ToolError, "already down"):
                candle.press("cmdUnlock")
            # leaves the button held: shutting down must not mind

    def test_a_release_without_a_press_is_an_error(self):
        with Candle() as candle:
            with self.assertRaisesRegex(ToolError, "is not down"):
                candle.release("cmdUnlock")
            candle.press("cmdUnlock")
            candle.release("cmdUnlock")
            with self.assertRaisesRegex(ToolError, "is not down"):
                candle.release("cmdUnlock")

    def test_a_held_button_that_gets_disabled_cannot_be_released(self):
        with Candle(job="small.nc") as candle:
            candle.prepare()
            candle.press("cmdFileOpen")
            candle.click("cmdFileSend")  # a running job disables Open
            candle.wait(lambda: not candle.enabled("cmdFileOpen"), what="Open to be disabled")
            with self.assertRaisesRegex(ToolError, "disabled"):
                candle.release("cmdFileOpen")

    def test_pressing_needs_the_motion_permission(self):
        with Candle(allow_motion=False) as candle:
            for act in (candle.press, candle.release):
                with self.assertRaisesRegex(ToolError, "--mcp-allow-motion"):
                    act("cmdUnlock")
            self.assertNotIn("$X", candle.received())


class Harness(unittest.TestCase):
    def test_a_missing_program_is_an_error_not_a_skip(self):
        with self.assertRaisesRegex(RuntimeError, "Candle is not built"):
            with Candle(binary="/nonexistent/candle"):
                pass


def run_job(name, **options):
    """Feed a job to the bare model, set up as prepare() leaves the machine.

    Returns what Grbl would answer, the machine time the job took and where
    the machine ended up.
    """
    model = GrblModel(MODEL_SETTINGS, HOME_SIGN, **options)
    replies, seconds = [], 0.0

    def run_until_quiet():
        nonlocal seconds
        for _ in range(100000):
            out = model.step(0.1)
            replies.extend(out)
            if not out and model.state not in ("Run", "Home"):
                return
            seconds += 0.1
        raise AssertionError(f"{name} does not come to rest")

    for line in ("$H", "G10 L2 P1 X%s Y%s Z%s" % G54, "G10 L2 P2 X%s Y%s Z%s" % G55):
        model.feed((line + "\n").encode())
        run_until_quiet()
    replies.clear()
    seconds = 0.0
    for line in file_lines(os.path.join(JOBS, name)):
        replies.extend(model.feed((line + "\n").encode()))
        run_until_quiet()
    return replies, seconds, model.mpos


class JobFiles(unittest.TestCase):
    """The jobs do on the model what their names say."""

    def test_small(self):
        replies, seconds, _ = run_job("small.nc")
        self.assertEqual(set(replies) - {"[MSG:Pgm End]"}, {"ok"})
        self.assertGreater(seconds, 20)   # a few seconds at --speed 10
        self.assertLess(seconds, 100)

    def test_g55(self):
        replies, _, mpos = run_job("g55.nc")
        self.assertEqual(set(replies) - {"[MSG:Pgm End]"}, {"ok"})
        # ends at X10 Y10 Z5 of the second work zero
        for actual, expected in zip(mpos, (G55[0] + 10, G55[1] + 10, G55[2] + 5)):
            self.assertAlmostEqual(actual, expected, places=3)

    def test_outside(self):
        replies, *_ = run_job("outside.nc")
        self.assertIn("ALARM:1", replies)

    def test_toolchange(self):
        replies, *_ = run_job("toolchange.nc")
        self.assertEqual(replies.count("error:20"), 1)
        replies, *_ = run_job("toolchange.nc", accept_m6=True)
        self.assertNotIn("error:20", replies)

    def test_error(self):
        replies, *_ = run_job("error.nc")
        self.assertEqual([r for r in replies if r.startswith("error")], ["error:20"])


if __name__ == "__main__":
    unittest.main()
