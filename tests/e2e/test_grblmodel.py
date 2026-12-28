"""Tests for the GRBL model behind `tools/firmwaresim.py --model`.

Run: python3 -m unittest tests/e2e/test_grblmodel.py
"""

import contextlib
import io
import json
import os
import socket
import subprocess
import sys
import time
import unittest

TOOLS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tools")
sys.path.insert(0, TOOLS)

from firmwaresim import MODEL_SETTINGS, Machine  # noqa: E402
from grblmodel import BufferOverflow, GrblModel  # noqa: E402

BANNER = "Grbl 1.1f ['$' for help]"
UNLOCK = "[MSG:'$H'|'$X' to unlock]"


def make(home_sign=(-1, -1, -1), accept_m6=False, **overrides):
    """A model with the simulator's settings; override with s20=1 etc."""
    settings = dict(MODEL_SETTINGS)
    settings.update({k[1:]: str(v) for k, v in overrides.items()})
    return GrblModel(settings, home_sign, accept_m6)


def free(**overrides):
    """A model with no homing lock and no hard limits, at machine zero."""
    overrides.setdefault("s21", 0)
    overrides.setdefault("s22", 0)
    return make(**overrides)


def send(model, *lines):
    out = []
    for line in lines:
        out += model.feed((line + "\n").encode())
    return out


def run(model, seconds=60.0):
    return model.step(seconds)


def status(model):
    return model.feed(b"?")[0]


class Base(unittest.TestCase):
    def assertPos(self, actual, expected):
        for a, e in zip(actual, expected):
            self.assertAlmostEqual(a, e, places=3, msg=f"{actual} != {expected}")


class DoorSleepCard(Base):
    def test_the_door(self):
        model = free()
        send(model, "M3 S1000", "G1 X10 F600")
        run(model, 0.5)
        model.set_door(True)
        self.assertEqual(model.state, "Door:2")
        run(model, 1)
        where = model.mpos[0]
        self.assertEqual((model.state, model.spindle), ("Door:1", 0))
        model.feed(b"~!")                       # not while it is open
        run(model, 1)
        self.assertEqual((model.state, model.mpos[0]), ("Door:1", where))
        model.set_door(False)
        self.assertEqual(model.state, "Door:0")
        model.feed(b"~")
        self.assertEqual((model.state, model.spindle), ("Run", 1000))
        run(model)
        self.assertPos(model.mpos, (10, 0, 0))

    def test_a_reset_with_the_door_open(self):
        model = free()
        send(model, "G1 X10 F600")
        run(model, 0.5)
        model.set_door(True)
        run(model, 1)
        self.assertEqual(model.feed(b"\x18"), [BANNER])
        self.assertEqual(model.state, "Door:1")
        model.set_door(False)
        model.feed(b"~")
        self.assertEqual(model.state, "Idle")

    def test_the_door_ends_a_jog(self):
        model = free()
        send(model, "$J=G91 X50 F600")
        run(model, 0.5)
        model.set_door(True)
        run(model, 1)
        model.set_door(False)
        model.feed(b"~")
        run(model)
        self.assertEqual(model.state, "Idle")
        self.assertLess(model.mpos[0], 10)

    def test_sleep(self):
        model = free()
        self.assertEqual(send(model, "$SLP"), ["[MSG:Sleeping]", "ok"])
        self.assertEqual(send(model, "G0 X5"), [])
        self.assertTrue(status(model).startswith("<Sleep|"))
        self.assertEqual(model.feed(b"\x18"), [BANNER, UNLOCK])
        self.assertEqual(model.state, "Alarm")

    def test_a_job_from_the_card(self):
        model = free()
        out = model.run_from_card("a.nc", ["G21", "G1 X5 F600", "G1 X10 F600"])
        self.assertEqual(out, [])
        self.assertIn("|SD:100.00,a.nc", status(model))
        self.assertEqual(run(model), [])
        self.assertPos(model.mpos, (10, 0, 0))
        self.assertNotIn("SD:", status(model))
        self.assertEqual(send(model, "G1 X5"), ["ok"])


class AlarmLockAndHoming(Base):
    def test_powers_up_locked_and_rejects_moves(self):
        m = make()
        self.assertEqual(m.state, "Alarm")
        self.assertEqual(send(m, "G0 X-1"), ["error:9"])
        self.assertEqual(send(m, "$J=G91X-1F100"), ["error:8"])
        self.assertEqual(send(m, "$G")[-1], "ok")
        self.assertEqual(m.feed(b"\x18"), [BANNER, UNLOCK])
        self.assertEqual(m.state, "Alarm")

    def test_not_locked_without_homing(self):
        m = make(s22=0)
        self.assertEqual(m.state, "Idle")
        self.assertEqual(send(m, "$H"), ["error:5"])

    def test_homing_answers_ok_when_finished_at_pulloff(self):
        for sign in ((-1, -1, -1), (1, -1, 1)):
            m = make(home_sign=sign)
            self.assertEqual(send(m, "$H"), [])
            self.assertEqual(m.state, "Home")
            self.assertEqual(run(m), ["ok"])
            self.assertEqual(m.state, "Idle")
            self.assertPos(m.mpos, [s * 4.0 for s in sign])

    def test_status_is_not_answered_until_homing_is_done(self):
        m = make()
        send(m, "$H")
        self.assertEqual(m.feed(b"?"), [])
        out = run(m)
        self.assertTrue(out[0].startswith("<Home|MPos:-4.000,-4.000,-4.000|"), out)
        self.assertEqual(out[1], "ok")

    def test_reset_during_homing(self):
        m = make()
        send(m, "$H")
        m.step(0.1)
        self.assertEqual(m.feed(b"\x18"), ["ALARM:6", BANNER, UNLOCK])
        self.assertEqual(m.state, "Alarm")
        self.assertEqual(run(m), [])

    def test_unlock(self):
        m = make()
        self.assertEqual(send(m, "$X"), ["[MSG:Caution: Unlocked]", "ok"])
        self.assertEqual(m.state, "Idle")


