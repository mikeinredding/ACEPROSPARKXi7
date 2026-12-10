#!/usr/bin/env python3
"""
fake_ace.py - a fake Anycubic ACE Pro (gen 1) for testing the BunnyAce Klipper
driver (ace.py) without the real hardware, e.g. inside the scribbler emulator.

It creates a virtual serial port (a pty), symlinks it to --link
(default /tmp/ttyACE0), and answers the driver's requests using the same
framing the driver uses:

    0xFF 0xAA | len (uint16 LE) | JSON payload | CRC16 (uint16 LE) | 0xFE

Methods implemented (everything ace.py sends):
    get_info, get_status, feed_filament, unwind_filament,
    start_feed_assist, stop_feed_assist, drying, drying_stop,
    get_filament_info

Physical behaviour (filament motion, assist counts, dryer heating) is a
simple model, NOT measured from a real ACE. Field names come from ace.py.

Only the Python standard library is used, so it runs on the printer itself.

Console commands (type while it runs; 'help' lists them):
    status | load IDX TYPE R,G,B [SKU] | empty IDX | jam IDX | stall IDX
    clear IDX | silent SECS | corrupt | unplug SECS | verbose | quit
"""
import argparse
import json
import os
import select
import signal
import struct
import sys
import termios
import time
import tty

AMBIENT_C = 25.0


def crc16(buf):
    """Same CRC as BunnyAce._calc_crc."""
    crc = 0xFFFF
    for byte in buf:
        data = byte ^ (crc & 0xFF)
        data ^= (data & 0x0F) << 4
        data &= 0xFF
        crc = ((data << 8) | (crc >> 8)) ^ (data >> 4) ^ (data << 3)
        crc &= 0xFFFF
    return crc


def build_frame(obj, bad_crc=False):
    payload = json.dumps(obj, separators=(",", ":")).encode("utf-8")
    crc = crc16(payload) ^ (0x5A5A if bad_crc else 0)
    return (b"\xff\xaa" + struct.pack("<H", len(payload)) + payload
            + struct.pack("<H", crc) + b"\xfe")


