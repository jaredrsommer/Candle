"""The shop view: whether a job fits the machine, and what it says and draws.

Travel is 300 x 200 x 80. The machine homes to 4, 4, -4 here, so X and Y go from 0
up and Z from 0 down. Work zero (G54) is at 20, 20, -20.

Run: python3 tests/e2e/run_parallel.py test_fit
"""

import os
import re
import tempfile
import time
import unittest

from harness import G54, G55, file_lines
from test_stop_pause import REAL, SLOW, install_with_plugin, job_path
from test_view import ViewTest, pixels

MINUS = "\u2212"
FITS = f"Fits, 20 mm spare at X{MINUS}"
OUTSIDE = "Goes 120 mm past X+"
START = ("G21 G90 G54", "G0 Z5", "G0 X0 Y0", "M3 S1001 (on)")
END = ("G0 Z5", "M5 (off)", "M30 (end)")


def is_red(color):
    # Also where it is thin and mixed with the background. The X axis is a lighter red
    red, green, blue = color
    return red > 90 and green < 0.42 * red and blue < 0.42 * red


class FitTest(ViewTest):
    def fits(self, candle, text, timeout=5):
        """The text, and all that has to go with it."""
        def shown():
            state = candle.shop_state()
            return (state["fit"], state["fitProblem"]) == (text, text.startswith("Goes")) \
                and candle.text("shopFit") == text
        candle.wait(shown, timeout, f"the text {text!r}, not {candle.text('shopFit')!r}")

    def scripted_view(self, **options):
        return self.ready_view(binary=install_with_plugin(), **options)

    def start_says(self, candle, text):
        candle.wait(lambda: candle.text("shopMain") == text, 5, f"the button {text}")

    def view_rows(self, candle):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "shot.png")
            candle.shot(path)
            rows = pixels(path)
        x, y, w, h = self.nodes(candle)["glwVisualizer"]["rect"]
        # without the axes and their red X in the corner
        return [row[x + 5:x + w - 5] for row in rows[y + 5:y + h - 100]]

    def red_pixels(self, candle):
        return sum(is_red(c) for row in self.view_rows(candle) for c in row)

    def assertRed(self, candle, red=True):
        # A look takes long on a busy computer, and the first one may come before the drawing
        looks, end = 0, time.time() + 10
        while looks < 4 or time.time() < end:
            count = self.red_pixels(candle)
            if count > 4 if red else count == 0:
                return
            looks += 1
            time.sleep(0.2)
        self.fail(f"{count} red pixels")

    def top(self, candle):
        candle.click("cmdTop")
        candle.click("cmdFit")
        time.sleep(1)       # it turns there


