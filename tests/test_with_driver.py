#!/usr/bin/env python3
"""
Load the repo's extras/ace.py inside a minimal mock of
Klipper and run it against fake_ace.py. Sensors are driven from the fake's
state file, as a stand-in for the real printer's filament sensors.
Run:  python3 test_with_driver.py
"""
import importlib.util, json, math, os, subprocess, sys, time, traceback

HERE = os.path.dirname(os.path.abspath(__file__))
LINK = "/tmp/ttyACE_test"
STATE = "/tmp/fake_ace_state.json"
SPLITTER_AT_MM = 600     # tip distance at which the "extruder/splitter" sensor trips
log_lines = []
scripts = []


def say(m):
    log_lines.append(m)
    print("  klipper:", m)


class Timer:
    def __init__(s, cb, when): s.cb, s.when = cb, when


class Reactor:
    NOW, NEVER = 0.0, math.inf
    def __init__(s): s.timers = []
    def monotonic(s): return time.monotonic()
    def register_timer(s, cb, when=0.0):
        t = Timer(cb, when); s.timers.append(t); return t
    def unregister_timer(s, t):
        s.timers.remove(t)   # like Klipper: ValueError if not registered
    def run_until(s, until):
        while time.monotonic() < until:
            now = time.monotonic()
            for t in list(s.timers):
                if t in s.timers and t.when <= now:
                    try:
                        t.when = t.cb(now)
                    except Exception as e:
                        say("EXCEPTION in timer %s: %r" % (t.cb.__name__, e))
                        t.when = now + 0.1
            time.sleep(0.01)
    def pause(s, until): s.run_until(until)


def fake_state():
    try:
        with open(STATE) as f: return json.load(f)
    except Exception: return None


class Helper:
    def __init__(s, name): s.name = name
    @property
    def filament_present(s):
        st = fake_state()
        if not st: return False
        tips = st["tip_mm"]
        if s.name in ("extruder_sensor", "splitter_sensor"):
            return max(tips) >= SPLITTER_AT_MM
        return False


class Sensor:
    def __init__(s, name): s.runout_helper = Helper(name)


class Toolhead:
    def __init__(s): s.pos = [0, 0, 0, 0.0]
    def get_position(s): return list(s.pos)
    def move(s, pos, speed): s.pos = list(pos)
    def get_last_move_time(s): return 0
    def get_status(s, e): return {"homed_axes": ""}


class Endstop:
    def __init__(s, name, printer): s.name, s.p = name, printer
    def query_endstop(s, t):
        if s.name == "toolhead_sensor":
            # trips once the extruder has pulled 20 mm after the splitter sensor
            return Helper("extruder_sensor").filament_present and \
                s.p.toolhead.pos[3] - s.p.e_at_splitter >= 20
        return Helper(s.name).filament_present


class Pins:
    def __init__(s, p): s.p = p
    def parse_pin(s, pin, a, b): return {"chip_name": "mcu", "pin": pin}
    def allow_multi_use_pin(s, n): pass
    def setup_pin(s, kind, pin): return Endstop(s.p.pin_names[pin], s.p)


class Gcode:
    def __init__(s): s.cmds = {}
    def register_command(s, name, fn, desc=None): s.cmds[name] = fn
    def respond_info(s, m): say(m)
    def respond_raw(s, m): say(m)
    def run_script_from_command(s, m):
        scripts.append(m); say("[gcode] " + m)


class GcodeMove:
    def reset_last_position(s): pass