class Settings(Base):
    def test_a_setting_is_written_at_rest_only(self):
        m = free()
        self.assertEqual(send(m, "$130=100.5"), ["ok"])
        self.assertIn("$130=100.5", send(m, "$$"))
        self.assertEqual(send(m, "$130=X", "$999=1"), ["error:3", "error:3"])
        send(m, "G1 X-5 F600")
        m.step(0.1)
        self.assertEqual(send(m, "$130=200"), ["error:8"])
        self.assertIn("$130=100.5", send(free(s130="100.5"), "$$"))

    def test_restoring_the_defaults_resets(self):
        m = free()
        send(m, "$130=100", "G91")
        out = send(m, "$RST=$")
        self.assertEqual(out[1], "ok")
        self.assertTrue(out[-1].startswith("Grbl"))
        self.assertIn("$130=300.000", send(m, "$$"))
        self.assertIn("G90", send(m, "$G")[0])


class Motion(Base):
    def test_feed_move_takes_cruise_plus_acceleration_time(self):
        # 10 mm at 10 mm/s with 10 mm/s^2: 1.0 s of travel plus 1.0 s of ramps.
        m = free()
        self.assertEqual(send(m, "G1 X10 F600"), ["ok"])
        self.assertEqual(m.state, "Run")
        m.step(1.99)
        self.assertEqual(m.state, "Run")
        m.step(0.02)
        self.assertEqual(m.state, "Idle")
        self.assertPos(m.mpos, [10, 0, 0])

    def test_small_steps_match_one_big_step(self):
        m = free()
        send(m, "G1 X10 F600")
        for _ in range(199):
            m.step(0.01)
        self.assertEqual(m.state, "Run")
        m.step(0.02)
        self.assertEqual(m.state, "Idle")

    def test_ok_when_the_line_enters_the_planner(self):
        m = free()
        out = send(m, *[f"G1 X{i} F600" for i in range(1, 18)])
        self.assertEqual(out, ["ok"] * 15)
        self.assertIn("|Bf:0,", status(m))
        self.assertEqual(run(m), ["ok"] * 2)
        self.assertEqual(len(m.received), 17)

    def test_status_report_fields(self):
        m = free()
        self.assertEqual(
            status(m),
            "<Idle|MPos:0.000,0.000,0.000|Bf:15,128|FS:0,0|WCO:0.000,0.000,0.000|Ov:100,100,100>")
        send(m, "M3 S500", "G1 X30 F600")
        m.step(1.5)
        report = status(m)
        self.assertTrue(report.startswith("<Run|MPos:10.000,0.000,0.000|Bf:14,128|FS:600,500|"), report)
        self.assertIn("|A:S", report)

    def test_incremental_inches_and_absolute_machine_moves(self):
        m = free()
        send(m, "G92 X10", "G20 G91 G0 X1", "G21 G90")
        run(m)
        self.assertPos(m.mpos, [25.4, 0, 0])
        send(m, "G53 G0 X5")
        run(m)
        self.assertPos(m.mpos, [5, 0, 0])
        send(m, "G0 X0")
        run(m)
        self.assertPos(m.mpos, [-10, 0, 0])

    def test_arc_runs_to_its_end_point_at_arc_length(self):
        # Half circle of radius 5 = 15.708 mm: 1.571 s + 1.0 s of ramps.
        m = free()
        self.assertEqual(send(m, "G2 X10 Y0 I5 J0 F600"), ["ok"])
        m.step(2.55)
        self.assertEqual(m.state, "Run")
        m.step(0.03)
        self.assertEqual(m.state, "Idle")
        self.assertPos(m.mpos, [10, 0, 0])

    def test_go_to_stored_position(self):
        m = free()
        send(m, "G0 X5 Y6", "G28.1", "G0 X0 Y0", "G28")
        run(m)
        self.assertPos(m.mpos, [5, 6, 0])

    def test_dwell(self):
        m = free()
        self.assertEqual(send(m, "G4 P2"), [])
        self.assertEqual(m.step(1.9), [])
        self.assertEqual(m.step(0.2), ["ok"])

    def test_spindle_change_waits_for_motion(self):
        m = free()
        self.assertEqual(send(m, "G1 X10 F600", "M3 S500"), ["ok"])
        m.step(1.0)
        self.assertEqual(m.spindle, 0)
        self.assertEqual(m.step(1.1), ["ok"])
        self.assertEqual(m.spindle, 500)

    def test_pause_answers_ok_only_after_resume(self):
        m = free()
        self.assertEqual(send(m, "G1 X10 F600", "M0"), ["ok"])
        self.assertEqual(run(m), [])
        self.assertEqual(m.state, "Hold:0")
        self.assertEqual(m.feed(b"~"), ["ok"])
        self.assertEqual(m.state, "Idle")

    def test_program_end_waits_for_motion(self):
        m = free()
        send(m, "G55", "M3 S100", "G91")
        self.assertEqual(send(m, "G1 X10 F600", "M30"), ["ok"])
        self.assertEqual(run(m), ["[MSG:Pgm End]", "ok"])
        self.assertEqual(m.spindle, 0)
        self.assertEqual(send(m, "$G")[0], "[GC:G1 G54 G17 G21 G90 G94 M5 M9 T0 F600 S100]")

    def test_probe_runs_to_target_and_reports(self):
        m = free()
        self.assertEqual(send(m, "G38.2 Z-5 F100"), [])
        self.assertEqual(run(m), ["[PRB:0.000,0.000,-5.000:1]", "ok"])
        self.assertIn("[PRB:0.000,0.000,-5.000:1]", send(m, "$#"))