class FakeAce:
    def __init__(self, args):
        self.args = args
        self.verbose = args.verbose
        self.slots = []
        for i in range(4):
            self.slots.append({"index": i, "status": "empty", "sku": "",
                               "type": "", "color": [0, 0, 0], "rfid": 0})
        # internal-only per-slot state (not sent to the driver)
        self.tip_mm = [0.0] * 4        # filament tip distance from ACE outlet
        self.jam = [False] * 4         # next feed/unwind returns an error
        self.stall = [False] * 4       # feeds "succeed" but filament doesn't move
        for spec in args.slot or []:
            self._load_spec(spec)

        self.op = None                 # active feed/unwind
        self.assist_index = -1
        self.feed_assist_count = 0
        self.cont_assist_time = 0.0
        self._assist_accum = 0.0
        self.dryer = {"status": "stop", "target_temp": 0, "duration": 0,
                      "remain_time": 0}
        self.temp = AMBIENT_C
        self.silent_until = 0.0
        self.corrupt_next = False
        self.last_tick = time.monotonic()
        self._last_state_write = 0.0

    # ---------- setup helpers ----------
    def _load_spec(self, spec):
        # "IDX:TYPE:R,G,B[:SKU]"
        parts = spec.split(":")
        idx = int(parts[0])
        color = [int(c) for c in parts[2].split(",")] if len(parts) > 2 else [255, 255, 255]
        self.load(idx, parts[1] if len(parts) > 1 else "PLA", color,
                  parts[3] if len(parts) > 3 else "")

    def load(self, idx, ftype, color, sku=""):
        self.slots[idx].update(status="ready", type=ftype, color=color,
                               sku=sku, rfid=0)

    def empty(self, idx):
        self.slots[idx].update(status="empty", type="", color=[0, 0, 0],
                               sku="", rfid=0)

    # ---------- status ----------
    def busy(self):
        return self.op is not None

    def status_result(self):
        return {
            "status": "busy" if self.busy() else "ready",
            "dryer": dict(self.dryer, remain_time=int(self.dryer["remain_time"])),
            "temp": int(round(self.temp)),
            "enable_rfid": 1,
            "fan_speed": 7000 if self.dryer["status"] == "drying" else 0,
            "feed_assist_count": self.feed_assist_count,
            "cont_assist_time": round(self.cont_assist_time, 1),
            "slots": [dict(s) for s in self.slots],
        }

    # ---------- simulation ----------
    def tick(self):
        now = time.monotonic()
        dt = now - self.last_tick
        self.last_tick = now

        if self.op:
            op = self.op
            step = min(op["remaining"], op["speed"] * dt)
            op["remaining"] -= step
            i = op["index"]
            if not self.stall[i]:
                if op["kind"] == "feed":
                    self.tip_mm[i] += step
                else:
                    self.tip_mm[i] = max(0.0, self.tip_mm[i] - step)
            if op["remaining"] <= 1e-6:
                log("op done: %s slot %d, tip now %.0f mm"
                    % (op["kind"], i, self.tip_mm[i]))
                self.op = None

        if self.assist_index >= 0:
            # Invented model: assist "pushes" about once per second.
            self._assist_accum += dt
            self.cont_assist_time += dt * 1000.0
            while self._assist_accum >= 1.0:
                self._assist_accum -= 1.0
                self.feed_assist_count += 1

        if self.dryer["status"] == "drying":
            target = float(self.dryer["target_temp"])
            self.dryer["remain_time"] = max(0.0, self.dryer["remain_time"] - dt)
            if self.dryer["remain_time"] <= 0:
                log("dryer finished")
                self.dryer.update(status="stop", target_temp=0, duration=0,
                                  remain_time=0)
        else:
            target = AMBIENT_C
        rate = 0.5 * dt  # degC per second
        if self.temp < target:
            self.temp = min(target, self.temp + rate)
        elif self.temp > target:
            self.temp = max(target, self.temp - rate)

        if self.args.state_file and now - self._last_state_write > 0.2:
            self._last_state_write = now
            self.write_state()

    def write_state(self):
        state = {
            "time": time.time(),
            "busy": self.busy(),
            "op": self.op,
            "assist_index": self.assist_index,
            "tip_mm": [round(t, 1) for t in self.tip_mm],
            "slots": self.slots,
        }
        tmp = self.args.state_file + ".tmp"
        with open(tmp, "w") as f:
            json.dump(state, f)
        os.replace(tmp, self.args.state_file)

    # ---------- request handling ----------
    def handle(self, req):
        method = req.get("method")
        params = req.get("params") or {}
        rid = req.get("id")
        try:
            result = self.dispatch(method, params)
            resp = {"id": rid, "code": 0, "msg": "success", "result": result}
        except AceError as e:
            resp = {"id": rid, "code": e.code, "msg": str(e), "result": {}}
        return resp

    def _index(self, params):
        idx = params.get("index")
        if not isinstance(idx, int) or not 0 <= idx < 4:
            raise AceError("invalid index: %r" % (idx,))
        return idx

    def _check_busy(self, method):
        if self.busy():
            if self.args.on_busy == "reject":
                raise AceError("busy (%s rejected)" % method, code=2)
            log("WARNING: %s arrived while busy; replacing current %s"
                % (method, self.op["kind"]))

    def dispatch(self, method, p):
        if method == "get_status":
            return self.status_result()

        if method == "get_info":
            return {"id": 0, "slot_num": 4,
                    "model": "Fake ACE Pro (emulator)",
                    "firmware": "fake-0.1", "boot_firmware": "fake-0.1"}

        if method in ("feed_filament", "unwind_filament"):
            idx = self._index(p)
            length = p.get("length", 0)
            speed = p.get("speed", 0)
            kind = "feed" if method == "feed_filament" else "unwind"
            if not isinstance(length, (int, float)) or not isinstance(speed, (int, float)):
                raise AceError("length and speed must be numbers")
            if length < 0:
                # ace.py's endless-spool retry sends feed with length -10.
                log("WARNING: %s with negative length %s on slot %d - "
                    "treating as the opposite direction (real ACE behaviour "
                    "unknown)" % (method, length, idx))
                kind = "unwind" if kind == "feed" else "feed"
                length = -length
            if length == 0 or speed <= 0:
                raise AceError("length and speed must be > 0")
            if kind == "feed" and self.slots[idx]["status"] != "ready":
                raise AceError("slot %d is empty" % idx, code=3)
            if self.jam[idx]:
                self.jam[idx] = False
                raise AceError("slot %d jammed (injected fault)" % idx, code=4)
            self._check_busy(method)
            self.op = {"kind": kind, "index": idx, "remaining": float(length),
                       "speed": float(speed)}
            log("%s slot %d: %s mm at %s mm/s (~%.1f s)"
                % (kind, idx, length, speed, length / speed))
            return {}

        if method == "start_feed_assist":
            idx = self._index(p)
            if self.slots[idx]["status"] != "ready":
                raise AceError("slot %d is empty" % idx, code=3)
            self.assist_index = idx
            log("feed assist ON slot %d" % idx)
            return {}

        if method == "stop_feed_assist":
            idx = self._index(p)
            if self.assist_index != idx:
                log("note: stop_feed_assist for slot %d but assist is on %d"
                    % (idx, self.assist_index))
            self.assist_index = -1
            log("feed assist OFF")
            return {}

        if method == "drying":
            temp = p.get("temp", 0)
            duration = p.get("duration", 0)
            if not isinstance(temp, int) or not 0 < temp <= self.args.max_dryer_temp:
                raise AceError("invalid dryer temp %r" % (temp,))
            if not isinstance(duration, int) or duration <= 0:
                raise AceError("invalid duration %r" % (duration,))
            self.dryer.update(status="drying", target_temp=temp,
                              duration=duration, remain_time=duration * 60.0)
            log("dryer ON %d C for %d min" % (temp, duration))
            return {}

        if method == "drying_stop":
            self.dryer.update(status="stop", target_temp=0, duration=0,
                              remain_time=0)
            log("dryer OFF")
            return {}

        if method == "get_filament_info":
            idx = self._index(p)
            s = self.slots[idx]
            # Shape is invented; ace.py only prints whatever comes back.
            return {"index": idx, "sku": s["sku"], "brand": "",
                    "type": s["type"], "color": s["color"],
                    "extruder_temp": {"min": 0, "max": 0},
                    "hotbed_temp": {"min": 0, "max": 0},
                    "diameter": 1.75, "rfid": s["rfid"]}

        raise AceError("unknown method %r" % (method,), code=1)


