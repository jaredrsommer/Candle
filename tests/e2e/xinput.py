"""Real key and mouse events on the private display of a test (XTEST extension).

    with XInput(candle) as x:
        x.focus()                   # there is no window manager to do it
        x.key("KP_6", True)
        x.point("cmdXPlus")
        x.button(True)
"""

import ctypes
import json

from harness import shortcuts

# X key codes of the evdev layout Xvfb uses
KEYS = {"KP_2": 88, "KP_4": 83, "KP_5": 84, "KP_6": 85, "KP_8": 80, "Num_Lock": 77}


KEYPAD = 0x20000000     # Qt::KeypadModifier
# Candle's own defaults for these
JOG_KEYS = shortcuts(**{action: KEYPAD | ord(digit) for action, digit in {
    "actJogYMinus": "2", "actJogXMinus": "4", "actJogStop": "5",
    "actJogXPlus": "6", "actJogYPlus": "8"}.items()})


class XInput:
    def __init__(self, candle):
        self.candle = candle
        self.x = ctypes.CDLL("libX11.so.6")
        self.xtst = ctypes.CDLL("libXtst.so.6")
        self.x.XOpenDisplay.restype = ctypes.c_void_p
        self.x.XDefaultRootWindow.restype = ctypes.c_ulong
        self.x.XCreateSimpleWindow.restype = ctypes.c_ulong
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

    def focus(self):
        """Give the keyboard to Candle's main window."""
        self.window = self.window or self._main_window()[0]
        self._focus(self.window)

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

    def key(self, name, down):
        self.xtst.XTestFakeKeyEvent(self.display, KEYS[name], int(down), 0)
        self._sync()

    def button(self, down):
        self.xtst.XTestFakeButtonEvent(self.display, 1, int(down), 0)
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
