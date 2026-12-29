"""The shop view at its smallest size, in every state: nothing is cut off, nothing covers anything
else, and the buttons used at the machine are big enough.

Run: python3 tests/e2e/run_parallel.py test_small
"""

import json
from itertools import combinations

from harness import G54
from test_messages import ALWAYS, ASK, MessageTest
from test_stop_pause import SLOW
from test_view import MACHINE

# A screen of 768 lines less the title bar and the taskbar of Windows 10
SMALLEST = 1024, 690
OVER = "shopPanel", "shopConsoleFrame", "glwVisualizer"      # they have a place of their own


class Smallest(MessageTest):
    def small(self, candle):
        self.xinput(candle).resize(*SMALLEST)
        candle.wait(lambda: self.view_nodes(candle)[0]["rect"][2:] == list(SMALLEST), 5, "the size")

    def assertAllThere(self, candle, buttons=ALWAYS, panel=()):
        """buttons: those that must be in sight, panel: those of the panel."""
        names = {*buttons, *panel}
        candle.wait(lambda: names <= self.seen(candle), 5, "the buttons")
        groups = {name: [] for name in ("shopView", *OVER)}
        rects = {}

        def walk(node, group):
            if not node.get("visible", True):
                return
            group = node["name"] if node["name"] in OVER else group
            children = [n for n in node.get("children", ()) if n.get("visible", True)]
            rects[node["name"]] = node["rect"]
            if node["class"] in ("QLabel", "FileLabel", "QPushButton", "MachineButton", "JogButton", "QProgressBar",
                                 "QToolButton") or node["name"].startswith("shop") and not children:
                groups[group].append((node["name"], node["rect"]))
            for child in children:
                walk(child, group)
        walk(json.loads(candle.tool("ui_tree", root="shopView", maxNodes=500)), "shopView")

        frame = rects["shopViewFrame"]
        groups["shopView"].append(("shopViewFrame", frame))
        self.assertGreaterEqual(frame[3], 150)
        for group, found in groups.items():
            left, top, width, height = rects["shopView"] if group == "shopView" else frame
            if group == "shopPanel" and found:
                x, y, w, h = rects[group]
                self.assertTrue(x >= left and y >= top and x + w <= left + width and y + h <= top + height,
                                f"the panel {rects[group]} in {frame}")
                left, top, width, height = rects[group]
            for name, (x, y, w, h) in found:
                self.assertTrue(x >= left and y >= top and x + w <= left + width and y + h <= top + height,
                                f"{name} {(x, y, w, h)} in {group} {(left, top, width, height)}")
            for (a, (ax, ay, aw, ah)), (b, (bx, by, bw, bh)) in combinations(found, 2):
                self.assertTrue(ax + aw <= bx or bx + bw <= ax or ay + ah <= by or by + bh <= ay, f"{a} on {b}")
        for name in names:
            self.assertGreaterEqual(min(rects[name][2:]), 44, name)

    def test_it_can_be_that_small(self):
        """As its user drags it: the X server itself lets it be smaller."""
        candle = self.view()
        self.assertEqual(self.xinput(candle).smallest(), SMALLEST)

    def test_locked_ready_cutting_paused_stopped(self):
        candle = self.view(prepare=False, speed=20)
        self.small(candle)
        self.assertMain(candle, "Home", state="Locked")
        self.assertAllThere(candle, MACHINE + ["shopUnlock"])
        candle.click("shopMain")
        self.assertMain(candle, "Start anyway", state="Ready", timeout=30)
        self.assertAllThere(candle, MACHINE)
        candle.set_offset(*G54)
        self.assertMain(candle, "Start")
        candle.sim({"speed": SLOW})
        candle.click("shopMain")
        self.cutting(candle)
        self.assertAllThere(candle)
        self.assertMain(candle, "Pause")
        candle.click("shopMain")
        self.screen(candle, "Paused")
        self.assertAllThere(candle)
        candle.click("shopStop")
        self.screen(candle, "Stopped")
        self.assertAllThere(candle, MACHINE + ["shopRaiseZ"])
        candle.click("shopConsole")
        self.assertAllThere(candle, MACHINE + ["shopRaiseZ"])

    def test_alarm(self):
        candle = self.view()
        self.small(candle)
        for alarm in range(1, 11):
            candle.sim({"alarm": alarm})
            self.screen(candle, "Alarm")
            self.assertAllThere(candle, MACHINE, ["shopPanelHome", "shopPanelUnlock"])
            candle.shop("home")
            self.screen(candle, "Ready", 30)

    def test_error(self):
        wrong = [f"G5 X{i}" for i in range(5)]        # they are on their way together
        for lines in [], wrong:
            candle = self.error(self.job("G21 G90", *lines, "G4 P1") if lines else "error.nc")
            self.small(candle)
            if lines:
                candle.wait(lambda: "And 2 more" in candle.text("shopPanelText"), what="all of them")
            self.assertAllThere(candle, panel=["shopPanelConsole", "shopPanelSkip", "shopPanelStop"])
            self.doCleanups()

    def test_waiting(self):
        comment = "pull the fan off the collet nut and do not move the machine at all until " * 5
        candle = self.start(self.job("G21 G90", "M3 S1000 (on)", *[f"({comment[i:i + 100]})" for i in (0, 100, 200)],
                                     "M0", "G4 P0.02"))
        self.panel(candle, "Waiting")
        self.small(candle)
        candle.wait(lambda: candle.visible("shopPanelSpindle"), what="the line about the spindle")
        self.assertAllThere(candle)

    def test_tool_change(self):
        candle = self.start(self.job("G21 G90", "M3 S1001 (on)", "M6 T2", "G1 X5 F600"), settings=ASK,
                            sim_args=("--accept-m6",))
        self.panel(candle, "ToolCommands")
        self.small(candle)
        self.assertAllThere(candle, panel=["shopPanelSend", "shopPanelDontSend"])
        candle.click("shopPanelDontSend")
        self.panel(candle, "ToolChange")
        self.assertAllThere(candle, MACHINE)
        for is_open in True, False:                     # and then it is held
            candle.sim({"door": is_open})
            candle.wait(lambda: candle.shop_state()["may"].count("resume") == (not is_open), what="the door")
            self.assertAllThere(candle, MACHINE)

    def test_connection_lost(self):
        candle = self.candle(speed=SLOW, shop=True, active=False)
        self.small(candle)
        candle.shop("start")
        self.cutting(candle)
        candle.sim({"disconnect": True})
        candle.wait(lambda: candle.visible("shopNotice"), 5, "the notice")
        self.assertAllThere(candle, MACHINE)

    def test_no_answer_with_a_question(self):
        """The most there can be above the 3D view: a notice, and a panel over it."""
        candle = self.error()
        self.small(candle)
        candle.sim({"mute": True})
        candle.wait(lambda: candle.text("shopState") == "No answer", 20, "that it is said")
        self.assertAllThere(candle, panel=["shopPanelConsole", "shopPanelSkip", "shopPanelStop"])

    def test_done(self):
        candle = self.start("small.nc")
        self.finished(candle)
        self.small(candle)
        self.assertAllThere(candle, MACHINE, ["shopPanelClose"])
