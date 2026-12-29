"""The program Candle holds: its file goes away during the job, or its lines are changed
just before the start or before it is saved.

Run: python3 tests/e2e/run_parallel.py test_program
"""

import ctypes
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time

from harness import DEFAULT_BINARY, ToolError, file_lines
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


# One thread in Qt's pool, and a signal that keeps it busy
ONE_THREAD = """
#define _GNU_SOURCE
#include <dlfcn.h>
#include <signal.h>
#include <time.h>
#include <unistd.h>

long sysconf(int name)
{
    long (*real)(int) = (long (*)(int))dlsym(RTLD_NEXT, "sysconf");
    return name == _SC_NPROCESSORS_ONLN ? 1 : real(name);
}

static void busy(int number)
{
    struct timespec left = { 5, 0 };
    while (nanosleep(&left, &left)) { }
}

__attribute__((constructor)) static void start(void) { signal(SIGUSR1, busy); }
"""


class Saved(ProgramTest):
    """Saving needs the toolpath of the edited program, and the pool has no thread for it: the
    main thread makes it by itself then."""

    def binary(self):
        """Candle with ONE_THREAD."""
        compiler = shutil.which("cc")
        if not compiler:
            self.skipTest("no C compiler")
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        library, path = (os.path.join(folder.name, name) for name in ("one.so", "candle"))
        subprocess.run([compiler, "-shared", "-fPIC", "-x", "c", "-", "-o", library, "-ldl"],
                       input=ONE_THREAD, text=True, check=True)
        binary = os.path.realpath(os.environ.get("CANDLE_BIN") or DEFAULT_BINARY)
        with open(path, "w") as f:
            f.write(f'#!/bin/sh\nLD_PRELOAD="{library}" exec "{binary}" "$@"\n')
        os.chmod(path, 0o755)
        return path

    def pool(self, pid):
        """The threads of Qt's pool."""
        found = []
        for thread in os.listdir(f"/proc/{pid}/task"):
            with open(f"/proc/{pid}/task/{thread}/comm") as f:
                if f.read().strip() == "Thread (pooled)":
                    found.append(int(thread))
        return found

    def test_with_no_free_thread(self):
        path = self.program(50)
        lines = file_lines(path)
        candle = self.candle(path, shop=False, active=False, binary=self.binary())
        x = self.xinput(candle)
        before = candle.shop_state()["lines"]
        x.click("tblProgram")
        time.sleep(0.3)
        candle.tool("file_load", path=path)     # a thread without work ends after a while
        time.sleep(0.5)
        pid = candle._candle.pid
        threads = self.pool(pid)
        self.assertEqual(len(threads), 1)
        self.assertEqual(ctypes.CDLL(None).tgkill(pid, threads[0], signal.SIGUSR1), 0)
        for number in 1, 2:
            x.key("Insert", True)
            x.key("Insert", False)
            candle.wait(lambda: candle.shop_state()["lines"] == before + number, 4, "the new line")
        self.assertFalse(candle.enabled("cmdFileSend"))

        candle.trigger("actFileSave")
        self.assertTrue(candle.enabled("cmdFileSend"))      # the thread is busy still
        self.assertEqual(len(file_lines(path)), len(lines))
        time.sleep(6)                                       # what the thread has left to do is old
        self.assertTrue(candle.enabled("cmdFileSend"))
        self.assertEqual(candle.shop_state()["lines"], before + 2)
        self.start(candle, shop=False)
        self.done(candle, shop=False)
        self.assertEqual(candle.program_lines(), lines)
