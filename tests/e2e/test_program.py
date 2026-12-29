"""The program Candle holds: its lines are changed just before the start. In both views.

Run: python3 tests/e2e/run_parallel.py test_program
"""

import os
import tempfile
import time

from harness import ToolError, file_lines
from test_view import ViewTest


class ProgramTest(ViewTest):
    def program(self, lines, text=None):
        """The path of a file with so many short moves, or with this text."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = os.path.join(folder.name, "stick.nc")
        with open(path, "wb") as f:
            f.write(text if text is not None else "".join(
                ["G21 G90 G17\n", "G1 X0 Y0 F3000\n"]
                + [f"G1 X{i % 200 / 20:.2f} Y{i // 200 / 20:.2f}\n" for i in range(lines)]).encode())
        return path

    def start(self, candle, shop):
        candle.click("shopMain" if shop else "cmdFileSend")

    def done(self, candle, shop):
        if shop:
            self.finished(candle, 90)
        else:
            boxes = candle.wait(candle.message_boxes, 90, "the job to finish")
            self.assertIn("Job done", boxes[0]["text"])
            candle.dismiss()


class Edited(ProgramTest):
    """A thread makes the toolpath anew after a change in the table. Start waits for it."""

    LINES = 300000

    def edited(self, **options):
        path = self.program(self.LINES)
        candle = self.candle(path, shop=False, active=False, **options)
        x = self.xinput(candle)
        before = candle.shop_state()["lines"]
        x.click("tblProgram")
        time.sleep(0.3)
        x.key("Insert", True)
        x.key("Insert", False)
        candle.wait(lambda: candle.shop_state()["lines"] == before + 1, what="the new line")
        return candle, file_lines(path)

    def assertRuns(self, candle, lines, shop):
        candle.wait(lambda: candle.enabled("shopMain" if shop else "cmdFileSend"), 30, "Start")
        self.start(candle, shop)
        candle.wait(lambda: len(candle.program_lines()) > 300, 30, "the job to run")
        sent = candle.program_lines()
        self.assertEqual(sent, lines[:len(sent)])

    def test_start_in_the_classic_view(self):
        candle, lines = self.edited()
        self.assertFalse(candle.enabled("cmdFileSend"))
        self.assertFalse(candle.enabled("cmdFileSendFromLine"))
        with self.assertRaises(ToolError):
            candle.tool("job_control", action="start")
        self.assertRuns(candle, lines, shop=False)

    def test_start_in_the_shop_view(self):
        candle, lines = self.edited()
        candle.shop("activate")
        self.assertNotIn("start", candle.shop_state()["may"])
        candle.shop("start")
        self.assertEqual(candle.state()["sender"], "Stopped")
        candle.shop("deactivate")
        candle.trigger("actViewShop")
        self.assertRuns(candle, lines, shop=True)
