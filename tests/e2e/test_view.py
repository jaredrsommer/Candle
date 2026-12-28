"""The shop view: what its buttons say, when they work, and what they do.

What happened is judged by the simulated machine, and by the widgets as Candle's
ui_tree tool describes them. Where it matters that a real click or key arrives,
it comes from the X server (see xinput.py).

Run: python3 tests/e2e/run_parallel.py test_view
"""

import json
import os
import re
import struct
import tempfile
import threading
import time
import unittest
import zlib
from itertools import accumulate

from harness import G54, ToolError, file_lines, shortcuts
from test_jog_zero import FAST, JogTest
from test_stop_pause import HOLD, REAL, RESUME, SLOW, job_path
from xinput import XInput

JOGS = ["shopJog" + axis + way for axis in "XYZ" for way in ("Plus", "Minus")]
ZEROS = ["shopZeroX", "shopZeroY", "shopZeroZ", "shopZeroXY"]
STEPS = {"shopStep001": 0.01, "shopStep01": 0.1, "shopStep1": 1, "shopStep10": 10, "shopStepHold": 0}
SPEEDS = {"shopSpeedSlow": 0, "shopSpeedMedium": 1, "shopSpeedFast": 2}
OVERRIDES = ["shopFeedMinus", "shopFeedPlus", "shopSpindleMinus", "shopSpindlePlus"]
MACHINE = ["shopMain", "shopStop", "shopOpen", *JOGS, *ZEROS, "shopGoXY", *STEPS, *SPEEDS, *OVERRIDES]
MOVING = {"home", "unlock", "start", "resume", "jog", "goToXY0", "raiseZ"}
LENT = "cboCommand", "cmdCommandSend", "cmdFit", "cmdTop", "cmdPerspective"
SIZES = (1024, 768), (1280, 800), (1920, 1080)
WELL, WHITE, PATH = (0x15, 0x1a, 0x1e), (255, 255, 255), (0x73, 0x82, 0x8c)


