"""Reads programs from the standard input, one a line as a JSON list of its lines, and
says for each on a line which of its lines the simulated Grbl refuses first, or 0."""

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tools"))
sys.dont_write_bytecode = True
import grblmodel  # noqa: E402

SETTINGS = {13: 0, 20: 0, 21: 0, 22: 0, 24: 500, 25: 1300, 27: 4, 30: 1000, 31: 0, 32: 0,
            110: 1300, 111: 1300, 112: 500, 120: 10, 121: 10, 122: 10, 130: 300, 131: 200, 132: 80}


def refused(lines):
    # Not M6: whether that is taken is up to the firmware, and a program goes on without it
    grbl = grblmodel.GrblModel(SETTINGS, accept_m6=True)
    for number, line in enumerate(lines, 1):
        answers = grbl.feed(line.encode("latin-1") + b"\n")
        while not any(a == "ok" or a.startswith("error") for a in answers):
            if grbl.state == "Hold:0":      # M0
                answers = answers + grbl.feed(b"~")
            answers = answers + grbl.step(1000)
        if not any(a == "ok" for a in answers):
            return number
    return 0


for program in sys.stdin:
    print(refused(json.loads(program)))
