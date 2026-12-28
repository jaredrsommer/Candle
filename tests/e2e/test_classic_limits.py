"""Classic view: the Hold jog and the machine outline stay within the travel.

Grbl builds differ in the side of zero that their travel lies on. Once homed it
is read from the machine; before that Candle's "reference" settings count.

Run: python3 tests/e2e/run_parallel.py test_classic_limits
"""

import re
import time
import unittest

from test_stop_pause import ShopTest

TRAVEL = (300, 200, 80)
BUTTONS = {"cmdXPlus": (0, 1), "cmdXMinus": (0, -1), "cmdYPlus": (1, 1), "cmdYMinus": (1, -1),
           "cmdZPlus": (2, 1), "cmdZMinus": (2, -1)}
HOLD = {"jogStep": 0, "jogFeed": 5}


class ClassicLimits(ShopTest):
    def classic(self, home=True, **options):
        candle = self.candle(prepare=home, active=False, settings=HOLD, **options)
        if home:
            candle.wait(lambda: candle.shop_state()["limitsKnown"], what="the limits")
        return candle

    def hold(self, candle, button):
        """Push a jog button, let go, and return the distance that was asked for."""
        jogs = len(self.jogs(candle))
        candle.press(button)
        try:
            candle.wait(lambda: len(self.jogs(candle)) > jogs, 3, "the jog line")
        except AssertionError:
            return 0
        finally:
            candle.release(button)
            candle.wait(lambda: candle.sim({"get": "state"})["state"] in ("Idle", "Alarm"),
                        what="the jog to end")
        values = re.search(r"X(\S+)Y(\S+)Z(\S+)F", self.jogs(candle)[jogs]).groups()
        return float(values[BUTTONS[button][0]])

    def outline(self, candle):
        """In machine coordinates: left, right, front, back, z."""
        o, zero = candle.state()["outline"], candle.sim({"get": "wco"})["wco"]
        return (o["left"] + zero[0], o["right"] + zero[0], o["front"] + zero[1],
                o["back"] + zero[1], o["z"] + zero[2])

    def assertOutline(self, candle, expected):
        try:
            candle.wait(lambda: all(abs(a - b) < 0.01 for a, b in
                                    zip(self.outline(candle), expected)), 3, "the outline")
        except AssertionError:
            self.assertPos(self.outline(candle), expected, 2)

    def test_hold_from_the_home_corner(self):
        for sign in (1, 1, -1), (-1, -1, -1):
            for soft in "0", "1":
                with self.subTest(sign=sign, soft_limits=soft):
                    candle = self.classic(home_sign=sign, sim_args=("--set", f"20={soft}"))
                    for button, (axis, way) in BUTTONS.items():
                        at = self.mpos(candle)[axis]
                        end = TRAVEL[axis] if sign[axis] > 0 else 0
                        left = end - at if way > 0 else at - end + TRAVEL[axis]
                        with self.subTest(button):
                            asked = self.hold(candle, button)
                            self.assertAlmostEqual(asked * way, left - 1, delta=0.002)
                            candle.wait(lambda: candle.state()["device"] == "Idle", what="rest")
                            time.sleep(0.2)
                    self.assertNotIn("ALARM", candle._log("sim"))

    def test_the_outline(self):
        for sign in (1, 1, -1), (-1, -1, -1):
            with self.subTest(sign):
                candle = self.classic(home_sign=sign)
                x, y = ((0, 300), (0, 200)) if sign[0] > 0 else ((-300, 0), (-200, 0))
                self.assertOutline(candle, (*x, *y, -80))
                self.assertTrue(candle.state()["outline"]["visible"])

    def test_as_before_until_it_is_homed(self):
        # by the reference settings alone, right or wrong
        for plus, x, z in (False, (0, 300), 0), (True, (-300, 0), -80):
            with self.subTest(plus=plus):
                candle = self.candle(prepare=False, active=False, home_sign=(-1, -1, -1), settings={
                    **HOLD, "referenceXPlus": plus, "referenceZPlus": plus})
                self.assertOutline(candle, (*x, 0, 200, z))
                candle.unlock()
                self.assertEqual(self.hold(candle, "cmdXMinus"), -300)
                candle.wait(lambda: candle.state()["device"] == "Idle", what="rest")
                candle.home()
                self.assertOutline(candle, (-300, 0, -200, 0, -80))
                candle.sim({"alarm": 9})        # and once homed is lost
                self.assertOutline(candle, (*x, 0, 200, z))

    def test_at_once_when_homing_tells_the_directions(self):
        # Grbl does not repeat the offset in every report
        for shop in False, True:
            with self.subTest(shop=shop):
                candle = self.candle(prepare=False, active=shop, home_sign=(-1, -1, -1),
                                     settings={**HOLD, "referenceZPlus": False})
                self.assertOutline(candle, (0, 300, 0, 200, 0))
                candle.sim({"wco_every": 100000})
                time.sleep(0.3)
                candle.home()
                self.assertOutline(candle, (-300, 0, -200, 0, -80))

    def test_hidden_in_the_shop_view_until_homed(self):
        candle = self.candle(prepare=False)
        self.assertFalse(candle.state()["outline"]["visible"])
        candle.shop("deactivate")
        self.assertTrue(candle.state()["outline"]["visible"])
        candle.shop("activate")
        self.assertFalse(candle.state()["outline"]["visible"])
        candle.home()
        candle.wait(lambda: candle.state()["outline"]["visible"], what="the outline")
        candle.sim({"alarm": 9})
        candle.wait(lambda: not candle.state()["outline"]["visible"], what="it to be hidden")


if __name__ == "__main__":
    unittest.main()