class Hold(Base):
    def test_hold_decelerates_blocks_lines_and_resumes_to_target(self):
        m = free()
        send(m, "G1 X30 F600")
        m.step(1.5)                       # cruising at x=10
        self.assertEqual(m.feed(b"!"), [])
        self.assertEqual(m.state, "Hold:1")
        self.assertEqual(send(m, "G1 X40", "$G"), [])
        m.step(0.5)
        self.assertEqual(m.state, "Hold:1")
        self.assertEqual(m.feed(b"~"), [])        # too early, ignored
        self.assertEqual(m.step(0.6), [])
        self.assertEqual(m.state, "Hold:0")
        self.assertPos(m.mpos, [15, 0, 0])
        self.assertEqual(run(m), [])
        self.assertPos(m.mpos, [15, 0, 0])
        out = m.feed(b"~")
        self.assertEqual(out[0], "ok")
        self.assertEqual(out[-1], "ok")
        run(m)
        self.assertEqual(m.state, "Idle")
        self.assertPos(m.mpos, [40, 0, 0])

    def test_hold_in_idle(self):
        m = free()
        m.feed(b"!")
        self.assertEqual(m.state, "Hold:0")
        m.feed(b"~")
        self.assertEqual(m.state, "Idle")

    def test_a_stop_with_moves_queued_completes_on_the_next_step(self):
        for line, byte, state in (("G1 X10 F600", b"!", "Hold:1"),
                                  ("$J=X10F600", b"!", "Jog"),
                                  ("$J=X10F600", b"\x85", "Jog")):
            m = free()
            send(m, line)
            m.feed(byte)
            self.assertEqual(m.state, state)
            self.assertEqual(m.feed(b"\x18"), ["ALARM:3", BANNER, UNLOCK])

    def test_hold_and_resume_in_one_write_stays_held(self):
        m = free()
        send(m, "G1 X10 F600")
        self.assertEqual(m.feed(b"!~"), [])
        self.assertEqual(m.state, "Hold:1")
        m.step(0.01)
        self.assertEqual(m.state, "Hold:0")
        run(m)
        self.assertPos(m.mpos, [0, 0, 0])

    def test_hold_pauses_a_dwell(self):
        m = free()
        send(m, "G4 P1")
        m.feed(b"!")
        self.assertEqual(run(m), [])
        m.feed(b"~")
        self.assertEqual(run(m), ["ok"])

    def test_spindle_stays_on_in_hold_unless_laser_mode(self):
        for laser, held in ((0, 500), (1, 0)):
            m = free(s32=laser)
            send(m, "M3 S500", "G1 X30 F600")
            m.step(1.5)
            m.feed(b"!")
            run(m)
            self.assertEqual(m.spindle, held)
            m.feed(b"~")
            self.assertEqual(m.spindle, 500)

    def test_spindle_stop_override_in_hold(self):
        m = free(s32=0)
        send(m, "M3 S500", "G1 X30 F600")
        m.step(1.5)
        m.feed(b"\x9e")                   # ignored outside Hold
        self.assertEqual(m.spindle, 500)
        m.feed(b"!")
        m.step(2)
        m.feed(b"\x9e")
        self.assertEqual(m.spindle, 0)
        self.assertNotIn("|A:", status(m))
        m.feed(b"~")
        self.assertEqual(m.spindle, 500)


