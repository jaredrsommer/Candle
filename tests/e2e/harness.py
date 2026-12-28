"""Runs the real Candle program against the simulated GRBL machine.

    with Candle(job="small.nc") as candle:
        candle.prepare()                    # home and set the work zeros
        candle.click("cmdFileSend")
        candle.wait(lambda: candle.message_boxes(), timeout=60)

Candle is driven through its MCP automation server (--mcp-port), on a private
Xvfb display, with a temporary HOME, so it never touches the real desktop,
settings or serial ports. The simulator is tools/firmwaresim.py --model.

The program is taken from $CANDLE_BIN, by default the install of build-dev:
    cmake --build build-dev --parallel 4 && cmake --install build-dev
That install is refused if it is older than a source file under src/, unless
CANDLE_E2E_ALLOW_STALE=1. Other programs are not checked.
"""

import collections
import ctypes
import http.client
import json
import os
import re
import select
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
JOBS = os.path.join(HERE, "jobs")
SIMULATOR = os.path.join(ROOT, "tools", "firmwaresim.py")
SOURCES = os.path.join(ROOT, "src")
DEFAULT_BINARY = os.path.join(ROOT, "build-dev", "Candle", "candle")

# What Candle sends by itself while it runs a job: the parser state poll, the
# settings and offset queries and the spindle speed update. Whole lines only.
# Nothing here may move the machine or switch anything on or off.
KNOWN_TRAFFIC = tuple(map(re.compile, (r"\$G", r"\$\$", r"\$#", r"S\d+")))

# Other lines Candle writes on its own or for a button: a job line reading the
# same could not be told apart from them.
CANDLES_OWN = KNOWN_TRAFFIC + tuple(map(re.compile, (
    r"M5", r"M3 S\d+", r"M2", r"G90", r"\$(H|X|C|SLP)", r"\$J=.*",
    r"G2[01]G(53G90|92)X.*")))

# The machine of the simulator: X and Y home to their low end, Z to the top.
HOME_SIGN = (1, 1, -1)
# Work zeros set by prepare(), in machine millimetres (for HOME_SIGN).
G54 = (20, 20, -20)
G55 = (120, 20, -20)

# What a fresh Candle would set for these, but its settings loader would not.
FIRST_RUN_DEFAULTS = {
    "rapidSpeed": 2000, "acceleration": 100, "arcLength": 0.1,
    "Tool": "#ff9900", "VisualizerBackground": "#ffffff", "VisualizerText": "#000000",
    "ToolpathNormal": "#000000", "ToolpathDrawn": "#d9d9d9",
    "ToolpathHighlight": "#9182e6", "ToolpathZMovement": "#ff0000",
    "ToolpathStart": "#ff0000", "ToolpathEnd": "#00ff00",
    "GridPrimary": "#e6e6e6", "GridSecondary": "#7f7f7f",
}


class ToolError(Exception):
    """An automation tool answered with an error."""


def file_lines(path):
    """The lines Candle sends for a G-code file: trimmed, blank ones dropped."""
    with open(path, encoding="ascii") as f:
        return [line.strip() for line in f if line.strip()]


class UnexpectedLines(AssertionError):
    """The machine got lines that neither the job nor the test accounts for."""


def _matches(line, patterns):
    return any(line == p if isinstance(p, str) else p.fullmatch(line) for p in patterns)


def check_job(lines):
    """Refuse a job with lines that could be taken for Candle's own."""
    clashes = [line for line in lines if _matches(line, CANDLES_OWN)]
    if clashes:
        raise ValueError(f"job lines Candle also writes by itself: {clashes!r}; "
                         "add a comment to them")


def judge_lines(received, discarded, job, declared=(), also=()):
    """Candle.program_lines() on given traffic; see there."""
    job_texts = set(job)
    declared_left = collections.Counter(declared)
    program, unexpected = [], []
    for line in received:
        if line in job_texts:
            program.append(line)
        elif _matches(line, KNOWN_TRAFFIC) or _matches(line, also):
            pass
        elif declared_left[line]:
            declared_left[line] -= 1
        else:
            unexpected.append(line)
    # A line a reset cut off is fine if it was the beginning of an expected one.
    expected = [*job_texts, *declared, "$G", "$$", "$#",
                *(a for a in also if isinstance(a, str))]
    for text in discarded:
        if not (any(line.startswith(text) for line in expected)
                or _matches(text, KNOWN_TRAFFIC) or _matches(text, also)):
            unexpected.append(text)
    if unexpected:
        raise UnexpectedLines(
            f"the machine got lines that are not in the job: {unexpected!r}")
    return program