class AceError(Exception):
    def __init__(self, msg, code=1):
        super().__init__(msg)
        self.code = code


def log(msg):
    sys.stdout.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), msg))
    sys.stdout.flush()


class Port:
    """A pty whose slave end is symlinked to `link`."""

    def __init__(self, link):
        self.link = link
        self.master = None
        self.slave = None

    def open(self):
        self.master, self.slave = os.openpty()
        tty.setraw(self.slave, termios.TCSANOW)
        name = os.ttyname(self.slave)
        try:
            os.unlink(self.link)
        except FileNotFoundError:
            pass
        os.symlink(name, self.link)
        log("virtual ACE port ready: %s -> %s" % (self.link, name))

    def close(self):
        for fd in (self.master, self.slave):
            if fd is not None:
                os.close(fd)
        self.master = self.slave = None
        try:
            os.unlink(self.link)
        except FileNotFoundError:
            pass


def parse_frames(buf, on_frame):
    """Consume complete frames from bytearray `buf`, calling on_frame(obj)."""
    while True:
        start = buf.find(b"\xff\xaa")
        if start < 0:
            # keep a trailing 0xFF in case it's the start of a header
            keep = buf[-1:] if buf[-1:] == b"\xff" else b""
            if len(buf) - len(keep):
                log("discarding %d junk bytes" % (len(buf) - len(keep)))
            buf[:] = keep
            return
        if start:
            log("discarding %d junk bytes before header" % start)
            del buf[:start]
        if len(buf) < 4:
            return
        n = struct.unpack("<H", buf[2:4])[0]
        total = 4 + n + 3
        if len(buf) < total:
            return
        payload = bytes(buf[4:4 + n])
        crc = struct.unpack("<H", buf[4 + n:6 + n])[0]
        end = buf[6 + n]
        del buf[:total]
        if end != 0xFE:
            log("bad frame terminator 0x%02x, dropped" % end)
            continue
        if crc != crc16(payload):
            log("bad CRC from driver, dropped")
            continue
        try:
            obj = json.loads(payload.decode("utf-8"))
        except ValueError as e:
            log("bad JSON from driver: %s" % e)
            continue
        on_frame(obj)


HELP = """commands:
  status                    show slots, filament positions, assist, dryer
  load IDX TYPE R,G,B [SKU] put a spool in a slot (e.g. load 1 PETG 0,0,255)
  empty IDX                 remove the spool / simulate runout
  jam IDX                   next feed/unwind on IDX returns an error
  stall IDX                 feeds on IDX 'succeed' but filament doesn't move
  clear IDX                 clear jam/stall on IDX
  silent SECS               ignore all requests for SECS (driver times out)
  corrupt                   send the next reply with a bad CRC
  unplug SECS               remove the port for SECS, then bring it back
  verbose                   toggle logging of get_status polls
  quit"""