class Reset(Base):
    def test_reset_in_hold_complete_keeps_position_without_alarm(self):
        m = free(s32=0)
        send(m, "G10 L2 P1 X1", "G10 L2 P2 X2", "G55", "G92 X7", "M3 S500", "G91 G1 X30 F600")
        m.step(1.5)
        m.feed(b"!")
        m.step(2)
        self.assertEqual(m.state, "Hold:0")
        held = m.mpos[:]
        self.assertEqual(m.spindle, 500)
        self.assertEqual(m.feed(b"\x18"), [BANNER])
        self.assertEqual(m.state, "Idle")
        self.assertPos(m.mpos, held)
        self.assertEqual(m.spindle, 0)
        self.assertPos(m.wco(), [1, 0, 0])
        self.assertEqual(send(m, "$G")[0], "[GC:G0 G54 G17 G21 G90 G94 M5 M9 T0 F0 S0]")
        self.assertIn("[G92:0.000,0.000,0.000]", send(m, "$#"))
        self.assertEqual(run(m), [])
        self.assertPos(m.mpos, held)

    def test_reset_while_moving_alarms(self):
        for hold in (False, True):        # Run, and still decelerating (Hold:1)
            m = free()
            send(m, "G1 X30 F600")
            m.step(1.5)
            if hold:
                m.feed(b"!")
                m.step(0.2)
            out = m.feed(b"\x18")
            self.assertEqual(out, ["ALARM:3", BANNER, UNLOCK])
            self.assertEqual(m.state, "Alarm")
            x = m.mpos[0]
            run(m)
            self.assertEqual(m.mpos[0], x)
            self.assertEqual(send(m, "G0 X0"), ["error:9"])

    def test_reset_drops_queued_and_partial_input(self):
        m = free()
        m.feed(b"!")
        send(m, "G1 X5 F600")
        m.feed(b"G1 X9")
        m.feed(b"\x18")
        self.assertEqual(send(m, ""), ["ok"])
        self.assertEqual(run(m), [])
        self.assertPos(m.mpos, [0, 0, 0])


class Jog(Base):
    def test_jog_cancel_stops_short_and_flushes(self):
        m = free()
        self.assertEqual(send(m, "$J=G91X10F600", "$J=G91X10F600"), ["ok", "ok"])
        self.assertEqual(m.state, "Jog")
        m.step(1.0)
        self.assertEqual(m.feed(b"\x85"), [])
        self.assertEqual(m.state, "Jog")          # decelerating
        run(m)
        self.assertEqual(m.state, "Idle")
        self.assertPos(m.mpos, [10, 0, 0])
        send(m, "G91 G0 X1")                      # parser position was resynced
        run(m)
        self.assertPos(m.mpos, [11, 0, 0])

    def test_jog_cancel_stops_short_of_the_target(self):
        m = free()
        send(m, "$J=G91X10F600")
        m.step(0.5)
        m.feed(b"\x85")
        run(m)
        self.assertEqual(m.state, "Idle")
        self.assertPos(m.mpos, [2.5, 0, 0])

    def test_jog_cancel_in_idle_does_not_affect_a_later_jog(self):
        m = free()
        m.feed(b"\x85")
        send(m, "$J=G90X10F600")
        run(m)
        self.assertPos(m.mpos, [10, 0, 0])

    def test_feed_hold_during_a_jog_cancels_it(self):
        m = free()
        send(m, "$J=X10F600")
        m.step(0.5)
        m.feed(b"!")
        self.assertEqual(m.state, "Jog")
        run(m)
        self.assertEqual(m.state, "Idle")
        self.assertPos(m.mpos, [2.5, 0, 0])

    def test_a_waiting_jog_keeps_its_target_through_a_cancel(self):
        for byte in (b"!", b"\x85"):
            for moved in (0.0, 0.3):
                m = free()
                send(m, *["$J=G91X1F600"] * 16)     # the last one waits for room
                m.step(moved)
                self.assertEqual(m.feed(byte), [])
                self.assertEqual(run(m), ["ok"])
                self.assertEqual(m.state, "Idle")
                self.assertPos(m.mpos, [16, 0, 0])
                send(m, "$J=G91X1F600")
                run(m)
                self.assertPos(m.mpos, [17, 0, 0])

    def test_reset_forgets_a_waiting_jog(self):
        m = free()
        send(m, *["$J=G91X1F600"] * 16)
        m.feed(b"\x18")
        send(m, "$X", "$J=G91X1F600")
        run(m)
        self.assertPos(m.mpos, [1, 0, 0])

    def test_jog_rules(self):
        m = free()
        self.assertEqual(send(m, "$J=X1"), ["error:22"])
        self.assertEqual(send(m, "$J=M3X1F100"), ["error:16"])
        self.assertEqual(send(m, "$JX1F100"), ["error:3"])
        send(m, "$J=X10F600")
        self.assertEqual(send(m, "G0 X0"), ["error:9"])
        run(m)
        send(m, "G1 X0 F600")
        self.assertEqual(send(m, "$J=X1F100"), ["error:8"])

    def test_reset_during_jog_alarms(self):
        m = free()
        send(m, "$J=X10F600")
        m.step(0.5)
        self.assertEqual(m.feed(b"\x18")[0], "ALARM:3")

    def test_jog_beyond_soft_limits(self):
        m = free(s20=1)
        self.assertEqual(send(m, "$J=G91X1F100"), ["error:15"])
        self.assertEqual(m.state, "Idle")