class Fit(FitTest):
    def test_a_job_that_fits(self):
        candle = self.ready_view()
        self.fits(candle, FITS)
        self.assertMain(candle, "Start", True)
        self.assertTrue(candle.state()["outline"]["visible"])
        self.top(candle)
        self.assertRed(candle, False)

    def test_a_job_that_does_not_fit_starts_anyway(self):
        # with nothing that stops it at the end of travel
        candle = self.ready_view(job="outside.nc", sim_args=("--set", "21=0"))
        self.fits(candle, OUTSIDE)
        self.assertMain(candle, "Start anyway", True)
        self.top(candle)
        self.assertRed(candle)
        candle.sim({"speed": SLOW})
        start = len(candle.received())
        candle.click("shopMain")
        self.assertMain(candle, "Pause", state="Cutting")
        self.fits(candle, OUTSIDE)
        candle.sim({"speed": 100})
        self.finished(candle)
        lines = file_lines(job_path("outside.nc"))
        self.assertEqual([l for l in candle.received()[start:] if l in lines], lines)
        self.assertMain(candle, "Start anyway", True)

    def test_a_click_is_for_what_the_button_said(self):
        # pushed while it said Start
        candle = self.ready_view()
        self.fits(candle, FITS)
        x = self.xinput(candle)
        x.point("shopMain")
        x.button(True)
        candle.set_offset(280, 20, -20)
        self.start_says(candle, "Start anyway")
        x.button(False)
        time.sleep(0.5)
        self.assertEqual(candle.state()["sender"], "Stopped")
        self.assertNotIn("G1 X40 F400", candle.received())

    def test_setting_zero_elsewhere(self):
        candle = self.ready_view()
        self.fits(candle, FITS)
        candle.tool("gcode_send", command="G53 G0 X270 Y50", waitMs=0)
        candle.wait(lambda: abs(self.mpos(candle)[0] - 270) < 0.01, 30, "the machine to be there")
        self.free(candle)
        candle.click("shopZeroX")
        self.fits(candle, "Goes 10 mm past X+")
        self.start_says(candle, "Start anyway")
        self.top(candle)
        self.assertRed(candle)
        candle.click("shopZeroY")
        candle.set_offset(100, 60, -20)
        self.fits(candle, f"Fits, 60 mm spare at Y{MINUS}")
        self.start_says(candle, "Start")
        self.assertRed(candle, False)

    def test_z(self):
        candle = self.ready_view()
        candle.set_offset(20, 20, -79.5)
        self.fits(candle, f"Goes 0.5 mm past Z{MINUS}")
        self.start_says(candle, "Start anyway")
        # which colors nothing
        self.top(candle)
        self.assertRed(candle, False)
        candle.set_offset(20, 20, -3)
        self.fits(candle, "Goes 2 mm past Z+")

    def test_loaded_before_homing(self):
        candle = self.view(job="outside.nc", prepare=False)
        self.fits(candle, "Home to see limits")
        candle.click("shopUnlock")
        self.assertMain(candle, "Start", True, "Ready")
        self.fits(candle, "Home to see limits")
        self.assertFalse(candle.state()["outline"]["visible"])
        candle.set_offset(*G54)
        self.top(candle)
        self.assertRed(candle, False)
        candle.home()
        self.fits(candle, OUTSIDE)
        self.assertMain(candle, "Start anyway", True)
        self.assertTrue(candle.state()["outline"]["visible"])
        self.assertRed(candle)

    def test_nothing_is_claimed_after_an_alarm(self):
        candle = self.ready_view(job="outside.nc")
        self.fits(candle, OUTSIDE)
        self.top(candle)
        self.assertRed(candle)
        candle.sim({"alarm": 9})
        self.assertMain(candle, "Home", state="Alarm")
        self.fits(candle, "Home to see limits")
        self.assertFalse(candle.state()["outline"]["visible"])
        self.assertRed(candle, False)
        candle.click("shopPanelUnlock")
        self.assertMain(candle, "Start", True, "Ready")
        self.fits(candle, "Home to see limits")

    def test_nothing_is_claimed_while_homing(self):
        candle = self.ready_view()
        self.fits(candle, FITS)
        candle.sim({"speed": REAL})
        candle.tool("gcode_send", command="G53 G0 X150 Y100", waitMs=0)
        self.free(candle)
        candle.shop("home")
        self.screen(candle, "Homing")
        self.assertEqual(candle.shop_state()["fit"], "")
        candle.sim({"speed": 50})
        self.fits(candle, FITS, 30)

    def test_unknown_size(self):
        candle = self.view(prepare=False, sim_args=("--set", "131=0"))
        candle.home()
        self.fits(candle, "Machine size unknown")
        self.assertMain(candle, "Start", True)
        self.assertFalse(candle.state()["outline"]["visible"])

    def outline_width(self, candle):
        outline = candle.state()["outline"]
        return outline["visible"] and outline["right"] - outline["left"]

    def test_the_size_is_changed(self):
        # in the console or by a script, and Candle asks for it by itself
        candle = self.ready_view(job="outside.nc")
        self.fits(candle, OUTSIDE)
        for size, text in ("250", "Goes 170 mm past X+"), ("500.0", FITS):
            with self.subTest(size):
                candle.tool("gcode_send", command=f"$130={size}", waitMs=0)
                self.fits(candle, text)
                candle.wait(lambda: abs(self.outline_width(candle) - float(size)) < 0.01, what="the outline")
        candle.tool("gcode_send", command="$RST=$", waitMs=0)
        # The controller starts anew then, and so does what is known about it
        candle.wait(lambda: candle.shop_state()["fit"] != FITS, what="the text to go")
        self.assertNotEqual(candle.shop_state()["fit"][:4], "Fits")
        # Not with the classic button: before the controller has said hello, Candle forgets that $H
        candle.shop("home")
        self.fits(candle, OUTSIDE, 30)
        self.assertLess(abs(self.outline_width(candle) - 300), 0.01)

    def test_the_size_is_changed_by_a_line_past_the_sender(self):
        candle = self.scripted_view(job="outside.nc")
        self.fits(candle, OUTSIDE)
        for lines, text in (("$130=500", FITS), ("G4 P0.01\\n$130=250.0", "Goes 170 mm past X+")):
            with self.subTest(lines):
                asked = candle.received().count("$$")
                self.run_script(candle, f'app.device.sendRuntimeCommand("{lines}\\n");')
                candle.wait(lambda: candle.received().count("$$") > asked, what="the question")
                self.fits(candle, text, 20)
        # The answer to a question from before the line is old
        candle.sim({"speed": 0})
        candle.tool("gcode_send", commands=["G4 P0.5", "$$"], waitMs=0)
        candle.wait(lambda: candle.received()[-1] == "$$", what="the question")
        self.run_script(candle, 'app.device.sendRuntimeCommand("$130=500\\n");')
        candle.sim({"speed": SLOW})
        self.fits(candle, FITS)
        candle.click("shopClassic")

    def test_nothing_is_asked_during_a_job(self):
        candle = self.ready_view()
        self.fits(candle, FITS)
        candle.sim({"speed": SLOW})
        start = len(candle.received())
        # In one go: the settings are changed, and the job starts before they are read
        candle.tool("gcode_send", command="G4 P0.5", waitMs=0)
        candle.tool("gcode_send", command="$130=250", waitMs=0)
        candle.wait(lambda: "$130=250" in candle.received()[start:], what="the setting")
        candle.wait(lambda: "$$" in candle.received()[start:], what="the question")
        self.fits(candle, FITS)
        candle.click("shopMain")
        self.cutting(candle)
        time.sleep(2)
        self.assertEqual(candle.received()[start:].count("$$"), 1)

    def test_without_a_program(self):
        candle = self.ready_view(job=None)
        self.fits(candle, "")
        candle.load("outside.nc")
        self.fits(candle, OUTSIDE)
        candle.load("small.nc")
        self.fits(candle, FITS)

    def test_the_classic_view_shows_nothing_of_it(self):
        candle = self.ready_view(job="outside.nc")
        self.fits(candle, OUTSIDE)
        candle.click("shopClassic")
        candle.wait(lambda: candle.visible("cmdHome"), what="the classic view")
        candle.click("cmdTop")
        time.sleep(1)
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "shot.png")
            candle.shot(path)
            x, y, w, h = self.nodes(candle)["glwVisualizer"]["rect"]
            rows = pixels(path)
        self.assertFalse([c for row in rows[y + 5:y + h - 5] for c in row[x + 5:x + w - 5]
                          if c == (0xc9, 0x38, 0x2b)])

    def test_offsets_come_with_a_later_report(self):
        # Grbl repeats the offset only now and then
        candle = self.ready_view()
        self.fits(candle, FITS)
        candle.sim({"wco_every": 100000})
        candle.set_offset(100, 60, -20)
        self.fits(candle, f"Fits, 60 mm spare at Y{MINUS}")
        candle.load("outside.nc")
        self.fits(candle, "Goes 200 mm past X+")
        # after a reset it is not known until one comes, and one does
        candle.click("cmdReset")
        candle.wait(lambda: candle.shop_state()["fit"] == "", what="the text to go")
        self.fits(candle, "Goes 200 mm past X+", 10)


