#!/usr/bin/env python3
"""TCP firmware simulator for Candle (Settings -> Connection -> Telnet).

Emulates two firmware profiles:
  arm32 (default)  Genmitsu PRO|MAX "Grbl for ARM32" V2.7 style: reset banner is
                   three lines and the second one starts with "Grbl" ("Grbl for
                   ARM32"), settings values carry "(...)" descriptions (issue #731).
  --plain          Standard Grbl 1.1 / grblHAL / FluidNC behaviour: one banner
                   line with a version number, plain numeric settings.

Usage:
  python tools/firmwaresim.py [--port 2323] [--plain]

Then in Candle: Settings -> Connection -> Telnet, 127.0.0.1, port 2323,
keep "Reset on connection" enabled so the banner sequence is exercised.
Real-time characters (0x18 reset, 0x85 jog cancel, '~', '!') are handled
without a feedback line, like the real protocol.

--model swaps the canned replies for grblmodel.GrblModel: standard Grbl 1.1
behaviour with motion over time, hold, jog, homing, offsets and alarms.
  --speed N       run the machine N times faster than real time
  --set N=VALUE   change a setting (repeatable); $32 is 0 here unless set
  --accept-m6     take M6 like some firmware does; stock Grbl answers error:20
  --control PORT  JSON lines, one request per line: {"alarm":1},
                  {"error_on":"X5"}, {"mute":true} (obey but answer nothing,
                  until false), {"damage":true} (the state in every status
                  report is unreadable, until false; "position": the first
                  number of its positions is),
                  {"restart":true} (as after a power cut),
                  {"disconnect":true}, {"speed":10}, {"lag":0.3} (answers
                  take that many seconds to arrive), {"wco_every":30} (the
                  offset is in every 30th report, and in the next one when it
                  changed; default 1), {"door":true} (open, until false),
                  {"card":["G1 X5 F100"],"name":"a.nc"} (a job from the SD
                  card, which stock Grbl does not have), {"lose":3} (so many
                  of the next "ok" do not arrive), {"garble":0.01} (that part
                  of all bytes becomes another one or gets lost, both ways),
                  {"get":"state"} (also
                  mpos, received, spindle, wco, overflows, discarded (text a
                  reset threw away), ov (override percentages),
                  realtime (real-time bytes received, without "?"),
                  marks (the same with the number of lines received before),
                  times (the same with the time.monotonic() it arrived),
                  reported (the state in the last status report)
  --home-sign X,Y,Z  direction of the homing switch per axis, 1 or -1
                  (default -1,-1,-1); travel runs from 0 towards it
  A port of 0 picks a free one; the "listening on" lines give the real port.
"""

import argparse
import json
import random
import re
import socket
import socketserver
import sys
import threading
import time

BANNER_ARM32 = ["Grbl 1.1f ['$' for help]", "Grbl for ARM32", "Version:ARM32 V2.7"]
BANNER_PLAIN = ["Grbl 1.1f ['$' for help]"]

# $130/$131/$132 travel per the machine in issue #731 (3020-PRO MAX V2).
SETTINGS_DESC = [
    ("0", "10", "step pulse,usec"), ("1", "25", "step idle delay,msec"),
    ("2", "0", "stepport invert mask"), ("3", "2", "dirport invert mask"),
    ("4", "0", "stepenable invert,bool"), ("5", "1", "lims pin invert,bool"),
    ("6", "0", "probe invert,bool"), ("10", "2", "status report mask:00000010"),
    ("11", "0.010", "junction deviation,mm"), ("12", "0.002", "arc tolerance,mm"),
    ("13", "0", "report inches,bool"), ("20", "0", "soft limits,bool"),
    ("21", "1", "hard limits,bool"), ("22", "1", "homing cycle,bool"),
    ("23", "3", "homing dir invert mask:00000011"),
    ("24", "500.000", "homing feed,millimeters/min"),
    ("25", "1300.000", "homing seek,millimeters/min"),
    ("26", "250", "homing debounce,microseconds"), ("27", "4.000", "homing pull-off,mm"),
    ("30", "1000.000", "rpm max"), ("31", "0.000", "rpm min"), ("32", "1", "laser mode,bool"),
    ("100", "100.000", "x steps,step/mm"), ("101", "100.000", "y steps,step/mm"),
    ("102", "100.000", "z steps,step/mm"),
    ("110", "1300.000", "x max rate,mm/min"), ("111", "1300.000", "y max rate,mm/min"),
    ("112", "500.000", "z max rate,mm/min"),
    ("120", "10.000", "x accel,mm/sec^2"), ("121", "10.000", "y accel,mm/sec^2"),
    ("122", "10.000", "z accel,mm/sec^2"),
    ("130", "300.000", "x axis max travel:mm"), ("131", "200.000", "y axis max travel:mm"),
    ("132", "80.000", "z axis max travel:mm"),
]

