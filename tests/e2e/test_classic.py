"""The classic window of the real program, against the simulated machine.

Run: python3 -m unittest discover tests/e2e   (needs a built Candle, see harness.py)
"""

import os
import sys
import unittest

from harness import G54, G55, HOME_SIGN, JOBS, ROOT, Candle, ToolError, file_lines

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

    Returns what Grbl would answer and the machine time the job took.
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
    return replies, seconds


class JobFiles(unittest.TestCase):
    """The jobs do on the model what their names say."""

    def test_small(self):
        replies, seconds = run_job("small.nc")
        self.assertEqual(set(replies) - {"[MSG:Pgm End]"}, {"ok"})
        self.assertGreater(seconds, 20)   # a few seconds at --speed 10
        self.assertLess(seconds, 100)

    def test_g55(self):
        replies, _ = run_job("g55.nc")
        self.assertEqual(set(replies) - {"[MSG:Pgm End]"}, {"ok"})
        self.assertIn("G55", " ".join(file_lines(os.path.join(JOBS, "g55.nc"))))

    def test_outside(self):
        replies, _ = run_job("outside.nc")
        self.assertIn("ALARM:1", replies)

    def test_toolchange(self):
        replies, _ = run_job("toolchange.nc")
        self.assertEqual(replies.count("error:20"), 1)
        replies, _ = run_job("toolchange.nc", accept_m6=True)
        self.assertNotIn("error:20", replies)

    def test_error(self):
        replies, _ = run_job("error.nc")
        self.assertEqual([r for r in replies if r.startswith("error")], ["error:20"])


if __name__ == "__main__":
    unittest.main()
