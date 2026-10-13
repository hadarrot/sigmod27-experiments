#!/usr/bin/env python3
"""Independent sleep detector for E3 runs.

Counting entries in `pmset -g log` is unreliable: it is a rolling buffer, so
the count can go DOWN during a run and a real sleep can scroll out of it.

This compares two clocks instead. time.time() is wall clock and keeps running
while the machine is asleep; time.monotonic() on macOS is mach_absolute_time,
which is suspended during sleep. Any gap between them is time the machine
spent asleep, measured locally and exactly.

Appends one line per detected sleep to e3/sleep_events.log.
"""
import time, sys, os

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sleep_events.log")
THRESHOLD = 5.0          # seconds of drift before we call it a sleep
INTERVAL = 10.0

def main():
    w0, m0 = time.time(), time.monotonic()
    with open(OUT, "a") as f:
        f.write(f"# watch started {time.strftime('%F %T')}\n")
        f.flush()
        while True:
            time.sleep(INTERVAL)
            w, m = time.time(), time.monotonic()
            drift = (w - w0) - (m - m0)
            if drift > THRESHOLD:
                f.write(f"{time.strftime('%F %T')}  SLEPT {drift:.1f}s "
                        f"(ended just before this timestamp)\n")
                f.flush()
                w0, m0 = w, m      # re-baseline so each sleep is reported once

if __name__ == "__main__":
    main()