class Offsets(Base):
    def test_g10_l20_zeroes_work_position_and_survives_reset(self):
        m = free()
        send(m, "G0 X5 Y6")
        run(m)
        self.assertEqual(send(m, "G10 L20 P1 X0"), ["ok"])
        self.assertPos(m.wco(), [5, 0, 0])
        m.feed(b"\x18")
        self.assertPos(m.wco(), [5, 0, 0])
        self.assertIn("|WCO:5.000,0.000,0.000|", status(m))

    def test_the_offset_is_not_in_every_report(self):
        m = free()
        m.wco_every = 3
        self.assertEqual(["WCO" in status(m) for _ in range(7)],
                         [True, False, False, True, False, False, True])
        send(m, "G92 X1")
        self.assertIn("WCO:-1.000", status(m))
        self.assertNotIn("WCO", status(m))

    def test_g55_g92_and_tlo_show_in_wco(self):
        m = free()
        send(m, "G10 L2 P2 X10 Y20", "G55")
        self.assertPos(m.wco(), [10, 20, 0])
        send(m, "G92 X-1")
        self.assertPos(m.wco(), [1, 20, 0])
        send(m, "G43.1 Z2")
        self.assertPos(m.wco(), [1, 20, 2])
        send(m, "G49", "G92.1")
        self.assertPos(m.wco(), [10, 20, 0])

    def test_hash_listing(self):
        out = send(free(), "$#")
        zero = "0.000,0.000,0.000"
        self.assertEqual(out, [f"[{n}:{zero}]" for n in
                               ("G54", "G55", "G56", "G57", "G58", "G59", "G28", "G30", "G92")]
                         + ["[TLO:0.000]", f"[PRB:{zero}:0]", "ok"])


class Limits(Base):
    def test_hard_limit_alarms_and_only_reset_is_accepted(self):
        m = make(s32=0)
        send(m, "$H")
        run(m)
        send(m, "M3 S500")
        self.assertEqual(send(m, "G91 G1 X-400 F1300"), ["ok"])
        self.assertEqual(run(m), ["ALARM:1", "[MSG:Reset to continue]"])
        self.assertPos(m.mpos, [-300, -4, -4])
        self.assertEqual(m.spindle, 0)
        self.assertEqual(send(m, "$H", "$X", "$G"), [])
        self.assertEqual(m.feed(b"?!~\x85"), [])
        self.assertEqual(run(m), [])
        self.assertEqual(m.feed(b"\x18"), [BANNER, UNLOCK])
        self.assertEqual(m.state, "Alarm")
        self.assertEqual(send(m, "$H"), [])
        self.assertEqual(run(m), ["ok"])

    def test_moving_off_the_switch_does_not_retrigger(self):
        m = make(s22=0)
        send(m, "G0 X1")
        self.assertEqual(run(m)[0], "ALARM:1")
        m.feed(b"\x18")
        send(m, "$X", "G0 X-5")
        self.assertEqual(run(m), [])
        self.assertPos(m.mpos, [-5, 0, 0])

    def test_positive_home_sign_travel(self):
        m = make(home_sign=(1, 1, 1))
        send(m, "$H")
        run(m)
        send(m, "G0 X300")
        self.assertEqual(run(m), [])
        send(m, "G0 X-1")
        self.assertEqual(run(m)[0], "ALARM:1")
        self.assertPos(m.mpos, [0, 4, 4])

    def test_soft_limit(self):
        m = free(s20=1)
        self.assertEqual(send(m, "G0 X1"), ["ALARM:2", "[MSG:Reset to continue]"])
        self.assertPos(m.mpos, [0, 0, 0])
        self.assertEqual(m.feed(b"\x18"), [BANNER, UNLOCK])

    def test_soft_limit_lets_the_machine_stop_first(self):
        m = free(s20=1)
        send(m, "G1 X-30 F600")
        m.step(1.5)
        self.assertEqual(send(m, "G1 X1"), [])
        self.assertEqual(m.state, "Hold:1")
        self.assertEqual(run(m), ["ALARM:2", "[MSG:Reset to continue]"])
        self.assertPos(m.mpos, [-15, 0, 0])


    def test_soft_limit_in_check_mode(self):
        m = free(s20=1)
        send(m, "$C")
        self.assertEqual(send(m, "G0 X500"), ["ALARM:2", "[MSG:Reset to continue]"])
        self.assertEqual(send(m, "G0 X-1"), [])
        self.assertEqual(m.feed(b"\x18"), [BANNER, UNLOCK])
        self.assertEqual(m.state, "Alarm")

    def test_soft_limit_is_checked_before_waiting_for_room(self):
        m = free(s20=1)
        send(m, *[f"G1 X-{i} F600" for i in range(1, 16)])
        m.step(0.3)
        self.assertEqual(send(m, "G1 X1"), [])
        self.assertEqual(m.state, "Hold:1")
        self.assertEqual(run(m), ["ALARM:2", "[MSG:Reset to continue]"])
        self.assertGreater(m.mpos[0], -1)

    def test_soft_limit_reached_by_a_line_that_was_waiting(self):
        m = free(s20=1)
        send(m, "G1 X-1 F600", "M3 S100", "G1 X-5", "G1 X1")
        self.assertEqual(run(m), ["ok", "ok", "ALARM:2", "[MSG:Reset to continue]"])