def stale_source(binary, sources):
    """A source file newer than the installed program, or None.

    Compiled sources are compared with the newest program or library of the
    install. The Candle plugins are copied as they are, so each is compared
    with its installed copy. Translation sources are not compiled.
    """
    install = os.path.dirname(binary)
    built = os.path.getmtime(binary)
    for folder, _, names in os.walk(install):
        for name in names:
            if ".so" in name:
                built = max(built, os.path.getmtime(os.path.join(folder, name)))
    for folder, _, names in os.walk(sources):
        for name in names:
            if name.startswith(".") or name.endswith(("~", ".ts", ".pyc")):
                continue
            path = os.path.join(folder, name)
            inside = os.path.relpath(path, sources)
            if inside.split(os.sep)[0] == "candleplugins":
                if name.endswith(".pro"):  # not installed
                    continue
                copy = os.path.join(install, inside)
                have = os.path.getmtime(copy) if os.path.exists(copy) else 0
            else:
                have = built
            # installing keeps whole seconds at least
            if int(os.path.getmtime(path)) > int(have):
                return path
    return None


# --- Candle's settings file ------------------------------------------------
# Candle keeps its settings as profiles: a QVariantList in Candle.conf holding
# (name, serialised QHash<QString, QVariant>) entries. There is no plain key to
# set, so the harness writes the same serialisation.

def _bytes(data):
    return struct.pack(">I", len(data)) + data


def _string(text):
    return _bytes(text.encode("utf-16-be"))


def _value(value):
    """A QVariant in the Qt 5 stream format: type, null flag, data."""
    if isinstance(value, bool):
        return struct.pack(">IBB", 1, 0, value)
    if isinstance(value, int):
        return struct.pack(">IBi", 2, 0, value)
    if isinstance(value, float):
        return struct.pack(">IBd", 6, 0, value)
    if isinstance(value, str):
        return struct.pack(">IB", 10, 0) + _string(value)
    if isinstance(value, bytes):
        return struct.pack(">IB", 12, 0) + _bytes(value)
    raise TypeError(f"no QVariant encoding for {value!r}")


def shortcuts(**keys):
    """The "shortcuts" setting: Qt key codes by action name.

    Without it no action has a shortcut in the tests, Num+6 and the like included.
    """
    text = struct.pack(">I", len(keys))
    for name, key in sorted(keys.items()):
        text += _string(name) + struct.pack(">III", 1, 1, key)  # one sequence of one key
    return text


def config_text(settings, shop=None):
    """Candle.conf with one "Default" profile holding the given settings.

    shop: whether the shop view is to open, or None to leave that to Candle.
    """
    blob = struct.pack(">I", len(settings)) + b"".join(
        _string("General/" + key) + _value(value) for key, value in settings.items())
    # QSettings' @Variant() uses the Qt 4.0 format: no null flags, and the user
    # type 127 followed by its name.
    profile = (struct.pack(">I", 127) + _bytes(b"SettingsProfileEntry\0")
               + _string("Default") + _bytes(blob))
    profiles = struct.pack(">II", 9, 1) + profile  # 9 = QVariantList, 1 entry
    escaped = "".join(f"\\x{byte:x}" for byte in profiles)
    # "[%General]" is how QSettings spells a group that is really called General.
    text = f"[%General]\nprofiles=@Variant({escaped})\n"
    return text if shop is None else text + f"shopView={str(shop).lower()}\n"


# --- processes -------------------------------------------------------------

def _die_with_parent():
    """Linux: end the child even if the test process is killed outright."""
    ctypes.CDLL(None).prctl(1, signal.SIGTERM)  # PR_SET_PDEATHSIG


