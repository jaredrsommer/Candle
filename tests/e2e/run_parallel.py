#!/usr/bin/env python3
"""Runs all end-to-end tests, several at a time.

    python3 tests/e2e/run_parallel.py [-j N] [part of a test name ...]

Every test runs in a Python process of its own. Its simulator, Candle and X
server have their own ports, display and temporary folder (see harness.py), so
the tests share nothing but the computer. By default as many run at once as it
has processors. A test that fails is reported, not run again.
"""

import argparse
import os
import re
import subprocess
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor, as_completed

HERE = os.path.dirname(os.path.abspath(__file__))
TIMEOUT = 300       # for one test


def names(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from names(item)
        else:
            yield item.id()


def run(name):
    start = time.monotonic()
    try:
        done = subprocess.run([sys.executable, "-m", "unittest", name], cwd=HERE,
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True, errors="replace",
                              timeout=TIMEOUT)
        # exactly this one test, or something is wrong with the name
        good = done.returncode == 0 and re.search(r"^Ran 1 test in", done.stdout, re.M)
        skipped = "skipped=" in done.stdout
        output = done.stdout
    except subprocess.TimeoutExpired as e:
        good, skipped = False, False
        # bytes, even though text was asked for
        output = e.stdout or ""
        if isinstance(output, bytes):
            output = output.decode(errors="replace")
        output += f"\nstill running after {TIMEOUT} s"
    return name, "skipped" if good and skipped else "ok" if good else "FAILED", \
        time.monotonic() - start, output


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("-j", "--jobs", type=int, default=os.cpu_count())
    parser.add_argument("filter", nargs="*", help="run only tests with one of these in the name")
    options = parser.parse_args()

    tests = [name for name in names(unittest.defaultTestLoader.discover(HERE))
             if not options.filter or any(part in name for part in options.filter)]
    if not tests:
        sys.exit("no such tests")

    start = time.monotonic()
    results = []
    with ThreadPoolExecutor(options.jobs) as pool:
        for future in as_completed([pool.submit(run, name) for name in tests]):
            name, result, seconds, output = future.result()
            results.append((result, seconds, name))
            print(f"{result:7} {seconds:6.1f} s  {name}", flush=True)
            if result == "FAILED":
                print(output, flush=True)

    failed = sorted(name for result, _, name in results if result == "FAILED")
    skipped = sum(result == "skipped" for result, _, _ in results)
    print(f"\nRan {len(results)} tests in {time.monotonic() - start:.0f} s, "
          f"{options.jobs} at a time: {len(failed)} failed, {skipped} skipped")
    for name in failed:
        print("FAILED", name)
    sys.exit(bool(failed))


if __name__ == "__main__":
    main()