SETTINGS_PLAIN = [(n, v) for (n, v, _) in SETTINGS_DESC]

# The modelled machine is a router with a spindle: laser mode is off.
MODEL_SETTINGS = {**dict(SETTINGS_PLAIN), "32": "0"}

TICK = 0.01  # seconds between model steps


class Machine:
    """Drives one GrblModel in real time; the machine outlives connections."""

    def __init__(self, speed, overrides=None, accept_m6=False, home_sign=(-1, -1, -1)):
        import grblmodel  # only --model needs it
        self.overflow_error = grblmodel.BufferOverflow
        self.model = grblmodel.GrblModel({**MODEL_SETTINGS, **(overrides or {})},
                                         home_sign=home_sign, accept_m6=accept_m6)
        self.realtime = []  # real-time bytes seen, except the frequent "?"
        self.times = []  # and when
        self.speed = speed
        self.lock = threading.Lock()
        self.client = None  # wfile of the connected sender
        self.muted = False
        self.damaged = False
        self.lag = 0.0
        self.lose = 0
        self.garble = 0.0
        self.random = random.Random(1)
        self.late = []  # (when, text) still on the way to the sender
        self.overflows = 0
        self.last = time.monotonic()

    def send(self, lines):
        """Write model output to the sender. Call with the lock held."""
        for line in lines:
            if not line.startswith("<"):  # status reports would flood the log
                print(f"[sim] >> {line}", flush=True)
        if self.damaged == "position":
            lines = [re.sub(r"(MPos|WCO):[^,.]*", r"\1:0#0", line) if line.startswith("<") else line
                     for line in lines]
        elif self.damaged:
            lines = ["<#?" + line[3:] if line.startswith("<") else line for line in lines]
        while self.lose and "ok" in lines:
            lines = list(lines)
            lines.remove("ok")
            self.lose -= 1
        if lines and self.client and not self.muted:
            self.late.append((time.monotonic() + self.lag,
                              self.noisy("".join(line + "\r\n" for line in lines).encode())))
        self.deliver()

    def noisy(self, data):
        if not self.garble:
            return data
        out = bytearray()
        for byte in data:
            if self.random.random() >= self.garble:
                out.append(byte)
            elif self.random.random() < 0.5:
                out.append(byte ^ 1 << self.random.randrange(7))
        return bytes(out)

    def deliver(self):
        """Hand over what has been on its way for long enough."""
        while self.late and self.late[0][0] <= time.monotonic():
            data = self.late.pop(0)[1]
            try:
                if self.client:
                    self.client.write(data)
                    self.client.flush()
            except (OSError, ValueError):
                self.client = None

    def advance(self):
        """Bring the model up to the present. Call with the lock held."""
        now = time.monotonic()
        self.send(self.model.step((now - self.last) * self.speed))
        self.last = now

    def run(self):
        while True:
            time.sleep(TICK)
            with self.lock:
                self.advance()

    def receive(self, data):
        with self.lock:
            self.advance()
            data = self.noisy(data)
            arrived = [b for b in data if b >= 0x80 or b in b"!~\x18"]
            self.realtime += arrived
            self.times += [(b, time.monotonic()) for b in arrived]
            while data:
                seen = len(self.model.received)
                try:
                    out, data = self.model.feed(data), b""
                except self.overflow_error as e:  # real Grbl drops the byte
                    self.overflows += 1
                    print(f"[sim] BUFFER OVERFLOW: {e}", flush=True)
                    out, data = e.replies, e.rest
                for line in self.model.received[seen:]:
                    print(f"[sim] << {line}", flush=True)
                self.send(out)

    def control(self, request):
        if len(request) > 1 and "card" not in request:      # several at once
            for item in request.items():
                reply = self.control(dict([item]))
                if "error" in reply:
                    break
            return reply
        with self.lock:
            self.advance()
            if "alarm" in request:
                self.send(self.model.trigger_alarm(int(request["alarm"])))
            elif "error_on" in request:
                if not isinstance(request["error_on"], (str, type(None))):
                    return {"error": "error_on takes a string or null"}
                self.model.error_on = request["error_on"]
            elif "mute" in request:
                self.muted = bool(request["mute"])
            elif "damage" in request:
                self.damaged = request["damage"]
            elif "lag" in request:
                self.lag = float(request["lag"])
            elif "door" in request:
                self.send(self.model.set_door(bool(request["door"])))
            elif "card" in request:
                self.send(self.model.run_from_card(request.get("name", "card.nc"), request["card"]))
            elif "lose" in request:
                self.lose = int(request["lose"])
            elif "garble" in request:
                self.garble = float(request["garble"])
            elif "wco_every" in request:
                self.model.wco_every = int(request["wco_every"])
            elif "speed" in request:
                self.speed = float(request["speed"])
            elif "restart" in request:
                self.send(self.model.restart())
            elif "disconnect" in request:
                if self.client:
                    self.client._sock.shutdown(socket.SHUT_RDWR)
            else:
                name = request.get("get")
                if name == "overflows":
                    return {name: self.overflows}
                if name == "ov":
                    return {name: dict(self.model._ov)}
                if name == "realtime":
                    return {name: list(self.realtime)}
                if name == "times":
                    return {name: list(self.times)}
                if name == "wco":
                    return {name: self.model.wco()}
                if name in ("state", "mpos", "received", "discarded", "spindle", "marks",
                            "reported"):
                    return {name: getattr(self.model, name)}
                return {"error": "unknown request"}
            return {"ok": True}