class NotChecked(FitTest):
    """What the program does cannot be judged: neither that it fits nor that it does not."""

    def assertNotChecked(self, candle, what):
        self.fits(candle, f"Fit not checked: {what}")
        self.start_says(candle, "Start")

    def line_of(self, name, word):
        return next(i for i, l in enumerate(file_lines(job_path(name)), 1)
                    if word in l.split("(")[0].split())

    def test_the_number_is_that_of_the_program_table(self):
        # which leaves out empty lines
        candle = self.ready_view()
        candle.load(self.job("(a)", "", "G21 G90", "", "G92 X0", *END))
        self.assertNotChecked(candle, "G92 in line 3")
        # A long word leaves room for the number
        candle.load(self.job(*["(a)"] * 12344, "THISISNOTGCODE1 X0", *END))
        self.xinput(candle).resize(1024, 768)
        self.assertNotChecked(candle, "THISISNO in line 12345")

    def test_comments_in_brackets(self):
        # The controller refuses the rest after the first closing bracket, and nothing moves
        candle = self.ready_view()
        candle.load(self.job("(cavity (with bosses))", *START, "( zero: X0 Y0 (between the pieces) )", "G1 X30 F500", *END))
        self.fits(candle, FITS)
        candle.load(self.job(*START, "(a (b) G0 X900", *END))
        self.assertNotChecked(candle, "comment in line 5")
        # Text is left of this one. What a controller does with that is not guessed
        candle.load(self.job("( zero: X0 Y0 = centre (between), Z0 = top )", *START, "G1 X30 F500", *END))
        self.assertNotChecked(candle, "comment in line 1")

    def test_places_of_the_machine(self):
        candle = self.ready_view()
        for line, text in (("G53 G0 Z0", FITS), ("G28", FITS), ("G53 G0 X390", "Goes 90 mm past X+"),
                           ("G28 X1000", "Goes 720 mm past X+"), ("G91 G28 Z500", "Goes 485 mm past Z+")):
            with self.subTest(line):
                candle.load(self.job(*START, line, "G90 G0 X30 Y0", *END))
                self.fits(candle, text)
                self.start_says(candle, "Start" if text == FITS else "Start anyway")

    def test_words_in_the_file(self):
        candle = self.ready_view()
        for line in "G92 X0", "G10 L20 P1 X0", "G43.1 Z1", "G38.2 Z-1 F10", "G55", "$H (home)":
            with self.subTest(line):
                candle.load(self.job(*START, line, "G1 X400 F500", *END))
                self.assertNotChecked(candle, f"{line.split()[0]} in line {len(START) + 1}")
        self.top(candle)
        self.assertRed(candle, False)
        candle.load("small.nc")
        self.fits(candle, FITS)

    def test_another_coordinate_system(self):
        candle = self.ready_view(job="g55.nc")
        self.assertNotChecked(candle, f"G55 in line {self.line_of('g55.nc', 'G55')}")
        candle.tool("gcode_send", command="G55", waitMs=0)
        candle.wait(lambda: candle.shop_state()["coordinateSystem"] == "G55", what="G55")
        x, y = G55[:2]
        room, side = min((x, "X"), (y, "Y"))
        self.fits(candle, f"Fits, {room:g} mm spare at {side}{MINUS}")
        candle.load("outside.nc")
        self.assertNotChecked(candle, f"G54 in line {self.line_of('outside.nc', 'G54')}")

    def test_modes_the_file_takes_for_granted(self):
        candle = self.ready_view(job=self.job("G0 X0 Y0 Z5", "G1 X30 F500", "M5 (off)"))
        self.fits(candle, FITS)
        for mode, back, missing in ("G91", "G90", "G90"), ("G20", "G21", "G21"):
            candle.tool("gcode_send", command=mode, waitMs=0)
            self.assertNotChecked(candle, f"no {missing} in the file")
            candle.tool("gcode_send", command=back, waitMs=0)
            self.fits(candle, FITS)

    def test_what_the_file_says_itself(self):
        # and it goes on to be known while the job changes these
        candle = self.ready_view(job=self.job("G21 G90 G54", *START[1:], "G1 X100 F500", *END))
        candle.tool("gcode_send", command="G91 G20", waitMs=0)
        self.fits(candle, FITS)
        candle.sim({"speed": SLOW})
        candle.click("shopMain")
        self.cutting(candle)
        candle.wait(lambda: candle.state()["program"]["currentLine"] > 1, 20, "the line with the modes")
        self.assertEqual(candle.shop_state()["fit"], FITS)

    def test_start_commands(self):
        for commands, harmless in ("M8\nG21 G90", True), ("G92 X0", False):
            with self.subTest(commands):
                candle = self.ready_view(settings={"useStartCommands": True, "startCommands": commands})
                if harmless:
                    self.fits(candle, FITS)
                else:
                    self.assertNotChecked(candle, "start commands")

    def test_tool_change_commands(self):
        settings = {"toolChangeUseCommands": True, "toolChangeCommands": "G92 Z0"}
        candle = self.ready_view(job="toolchange.nc", settings=settings)
        self.assertNotChecked(candle, "tool change commands")
        candle.load("small.nc")
        self.fits(candle, FITS)


