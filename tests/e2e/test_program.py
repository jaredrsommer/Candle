"""The program Candle holds: its file goes away during the job, or its lines are changed
just before the start. In both views.

Run: python3 tests/e2e/run_parallel.py test_program
"""

import os
import re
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


class FileGone(ProgramTest):
    """A USB stick that is pulled during the job."""

    def run_without(self, shop, take_away):
        path = self.program(1500)
        lines = file_lines(path)
        candle = self.candle(path, shop=shop, active=False, speed=100)
        self.start(candle, shop)
        candle.wait(lambda: len(candle.received()) > 200, what="the job to run")
        take_away(path)
        self.assertLess(len(candle.received()), 1000)
        self.done(candle, shop)
        self.assertEqual(candle.program_lines(), lines)

    def test_cut_short_in_the_shop_view(self):
        self.run_without(True, lambda path: os.truncate(path, 0))

    def test_cut_short_in_the_classic_view(self):
        self.run_without(False, lambda path: os.truncate(path, 0))

    def test_deleted_in_the_shop_view(self):
        self.run_without(True, os.remove)

    def test_deleted_in_the_classic_view(self):
        self.run_without(False, os.remove)


class Lines(ProgramTest):
    def test_as_in_the_file(self):
        """Whatever its line ends, with a byte order mark and other letters."""
        lines = ["G21 G90 (Fräser ⌀ 6)", "G1 X1 F3000", "G1 X2 (ü)", "G1 X3"]
        # the simulator hears only ASCII, as Grbl does
        sent = [line.encode("ascii", "ignore").decode() for line in lines]
        for name, text in {
                "CRLF": "\r\n".join(lines) + "\r\n", "no last newline": "\n".join(lines),
                "byte order mark": "\ufeff" + "\r\n".join(lines),
                "blank lines": "\n\n" + "\n \n".join(lines) + "\n\n"}.items():
            for shop in True, False:
                with self.subTest(name, shop=shop):
                    candle = self.candle("small.nc", shop=shop, active=False)
                    candle.tool("file_load", path=self.program(0, text.encode()))
                    candle.wait(lambda: candle.shop_state()["lines"] == len(lines), what="the file")
                    before = len(candle.received())
                    self.start(candle, shop)
                    self.done(candle, shop)
                    self.assertEqual([line for line in candle.received()[before:]
                                      if re.match("G1|G21 G90", line)], sent)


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