class ControlHandler(socketserver.StreamRequestHandler):
    def handle(self):
        for line in self.rfile:
            try:
                reply = self.server.machine.control(json.loads(line))
            except (ValueError, TypeError, AttributeError) as e:
                reply = {"error": str(e)}
            self.wfile.write((json.dumps(reply) + "\n").encode())


class Handler(socketserver.StreamRequestHandler):
    # Single-firmware emulation: one client at a time, like a real COM port.
    def handle(self):
        self.request.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        print(f"[sim] client {self.client_address} connected", flush=True)
        if self.server.machine:
            self.handle_model(self.server.machine)
            return
        buf = b""
        realtime = {0x18: "reset", 0x85: "jog-cancel", 0x21: "feed-hold", 0x7E: "resume"}
        try:
            while True:
                chunk = self.rfile.read(1)
                if not chunk:
                    break
                b = chunk[0]
                if b in realtime:  # real-time commands: no feedback line
                    if b == 0x18:
                        self.banner()
                    continue
                if b in (0x0A, 0x0D):
                    if buf:
                        self.command(buf.decode("ascii", "replace"))
                        buf = b""
                    continue
                buf += chunk
                if len(buf) > 512:
                    buf = b""
        except ConnectionResetError:
            pass  # Candle killed/closed without a clean FIN
        finally:
            print(f"[sim] client {self.client_address} disconnected", flush=True)

    def handle_model(self, machine):
        with machine.lock:
            machine.client = self.wfile
            machine.late.clear()
        try:
            while True:
                chunk = self.request.recv(4096)
                if not chunk:
                    break
                machine.receive(chunk)
        except ConnectionResetError:
            pass
        finally:
            with machine.lock:
                if machine.client is self.wfile:
                    machine.client = None
            print(f"[sim] client {self.client_address} disconnected", flush=True)

    def send_lines(self, lines, final="ok"):
        for line in lines:
            self.wfile.write((line + "\r\n").encode())
        if final:
            self.wfile.write((final + "\r\n").encode())
        self.wfile.flush()

    def banner(self):
        banners = BANNER_PLAIN if self.server.plain else BANNER_ARM32
        for line in banners:
            self.wfile.write((line + "\r\n").encode())
        self.wfile.flush()

    def command(self, cmd):
        print(f"[sim] << {cmd}", flush=True)
        c = cmd.strip()
        # Real-time characters are intercepted per-byte by Grbl, not per-line:
        # "?$$" (Candle's hidden-command form) = status report + "$$".
        if "?" in c:
            self.send_lines(["<Idle|MPos:0.000,0.000,0.000|Bf:15,128|FS:0,0>"], final=None)
            c = c.replace("?", "").strip()
            if not c:
                return
        if c == "$$":
            if self.server.plain:
                self.send_lines([f"${n}={v}" for (n, v) in SETTINGS_PLAIN])
            else:
                self.send_lines([f"${n}={v} ({d})" for (n, v, d) in SETTINGS_DESC])
        elif c == "$#":
            self.send_lines(["G54 X:0.000 Y:0.000 Z:0.000",
                             "G57 X:0.000 Y:0.000 Z:0.000"])
        elif c == "$G":
            self.send_lines(["G0 G54 G17 G21 G90 G94 M5 M9 T0 F0 S0"])
        elif c == "$I":
            banner = "ARM32 V2.7.20240824" if not self.server.plain else "1.1f.20170801"
            self.send_lines([f"[VER:{banner}:]", "[OPT:VZL,35,254]"])
        elif c == "$N":
            self.send_lines(["$N0=", "$N1="])
        elif c == "$":
            self.send_lines(["$G", "$#", "$I", "$N"], final=None)
        elif c.startswith("$") and not c.startswith("$J="):
            self.send_lines([], final="error:3")
        else:
            self.send_lines([])