class Red(FitTest):
    def test_what_is_done_is_not_red(self):
        job = self.job(*START, "G1 X400 F6000", "Y20", "X200", "X0 F60", *END)
        candle = self.ready_view(job=job, sim_args=("--set", "21=0"))
        self.top(candle)
        self.assertRed(candle)
        candle.sim({"speed": 30})
        candle.click("shopMain")
        # Moves are done when a later one is reported, so look while the last one is under way
        candle.wait(lambda: self.wpos(candle)[1] == 20 and self.wpos(candle)[0] < 199, 60, "the last move")
        candle.sim({"speed": SLOW})
        self.assertRed(candle, False)
        self.assertEqual(candle.shop_state()["screen"], "Cutting")

    """Drawn red: all that is outside, however short, and nothing that is inside."""

    def rows_of(self, *lines):
        candle = self.ready_view(job=self.job(*START, *lines, *END))
        candle.wait(lambda: candle.shop_state()["fitProblem"], 10, "the check")
        return candle

    def test_only_what_is_outside(self):
        # A square with one side outside. The right half of the picture is red, not the left
        candle = self.rows_of("G1 Z-1 F200", "G1 X300 F500", "Y100", "X0", "Y0")
        self.fits(candle, "Goes 20 mm past X+")
        self.top(candle)
        self.assertRed(candle)
        rows = self.view_rows(candle)
        width = len(rows[0])
        red = [x for row in rows for x, c in enumerate(row) if is_red(c)]
        # the two sides that lead there are outside as well, the one at X0 is not
        left = min(red)
        self.assertGreater(max(red) - left, width / 8)
        greys = [x for row in rows for x, c in enumerate(row) if c == (0x73, 0x82, 0x8c)]
        self.assertTrue(greys)
        self.assertLessEqual(min(greys), left + 3)

    def test_a_short_part_of_a_big_file(self):
        # More segments than are drawn one by one: the lines of a big file are merged
        lines = []
        for i in range(2600):
            y = i * 0.05
            lines += [f"G1 X{x if i % 2 == 0 else 100 - x} Y{y:.2f}" for x in range(100)]
        at = len(lines) // 2
        # 0.3 mm outside for 0.2 mm, in the middle of the file
        lines[at:at] = ["G0 X279.9 Y60", "G1 Y60.1", "G1 X280.3", "G1 Y60.3", "G1 X279.9", "G1 Y60.4"]
        candle = self.rows_of("G1 Z-1 F2000", *lines)
        self.fits(candle, "Goes 0.3 mm past X+", 20)
        self.xinput(candle).resize(1024, 768)
        self.top(candle)

        def red():
            rows = self.view_rows(candle)
            return [(x, y) for y, row in enumerate(rows) for x, c in enumerate(row) if is_red(c)]
        candle.wait(red, 20, "the red part")
        found = red()
        # there, and nowhere else
        self.assertLess(max(x for x, _ in found) - min(x for x, _ in found), 12)
        self.assertLess(max(y for _, y in found) - min(y for _, y in found), 12)


if __name__ == "__main__":
    unittest.main()
