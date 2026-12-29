"""Real key and mouse events on the private display of a test (XTEST extension).

    with XInput(candle) as x:
        x.focus()                   # there is no window manager to do it
        x.key("KP_6", True)
        x.point("cmdXPlus")
        x.button(True)
"""

import ctypes
import json
import time

from harness import shortcuts

# X key codes of the evdev layout Xvfb uses
KEYS = {"KP_2": 88, "KP_4": 83, "KP_5": 84, "KP_6": 85, "KP_8": 80, "Num_Lock": 77,
        "Shift": 50, "Tab": 23, "space": 65, "Escape": 9, "Return": 36, "KP_Enter": 104, "F9": 75,
        "Insert": 118}


KEYPAD = 0x20000000     # Qt::KeypadModifier
# Candle's own defaults for these
JOG_KEYS = shortcuts(**{action: KEYPAD | ord(digit) for action, digit in {
    "actJogYMinus": "2", "actJogXMinus": "4", "actJogStop": "5",
    "actJogXPlus": "6", "actJogYPlus": "8"}.items()})


class _KeyEvent(ctypes.Structure):
    _fields_ = [("type", ctypes.c_int), ("serial", ctypes.c_ulong), ("send_event", ctypes.c_int),
                ("display", ctypes.c_void_p), ("window", ctypes.c_ulong),
                ("root", ctypes.c_ulong), ("subwindow", ctypes.c_ulong), ("time", ctypes.c_ulong),
                ("x", ctypes.c_int), ("y", ctypes.c_int), ("x_root", ctypes.c_int),
                ("y_root", ctypes.c_int), ("state", ctypes.c_uint), ("keycode", ctypes.c_uint),
                ("same_screen", ctypes.c_int)]


class _Attributes(ctypes.Structure):
    _fields_ = [(name, ctypes.c_int) for name in ("x", "y", "width", "height", "border", "depth")] + [
        ("visual", ctypes.c_void_p), ("root", ctypes.c_ulong), ("c_class", ctypes.c_int),
        ("bit_gravity", ctypes.c_int), ("win_gravity", ctypes.c_int), ("backing_store", ctypes.c_int),
        ("backing_planes", ctypes.c_ulong), ("backing_pixel", ctypes.c_ulong),
        ("save_under", ctypes.c_int), ("colormap", ctypes.c_ulong), ("map_installed", ctypes.c_int),
        ("map_state", ctypes.c_int), ("all_event_masks", ctypes.c_long),
        ("your_event_mask", ctypes.c_long), ("do_not_propagate_mask", ctypes.c_long),
        ("override_redirect", ctypes.c_int), ("screen", ctypes.c_void_p)]


class _SizeHints(ctypes.Structure):
    _fields_ = [("flags", ctypes.c_long)] + [(name, ctypes.c_int) for name in (
        "x", "y", "width", "height", "min_width", "min_height", "max_width", "max_height", "width_inc",
        "height_inc", "min_aspect_x", "min_aspect_y", "max_aspect_x", "max_aspect_y", "base_width",
        "base_height", "win_gravity")]