class Printer:
    def __init__(s):
        s.reactor = Reactor(); s.gcode = Gcode(); s.toolhead = Toolhead()
        s.vars = type("V", (), {"allVariables": {}})()
        s.objects = {}; s.handlers = {}; s.sensors = {}; s.e_at_splitter = 0.0
        s.pin_names = {"PA1": "extruder_sensor", "PA2": "toolhead_sensor",
                       "PA3": "splitter_sensor"}
    def add_object(s, n, o): s.objects[n] = o
    def get_reactor(s): return s.reactor
    def register_event_handler(s, ev, fn): s.handlers.setdefault(ev, []).append(fn)
    def load_object(s, config, section):
        if section.startswith("filament_switch_sensor"):
            name = section.split()[1]
            s.sensors[section] = Sensor(name); return s.sensors[section]
        return type("Q", (), {"register_endstop": lambda *a: None})()
    def lookup_object(s, name, default=None):
        return {"gcode": s.gcode, "save_variables": s.vars, "toolhead": s.toolhead,
                "pins": Pins(s), "gcode_move": GcodeMove()}.get(
                    name, s.sensors.get(name, default))


class FileConfig:
    def add_section(s, x): pass
    def set(s, *a): pass


class Config:
    def __init__(s, p, opts): s.p, s.opts, s.fileconfig = p, opts, FileConfig()
    def get_printer(s): return s.p
    def get_name(s): return "ace"
    def get(s, k, d=None): return s.opts.get(k, d)
    def getint(s, k, d=None): return int(s.opts.get(k, d))
    def getboolean(s, k, d=None): return bool(s.opts.get(k, d))


class GError(Exception): pass


class GCmd:
    def __init__(s, **kw): s.kw = kw
    error = GError
    def get_int(s, k, d=None, minval=None, maxval=None):
        v = s.kw.get(k, d)
        if v is None: raise GError("missing " + k)
        return int(v)
    def get(s, k, d=None): return s.kw.get(k, d)
    def respond_info(s, m): say(m)
    def respond_raw(s, m): say(m)


def load_driver():
    spec = importlib.util.spec_from_file_location("ace", os.path.join(HERE, "..", "extras", "ace.py"))
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    return mod


results = []
def check(name, cond):
    results.append((name, bool(cond)))
    print(("PASS " if cond else "FAIL ") + name)


