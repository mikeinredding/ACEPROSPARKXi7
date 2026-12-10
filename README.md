# ACE Pro for the Creality SPARKX i7

A Klipper driver and configuration for using the **Anycubic Color Engine Pro (ACE Pro)**
as the multi-colour unit on a **Creality SPARKX i7**, in place of Creality's CFS.

> **Status: work in progress.** The driver and toolchanges (`T0`, `T1`, full unload) run on
> Creality's own i7 firmware (1.1.5.10) inside the [scribbler](https://github.com/destinal/scribbler)
> emulator, against a fake ACE Pro. **Not yet tested on a real i7** — and a real ACE will most
> likely not show up on a stock i7 at all, because its kernel has no `cdc_acm` USB serial
> driver. Details, workarounds and test steps: **[docs/SPARKX_I7.md](docs/SPARKX_I7.md)**.

## 📜 Credits

This project builds on the work of others:

- **[ACEPROK1Max](https://github.com/swilsonnc/ACEPROK1Max)** by swilsonnc — the driver, panels and docs this repository was forked from
- **[ACEPROSV08](https://github.com/szkrisz/ACEPROSV08)** — which ACEPROK1Max was forked from
- **[BunnyACE](https://github.com/BlackFrogKok/BunnyACE)** — base driver fork
- **[DuckACE](https://github.com/utkabobr/DuckACE)** — base driver implementation
- **[ACEResearch](https://github.com/printers-for-people/ACEResearch)** — the original ACE Pro protocol research ([PROTOCOL.md](PROTOCOL.md))

## 📁 What's here

| Path | What |
|---|---|
| `extras/ace.py` | The Klipper driver (goes in `klippy/extras/`). Changes from upstream: `serial_override:` option; no crash when Klipper disconnects before the ACE has connected; ACE error replies no longer shut Klipper down |
| `extras/temperature_ace.py` | ACE dryer temperature as a Klipper temperature sensor (from upstream; not yet tried on the i7) |
| `ace.cfg` | i7 configuration: driver settings, `T0`–`T3` (taken over from Creality's box module), cut/purge/heat macros using the i7's own cutter and purge spot, and an `M8200` replacement so Creality Print / Creality Cloud G-code drives the ACE |
| `tools/fake_ace.py` | A fake ACE Pro on a virtual serial port (same framing, methods and errors), with commands to inject faults — for testing without hardware |
| `tools/ace_sensor_bridge.py` | Links the fake ACE to the emulated i7's filament sensor in scribbler |
| `tests/test_with_driver.py` | Runs `extras/ace.py` in a minimal mock of Klipper against the fake ACE (20 checks, incl. a full toolchange) |
| `docs/SPARKX_I7.md` | Test results, the fixes, i7 specifics, the USB problem, slicer notes, to-do list, emulator set-up |
| `PROTOCOL.md` | ACE Pro serial protocol notes (ACEResearch) |
| `fluidd/`, `mainsail/`, `ace-dashboard/`, `moonraker/` | Status/control panels from upstream — not yet tried on the i7 |

## 🚀 Getting started

### On a SPARKX i7

Root access must be on (touchscreen: Settings → *Root account information*). Copy this
repository to the printer, for example from a PC:

```bash
scp -r ACEPROSPARKXi7 root@<printer-ip>:/mnt/UDISK/
```

then on the printer (SSH as root):

```bash
cd /mnt/UDISK/ACEPROSPARKXi7
sh install.sh          # install or update, then restarts Klipper
sh install.sh -u       # uninstall
```

The installer copies the driver into Klipper, installs `ace.cfg` (an existing one is kept;
the new version is written as `ace.cfg.new` unless you add `--force-config`), adds the
shared sensor pin to `[duplicate_pin_override]` and `[include ace.cfg]` to `printer.cfg`
(only if they're missing), and backs up `printer.cfg` first. **Remember:** on a stock i7 a
real ACE most likely won't get a serial port yet — see [the USB problem](docs/SPARKX_I7.md#the-usb-problem-on-a-real-i7).

### In the emulator

With an emulated i7 running in [scribbler](https://github.com/destinal/scribbler) (set-up in
[docs/SPARKX_I7.md](docs/SPARKX_I7.md#testing-in-the-emulator)), from this repository in WSL/Linux:

```bash
tools/emulator_setup.sh i7-ace            # copies everything in, starts the fake ACE, installs
python3 tools/ace_sensor_bridge.py i7-ace # leave running; then T0 in Fluidd
```

### Offline test

Any computer with Python 3 and pyserial:

```bash
pip install pyserial
python3 tests/test_with_driver.py
```

## ✅ Driver features

- 4-slot filament management, toolchanges with cutting
- Endless spool (switch to a matching slot on runout)
- Feed assist, dryer control
- Persistent slot inventory and state (`save_variables`)
- Diagnostics

## 🎯 Commands reference

### Basic operations
| Command | Description | Parameters |
|---------|-------------|------------|
| `T0` … `T3` | Change to that slot (on the i7, Creality's own versions stay available as `M9100`–`M9103`) | – |
| `ACE_CHANGE_TOOL` | Tool change; `-1` unloads | `TOOL=<0-3\|-1>` |
| `ACE_CHANGE_SPOOL` | Retract a slot's filament back into the ACE | `INDEX=<0-3>` |
| `ACE_FEED` | Feed filament | `INDEX=<0-3> LENGTH=<mm> [SPEED=<mm/s>]` |
| `ACE_RETRACT` | Retract filament | `INDEX=<0-3> LENGTH=<mm> [SPEED=<mm/s>]` |
| `ACE_GET_CURRENT_INDEX` | Currently loaded slot | Returns `-1, 0, 1, 2, 3` |

### Feed assist
| Command | Description | Parameters |
|---------|-------------|------------|
| `ACE_ENABLE_FEED_ASSIST` | Enable feed assist | `INDEX=<0-3>` |
| `ACE_DISABLE_FEED_ASSIST` | Disable feed assist | `[INDEX=<0-3>]` |

### Inventory
| Command | Description | Parameters |
|---------|-------------|------------|
| `ACE_SET_SLOT` | Set slot info | `INDEX=<0-3> COLOR=<R,G,B> TYPE=<material> TEMP=<°C> [SKU=] [RFID=]` |
| `ACE_SET_SLOT` | Set slot empty | `INDEX=<0-3> EMPTY=1` |
| `ACE_QUERY_SLOTS` | Show all slots | – |
| `ACE_SAVE_INVENTORY` | Save inventory now | – |
| `ACE_FILAMENT_INFO` | Ask the ACE about a slot's spool | `INDEX=<0-3>` |

### Endless spool
| Command | Description |
|---------|-------------|
| `ACE_ENABLE_ENDLESS_SPOOL` | Enable endless spool |
| `ACE_DISABLE_ENDLESS_SPOOL` | Disable endless spool |
| `ACE_ENDLESS_SPOOL_STATUS` | Show endless spool status |

When enabled, a runout switches to the next ready slot with the same material type
(preferring the same colour); with no such slot the print pauses.

### Dryer
| Command | Description | Parameters |
|---------|-------------|------------|
| `ACE_START_DRYING` | Start the dryer | `TEMP=<°C> [DURATION=<minutes>]` |
| `ACE_STOP_DRYING` | Stop the dryer | – |

### Diagnostics
| Command | Description |
|---------|-------------|
| `ACE_STATUS` | The ACE's raw status |
| `ACE_TEST_RUNOUT_SENSOR` | Show sensor states |
| `ACE_DEBUG` | Send a raw request: `METHOD=<name> [PARAMS=<json>]` |

## 📄 License

GPL-3.0, as the projects it is based on — see [LICENSE](LICENSE).