def pixels(path):
    """The rows of a PNG with 8 bits a channel, as lists of (red, green, blue)."""
    with open(path, "rb") as f:
        data = f.read()
    at, packed = 8, b""
    while at < len(data):
        length, kind = struct.unpack(">I4s", data[at:at + 8])
        body = data[at + 8:at + 8 + length]
        if kind == b"IHDR":
            width, height, depth, color = struct.unpack(">IIBB", body[:10])
            assert depth == 8 and color in (2, 6)
        elif kind == b"IDAT":
            packed += body
        at += length + 12
    size = 3 if color == 2 else 4
    raw, stride = zlib.decompress(packed), width * size
    rows, above = [], bytearray(stride)
    for y in range(height):
        kind, line = raw[y * (stride + 1)], bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        if kind == 1:
            for c in range(size):
                line[c::size] = bytes(v & 255 for v in accumulate(line[c::size]))
        elif kind == 2:
            line = bytearray((a + b) & 255 for a, b in zip(line, above)) if any(line) else above
        for i in range(stride if kind > 2 else 0):
            left = line[i - size] if i >= size else 0
            up, corner = above[i], above[i - size] if i >= size else 0
            if kind == 4:
                p = left + up - corner
                _, _, best = min((abs(p - v), n, v) for n, v in enumerate((left, up, corner)))
            line[i] = (line[i] + (left, up, (left + up) // 2, best if kind == 4 else 0)[kind - 1]) & 255
        # most rows are like the one before
        rows.append(rows[-1] if rows and line == above
                    else list(zip(line[::size], line[1::size], line[2::size])))
        above = line
    return rows


# What small.nc does while its zero is still where the machine's own is, at the top of Z
NO_ZERO = "Goes 5 mm past Z+"


class ViewTest(JogTest):
    def view(self, **options):
        """Candle started in the shop view."""
        return self.candle(shop=True, active=False, **options)

    def ready_view(self, **options):
        return self.ready(shop=True, active=False, **options)

    def xinput(self, candle):
        x = XInput(candle)
        self.addCleanup(x.__exit__)
        x.focus()
        return x

    def nodes(self, candle):
        """Every widget of the main window by name, those of the view last."""
        found = {}

        def walk(node):
            found[node["name"]] = node
            for child in node.get("children", ()):
                walk(child)
        for window in json.loads(candle.tool("ui_tree", maxNodes=2000))["windows"]:
            if window["class"] == "frmMain":
                walk(window)
        return found

    def view_nodes(self, candle):
        found = []

        def walk(node):
            found.append(node)
            for child in node.get("children", ()):
                walk(child)
        walk(json.loads(candle.tool("ui_tree", root="shopView", maxNodes=500)))
        return found

    def assertEnabled(self, candle, names, enabled, timeout=3):
        """Soon: a button follows the state it shows within a tenth of a second."""
        names = {names} if isinstance(names, str) else set(names)

        def all_are():
            found = [n for n in self.view_nodes(candle) if n["name"] in names]
            return len(found) == len(names) and all(n.get("enabled", True) == enabled for n in found)
        candle.wait(all_are, timeout, f"{names} to be {'enabled' if enabled else 'disabled'}")

    def assertLaidOut(self, candle, width, height, buttons):
        """Everything is inside the window, and nothing on anything else. The buttons are big."""
        names = {*buttons, "shopConsole", "shopClassic", "shopWorkX", "shopTime", "shopState", "shopPercent"}
        nodes = candle.wait(lambda: (lambda n: n[0]["rect"][2:] == [width, height] and n)(
            self.view_nodes(candle)), 5, "the size")
        rects = {n["name"]: n["rect"] for n in nodes if n["name"] in names and n.get("visible", True)}
        self.assertEqual(set(rects), names)
        for name, (left, top, w, h) in rects.items():
            self.assertTrue(left >= 0 and top >= 0 and left + w <= width
                            and top + h <= height, f"{name} {rects[name]}")
            if name in buttons and not name.startswith("shopWork"):
                self.assertGreaterEqual(h, 44, name)
                self.assertGreaterEqual(w, 44, name)
        for a in rects:
            for b in rects:
                (ax, ay, aw, ah), (bx, by, bw, bh) = rects[a], rects[b]
                self.assertTrue(a >= b or ax + aw <= bx or bx + bw <= ax
                                or ay + ah <= by or by + bh <= ay, f"{a} on {b}")
        return rects

    def assertGone(self, candle, names):
        """Out of sight, and disabled as well."""
        nodes = {n["name"]: n for n in self.view_nodes(candle)}
        self.assertEqual([n for n in names if nodes[n].get("visible", True) or nodes[n].get("enabled", True)], [])

    def assertMain(self, candle, text, enabled=True, state=None, timeout=10):
        if state:
            candle.wait(lambda: candle.text("shopState") == state, timeout, f"the state {state}")
        candle.wait(lambda: candle.text("shopMain") == text, timeout, f"the button {text}")
        self.assertEnabled(candle, "shopMain", enabled)

    def background(self, candle):
        """The color most of the 3D view has."""
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "shot.png")
            candle.shot(path)
            rows = pixels(path)
        x, y, w, h = self.nodes(candle)["glwVisualizer"]["rect"]
        colors = [c for row in rows[y + 5:y + h - 5] for c in row[x + 5:x + w - 5]]
        return max(set(colors), key=colors.count), set(colors)


class MainButton(ViewTest):
    def test_from_power_on_to_a_finished_job(self):
        candle = self.view(prepare=False, speed=REAL)
        self.assertMain(candle, "Home", state="Locked")
        self.assertTrue(candle.visible("shopUnlock"))
        self.assertEnabled(candle, ["shopStop", "shopUnlock"], True)
        candle.click("shopMain")
        self.assertMain(candle, "Home", False, "Homing")
        self.assertFalse(candle.visible("shopUnlock"))
        self.assertEnabled(candle, "shopStop", True)
        candle.sim({"speed": 50})
        self.assertMain(candle, "Start anyway", state="Ready")
        self.assertEqual(candle.text("shopFit"), NO_ZERO)
        candle.set_offset(*G54)
        candle.sim({"speed": SLOW})
        self.assertMain(candle, "Start")
        candle.click("shopMain")
        self.assertMain(candle, "Pause", state="Cutting")
        self.cutting(candle)
        candle.sim({"speed": 0.05})     # time to look while it brakes
        candle.click("shopMain")
        self.assertMain(candle, "Resume", False, "Pausing")
        candle.sim({"speed": SLOW})
        self.assertMain(candle, "Resume", True, "Paused")
        self.assertEnabled(candle, "shopStop", True)
        candle.click("shopMain")
        self.assertMain(candle, "Pause", state="Cutting")
        candle.click("shopStop")
        self.assertMain(candle, "Start", state="Stopped")

    def test_unlocked(self):
        candle = self.view(prepare=False)
        candle.click("shopUnlock")
        self.assertMain(candle, "Start", state="Ready")
        self.assertIn("$X", candle.received())
        self.assertEqual(candle.text("shopFit"), "Home to see limits")

    def test_without_a_program(self):
        candle = self.view(job=None)
        self.assertMain(candle, "Start", False, "Ready")

    def test_alarm(self):
        for code in 1, 9:
            with self.subTest(code=code):
                candle = self.view()
                candle.sim({"alarm": code})
                self.assertMain(candle, "Home", state="Alarm")
                self.assertFalse(candle.visible("shopUnlock"))
                self.assertEnabled(candle, ["shopPanelHome", "shopPanelUnlock", "shopStop"], True)
                self.assertTrue(candle.text("shopPanelText"))
                candle.click("shopMain")
                self.assertMain(candle, "Start", state="Ready", timeout=30)
                self.assertFalse(candle.visible("shopPanel"))

    def test_changing_tool(self):
        candle = self.view(job="toolchange.nc", sim_args=("--accept-m6",),
                           settings={"toolChangePause": True})
        candle.click("shopMain")
        self.assertMain(candle, "Resume", state="Changing tool")
        self.assertEnabled(candle, [*ZEROS, *JOGS, "shopGoXY"], True)
        # jog up, and zero Z on the new tool
        z = self.at(candle, "Z")
        candle.click("shopStep10")
        candle.click("shopJogZPlus")
        candle.wait(lambda: abs(self.at(candle, "Z") - z - 10) < 1e-6, what="the step")
        self.assertMain(candle, "Resume", state="Changing tool")
        candle.click("shopZeroZ")
        candle.wait(lambda: self.wpos(candle)[2] == 0, what="the zero")
        # Grbl would refuse the program's lines during a jog
        candle.sim({"speed": REAL})
        candle.click("shopJogZMinus")
        self.assertEnabled(candle, "shopMain", False)
        candle.shop("resume")
        self.assertEqual(candle.state()["sender"], "ChangingTool")
        candle.sim({"speed": 20})
        self.assertEnabled(candle, "shopMain", True)
        candle.click("shopMain")
        self.finished(candle)
        self.assertNotIn("error", candle.tool("console_tail", lines=30))
        self.assertEqual(
            candle.program_lines(also=(re.compile(r"\$J=.*"), "G10 L20 P1 Z0")),
            file_lines(job_path("toolchange.nc")))

    def test_not_connected(self):
        candle = self.view()
        candle._sim.terminate()
        self.addCleanup(setattr, candle, "_sim", None)
        self.addCleanup(candle._sim.wait)
        # candle.wait() would complain about the simulator
        deadline = time.monotonic() + 10
        while candle.text("shopMain") != "Not connected" and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual(candle.text("shopMain"), "Not connected")
        self.assertEqual({n["name"] for n in self.view_nodes(candle)
                          if n["name"] in MACHINE and n.get("enabled", True)}, {"shopOpen"})

    def test_a_click_is_for_what_the_button_said(self):
        # pushed while it said Pause, let go when the job is over
        candle = self.view(speed=SLOW)
        x = self.xinput(candle)
        candle.click("shopMain")
        self.cutting(candle)
        x.point("shopMain")
        x.button(True)
        candle.shop("stop")
        self.assertMain(candle, "Start", state="Stopped")
        lines = candle.program_lines()
        x.button(False)
        time.sleep(0.5)
        self.assertEqual(candle.state()["sender"], "Stopped")
        self.assertEqual(candle.program_lines(), lines)

    def test_not_while_it_would_be_refused(self):
        # Home while a jog may be under way
        candle = self.ready_view()
        self.busy(candle)
        self.push(candle, x=1)
        candle.wait(lambda: self.jogs(candle), what="the jog line")
        self.assertNotIn("home", candle.shop_state()["may"])
        self.assertMain(candle, "Start", False)
        self.let_go(candle)
        self.go_on(candle)
        self.assertMain(candle, "Start", True)
        # Start until the settings are here
        candle.click("cmdReset")
        candle.wait(lambda: candle.shop_state()["screen"] == "Ready", what="the reset")
        self.assertMain(candle, "Start", False)
        self.assertEnabled(candle, [*JOGS, *ZEROS, "shopGoXY"], False)
        self.assertMain(candle, "Start", True)


class Moving(ViewTest):
    MOVES = [*JOGS, *ZEROS, "shopGoXY", *STEPS, *SPEEDS]

    def test_only_when_the_machine_is_free(self):
        candle = self.view(prepare=False, speed=REAL)
        self.assertEnabled(candle, self.MOVES, False)
        candle.click("shopMain")
        self.assertMain(candle, "Home", False, "Homing")
        self.assertEnabled(candle, self.MOVES, False)
        candle.sim({"speed": 50})
        self.assertMain(candle, "Start anyway", state="Ready")
        candle.prepare()
        self.assertMain(candle, "Start")
        self.assertEnabled(candle, self.MOVES, True)
        candle.sim({"speed": SLOW})
        candle.click("shopMain")
        self.cutting(candle)
        self.assertGone(candle, self.MOVES)
        candle.click("shopMain")
        self.assertMain(candle, "Resume", state="Paused")
        self.assertGone(candle, self.MOVES)
        candle.sim({"alarm": 9})
        self.assertMain(candle, "Home", state="Alarm")
        self.assertEnabled(candle, self.MOVES, False)

    def test_go_to_zero(self):
        candle = self.view(prepare=False)
        candle.click("shopUnlock")
        self.assertMain(candle, "Start", state="Ready")
        self.assertEnabled(candle, JOGS, True)
        self.assertEnabled(candle, "shopGoXY", False)       # not homed
        candle.prepare()
        self.assertEnabled(candle, "shopGoXY", True)
        candle.set_offset(0, 20, -20)                       # out of reach
        self.assertEnabled(candle, "shopGoXY", False)
        candle.set_offset(*G54)
        self.assertEnabled(candle, "shopGoXY", True)
        candle.click("shopGoXY")
        candle.wait(lambda: self.mpos(candle)[:2] == [20, 20], what="X0 Y0")

    def test_steps_speeds_and_zeros(self):
        candle = self.ready_view(speed=50)
        for name, step in STEPS.items():
            candle.click(name)
            candle.wait(lambda: candle.shop_state()["jogStep"] == step, what=name)
            candle.wait(lambda: candle._widget(name)["checked"], what="its mark")
        for name, speed in SPEEDS.items():
            candle.click(name)
            candle.wait(lambda: candle.shop_state()["jogSpeed"] == speed, what=name)
        candle.click("shopStep10")
        for name, axis, way in ((n, n[7], 1 if n.endswith("Plus") else -1) for n in JOGS):
            with self.subTest(name):
                before = self.at(candle, axis)
                self.assertEnabled(candle, name, True)
                candle.click(name)
                candle.wait(lambda: abs(self.at(candle, axis) - before - 10 * way) < 1e-6, what=name)
                self.free(candle)
        for name, zeros in (("shopZeroX", (0,)), ("shopZeroZ", (0, 2)), ("shopZeroXY", (0, 1, 2))):
            self.assertEnabled(candle, name, True)
            candle.click(name)
            candle.wait(lambda: all(self.wpos(candle)[i] == 0 for i in zeros), what=name)
            candle.wait(lambda: candle.text("shopWork" + "XYZ"[zeros[-1]]) == "0.000", what="the digits")

    def test_overrides(self):
        candle = self.view()
        for name, sim, up, down in (("shopFeed", "f", 110, 90), ("shopSpindle", "s", 110, 90)):
            with self.subTest(name):
                for button, times, value in ("Plus", 1, up), ("Minus", 2, down):
                    for _ in range(times):
                        candle.click(name + button)
                    candle.wait(lambda: candle.sim({"get": "ov"})["ov"][sim] == value, 20, f"{value} %")
                    candle.wait(lambda: candle.text(name) == f"{value}%", what="the text")


class JogButtons(ViewTest):
    def held_down(self, step="shopStepHold"):
        """A real push on X+, and the jog under way."""
        candle = self.ready_view(jog_speed=FAST)
        x = self.xinput(candle)
        candle.click(step)
        self.assertEnabled(candle, "shopJogXPlus", True)
        x.point("shopJogXPlus")
        x.button(True)
        candle.wait(lambda: candle.state()["device"] == "Jog", what="the jog")
        return candle, x

    def test_as_long_as_it_is_down(self):
        candle, x = self.held_down()
        before = self.at(candle, "X")
        # not disabled by its own jog
        for _ in range(5):
            self.assertTrue(candle.enabled("shopJogXPlus"))
        self.assertEqual(self.cancels(candle), 0)
        candle.wait(lambda: self.at(candle, "X") > before + 5, what="more of it")
        x.button(False)
        self.assertCancelled(candle, 0)
        self.assertAtRest(candle, 1)

    def test_ends_when_it_is_disabled(self):
        # by silence: nothing else would end the jog
        candle, x = self.held_down()
        candle.sim({"mute": True})
        self.assertEnabled(candle, "shopJogXPlus", False, 5)
        self.assertCancelled(candle, 0)
        self.assertAtRest(candle, 1)
        # the mouse is still down, and moves on the button: nothing starts by itself
        candle.sim({"mute": False})
        self.assertEnabled(candle, "shopJogXPlus", True)
        x.point("shopJogXPlus", dx=5)
        x.point("shopJogXPlus", dx=-5)
        self.assertAtRest(candle, 1)
        x.button(False)

    def test_ends_when_it_is_hidden(self):
        candle, x = self.held_down()
        candle.click("shopClassic")
        self.assertCancelled(candle, 0)
        self.assertAtRest(candle, 1)

    def test_ends_when_the_mouse_leaves_it(self):
        candle, x = self.held_down()
        x.point("shopState")
        self.assertCancelled(candle, 0)
        self.assertAtRest(candle, 1)
        x.point("shopJogXPlus")                 # back with the button down
        self.assertAtRest(candle, 1)

    def test_a_tap_and_another(self):
        candle, x = self.held_down("shopStep1")
        x.button(False)
        self.free(candle)
        x.click("shopJogXPlus")
        candle.wait(lambda: abs(self.at(candle, "X") - 152) < 1e-6, what="two steps")

    def test_a_release_leaves_go_to_zero_alone(self):
        # and so do the buttons it disables
        candle = self.ready_view(speed=SLOW)
        candle.click("shopGoXY")
        candle.wait(lambda: self.at(candle, "X") < 140, what="X on its way")
        candle.wait(lambda: self.mpos(candle)[:2] == [20, 20], 30, "X0 Y0")
        self.assertEqual(self.cancels(candle), 0)


class Keys(ViewTest):
    def focus(self, candle, x, name):
        for _ in range(60):
            if candle._widget(name).get("focus"):
                return
            x.key("Tab", True)
            x.key("Tab", False)
            time.sleep(0.05)
        self.fail(f"Tab does not reach {name}")

    def hold(self, candle, x, key):
        x.no_repeats()
        x.key(key, True)
        for _ in range(8):
            x.repeat(key, 0.02)
        time.sleep(0.2)
        x.key(key, False)
        time.sleep(0.3)

    def test_no_key_works_the_machine(self):
        candle = self.ready_view()
        x = self.xinput(candle)

        def spindle_speed_sent():
            lines = candle.received()
            return any(re.fullmatch(r"S\d+", l) for l in lines[len(lines) - lines[::-1].index("$H"):])
        # Candle itself sends it once, up to a second or two after homing
        candle.wait(spindle_speed_sent, what="the spindle speed")
        count = len(candle.received())
        for name in "shopJogXPlus", "shopZeroX", "shopGoXY", "shopMain":
            self.focus(candle, x, name)
            for key in "space", "Return", "KP_Enter":
                with self.subTest(name=name, key=key):
                    self.hold(candle, x, key)
        self.assertEqual([l for l in candle.received()[count:] if l != "$G"], [])
        self.assertEqual(candle.state()["sender"], "Stopped")

    def test_no_key_homes_or_resumes(self):
        candle = self.view(prepare=False)
        x = self.xinput(candle)
        for name in "shopMain", "shopUnlock":
            self.focus(candle, x, name)
            self.hold(candle, x, "space")
        self.assertFalse({"$H", "$X"} & set(candle.received()))
        candle.prepare()
        candle.sim({"speed": SLOW})
        candle.click("shopMain")
        self.cutting(candle)
        self.focus(candle, x, "shopMain")
        self.hold(candle, x, "space")
        self.assertEqual(candle.shop_state()["screen"], "Cutting")
        candle.shop("pause")
        self.screen(candle, "Paused")
        self.focus(candle, x, "shopMain")
        self.hold(candle, x, "space")
        self.assertEqual(candle.shop_state()["screen"], "Paused")

    def test_tab_stays_in_the_view(self):
        candle = self.ready_view()
        x = self.xinput(candle)
        inside = {n["name"] for n in self.view_nodes(candle)}
        seen = []
        for _ in range(70):
            x.key("Tab", True)
            x.key("Tab", False)
            time.sleep(0.03)
            seen += [n["name"] for n in self.nodes(candle).values() if n.get("focus")]
        self.assertGreater(len(set(seen)), 20)
        self.assertLessEqual(set(seen), inside)
        # also when a job takes the focus and disables what had it
        candle.sim({"speed": SLOW})
        candle.click("shopMain")
        self.cutting(candle)
        for _ in range(20):
            x.key("Tab", True)
            x.key("Tab", False)
            for node in self.nodes(candle).values():
                if node.get("focus"):
                    self.assertIn(node["name"], inside)

    def test_shortcuts_of_the_classic_view(self):
        keys = {"settings": {"shortcuts": shortcuts(actProgramSend=0x01000038)}}    # F9
        for shop in False, True:
            with self.subTest(shop=shop):
                candle = self.candle(shop=shop, active=False, **keys)
                x = self.xinput(candle)
                x.key("F9", True)
                x.key("F9", False)
                time.sleep(0.5)
                self.assertEqual(candle.state()["sender"] != "Stopped", not shop)


class State(ViewTest):
    def test_silence_is_shown(self):
        candle = self.ready_view()
        self.assertFalse(candle.shop_state()["stale"])
        candle.sim({"mute": True})
        candle.wait(lambda: candle.text("shopState") == "No answer", 5, "the sign")
        self.assertTrue(candle.shop_state()["stale"])
        self.assertIn("does not answer", candle.text("shopNotice"))
        self.assertEnabled(candle, [*JOGS, *ZEROS, "shopGoXY", "shopMain"], False)
        self.assertEnabled(candle, "shopStop", True)
        candle.sim({"mute": False})
        candle.wait(lambda: candle.text("shopState") == "Ready", 5, "the machine to be back")
        self.assertFalse(candle.visible("shopNotice"))

    def test_silence_that_belongs_to_it(self):
        candle = self.view(speed=100)
        candle.tool("gcode_send", command="G53 G0 X290 Y190 Z-70", waitMs=0)
        candle.wait(lambda: self.at(candle, "X") == 290, what="the far end")
        self.free(candle)
        candle.sim({"speed": REAL})
        candle.shop("home")
        self.screen(candle, "Homing")
        for _ in range(35):
            self.assertFalse(candle.shop_state()["stale"])
            time.sleep(0.1)
        self.assertEqual(candle.text("shopState"), "Homing")
        candle.sim({"speed": 100})
        while candle.shop_state()["screen"] == "Homing":
            pass
        for _ in range(20):
            self.assertFalse(candle.shop_state()["stale"])      # nor when it is over
        candle.sim({"alarm": 1})
        self.screen(candle, "Alarm")
        for _ in range(30):
            self.assertFalse(candle.shop_state()["stale"])
            time.sleep(0.1)

    def test_stopped_is_said_once(self):
        candle = self.view(speed=SLOW)
        for _ in range(8):
            self.assertMain(candle, "Start")
            candle.click("shopMain")
            self.cutting(candle)
            candle.click("shopStop")
            seen, end = [], time.monotonic() + 10
            while time.monotonic() < end and (seen[-1:] != ["Stopped"] or candle.shop_state()["screen"] != "Stopped"):
                text = candle.text("shopState")
                if text != "Cutting" and text not in seen[-1:]:
                    seen.append(text)
            self.assertEqual(seen, ["Stopping", "Stopped"])

    def test_a_file_opened_after_a_stop(self):
        candle = self.view(speed=SLOW)
        candle.click("shopMain")
        self.cutting(candle)
        candle.click("shopStop")
        candle.wait(lambda: candle.text("shopState") == "Stopped", what="the stop")
        self.assertTrue(candle.visible("shopRaiseZ"))
        z = self.at(candle, "Z")
        self.assertEnabled(candle, "shopRaiseZ", True)
        candle.sim({"speed": 20})
        candle.click("shopRaiseZ")
        candle.wait(lambda: abs(self.at(candle, "Z") - z - 10) < 1e-6, what="Z")
        candle.load("g55.nc")
        candle.wait(lambda: candle.text("shopState") == "Ready", what="Ready")
        self.assertFalse(candle.visible("shopRaiseZ"))
        self.assertEqual(candle.text("shopFile"), "g55.nc")
        self.assertEqual(candle.text("shopPercent"), "0%")
        self.assertMain(candle, "Start")

    def test_a_file_opened_while_z_is_raised(self):
        # Candle's last report may still be of the jog when the file is there
        candle = self.view(speed=SLOW)
        candle.click("shopMain")
        self.cutting(candle)
        candle.click("shopStop")
        self.assertEnabled(candle, "shopRaiseZ", True, 10)
        candle.click("shopRaiseZ")
        candle.wait(lambda: candle.text("shopState") == "Moving", what="the jog")
        candle.sim({"speed": 0})                # it takes as long as the test wants
        candle.load("g55.nc")
        self.assertEqual(candle.text("shopState"), "Moving")
        candle.sim({"speed": 20})
        candle.wait(lambda: candle.text("shopState") == "Ready", what="Ready")

    def test_fit(self):
        candle = self.view(prepare=False)
        self.assertEqual(candle.text("shopFit"), "Home to see limits")
        candle.prepare()
        candle.wait(lambda: candle.text("shopFit").startswith("Fits, "), what="the result")
        candle = self.view(sim_args=("--set", "131=0"))
        candle.wait(lambda: candle.text("shopFit") == "Machine size unknown", what="the text")

    def test_progress(self):
        candle = self.view(job="g55.nc", speed=SLOW)
        self.assertRegex(candle.text("shopTime"), "^About ")
        candle.click("shopMain")
        candle.wait(lambda: candle.text("shopSystem") == "G55", 20, "the coordinate system")
        candle.wait(lambda: 0 < int(candle.text("shopPercent")[:-1]) < 100, 20, "some progress")
        self.assertRegex(candle.text("shopTime"), " done, .* left$")

    def test_a_temporary_zero_that_was_lost(self):
        candle = self.view(speed=SLOW)
        candle.tool("gcode_send", command="G92 X0", waitMs=0)
        candle.click("shopMain")
        candle.wait(lambda: candle.state()["program"]["currentLine"] > 3, 20, "some of the job")
        candle.click("shopStop")
        candle.wait(lambda: "G92" in candle.text("shopNotice"), what="the notice")
        self.assertTrue(candle.visible("shopNotice"))


class Switching(ViewTest):
    def test_a_whole_job_by_clicks(self):
        candle = self.view(prepare=False, speed=20)
        x = self.xinput(candle)
        self.assertMain(candle, "Home", state="Locked")
        x.click("shopMain")
        self.assertMain(candle, "Start anyway", state="Ready", timeout=30)
        self.assertEqual(candle.text("shopFit"), NO_ZERO)
        candle._declared.append("$H")
        for name, way in ("shopJogXPlus", 1), ("shopJogYPlus", 1), ("shopJogZMinus", -1):
            x.click("shopStep10")
            for _ in range(2):
                before, axis = self.at(candle, name[7]), name[7]
                self.assertEnabled(candle, name, True)
                x.click(name)
                candle.wait(lambda: abs(self.at(candle, axis) - before - 10 * way) < 1e-6, what=name)
                self.free(candle)
        for name in "shopZeroXY", "shopZeroZ":
            self.assertEnabled(candle, name, True)
            x.click(name)
            self.free(candle)
        candle.wait(lambda: self.wpos(candle) == [0, 0, 0], what="the zeros")
        self.assertMain(candle, "Start")
        x.click("shopMain")
        self.finished(candle, 60)
        self.assertEqual(candle.program_lines(also=(re.compile(r"\$J=.*|G10 L20 .*"),)),
                         file_lines(job_path("small.nc")))

    def test_the_choice_is_remembered(self):
        candle = self.candle(prepare=False, active=False)
        self.assertFalse(candle.shop_state()["active"])
        candle.trigger("actViewShop")
        candle.wait(lambda: candle.shop_state()["active"], what="the shop view")
        self.assertTrue(candle.visible("shopMain"))
        candle.restart()
        self.assertTrue(candle.shop_state()["active"])
        self.assertTrue(candle.visible("shopMain"))
        candle.click("shopClassic")
        candle.wait(lambda: not candle.shop_state()["active"], what="the classic view")
        self.assertFalse(candle.visible("shopMain"))
        candle.restart()
        self.assertFalse(candle.shop_state()["active"])

    def test_the_first_time(self):
        for portable in False, True:
            with self.subTest(portable=portable):
                candle = self.candle(shop=None, portable=portable, prepare=False, active=False)
                self.assertEqual(candle.shop_state()["active"], portable)

    def switch(self, candle, on):
        if on:
            candle.trigger("actViewShop")
        else:
            candle.click("shopClassic")
        candle.wait(lambda: candle.shop_state()["active"] == on, what="the other view")

    def test_during_a_job(self):
        candle = self.candle(active=False)
        candle.click("cmdFileSend")
        candle.wait(candle.message_boxes, 60, "the job to finish")
        classic = candle.program_lines()
        candle = self.candle(active=False, speed=SLOW)
        candle.click("cmdFileSend")
        self.cutting(candle)
        for i in range(20):
            self.switch(candle, i % 2 == 0)
        self.assertNotEqual(candle.state()["sender"], "Stopped")
        candle.sim({"speed": 20})
        candle.wait(candle.message_boxes, 60, "the job to finish")
        self.assertEqual(candle.program_lines(), classic)
        self.assertEqual(classic, file_lines(job_path("small.nc")))

    def seen(self, candle):
        """What there is to see: place and state by name."""
        return {name: (node["rect"], node.get("enabled", True))
                for name, node in self.nodes(candle).items()
                if name and not name.startswith("qt_") and node.get("visible", True)}

    def assertSame(self, candle, before, after):
        """Soon: the layout follows."""
        def differs():
            now = after()
            return {n: (before.get(n), now.get(n)) for n in set(before) | set(now)
                    if before.get(n) != now.get(n)}
        deadline = time.monotonic() + 3
        while differs() and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertEqual(differs(), {})

    def test_started_in_the_shop_view(self):
        # the first time, without a saved layout, and with the one saved at the end
        classic = self.candle(active=False)
        shop = self.view()
        for start in "first", "second":
            with self.subTest(start):
                self.switch(shop, False)
                self.assertSame(shop, self.seen(classic), lambda: self.seen(shop))
                self.switch(shop, True)
                classic.restart()
                shop.restart()
                self.assertTrue(shop.shop_state()["active"])
                classic.prepare()
                shop.prepare()

    def test_the_classic_view_is_as_before(self):
        candle = self.candle(active=False)
        seen = lambda: self.seen(candle)
        before, color = seen(), self.background(candle)[0]
        self.assertEqual(color, WHITE)
        for _ in range(3):
            self.switch(candle, True)
            self.switch(candle, False)
        time.sleep(0.5)
        after = seen()
        self.assertEqual({n: v for n, v in after.items() if v != before.get(n)}, {})
        self.assertEqual(set(after), set(before))
        self.assertEqual(self.background(candle)[0], WHITE)

    def test_colors(self):
        candle = self.view()
        color, all_colors = self.background(candle)
        self.assertEqual(color, WELL)
        # the user's text and toolpath colors, and the red of Z moves, are not there
        self.assertFalse(all_colors & {WHITE, (0, 0, 0), (255, 0, 0)})
        candle.click("shopClassic")
        candle.wait(lambda: not candle.shop_state()["active"], what="the classic view")
        self.assertEqual(self.background(candle)[0], WHITE)

    def test_not_in_heightmap_mode(self):
        candle = self.candle(active=False)
        self.assertNotIn("not enabled", self.trigger_text(candle))
        candle.click("shopClassic")
        candle.wait(lambda: not candle.shop_state()["active"], what="the classic view")
        candle.click("cmdHeightMapCreate")
        candle.wait(lambda: not self.action_works(candle), what="the menu entry to be disabled")
        self.assertFalse(candle.shop_state()["active"])
        candle.click("cmdHeightMapMode")
        self.assertTrue(self.action_works(candle))

    def trigger_text(self, candle):
        return candle.tool("action_trigger", objectName="actViewShop")

    def action_works(self, candle):
        try:
            self.trigger_text(candle)
        except Exception:
            return False
        return True


class FloatingDocks(ViewTest):
    """A dock torn off the main window is a window of its own, above it."""

    def windows(self, candle):
        """The floating docks there are to see: name -> place."""
        return {w["name"]: w["rect"] for w in
                json.loads(candle.tool("ui_tree", maxNodes=2000))["windows"]
                if w["class"] == "QDockWidget" and w.get("visible", True)}

    def tear_off(self, candle, x, name):
        x.point(name, corner=(30, 8))
        for _ in range(2):
            x.button(True)
            x.button(False)
        candle.wait(lambda: name in self.windows(candle), what=f"{name} to float")
        x.focus()

    def classic(self, candle, on=True):
        candle.click("shopClassic") if on else candle.trigger("actViewShop")
        candle.wait(lambda: candle.shop_state()["active"] != on, what="the other view")

    def assertStopWorks(self, candle, x):
        """By a real click while cutting."""
        self.assertMain(candle, "Start")
        candle.sim({"speed": REAL})
        candle.click("shopMain")
        self.cutting(candle)
        since = len(self.marks(candle))
        x.click("shopStop")
        self.assertStoppedCleanly(candle, since)

    def test_stop_is_on_top(self):
        candle = self.candle(active=False)
        x = self.xinput(candle)
        self.tear_off(candle, x, "dockDevice")
        before = self.windows(candle), x.windows()
        self.assertEqual(len(before[1]), 2)
        self.classic(candle, False)
        self.assertEqual(self.windows(candle), {})
        self.assertEqual(len(x.windows()), 1)
        self.assertStopWorks(candle, x)
        self.classic(candle)
        self.assertEqual((self.windows(candle), x.windows()), before)
        self.assertTrue(candle.visible("cmdHome"))

    def test_the_layout_is_kept(self):
        # as a restart of the classic view keeps it
        candle = self.candle(active=False)
        x = self.xinput(candle)
        self.tear_off(candle, x, "dockDevice")
        candle.restart()
        before = self.windows(candle), x.windows()
        self.assertEqual(list(before[0]), ["dockDevice"])
        self.classic(candle, False)
        for _ in range(2):
            candle.restart()
            self.assertTrue(candle.shop_state()["active"])
            self.assertEqual(self.windows(candle), {})
            self.assertEqual(len(x.windows()), 1)
        x = self.xinput(candle)
        candle.load("small.nc")     # first: opening a file ends a wish to home that still waits
        candle.shop("home")
        self.assertStopWorks(candle, x)
        self.classic(candle)
        self.assertEqual((self.windows(candle), x.windows()), before)
        candle.restart()
        self.assertEqual((self.windows(candle), x.windows()), before)

    def test_shown_while_the_view_is_open(self):
        candle = self.scripted(active=False)

        def dock(code):
            candle.tool("ui_set", objectName="txtTestScript", value="var all = QApplication.topLevelWidgets();"
                        "for (var i = 0; i < all.length; i++)"
                        f"if (all[i].objectName == 'frmMain') all[i].dockDevice.{code};")
            candle.click("cmdTestScript")
        self.classic(candle, False)
        dock("floating = true")
        self.assertEqual(self.windows(candle), {})
        self.classic(candle)
        self.assertEqual(list(self.windows(candle)), ["dockDevice"])
        dock("visible = false")
        candle.wait(lambda: not self.windows(candle), what="the dock to go")
        self.classic(candle, False)
        self.classic(candle)
        self.assertEqual(self.windows(candle), {})      # what was hidden stays it
        self.classic(candle, False)
        dock("visible = true")
        self.assertEqual(self.windows(candle), {})
        self.classic(candle)
        self.assertEqual(list(self.windows(candle)), ["dockDevice"])


class Layout(ViewTest):
    def test_everything_fits(self):
        candle = self.view()
        x = self.xinput(candle)
        for width, height in SIZES:
            for alarm in False, True:
                with self.subTest(width=width, height=height, alarm=alarm):
                    x.resize(width, height)
                    if alarm:
                        candle.sim({"alarm": 9})
                        self.screen(candle, "Alarm")
                    else:
                        self.screen(candle, "Ready")
                    self.assertLaidOut(candle, width, height, MACHINE + [
                        "shopWorkX", *["shopPanelHome", "shopPanelUnlock"] * alarm])
                    if alarm:
                        candle.shop("home")
                        self.screen(candle, "Ready", 30)

    def test_console(self):
        candle = self.view()
        self.assertFalse(candle.visible("txtConsole"))
        candle.click("shopConsole")
        candle.wait(lambda: candle.visible("txtConsole"), what="the console")
        x = self.xinput(candle)
        x.click("cmdClearConsole")              # it is on top of the 3D view
        candle.wait(lambda: candle.text("txtConsole") == "", what="the click")
        candle.click("shopConsole")
        candle.wait(lambda: not candle.visible("txtConsole"), what="the console to go")


class BigFile(ViewTest):
    def progress(self, candle):
        """Of the lines that are read, 0 to 1."""
        for window in json.loads(candle.tool("ui_tree", filter="QProgress"))["windows"]:
            for node in window.get("children", ()):
                if node["class"] == "QProgressBar" and window["class"] == "QProgressDialog":
                    return node["value"] / node["maximum"]

    def big(self, lines):
        with tempfile.NamedTemporaryFile("w", suffix=".nc", delete=False) as f:
            f.write("G21 G90\n")
            for i in range(lines):
                f.write(f"G1 X{i % 100}.{i % 7} Y{i // 100 % 100} F1000\n")
        self.addCleanup(os.remove, f.name)
        return f.name

    def arcs(self, lines):
        """Quick to read, and long to make a toolpath of: small half circles, row after row,
        of 36 lines each."""
        with tempfile.NamedTemporaryFile("w", suffix=".nc", delete=False) as f:
            f.write("G21 G90 G17\nG0 X0 Y0\nG1 Z-1 F500\n")
            for i in range(lines):
                row, column = divmod(i, 250)
                x, way = (column + 1, 0.5) if row % 2 == 0 else (249 - column, -0.5)
                y = f"{row * 150 / lines * 250:.3f}"
                # straight to the next row: Grbl refuses an arc with two different radii
                f.write(f"G1 X{x} Y{y} F1000\n" if column == 0 else f"G2 X{x} Y{y} I{way} J0 F1000\n")
        self.addCleanup(os.remove, f.name)
        return f.name

    def opening(self, candle, path):
        """Until it is under way."""
        candle.tool("file_load", path=path, wait=False)
        candle.wait(lambda: self.loading(candle), 20, "the file to be read")

    def loading(self, candle):
        return candle.shop_state()["loading"]

    def opened(self, candle):
        candle.wait(lambda: not self.loading(candle), 60, "the file to be open")

    def test_a_relief_has_straight_edges(self):
        """Fewer lines are drawn than there are, but each row still goes to its end.
        Not at the work zero, whose mark would lie on it."""
        with tempfile.NamedTemporaryFile("w", suffix=".nc", delete=False) as f:
            f.write("G21 G90\nG0 X20 Y20\nG1 Z-1 F500\n")
            for row in range(900):
                count = 99 + row // 60 % 3      # or each row would hide what the last one lacks
                for i in range(count + 1):
                    at = 200 * (i if row % 2 == 0 else count - i) / count
                    f.write(f"G1 X{20 + at:.3f} Y{20 + row / 6:.3f} Z{-1 - i % 3 / 10} F1000\n")
        self.addCleanup(os.remove, f.name)
        candle = self.view()
        x = self.xinput(candle)
        x.resize(1280, 800)
        self.opening(candle, f.name)
        self.opened(candle)
        candle.click("cmdTop")
        candle.click("cmdFit")
        time.sleep(2)
        left, top, width, height = {n["name"]: n["rect"] for n in self.view_nodes(candle)}["glwVisualizer"]
        ends = []
        for y in range(top, top + height):
            path = [i for i, c in enumerate(x.screen_row(left, y, width - 120))
                    if all(abs((c >> s & 255) - p) < 12 for s, p in zip((16, 8, 0), PATH))]
            path = [i for i in path if i > path[0] + 5]     # the outline of the table is as gray
            if len(path) > 200:
                ends.append(path[-1])   # at the other end is the tool
        self.assertGreater(len(ends), 100)
        ends = ends[3:-3]
        self.assertLessEqual(max(ends) - min(ends), 1, ends)

    def test_candle_answers_all_the_time(self):
        """Also after the last line was read, when the toolpath is made of the arcs."""
        candle = self.view()
        self.opening(candle, self.arcs(100000))
        delays = []
        while not delays or self.loading(candle):
            start = time.monotonic()
            candle.shop_state()
            delays.append(round(time.monotonic() - start, 2))
        self.assertGreater(len(delays), 5)
        # the last answer had to wait for the first picture, which takes its time in a test
        self.assertLess(max(delays[:-1]), 0.5, delays)
        self.assertLess(delays[-1], 2, delays)

    def test_nothing_is_said_about_the_fit_meanwhile(self):
        candle = self.ready_view(job="outside.nc")
        candle.wait(lambda: candle.text("shopFit") == "Goes 120 mm past X+", what="the fit of the old file")
        self.assertTrue(candle.state()["outline"]["visible"])
        self.opening(candle, self.arcs(100000))
        seen = []
        while True:
            now = candle.text("shopFit"), candle.shop_state()["fitProblem"], candle.state()["outline"]["visible"]
            if not self.loading(candle):    # so it was loading when that was asked
                break
            seen.append(now)
        self.assertGreater(len(seen), 5)
        self.assertEqual(set(seen), {("", False, False)})
        candle.wait(lambda: candle.text("shopFit").startswith("Fits, "), what="the fit of the new file")
        self.assertTrue(candle.state()["outline"]["visible"])

    def test_stop_works_when_all_lines_are_read(self):
        candle = self.ready_view()
        x = self.xinput(candle)
        x.point("shopStop")
        candle.tool("gcode_send", command="G1 X0 F100", waitMs=0)
        candle.wait(lambda: self.sim_state(candle) == "Run", what="a long move")
        self.opening(candle, self.arcs(100000))
        candle.wait(lambda: self.progress(candle) == 1, 20, "the last line")
        start = time.monotonic()
        x.button(True)
        x.button(False)
        candle.wait(lambda: HOLD in self.bytes(candle), 20, "the hold")
        self.assertLess(time.monotonic() - start, 1)     # seconds without this, also at full load
        self.assertTrue(self.loading(candle), "the file was opened too fast for this test")

    def test_nothing_moves_while_a_file_is_opened(self):
        candle = self.ready_view()
        x = self.xinput(candle)
        candle.click("shopConsole")
        candle.wait(lambda: candle.visible("cboCommand"), what="the console")
        x.click("cboCommand")
        candle.tool("ui_set", objectName="cboCommand", value="G0X10")
        received = len(candle.received())
        self.opening(candle, self.arcs(100000))
        x.key("Return", True)
        x.key("Return", False)
        x.click("cmdCommandSend")
        for command in "G0X11", "$H", "$J=G91X1F100", "M3S100":
            candle.tool("gcode_send", command=command, waitMs=0)
        for tool, action in ("motion_control", "resume"), ("job_control", "start"):
            with self.assertRaises(ToolError):
                candle.tool(tool, action=action)
        self.assertFalse(MOVING & set(candle.shop_state()["may"]))
        nodes = self.nodes(candle)
        for name in LENT:
            self.assertFalse(nodes[name].get("enabled", True), name)
        self.assertTrue(self.loading(candle), "the file was opened too fast for this test")
        self.opened(candle)
        self.free(candle)
        self.assertEqual([l for l in candle.received()[received:] if not re.match(r"\$[$#G]|S\d", l)], [])
        self.assertNotIn(RESUME, self.bytes(candle))
        self.assertEqual(candle.state()["sender"], "Stopped")
        nodes = self.nodes(candle)
        for name in LENT:
            self.assertTrue(nodes[name].get("enabled", True), name)
        x.click("cmdCommandSend")
        candle.wait(lambda: "G0X10" in candle.received(), what="the line when it is open")

    def test_turning_off_works_while_a_file_is_opened(self):
        candle = self.scripted(shop=True, active=False)
        received = len(candle.received())
        self.opening(candle, self.arcs(100000))
        refused = "G0X11M5", "M5G1X12F100", "M3M5", "M8", "M50", "G4P1M9", "M5 (off)", "M5;off"
        for command in "M5", "m9 ", "M05\tM9", *refused:
            candle.tool("gcode_send", command=command, waitMs=0)
        self.run_script(candle, "app.device.sendCommand('M5 M9');"
                                "app.device.sendRuntimeCommand('M9\\n');"
                                "app.device.sendRuntimeCommand('M3S100\\n');"
                                "app.device.sendRuntimeCommand('M5\\nG0X9\\n');")
        self.assertTrue(self.loading(candle), "the file was opened too fast for this test")
        self.opened(candle)
        self.free(candle)
        self.assertEqual([l for l in candle.received()[received:] if not re.match(r"\$[$#G]|S\d", l)],
                         ["M5", "m9 ", "M05\tM9", "M5 M9", "M9"])

    def test_nothing_hides_in_a_harmless_line_while_a_file_is_opened(self):
        """Grbl gets the text as it is: a line ends in a comment too, and a real-time
        character counts anywhere."""
        candle = self.scripted(shop=True, active=False)
        hidden = "(\nG0X10)", "(\rG0X10)", "(~)", ";~", "(\x85)", "(\x90)", "\nG0X10", "\n\n~"
        commands = [c + h for c in ("M5", "S100", "G54", "$X", "$110=1300", "[ESP800]") for h in hidden]
        self.opening(candle, self.arcs(100000))
        received, count = len(candle.received()), len(self.bytes(candle))
        self.run_script(candle, f"var lines = {json.dumps(commands)};"
                                "for (var i = 0; i < lines.length; i++) {"
                                "app.device.sendCommand(lines[i]); app.device.sendRuntimeCommand(lines[i]); }")
        self.assertTrue(self.loading(candle), "the file was opened too fast for this test")
        self.opened(candle)
        self.free(candle)
        self.assertEqual([l for l in candle.received()[received:]
                          if not re.fullmatch(r"\$[$#G]|S\d+", l)], [])
        self.assertEqual(self.bytes(candle)[count:], [])

    def test_go_to_zero_does_not_go_on(self):
        candle = self.ready_view(at="X150 Y100 Z-75")
        candle.shop("goToXY0")
        candle.wait(lambda: self.jogs(candle), what="Z to go up")
        self.opening(candle, self.arcs(100000))
        candle.sim({"speed": 100})
        self.opened(candle)
        self.free(candle)
        self.assertEqual(self.mpos(candle)[:2], [150, 100])

    def test_the_view_while_a_file_is_opened(self):
        """Its toolpath is being written then: nothing may read it."""
        candle = self.view()
        x = self.xinput(candle)
        path = self.arcs(100000)
        for _ in range(2):
            self.opening(candle, path)
            count = 0
            while self.loading(candle):
                x.resize(*SIZES[count % 2])     # paints it
                x.point("glwVisualizer", corner=(100, 100))
                x.button(True)
                x.point("glwVisualizer", corner=(130, 120))
                x.button(False)
                count += 1
            self.assertGreater(count, 2)
        self.assertMain(candle, "Start")
        self.assertIn(PATH, self.background(candle)[1])

    def test_an_aborted_file(self):
        candle = self.view()
        self.opening(candle, self.arcs(100000))
        candle.tool("ui_click", text="Abort")
        self.opened(candle)
        self.assertMain(candle, "Start", False)
        self.assertEqual(candle.text("shopFile"), "No file open")
        self.assertIn("not opened", candle.text("shopNotice"))
        self.assertEqual(candle.state()["program"]["fileName"], "")
        candle.load("g55.nc")
        self.assertMain(candle, "Start")
        self.assertEqual(candle.text("shopFile"), "g55.nc")
        self.assertFalse(candle.visible("shopNotice"))

    def test_candle_stays_while_a_file_is_opened(self):
        candle = self.view()
        self.opening(candle, self.arcs(100000))
        candle.trigger("actFileExit")
        self.opened(candle)
        self.assertMain(candle, "Start")
        candle.restart()

    def test_an_aborted_file_in_the_classic_view(self):
        candle = self.candle(active=False)
        path = self.big(400000)
        self.opening(candle, path)
        candle.tool("ui_click", text="Abort")
        self.opened(candle)
        program = candle.state()["program"]
        self.assertEqual(program["fileName"], path)
        self.assertLess(program["lineCount"], 400000)

    def test_stop_works_while_a_file_is_opened(self):
        candle = self.ready_view()
        x = self.xinput(candle)
        path = self.big(400000)
        candle.click("shopStepHold")
        self.held(candle, x=1)
        x.point("shopStop")
        cancels = self.cancels(candle)
        loading = threading.Thread(target=candle.tool, args=("file_load",), kwargs={"path": path})
        loading.start()
        self.addCleanup(loading.join)
        time.sleep(0.4)
        x.button(True)
        x.button(False)
        deadline = time.monotonic() + 1.5
        while self.cancels(candle) == cancels and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(loading.is_alive(), "the file was opened too fast for this test")
        self.assertGreater(self.cancels(candle), cancels)


if __name__ == "__main__":
    unittest.main()