def main():
    for f in (STATE,):
        if os.path.exists(f): os.remove(f)
    fake = subprocess.Popen(
        [sys.executable, os.path.join(HERE, "..", "tools", "fake_ace.py"), "--link", LINK,
         "--slot", "0:PLA:255,0,0", "--slot", "1:PETG:0,0,255",
         "--state-file", STATE, "--no-console"],
        stdout=open("/tmp/fake_ace.log", "w"), stderr=subprocess.STDOUT)
    try:
        for _ in range(50):
            if os.path.exists(LINK): break
            time.sleep(0.1)
        mod = load_driver()
        p = Printer()
        ace = mod.load_config(Config(p, {
            "serial_override": LINK, "baud": 115200,
            "extruder_sensor_pin": "PA1", "toolhead_sensor_pin": "PA2",
            "splitter_sensor_pin": "PA3",
            "feed_speed": 200, "retract_speed": 200,
            "toolchange_load_length": 700, "toolchange_retract_length": 150}))
        R = p.reactor
        # Klipper may disconnect before the ACE ever connected (MCU config reset)
        try:
            for fn in p.handlers["klippy:disconnect"]: fn()
            early_ok = True
        except Exception as e:
            say("early disconnect raised %r" % e); early_ok = False
        check("disconnect before connect is harmless", early_ok)
        ace._queue = __import__("queue").Queue()
        for fn in p.handlers["klippy:ready"]: fn()
        R.run_until(time.monotonic() + 2.5)

        check("driver connected to fake", ace._connected)
        check("get_info parsed (model)", ace.model == "Fake ACE Pro (emulator)")
        check("get_status polled into _info", ace._info["slots"][0]["type"] == "PLA")
        check("status ready", ace._info["status"] == "ready")

        # Feed and retract
        p.gcode.cmds["ACE_FEED"](GCmd(INDEX=0, LENGTH=100, SPEED=100))
        ace.wait_ace_ready()
        R.run_until(time.monotonic() + 1.0)
        check("feed moved filament 100 mm", abs(fake_state()["tip_mm"][0] - 100) < 1)
        p.gcode.cmds["ACE_RETRACT"](GCmd(INDEX=0, LENGTH=100, SPEED=100))
        ace.wait_ace_ready(); R.run_until(time.monotonic() + 1.0)
        check("retract brought it back", fake_state()["tip_mm"][0] < 1)

        # Feed assist
        p.gcode.cmds["ACE_ENABLE_FEED_ASSIST"](GCmd(INDEX=1))
        R.run_until(time.monotonic() + 2.5)
        check("feed assist index tracked", ace._feed_assist_index == 1)
        check("assist count rising", ace._info["feed_assist_count"] >= 1)
        p.gcode.cmds["ACE_DISABLE_FEED_ASSIST"](GCmd(INDEX=1))
        R.run_until(time.monotonic() + 1.0)
        check("feed assist off", ace._feed_assist_index == -1)

        # Dryer
        p.gcode.cmds["ACE_START_DRYING"](GCmd(TEMP=45, DURATION=60))
        R.run_until(time.monotonic() + 1.5)
        check("dryer drying", ace._info["dryer"]["status"] == "drying")
        p.gcode.cmds["ACE_STOP_DRYING"](GCmd())
        R.run_until(time.monotonic() + 1.0)
        check("dryer stopped", ace._info["dryer"]["status"] == "stop")

        # Error path: feed from empty slot 3
        n = len(log_lines)
        p.gcode.cmds["ACE_FEED"](GCmd(INDEX=3, LENGTH=10, SPEED=100))
        R.run_until(time.monotonic() + 1.0)
        check("empty-slot feed reported as error",
              any("slot 3 is empty" in l for l in log_lines[n:]))
        check("error reply did not escape into the reactor",
              not any("EXCEPTION in timer" in l for l in log_lines[n:]))

        # ACE_DEBUG with unknown method
        n = len(log_lines)
        p.gcode.cmds["ACE_DEBUG"](GCmd(METHOD="bogus", PARAMS="{}"))
        R.run_until(time.monotonic() + 1.0)   # no 2 s stall after an error any more
        check("unknown method -> error reply",
              any("unknown method" in l for l in log_lines[n:]))

        # Full toolchange T-1 -> T0 using simulated sensors
        p.e_at_splitter = 0.0
        orig_move = ace._extruder_move
        def move_hook(length, speed):
            if not Helper("extruder_sensor").filament_present:
                p.e_at_splitter = p.toolhead.pos[3] + length
            return orig_move(length, speed)
        ace._extruder_move = move_hook
        ace.variables["ace_current_index"] = -1
        t0 = time.monotonic()
        import signal
        def _alarm(*a): raise TimeoutError("toolchange hung for 60 s")
        signal.signal(signal.SIGALRM, _alarm); signal.alarm(60)
        try:
            p.gcode.cmds["ACE_CHANGE_TOOL"](GCmd(TOOL=0))
            ok = True
        except Exception:
            traceback.print_exc(); ok = False
        signal.alarm(0)
        check("toolchange to T0 completed (%.1f s)" % (time.monotonic() - t0), ok)
        check("ace_current_index = 0", ace.variables.get("ace_current_index") == 0)
        check("filament reached nozzle", ace.variables.get("ace_filament_pos") == "nozzle")
        check("CUT_TIP and toolchange macros called",
              "CUT_TIP" in scripts and any(s.startswith("_ACE_POST_TOOLCHANGE") for s in scripts))
        try:
            for fn in p.handlers["klippy:disconnect"]: fn()
            late_ok = True
        except Exception as e:
            say("disconnect raised %r" % e); late_ok = False
        check("disconnect after use is clean", late_ok)
    finally:
        fake.terminate(); fake.wait()
    print("\n%d/%d checks passed" % (sum(r for _, r in results), len(results)))
    print("fake ACE log: /tmp/fake_ace.log")
    return 0 if all(r for _, r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