def setting(text):
    """Parse one --set N=VALUE."""
    number, _, value = text.partition("=")
    try:
        float(value)
    except ValueError:
        value = None
    if value is None or number not in MODEL_SETTINGS:
        raise argparse.ArgumentTypeError(f"expected a known setting as N=VALUE, got {text!r}")
    return number, value


def signs(text):
    """Parse --home-sign X,Y,Z."""
    parts = text.split(",")
    if len(parts) != 3 or any(p not in ("1", "-1") for p in parts):
        raise argparse.ArgumentTypeError(f"expected X,Y,Z as 1 or -1, got {text!r}")
    return tuple(int(p) for p in parts)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=2323)
    ap.add_argument("--plain", action="store_true",
                    help="emulate standard Grbl 1.1 output instead of the ARM32 fork")
    ap.add_argument("--model", action="store_true",
                    help="simulate the machine: standard Grbl 1.1 with motion and alarms")
    ap.add_argument("--speed", type=float, default=1.0,
                    help="with --model: time multiplier")
    ap.add_argument("--control", type=int, metavar="PORT",
                    help="with --model: port for JSON test requests")
    ap.add_argument("--set", type=setting, action="append", default=[], metavar="N=VALUE",
                    help="with --model: change a setting (repeatable)")
    ap.add_argument("--accept-m6", action="store_true",
                    help="with --model: take M6 instead of answering error:20")
    ap.add_argument("--home-sign", type=signs, metavar="X,Y,Z",
                    help="with --model: homing direction per axis, 1 or -1")
    args = ap.parse_args()
    if not args.model and (args.control is not None or args.set or args.accept_m6
                           or args.home_sign):
        ap.error("--control, --set, --accept-m6 and --home-sign need --model")

    socketserver.TCPServer.allow_reuse_address = True
    with socketserver.ThreadingTCPServer((args.host, args.port), Handler) as srv:
        srv.plain = args.plain
        srv.machine = (Machine(args.speed, dict(args.set), args.accept_m6,
                               args.home_sign or (-1, -1, -1))
                       if args.model else None)
        if args.control is not None:
            control = socketserver.ThreadingTCPServer((args.host, args.control), ControlHandler)
            control.daemon_threads = True
            control.machine = srv.machine
            threading.Thread(target=control.serve_forever, daemon=True).start()
            print(f"[sim] control listening on {args.host}:{control.server_address[1]}",
                  flush=True)
        if args.model:
            srv.daemon_threads = True
            threading.Thread(target=srv.machine.run, daemon=True).start()
        profile = "model" if args.model else "plain grbl 1.1" if args.plain else "ARM32 V2.7"
        print(f"[sim] {profile} listening on {args.host}:{srv.server_address[1]}", flush=True)
        srv.serve_forever()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