class XInput:
    def __init__(self, candle):
        self.candle = candle
        self.x = ctypes.CDLL("libX11.so.6")
        self.xtst = ctypes.CDLL("libXtst.so.6")
        self.x.XOpenDisplay.restype = ctypes.c_void_p
        self.x.XDefaultRootWindow.restype = ctypes.c_ulong
        self.x.XCreateSimpleWindow.restype = ctypes.c_ulong
        self.x.XGetImage.restype = ctypes.c_void_p
        self.x.XGetPixel.restype = ctypes.c_ulong
        self.display = ctypes.c_void_p(self.x.XOpenDisplay(candle._display.encode()))
        if not self.display:
            raise RuntimeError(f"cannot open display {candle._display}")
        self.root = ctypes.c_ulong(self.x.XDefaultRootWindow(self.display))
        self.other = None
        self.window = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.x.XCloseDisplay(self.display)

    def _sync(self):
        self.x.XSync(self.display, 0)

    def _main_window(self):
        """The biggest top-level window, Candle's own."""
        root, parent, count = ctypes.c_ulong(), ctypes.c_ulong(), ctypes.c_uint()
        children = ctypes.POINTER(ctypes.c_ulong)()
        self.x.XQueryTree(self.display, self.root, ctypes.byref(root), ctypes.byref(parent),
                          ctypes.byref(children), ctypes.byref(count))
        best = 0, None, 0, 0
        for i in range(count.value):
            window = children[i]
            x, y = ctypes.c_int(), ctypes.c_int()
            w, h, border, depth = (ctypes.c_uint() for _ in range(4))
            self.x.XGetGeometry(self.display, ctypes.c_ulong(window), ctypes.byref(root),
                                *map(ctypes.byref, (x, y, w, h, border, depth)))
            best = max(best, (w.value * h.value, window, x.value, y.value))
        self.x.XFree(children)
        return best[1:]

    def windows(self):
        """Where the windows on the screen are: a list of [x, y, width, height]."""
        root, parent, count = ctypes.c_ulong(), ctypes.c_ulong(), ctypes.c_uint()
        children = ctypes.POINTER(ctypes.c_ulong)()
        self.x.XQueryTree(self.display, self.root, ctypes.byref(root), ctypes.byref(parent),
                          ctypes.byref(children), ctypes.byref(count))
        found = []
        for i in range(count.value):
            a = _Attributes()
            self.x.XGetWindowAttributes(self.display, ctypes.c_ulong(children[i]), ctypes.byref(a))
            if a.map_state == 2:                # IsViewable
                found.append([a.x, a.y, a.width, a.height])
        self.x.XFree(children)
        return found

    def screen_row(self, x, y, width):
        """What the screen really shows there, as 0xrrggbb. Candle's own picture of itself is
        painted anew for it."""
        image = ctypes.c_void_p(self.x.XGetImage(self.display, self.root, x, y, width, 1,
                                                 ctypes.c_ulong(0xffffffff), 2))    # ZPixmap
        row = [self.x.XGetPixel(image, i, 0) & 0xffffff for i in range(width)]
        self.x.XDestroyImage(image)
        return row

    def focus(self):
        """Give the keyboard to Candle's main window."""
        self.window = self.window or self._main_window()[0]
        self._focus(self.window)
        time.sleep(0.3)

    def focus_elsewhere(self):
        """Give the keyboard to a window of another program: this one."""
        if self.other is None:
            self.other = self.x.XCreateSimpleWindow(self.display, self.root, 1900, 1060,
                                                    10, 10, 0, 0, 0)
            self.x.XMapWindow(self.display, ctypes.c_ulong(self.other))
            self._sync()
        self._focus(self.other)

    def _focus(self, window):
        self.x.XSetInputFocus(self.display, ctypes.c_ulong(window), 2, 0)
        self._sync()

    def resize(self, width, height):
        """Candle's main window, as its user would drag it."""
        window, _, _ = self._main_window()
        self.x.XMoveResizeWindow(self.display, ctypes.c_ulong(window), 0, 0, width, height)
        self._sync()

    def smallest(self):
        """The size the main window asks the window manager not to go below."""
        hints, supplied = _SizeHints(), ctypes.c_long()
        self.x.XGetWMNormalHints(self.display, ctypes.c_ulong(self._main_window()[0]),
                                 ctypes.byref(hints), ctypes.byref(supplied))
        return hints.min_width, hints.min_height

    def click(self, name):
        """A real click: goes to whatever is on top there."""
        self.point(name)
        self.button(True)
        self.button(False)

    def key(self, name, down):
        self.xtst.XTestFakeKeyEvent(self.display, KEYS[name], int(down), 0)
        self._sync()

    def no_repeats(self):
        self.x.XAutoRepeatOff(self.display)
        self._sync()

    def repeat(self, name, gap):
        """What the X server sends when a held key repeats: up and down with one time.

        With a gap between them, as on a busy computer. Call no_repeats() before
        the key goes down, or the server's own pairs get mixed with these.
        """
        self.repeats = getattr(self, "repeats", 1000) + 1000
        for kind, mask in ((3, 2), (2, 1)):     # KeyRelease, KeyPress
            event = _KeyEvent(kind, 0, 1, self.display, self.window, self.root.value, 0,
                              self.repeats, 1, 1, 1, 1, 16, KEYS[name], 1)     # 16: Num Lock
            union = ctypes.create_string_buffer(192)
            ctypes.memmove(union, ctypes.byref(event), ctypes.sizeof(event))
            self.x.XSendEvent(self.display, ctypes.c_ulong(self.window), 0,
                              ctypes.c_long(mask), union)
            self._sync()
            time.sleep(gap)

    def button(self, down, number=1):
        self.xtst.XTestFakeButtonEvent(self.display, number, int(down), 0)
        self._sync()

    def point(self, name, dx=0, corner=None):
        """Move the mouse to the middle of a widget of the main window, or beside it,
        or to a point given from its top left corner."""
        tree = json.loads(self.candle.tool("ui_tree", filter=name))

        def find(node):
            if node.get("name") == name:
                return node["rect"]
            return next(filter(None, map(find, node.get("children", ()))), None)

        x, y, w, h = next(filter(None, map(find, tree["windows"])))
        _, left, top = self._main_window()
        dx, dy = corner or (w // 2 + dx, h // 2)
        self.xtst.XTestFakeMotionEvent(self.display, -1, left + x + dx, top + y + dy, 0)
        self._sync()