def console(ace, port, line):
    parts = line.split()
    if not parts:
        return True
    cmd, a = parts[0].lower(), parts[1:]
    try:
        if cmd == "help":
            print(HELP)
        elif cmd == "status":
            print(json.dumps(ace.status_result(), indent=1))
            print("tip_mm:", [round(t) for t in ace.tip_mm],
                  "op:", ace.op, "assist:", ace.assist_index,
                  "jam:", ace.jam, "stall:", ace.stall)
        elif cmd == "load":
            color = [int(c) for c in a[2].split(",")] if len(a) > 2 else [255, 255, 255]
            ace.load(int(a[0]), a[1], color, a[3] if len(a) > 3 else "")
            log("slot %s loaded" % a[0])
        elif cmd == "empty":
            ace.empty(int(a[0]))
            log("slot %s empty" % a[0])
        elif cmd == "jam":
            ace.jam[int(a[0])] = True
            log("slot %s will jam on next move" % a[0])
        elif cmd == "stall":
            ace.stall[int(a[0])] = True
            log("slot %s stalled" % a[0])
        elif cmd == "clear":
            ace.jam[int(a[0])] = ace.stall[int(a[0])] = False
            log("slot %s faults cleared" % a[0])
        elif cmd == "silent":
            ace.silent_until = time.monotonic() + float(a[0])
            log("ignoring requests for %s s" % a[0])
        elif cmd == "corrupt":
            ace.corrupt_next = True
            log("next reply will have a bad CRC")
        elif cmd == "unplug":
            secs = float(a[0])
            port.close()
            log("unplugged for %s s" % secs)
            time.sleep(secs)
            port.open()
        elif cmd == "verbose":
            ace.verbose = not ace.verbose
            log("verbose %s" % ("on" if ace.verbose else "off"))
        elif cmd in ("quit", "exit"):
            return False
        else:
            print("unknown command; type 'help'")
    except (IndexError, ValueError) as e:
        print("bad arguments (%s); type 'help'" % e)
    return True


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--link", default="/tmp/ttyACE0",
                    help="symlink path for the virtual port (default %(default)s)")
    ap.add_argument("--slot", action="append", metavar="IDX:TYPE:R,G,B[:SKU]",
                    help="preload a slot, e.g. --slot 0:PLA:255,0,0 (repeatable)")
    ap.add_argument("--on-busy", choices=["accept", "reject"], default="accept",
                    help="what to do with a move request while a move is running "
                         "(real ACE behaviour unknown; default %(default)s)")
    ap.add_argument("--max-dryer-temp", type=int, default=55)
    ap.add_argument("--state-file",
                    help="write filament positions etc. as JSON here (for a sensor bridge)")
    ap.add_argument("--verbose", action="store_true",
                    help="also log the get_status polls (every 0.5 s)")
    ap.add_argument("--no-console", action="store_true",
                    help="don't read commands from stdin (for running in the background)")
    args = ap.parse_args()

    ace = FakeAce(args)
    # stopped with kill/SIGTERM: clean up the port link too (via finally below)
    signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))
    port = Port(args.link)
    port.open()
    log("type 'help' for commands" if not args.no_console else "console disabled")

    buf = bytearray()
    use_stdin = not args.no_console

    def on_frame(req):
        method = req.get("method")
        if time.monotonic() < ace.silent_until:
            log("(silent) ignored %s" % method)
            return
        resp = ace.handle(req)
        if ace.verbose or method != "get_status":
            log("<- %s  -> %s" % (json.dumps(req), json.dumps(resp)
                                  if method != "get_status" else "status ok"))
        bad = ace.corrupt_next
        ace.corrupt_next = False
        os.write(port.master, build_frame(resp, bad_crc=bad))

    try:
        while True:
            fds = [port.master] + ([sys.stdin] if use_stdin else [])
            r, _, _ = select.select(fds, [], [], 0.05)
            if port.master in r:
                try:
                    data = os.read(port.master, 4096)
                except OSError:
                    data = b""
                if data:
                    buf += data
                    parse_frames(buf, on_frame)
            if use_stdin and sys.stdin in r:
                line = sys.stdin.readline()
                if not line:          # stdin closed: keep running headless
                    use_stdin = False
                elif not console(ace, port, line.strip()):
                    break
            ace.tick()
    except KeyboardInterrupt:
        pass
    finally:
        port.close()
        log("bye")


if __name__ == "__main__":
    main()