def _stop(process):
    """End a child, by force if asking fails, is ignored or is interrupted."""
    if process and process.poll() is None:
        try:
            process.terminate()
            process.wait(5)
        except subprocess.TimeoutExpired:
            pass
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Candle:
    """Candle connected to a freshly started simulator. See the module text.

    job          G-code file to load once connected (a name in jobs/ or a path)
    shop         start in the shop view (True), or in the view Candle chooses (None)
    home_sign    homing direction of the simulated machine, per axis
    allow_motion start Candle with --mcp-allow-motion
    settings     more Candle settings, by the names storeSettings() uses
    sim_args     more firmwaresim.py options, e.g. ("--accept-m6",)
    portable     run a copy with portable.ini, in the temporary folder
    """

    def __init__(self, job=None, shop=False, home_sign=HOME_SIGN, *, allow_motion=True,
                 settings=None, sim_args=(), binary=None, portable=False):
        self.shop_view = shop
        self.portable = portable
        self.job = job
        self.home_sign = home_sign
        self.allow_motion = allow_motion
        self.settings = settings or {}
        self.sim_args = tuple(sim_args)
        self.binary = binary or os.environ.get("CANDLE_BIN") or DEFAULT_BINARY
        self.dir = None
        self._candle = self._sim = self._xvfb = None
        self._control = None
        self._job_lines = None
        self._mark = self._discard_mark = 0
        self._declared = []  # lines the harness itself has made Candle send
        self._http = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    # --- start and stop ----------------------------------------------------

    def __enter__(self):
        self._check_binary()
        self.dir = tempfile.mkdtemp(prefix="candle-e2e-")
        try:
            if self.portable:
                self._copy_portable()
            self._start_sim()
            self._start_xvfb()
            self._start_candle()
            self._wait_connected()
            if self.job:
                self.load(self.job)
        except BaseException:
            self._close(failed=True)
            raise
        return self

    def __exit__(self, kind, value, trace):
        self._close(failed=kind is not None)

    def _check_binary(self):
        if not os.access(self.binary, os.X_OK):
            raise RuntimeError(
                f"Candle is not built: no program at {self.binary}. Run\n"
                "  cmake --build build-dev --parallel 4 && cmake --install build-dev\n"
                "or point CANDLE_BIN at the program.")
        if os.path.exists(os.path.join(os.path.dirname(self.binary), "portable.ini")):
            # A portable copy would ignore the temporary settings and use its
            # own, which may point at a real machine.
            raise RuntimeError(f"{self.binary} is a portable copy (portable.ini); "
                               "the tests need a normal install")
        if (os.path.realpath(self.binary) == os.path.realpath(DEFAULT_BINARY)
                and os.environ.get("CANDLE_E2E_ALLOW_STALE") != "1"):
            newer = stale_source(self.binary, SOURCES)
            if newer:
                raise RuntimeError(
                    f"{self.binary} is older than {newer}. Run\n"
                    "  cmake --build build-dev --parallel 4 && cmake --install build-dev\n"
                    "or set CANDLE_E2E_ALLOW_STALE=1 to test it anyway.")
        if not shutil.which("Xvfb"):
            raise RuntimeError("Xvfb is not installed (package xvfb)")

    def _copy_portable(self):
        folder = os.path.join(self.dir, "portable")
        source = os.path.dirname(self.binary)
        os.mkdir(folder)
        for name in os.listdir(source):
            if os.path.join(source, name) != self.binary:
                os.symlink(os.path.join(source, name), os.path.join(folder, name))
        # Candle looks beside the real program
        self.binary = shutil.copy2(self.binary, folder)
        open(os.path.join(folder, "portable.ini"), "w").close()

    def _close(self, failed):
        """Shut everything down. Every step runs, whatever an earlier one did."""
        control, self._control = self._control, None
        steps = []
        if failed:
            steps.append(lambda: sys.stderr.write(self._logs()))
        if control:
            steps += [control[1].close, control[0].close]
        steps += [lambda p=p: _stop(p) for p in (self._candle, self._sim, self._xvfb)]
        steps.append(lambda: shutil.rmtree(self.dir, ignore_errors=True))

        errors, interrupt = [], None
        for step in steps:
            try:
                step()
            except Exception as e:
                sys.stderr.write(f"cleaning up: {e!r}\n")
                errors.append(e)
            except BaseException as e:  # Ctrl-C: finish, then pass it on
                interrupt = e
        if interrupt:
            raise interrupt
        if errors and not failed:  # do not hide the failure of the test
            raise errors[0]

    def _spawn(self, name, command, **options):
        with open(os.path.join(self.dir, name + ".log"), "ab") as log:
            return subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log,
                                    stderr=subprocess.STDOUT, cwd=self.dir,
                                    preexec_fn=_die_with_parent, **options)

    def _log(self, name):
        try:
            with open(os.path.join(self.dir, name + ".log"), errors="replace") as f:
                return f.read()
        except OSError:
            return ""

    def _logs(self, lines=40):
        text = ""
        for name in ("sim", "candle", "xvfb"):
            tail = self._log(name).splitlines()[-lines:]
            text += f"\n--- last lines of {name}.log ---\n" + "\n".join(tail) + "\n"
        return text

    def _start_sim(self):
        self._sim = self._spawn("sim", [
            sys.executable, "-u", SIMULATOR, "--model", "--speed", "10",
            "--port", "0", "--control", "0",
            "--home-sign=" + ",".join(map(str, self.home_sign)), *self.sim_args])

        def ports():
            found = {}
            for line in self._log("sim").splitlines():
                words = line.split()
                if "listening" in words and line.startswith("[sim]"):
                    found[words[1]] = int(line.rsplit(":", 1)[1])
            return found if {"model", "control"} <= set(found) else None

        found = self.wait(ports, what="the simulator to listen")
        self.port = found["model"]
        sock = socket.create_connection(("127.0.0.1", found["control"]), timeout=10)
        self._control = sock, sock.makefile("r")

    def _start_xvfb(self):
        read, write = os.pipe()
        try:
            self._xvfb = self._spawn("xvfb", [
                "Xvfb", "-displayfd", str(write), "-screen", "0", "1920x1080x24",
                "-nolisten", "tcp"], pass_fds=[write])
            os.close(write)
            write = None
            number = b""
            deadline = time.monotonic() + 15
            while not number.endswith(b"\n"):
                left = deadline - time.monotonic()
                if left <= 0 or not select.select([read], [], [], left)[0]:
                    raise AssertionError("Xvfb did not start")
                chunk = os.read(read, 16)
                if not chunk:
                    raise AssertionError("Xvfb exited")
                number += chunk
            self._display = f":{int(number)}"
        finally:
            os.close(read)
            if write is not None:
                os.close(write)

    def _environment(self):
        # Built from scratch: an inherited WAYLAND_DISPLAY or session bus would
        # let the program reach the real desktop.
        env = {"PATH": os.environ.get("PATH", os.defpath), "LANG": "C.UTF-8",
               "DISPLAY": self._display, "QT_QPA_PLATFORM": "xcb"}
        for name in ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME",
                     "XDG_RUNTIME_DIR", "TMPDIR"):
            env[name] = os.path.join(self.dir, name.lower())
            os.makedirs(env[name], mode=0o700, exist_ok=True)
        return env

    def _start_candle(self):
        env = self._environment()
        if self.portable:
            conf = os.path.join(self.dir, "portable", "settings", "Candle", "Candle.ini")
        else:
            conf = os.path.join(env["XDG_CONFIG_HOME"], "Candle", "Candle.conf")
        if not os.path.exists(conf):            # restart() keeps what Candle saved
            os.makedirs(os.path.dirname(conf))
            with open(conf, "w") as f:
                f.write(config_text({
                    **FIRST_RUN_DEFAULTS,
                    "connectionType": 1,  # Telnet
                    "telnetAddress": "127.0.0.1", "telnetPort": self.port,
                    **self.settings}, self.shop_view))

        # Candle cannot pick its own MCP port, so another program may take the
        # chosen one first: check who answers, and try again with another port.
        for attempt in range(3):
            port = _free_port()
            command = [self.binary, "--mcp-port", str(port)]
            if self.allow_motion:
                command.append("--mcp-allow-motion")
            self._candle = self._spawn("candle", command, env=env)
            self._url = f"http://127.0.0.1:{port}"
            seen = len(self._log("candle"))

            def answered():
                if "cannot listen" in self._log("candle")[seen:]:
                    return "taken"
                try:
                    with self._http.open(self._url + "/health", timeout=5) as reply:
                        pid = json.load(reply)["pid"]
                except (OSError, ValueError, http.client.HTTPException):
                    return None     # or another program that has the port
                return "ours" if pid == self._candle.pid else "taken"

            if self.wait(answered, 30, "Candle's automation server") == "ours":
                return
            _stop(self._candle)
        raise AssertionError("could not get a port for Candle")

    def restart(self):
        """Close Candle as its user would, and start it again."""
        self.trigger("actFileExit")
        code = self._candle.wait(20)
        if code:
            raise RuntimeError(f"Candle ended with {code}")
        self._start_candle()
        self._wait_connected()

    def _wait_connected(self):
        def connected():
            state = self.state()
            return (state["connected"] and state.get("connection") == "TelnetConnection"
                    and state["device"] in ("Alarm", "Idle")
                    # the settings queries that follow the reset
                    and {"$$", "$#"} <= set(self.received()))
        self.wait(connected, 30, "Candle to connect and query the machine")

    # --- talking to Candle and the simulator -------------------------------

    def tool(self, name, **arguments):
        """Call an automation tool; return its text answer."""
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                           "params": {"name": name, "arguments": arguments}}).encode()
        request = urllib.request.Request(self._url + "/mcp", body,
                                         {"Content-Type": "application/json"})
        deadline = time.monotonic() + 20
        while True:
            try:
                with self._http.open(request, timeout=20) as reply:
                    answer = json.load(reply)
            except (OSError, ValueError) as e:
                raise AssertionError(f"no answer from Candle to {name}: {e}") from e
            if "result" in answer:
                break
            busy = "in progress" in answer["error"]["message"]
            if not busy or time.monotonic() > deadline:
                raise ToolError(f"{name}: {answer['error']['message']}")
            time.sleep(0.05)
        text = answer["result"]["content"][0]["text"]
        if answer["result"]["isError"]:
            raise ToolError(f"{name}: {text}")
        return text

    def state(self):
        """machine_state: connection, device, sender, positions, program."""
        return json.loads(self.tool("machine_state"))

    def shop(self, action, **arguments):
        """Call the shop view's controller: activate, home, start, stop, ..."""
        self.tool("shop_action", action=action, **arguments)

    def shop_state(self):
        """What the shop view shows: screen, homed, alarm, notice, ..."""
        return json.loads(self.tool("shop_state"))

    def sim(self, cmd):
        """Send one request to the simulator's control port."""
        sock, replies = self._control
        sock.sendall((json.dumps(cmd) + "\n").encode())
        reply = json.loads(replies.readline())
        if "error" in reply:
            raise ValueError(f"simulator: {reply['error']}")
        return reply

    def received(self):
        """Every line the machine has been sent."""
        return self.sim({"get": "received"})["received"]

    def wait(self, fn, timeout=10, what=None):
        """Poll fn until it returns something true, and return that."""
        deadline = time.monotonic() + timeout
        while True:
            result = fn()
            if result:
                return result
            for name, process in (("Candle", self._candle), ("the simulator", self._sim),
                                  ("Xvfb", self._xvfb)):
                if process and process.poll() is not None:
                    raise AssertionError(f"{name} exited with {process.returncode} while "
                                         f"waiting for {what or fn.__name__}")
            if time.monotonic() > deadline:
                raise AssertionError(f"timed out after {timeout} s waiting for "
                                     f"{what or fn.__name__}{self._describe()}")
            time.sleep(0.05)

    def _describe(self):
        text = ""
        if self._candle and self._candle.poll() is None:
            try:
                text = f"\nCandle: {self.tool('machine_state')}"
                text += f"\nConsole: {self.tool('console_tail', lines=15)}"
            except (AssertionError, ToolError) as e:
                text += f"\nCandle does not answer: {e}"
        return text

    # --- widgets -------------------------------------------------------------

    def click(self, name):
        """Click a button or trigger an action, by objectName."""
        self.tool("ui_click", objectName=name)

    def trigger(self, name):
        """Trigger a menu action (actions without a visible widget)."""
        self.tool("action_trigger", objectName=name)

    def press(self, name):
        """Push the mouse button down on a button, and keep it down.

        Raises ToolError if it was not pressed, e.g. because it is down already.
        A button still held when the harness shuts down dies with Candle.
        """
        self.tool("ui_mouse", objectName=name, action="press")

    def release(self, name):
        """Let go of a button held by press().

        Raises ToolError if nothing was released: the button is not down, for
        instance because Qt let go of it when it was disabled or hidden.
        """
        self.tool("ui_mouse", objectName=name, action="release")

    def _widget(self, name):
        return json.loads(self.tool("ui_tree", root=name, maxNodes=1))

    def text(self, name):
        node = self._widget(name)
        return str(node.get("text", node.get("value", "")))

    def enabled(self, name):
        return self._widget(name).get("enabled", True)

    def visible(self, name):
        return self._widget(name).get("visible", True)

    def shot(self, path):
        """Save a screenshot of the main window and any dialogs to a PNG."""
        self.tool("screenshot", savePath=os.path.abspath(path))

    def message_boxes(self):
        """The open message boxes: title, text, buttons."""
        return json.loads(self.tool("message_box"))["boxes"]

    def dismiss(self, button=None):
        """Close the topmost message box with a button, by default its OK."""
        if button is None:
            self.tool("message_box", accept=True)
        else:
            self.tool("message_box", button=button)

    # --- the machine -----------------------------------------------------------

    def _wait_device(self, device):
        self.wait(lambda: self.state()["device"] == device, 30, f"the machine to be {device}")

    def unlock(self):
        """$X with the Unlock button."""
        self._declared.append("$X")
        self.click("cmdUnlock")
        self._wait_device("Idle")

    def home(self):
        """$H with the Home button; Candle queries the offsets afterwards."""
        queries = self.received().count("$#")
        self._declared.append("$H")
        self.click("cmdHome")
        # GRBL answers nothing while homing, so the state seen just after the
        # click is stale: wait for what Candle sends once homing has finished.
        self.wait(lambda: self.received().count("$#") > queries, 30, "homing to finish")
        self._wait_device("Idle")

    def set_offset(self, x, y, z, p=1):
        """Store a work zero, in machine coordinates, in G54 (p=1) to G59."""
        queries = self.received().count("$#")
        command = f"G10 L2 P{p} X{x} Y{y} Z{z}"
        self._declared.append(command)
        self.tool("gcode_send", command=command, waitMs=0)
        self.wait(lambda: self.received().count("$#") > queries, 10, "the offset to be stored")

    def prepare(self):
        """Home, then set the G54 and G55 work zeros where the jobs expect them."""
        self.home()
        self.set_offset(*G54, p=1)
        self.set_offset(*G55, p=2)

    # --- the program -------------------------------------------------------

    def load(self, job):
        """Load a G-code file (a name in jobs/ or a path) into Candle."""
        path = os.path.join(JOBS, job)
        lines = file_lines(path)
        check_job(lines)
        self.tool("file_load", path=path)
        # the table always ends with one empty row
        self.wait(lambda: self.state()["program"]["lineCount"] == len(lines) + 1,
                  what=f"{job} to load")
        self._job_lines = lines
        self._mark = len(self.received())
        self._discard_mark = len(self.discarded())
        self._declared = []

    def discarded(self):
        """Text the machine threw away because a reset caught it."""
        return self.sim({"get": "discarded"})["discarded"]

    def program_lines(self, also=()):
        """The lines of the loaded file that the machine has received, in order.

        Only lines that arrived since load() count. Each must be one of these,
        or UnexpectedLines is raised:
          - a line of the loaded file (returned, the only ones that are);
          - Candle's own traffic while a job runs: KNOWN_TRAFFIC, which holds
            nothing that moves the machine or switches anything;
          - a line this harness made Candle send with home(), unlock() or
            set_offset(), once for each call;
          - a line matching "also": exact texts or compiled patterns for what
            the test makes Candle send on purpose (buttons, gcode_send, the M2
            and restore lines of an abort, jogging).
        Job lines are not matched against the file's order or count, so a line
        sent twice, out of order or missing shows in the result.

        A reset (^X) can catch a line half way, or arrive just before one. The
        machine never executes such text and it is not returned, but it is
        checked: unless it is the beginning of an accepted line it raises too.
        A line still without its end when this is called is not judged yet.
        """
        if self._job_lines is None:
            raise ValueError("no job loaded: use load() or Candle(job=...)")
        return judge_lines(self.received()[self._mark:],
                           self.discarded()[self._discard_mark:],
                           self._job_lines, self._declared, also)