class Parser(Base):
    def test_unknown_and_malformed_words_get_error_codes(self):
        m = free()
        for line, code in [("G5", 20), ("M10", 20), ("Q1", 20), ("123", 1), ("GX", 2),
                           ("G0 G1 X1", 24), ("G90 G91", 21), ("G1 X1", 22), ("G0 X1 X2", 25),
                           ("G10 G0 X1", 24), ("G10 P1 X0", 28), ("G4", 28), ("G0 P1", 36),
                           ("S-1", 4), ("G1.5", 23), ("G53 G2 X1 I1 F1", 30), ("G80 X1", 31),
                           ("$Z", 2), ("$99=1", 3), ("G2 X1 F100", 35), ("X" + "1" * 90, 11)]:
            self.assertEqual(send(m, line), [f"error:{code}"], line)
        self.assertEqual(run(m), [])
        self.assertPos(m.mpos, [0, 0, 0])

    def test_comments_spaces_case_and_accepted_words(self):
        m = free()
        lines = ["g21 g17 g90 g94 (setup)", "; comment", "G18", "G19", "T1", "M7", "M8",
                 "M9", "M4 S10", "M5", "G40 G49 G61", "N10 F100"]
        self.assertEqual(send(m, *lines), ["ok"] * len(lines))
        self.assertEqual(m.received, lines)

    def test_m6_is_unsupported_unless_the_firmware_takes_it(self):
        self.assertEqual(send(free(), "T1 M6"), ["error:20"])
        self.assertEqual(send(free(accept_m6=True), "T1 M6"), ["ok"])

    def test_system_queries(self):
        m = free()
        self.assertEqual(send(m, "$$")[:2], ["$0=10", "$1=25"])
        self.assertEqual(send(m, "$I"), ["[VER:1.1f.20170801:]", "[OPT:V,15,128]", "ok"])
        self.assertEqual(send(m, "$N"), ["$N0=", "$N1=", "ok"])
        send(m, "G1 X10 F600")
        self.assertEqual(send(m, "$#"), ["error:8"])
        self.assertEqual(send(m, "$G")[-1], "ok")

    def test_check_mode(self):
        m = free()
        self.assertEqual(send(m, "$C"), ["[MSG:Enabled]", "ok"])
        self.assertEqual(send(m, "G1 X10 F600", "M0"), ["ok", "ok"])
        self.assertEqual(m.state, "Check")
        self.assertPos(m.mpos, [0, 0, 0])
        self.assertEqual(send(m, "$C"), ["[MSG:Disabled]", "ok", BANNER])
        self.assertEqual(m.state, "Idle")


class RealtimeAndBuffer(Base):
    def test_realtime_bytes_are_removed_even_mid_line(self):
        m = free()
        out = m.feed(b"G1 X?1\x910 F6\xa000\n")
        self.assertTrue(out[0].startswith("<Idle|"), out)
        self.assertEqual(out[1:], ["ok"])
        self.assertEqual(m.received, ["G1 X10 F600"])

    def test_overrides(self):
        m = free()
        m.feed(b"\x91\x91\x93\x96\x9b")
        self.assertIn("|Ov:121,50,90>", status(m))
        m.feed(b"\x90\x95\x99")
        self.assertIn("|Ov:100,100,100>", status(m))
        m.feed(b"\x92" * 20 + b"\x97" + b"\x9a" * 20)
        self.assertIn("|Ov:10,25,200>", status(m))
        send(m, "G1 X10 F600")           # 10 % of 10 mm/s
        m.step(5)
        self.assertEqual(m.state, "Run")
        self.assertIn("|FS:60,", status(m))
        m.feed(b"\x18")
        self.assertIn("|Ov:100,100,100>", status(m))

    def test_receive_buffer_overflow(self):
        m = free()
        m.feed(b"!")                      # nothing is answered while holding
        m.feed(b"G" * 63 + b"\n" + b"G" * 63 + b"\n")
        m.feed(b"?\x91")                  # real-time bytes take no room
        self.assertIn("|Bf:15,0|", status(m))
        with self.assertRaises(BufferOverflow):
            m.feed(b"G")

    def test_bytes_after_a_reset_in_the_same_write_are_lost(self):
        m = free()
        self.assertEqual(m.feed(b"\x18G0 X5\n?"), [BANNER])
        self.assertEqual(m.received, [])
        self.assertEqual(send(m, "G0 X1"), ["ok"])
        run(m)
        send(m, "$C")
        self.assertEqual(m.feed(b"$C\nG0 X9\n"), ["[MSG:Disabled]", "ok", BANNER])
        self.assertEqual(m.received[-1], "$C")

    def test_overflow_keeps_the_replies_and_the_unread_bytes(self):
        m = free()
        m.feed(b"!")
        with self.assertRaises(BufferOverflow) as raised:
            m.feed(b"?" + b"G" * 129 + b"?")
        self.assertTrue(raised.exception.replies[0].startswith("<Hold:0|"))
        self.assertEqual(raised.exception.rest, b"?")

    def test_answered_lines_free_the_buffer(self):
        m = free()
        self.assertEqual(len(m.feed(b"G21\n" * 100)), 100)


