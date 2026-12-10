#!/usr/bin/env python3
"""
Links the fake ACE to the emulated i7's filament sensor (runs in WSL, not on
the printer). It reads the fake ACE's state file through adb and flips the
sensor with `scribbler control ID filament0=in|out`: filament is "at the
sensor" once any slot's filament tip has gone AT mm from the ACE.

    python3 ace_sensor_bridge.py [PRINTER_ID] [AT_MM]      (defaults: i7-ace 450)
"""
import json, os, subprocess, sys, time

ID = sys.argv[1] if len(sys.argv) > 1 else "i7-ace"
AT = float(sys.argv[2]) if len(sys.argv) > 2 else 450.0
SCRIBBLER = os.path.expanduser("~/scribbler/squashfs-root/usr/bin/scribbler")
STATE = "/tmp/fake_ace_state.json"


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def main():
    log("bridge for %s: sensor 'in' when a filament tip is >= %.0f mm out (Ctrl+C stops)" % (ID, AT))
    shown = None
    while True:
        try:
            r = subprocess.run([SCRIBBLER, "adb", ID, "cat " + STATE],
                               capture_output=True, text=True, timeout=30)
            st = json.loads(r.stdout)
            tips = st["tip_mm"]
            want = "in" if max(tips) >= AT else "out"
            if want != shown:
                subprocess.run([SCRIBBLER, "control", ID, "filament0=" + want],
                               check=True, timeout=30)
                log("tips %s mm -> sensor %s" % ([round(t) for t in tips], want.upper()))
                shown = want
        except KeyboardInterrupt:
            raise
        except Exception as e:
            log("bridge: %s" % (e,))
            time.sleep(2)
        time.sleep(0.3)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log("stopped")