class Injection(Base):
    def test_error_on_answers_once(self):
        m = free()
        m.error_on = "X5"
        self.assertEqual(send(m, "G0 X1", "G0 X5", "G0 X5"), ["ok", "error:20", "ok"])
        self.assertIsNone(m.error_on)

    def test_trigger_alarm(self):
        m = free()
        send(m, "G1 X30 F600")
        self.assertEqual(m.trigger_alarm(1), ["ALARM:1", "[MSG:Reset to continue]"])
        self.assertEqual(m.state, "Alarm")
        self.assertEqual(send(m, "$X"), [])
        self.assertEqual(m.feed(b"\x18"), [BANNER, UNLOCK])
        self.assertEqual(m.trigger_alarm(5), ["ALARM:5"])
        self.assertEqual(send(m, "G0 X1"), ["error:9"])


class Discarded(unittest.TestCase):
    """Text a reset throws away stays visible."""

    def test_a_half_line_and_what_follows_the_reset(self):
        m = free()
        m.feed(b"G0 X1\nG1 Z-1")
        m.feed(b"0 F2\x18G0 X4\nG1?")
        self.assertEqual(m.received, ["G0 X1"])
        self.assertEqual(m.discarded, ["G1 Z-10 F2", "G0 X4", "G1"])

    def test_nothing_from_an_ordinary_reset(self):
        m = free()
        m.feed(b"G0 X1\n\x18")
        self.assertEqual(m.discarded, [])


class Server(unittest.TestCase):
    def start(self, *options):
        """Run the simulator; return functions to talk to it."""
        ports = []
        for _ in range(2):
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                ports.append(s.getsockname()[1])
        sim = subprocess.Popen(
            [sys.executable, os.path.join(TOOLS, "firmwaresim.py"), "--model", "--speed", "50",
             "--port", str(ports[0]), "--control", str(ports[1]), *options],
            stdout=subprocess.PIPE, text=True)
        self.addCleanup(sim.wait)
        self.addCleanup(sim.stdout.close)
        self.addCleanup(sim.kill)
        self.assertIn("listening", sim.stdout.readline())

        dev = socket.create_connection(("127.0.0.1", ports[0]), timeout=5)
        ctl = socket.create_connection(("127.0.0.1", ports[1]), timeout=5)
        self.addCleanup(dev.close)
        self.addCleanup(ctl.close)
        dev_in, ctl_in = dev.makefile("r", newline="\r\n"), ctl.makefile("r")
        self.addCleanup(dev_in.close)
        self.addCleanup(ctl_in.close)

        def line():
            return dev_in.readline().rstrip("\r\n")

        def control(request):
            ctl.sendall((json.dumps(request) + "\n").encode())
            return json.loads(ctl_in.readline())

        return dev.sendall, line, control

    def test_model_and_control_ports(self):
        write, line, control = self.start()
        write(b"\x18")
        self.assertEqual([line(), line()], [BANNER, UNLOCK])
        self.assertEqual(control({"get": "state"}), {"state": "Alarm"})
        write(b"$H\n")
        self.assertEqual(line(), "ok")          # sent by the clock, not by input
        self.assertEqual(control({"error_on": "X-5"}), {"ok": True})
        write(b"G0 X-5\n")
        self.assertEqual(line(), "error:20")
        self.assertEqual(control({"alarm": 1}), {"ok": True})
        self.assertEqual([line(), line()], ["ALARM:1", "[MSG:Reset to continue]"])
        self.assertEqual(control({"get": "received"}), {"received": ["$H", "G0 X-5"]})

    def test_mute_restart_and_disconnect(self):
        write, line, control = self.start()
        write(b"$H\n")
        self.assertEqual(line(), "ok")
        control({"mute": True})
        write(b"G92 X1\n")                     # obeyed, not answered
        deadline = time.monotonic() + 5         # the two ports are not in step
        while len(control({"get": "received"})["received"]) < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(control({"get": "received"})["received"], ["$H", "G92 X1"])
        control({"mute": False})
        self.assertNotEqual(control({"get": "mpos"})["mpos"], [0, 0, 0])
        control({"restart": True})
        self.assertEqual([line(), line()], [BANNER, UNLOCK])
        self.assertEqual(control({"get": "mpos"})["mpos"], [0, 0, 0])
        self.assertEqual(control({"get": "wco"})["wco"], [0, 0, 0])
        control({"disconnect": True})
        self.assertEqual(line(), "")

    def test_a_damaged_position(self):
        write, line, control = self.start()
        write(b"?")
        self.assertIn("|MPos:0.000,0.000,0.000|", line())
        control({"damage": "position"})
        write(b"?")
        self.assertRegex(line(), r"^<Alarm\|MPos:0#0\.000,0\.000,0\.000\|")
        control({"damage": False})
        write(b"?")
        self.assertIn("|MPos:0.000,0.000,0.000|", line())

    def test_when_real_time_bytes_came(self):
        write, line, control = self.start()
        before = time.monotonic()
        write(b"!\x85?")
        line()
        times = control({"get": "times"})["times"]
        self.assertEqual([b for b, _ in times], [0x21, 0x85])
        self.assertTrue(before <= times[0][1] <= times[1][1] <= time.monotonic())

    def test_setting_and_m6_options(self):
        write, line, _ = self.start("--set", "32=1", "--set", "130=250", "--accept-m6")
        write(b"$$\n")
        settings = []
        while not settings or settings[-1] != "ok":
            settings.append(line())
        self.assertIn("$32=1", settings)
        self.assertIn("$130=250", settings)
        write(b"$X\nM6\n")
        self.assertEqual([line(), line(), line()], ["[MSG:Caution: Unlocked]", "ok", "ok"])

    def test_port_zero_is_announced_with_the_real_port(self):
        sim = subprocess.Popen(
            [sys.executable, os.path.join(TOOLS, "firmwaresim.py"), "--model",
             "--port", "0", "--control", "0"], stdout=subprocess.PIPE, text=True)
        self.addCleanup(sim.wait)
        self.addCleanup(sim.stdout.close)
        self.addCleanup(sim.kill)
        for name in ("control", "model"):
            words = sim.stdout.readline().split()
            self.assertEqual(words[1], name)
            port = int(words[-1].rsplit(":", 1)[1])
            socket.create_connection(("127.0.0.1", port), timeout=5).close()

    def test_home_sign_option(self):
        write, line, control = self.start("--home-sign", "1,1,-1")
        write(b"$H\n")
        self.assertEqual(line(), "ok")
        self.assertEqual(control({"get": "mpos"}), {"mpos": [4.0, 4.0, -4.0]})

    def test_realtime_bytes_and_overrides_can_be_read(self):
        write, line, control = self.start()
        write(b"\x96?\n")
        line()      # the status report
        line()      # ok for the empty line
        self.assertEqual(control({"get": "ov"}), {"ov": {"f": 100, "r": 50, "s": 100}})
        self.assertEqual(control({"get": "realtime"}), {"realtime": [0x96]})
        self.assertEqual(control({"get": "marks"}), {"marks": [[0x96, 0]]})
        self.assertEqual(control({"get": "reported"}), {"reported": "Alarm"})

    def test_bad_options_are_refused(self):
        for options in (["--model", "--set", "999=1"], ["--model", "--set", "32"],
                        ["--model", "--set", "32=on"], ["--set", "32=1"], ["--accept-m6"],
                        ["--model", "--home-sign", "1,1"], ["--model", "--home-sign", "1,0,1"],
                        ["--home-sign", "1,1,1"]):
            done = subprocess.run(
                [sys.executable, os.path.join(TOOLS, "firmwaresim.py"), "--port", "0", *options],
                capture_output=True, text=True, timeout=10)
            self.assertEqual(done.returncode, 2, options)


class Driver(unittest.TestCase):
    """firmwaresim.Machine without sockets."""

    def test_laser_mode_is_off_unless_set(self):
        self.assertEqual(Machine(1).model.settings[32], "0")
        for overrides, held in (({}, 500), ({"32": "1"}, 0)):
            model = Machine(1, overrides).model
            send(model, "$X", "M3 S500", "G91 G1 X-30 F600")
            model.step(1.5)
            model.feed(b"!")
            model.step(5)
            self.assertEqual(model.state, "Hold:0")
            self.assertEqual(model.spindle, held)

    def test_error_on_must_be_a_string_or_null(self):
        machine = Machine(1)
        for bad in (5, ["X5"], {}, True):
            self.assertIn("error", machine.control({"error_on": bad}), bad)
            self.assertIsNone(machine.model.error_on)
        for good in ("X5", None):
            self.assertEqual(machine.control({"error_on": good}), {"ok": True})
            self.assertEqual(machine.model.error_on, good)

    def test_an_overflow_does_not_lose_the_rest_of_the_write(self):
        machine = Machine(1)
        machine.client = io.BytesIO()
        with contextlib.redirect_stdout(io.StringIO()):
            machine.receive(b"!" + b"G" * 129 + b"?")
        self.assertEqual(machine.overflows, 1)
        self.assertIn(b"Bf:15,0|", machine.client.getvalue())

    def test_lag_delays_answers_but_not_the_machine(self):
        machine = Machine(1)
        machine.client = io.BytesIO()
        machine.control({"lag": 0.05})
        with contextlib.redirect_stdout(io.StringIO()):
            machine.receive(b"$X\n")
            self.assertEqual(machine.model.state, "Idle")
            self.assertEqual(machine.client.getvalue(), b"")
            time.sleep(0.06)
            machine.advance()
        self.assertTrue(machine.client.getvalue().endswith(b"ok\r\n"))

    def test_the_model_is_only_imported_when_used(self):
        code = "import sys, firmwaresim; sys.exit('grblmodel' in sys.modules)"
        self.assertEqual(subprocess.run([sys.executable, "-c", code], cwd=TOOLS).returncode, 0)


if __name__ == "__main__":
    unittest.main()
