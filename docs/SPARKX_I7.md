# ACE Pro on the Creality SPARKX i7

Status: **working in an emulator, not yet on a real i7.** Everything below was
run on Creality's own i7 firmware (1.1.5.10) inside
[scribbler](https://github.com/destinal/scribbler), with a fake ACE Pro
(`tools/fake_ace.py`) standing in for the real one.

## What has been shown to work (emulated i7, fake ACE)

| Test | Result |
|---|---|
| Driver loads in Creality's Klipper (Python 3.9, pyserial 3.4 already present) | ✅ |
| Connects, `get_info`, status polling | ✅ |
| `ACE_STATUS`, `ACE_FILAMENT_INFO`, `ACE_FEED`, `ACE_RETRACT` | ✅ |
| Feed assist on/off, dryer start/stop | ✅ |
| ACE error reply (feed from an empty slot) | ✅ reported as `!! ACE Error: ...`, Klipper keeps running (was a shutdown, see fixes) |
| Klipper restart / MCU config reset before the ACE has connected | ✅ (was a crash, see fixes) |
| `T0` from nothing loaded: home, heat, cut, 500 mm feed, sensor, push to nozzle, purge | ✅ ~4.5 min incl. homing and heating |
| `T1` from `T0`: cut with Creality's cutter, unload until the sensor clears, park, load slot 1, purge | ✅ ~2 min |
| `ACE_CHANGE_TOOL TOOL=-1` (full unload) | ✅ |

Not yet tested: a sliced multi-colour job, endless spool, fault cases (jams,
ACE disconnects), and anything on real hardware.

## Fixes made to `extras/ace.py`

1. **`serial_override:`** - new option: open this exact port instead of
   auto-detecting one whose USB description contains "ACE". Needed for the
   emulator's virtual port, and likely on a real i7 (see USB below).
2. **Disconnect before connect crashed Klipper.** Klipper disconnects during
   startup when it resets an MCU after a config change; the driver tried to
   close a serial port it had never opened (`'NoneType' object has no
   attribute 'close'`) and Klipper got stuck in `startup`. Now it only closes
   and unregisters what exists.
3. **Any ACE error reply shut Klipper down.** The reply callbacks raise on a
   non-zero `code`; they run inside Klipper's reactor, where an uncaught
   exception is fatal (`Klipper state: Shutdown`). On a real printer that would
   be any jam/empty-slot/refused-dryer reply, mid-print included. Now the error
   is shown as `!! ACE Error: ...` and the driver carries on (no 2 s stall).
4. `name is "..."` string comparisons replaced by `==` (Python warning; no
   behaviour change).

`tests/test_with_driver.py` loads the real `extras/ace.py` in a minimal mock of
Klipper and runs it against the fake ACE (20 checks, incl. a full toolchange).

## i7 specifics (`ace.cfg`)

- **One filament sensor.** The i7 has a single sensor just before the extruder
  gears, `!nozzle_mcu:PA1` (`[filament_switch_sensor filament_sensor]`). The
  driver wants three; all three share it. Sharing a pin needs it in the
  **existing** `[duplicate_pin_override]` in `printer.cfg` (a second section
  would replace Creality's list):
  `pins: PA8,...,PA11,nozzle_mcu:PA1`
- **Include order.** `[include ace.cfg]` must come **after**
  `[duplicate_pin_override]` (the i7's is around line 300), e.g. just above the
  `#*# <---------------------- SAVE_CONFIG` block.
- **`[save_variables]`** does not exist on the i7; `ace.cfg` adds it.
- **`T0`-`T3` are already registered by Creality's box (CFS) module** (without
  help text, so they don't show in command lists). `ace.cfg` takes them over
  with `rename_existing: M9100`-`M9103` (Klipper only allows renaming a
  letter+number command to another letter+number name; `T100`-`T103` would
  work too, but Fluidd shows a tool button for every `T<number>`). With this,
  the CFS and the ACE can't be used on the same printer.
- **Cutting** reuses Creality's own `BOX_MOVE_TO_CUT` (as their `DO_CUT` macro
  does), so the self-check's calibrated `cut_pos_x` is used.
- **Fluidd tool buttons** are coloured with each slot's spool colour and the
  loaded slot is highlighted (`_ACE_UPDATE_TOOL_BUTTONS`, after every `T<n>` and
  every 10 s).
- **Purge** uses Creality's `PRINTER_PARAM` `extrude_position` / `max_y_position`.
- **Lengths** (`toolchange_load_length: 500`, sensor at ~450 mm,
  `toolchange_retract_length: 100`) are placeholders - measure on the real
  printer. Parking must leave the tip **behind the point where the four tubes
  join**, or the next colour can't pass.

## The USB problem on a real i7

The ACE is a USB CDC-ACM device, **ID `28e9:018a`, product "ACE"** (seen on a
K1, where `cdc_acm` gives `/dev/ttyACM0`: interface 0 class `02`, interface 1
class `0a`).

The i7's stock kernel (5.4.61) is built **without `cdc_acm`**
(`# CONFIG_USB_ACM is not set`). Built in: `ch341`, `usbserial_generic`, and
`usbfs`. So a plugged-in ACE will most likely get **no serial port**.

Options, easiest first (none tried yet):

1. **Generic USB-serial driver**, at every boot:
   `echo 28e9 018a > /sys/bus/usb-serial/drivers/generic/new_id`.
   It may create a port per interface (both named "ACE"; only the data one,
   interface `1.1`, works) - set `serial_override:` to that one. It does not
   send CDC line-coding/DTR; unknown whether the ACE needs them.
2. **Talk to the ACE over usbfs from Python** (pyusb or raw ioctls), replacing
   the driver's serial layer. No kernel driver needed; survives firmware updates.
3. **Build `cdc-acm.ko`** for Creality's exact kernel (needs matching source).

The emulated i7 runs Creality's real kernel, so option 1 could be tried there
with a real ACE passed through (usbipd-win -> WSL -> scribbler).

## Slicing

Creality Print's / Creality Cloud's / OrcaSlicer's i7 profile (from Creality
Print 7.1) drives colour changes with Creality's CFS macro `M8200` around
`T[next_extruder]`: `M8200 P S<next>` (prepare), `M8200 R [E-<mm>]` (pull back),
`M8200 C S0` (cut), `M8200 L I<next>` (load), `T<next>`, `M8200 O` (done). The
**start G-code always sends `M8200 P` and `T[initial]` too, even for one colour**.

`ace.cfg` therefore replaces Creality's `M8200` (a macro in `box.cfg`; a section
with the same name loaded later wins, and its `variable_tnn` is kept) with one
that does nothing - `T0`-`T3` do the whole change on the ACE - and prints
`ACE: colour change to slot N coming` on `M8200 P`. `_ACE_POST_TOOLCHANGE` only
purges for toolchanges by hand; during a print the slicer's own flush after
`T<n>` does it.

Still to try: a real two-colour job sliced with the stock profile, exported and
started from Fluidd (Creality's `START_PRINT` calls `BOX_START_PRINT`,
`BOX_GO_TO_EXTRUDE_POS` and `BOX_NOZZLE_CLEAN`; these should be fine, as the i7
is also sold without a CFS). Sending from Creality Print / Creality Cloud goes
through Creality's own software, which may expect a CFS slot mapping for
multi-colour jobs - to be tried on a real printer.

## Filament sensor and print start

The i7's one filament sensor (`!nozzle_mcu:PA1`) is shared by Creality's
`[filament_switch_sensor filament_sensor]` (pauses on runout) and the driver's
three sensors. Creality's sensor code (a modified `filament_switch_sensor.py`)
acts only on a change, present -> absent, while printing.

- **During a toolchange** the unload empties the sensor on purpose, which would
  pause the print. `_ACE_PRE_TOOLCHANGE` disables `filament_sensor` and
  `splitter_sensor` (`SET_FILAMENT_SENSOR ... ENABLE=0`; a disabled sensor still
  tracks presence, so the driver can read it) and `_ACE_POST_TOOLCHANGE`
  re-enables them.
- **At print start** Creality's `virtual_sdcard` (`rack_prepare`) checks the
  sensor before any of the file's G-code runs, and pauses (`key358 filament
  switch sensor runout`) unless filament is detected or a CFS is enabled. With
  the ACE nothing may be loaded yet, so `ace.cfg` takes over
  `SDCARD_PRINT_FILE` (how Fluidd, Mainsail and Moonraker start prints): if no
  slot is loaded it loads the active one, or the first ready one, then starts
  the print.
- **A real runout** during a print: Creality's sensor pauses as before; the
  driver's `splitter_sensor` calls `FILAMENT_RUNOUT_HANDLER`, which only reports.

## Known issues / to do

- If a toolchange fails midway, the sensors stay disabled until the next
  successful toolchange (or a Klipper restart).
- Endless spool and Creality's runout pause both act on a runout; with endless
  spool on, Creality's pause still fires. Not yet handled.
- Prints started from the i7's touchscreen or Creality Print/Cloud may not go
  through `SDCARD_PRINT_FILE`, so the print-start load may not happen there -
  load a slot (`T0`...) first.

- **No timeout on the unload loop** (`while extruder_sensor present: ...`) or on
  the wait for the sensor while loading - a stuck filament loops forever.
- The fake ACE does not yet copy two behaviours from `PROTOCOL.md`: reconnect
  after 3 s without a complete frame, and freezing on frames over 1024 bytes.
- A real sliced multi-colour test (the `M8200` shim is in place).

## Testing in the emulator

Set-up used (Windows 11 + WSL2 Ubuntu 24.04, scribbler 0.1.24 AppImage):

```bash
# scribbler in WSL (unpacked: the AppImage needs FUSE otherwise)
./scribbler-*.AppImage --appimage-extract
sudo apt install -y libopengl0 libegl1 libgl1 libxkbcommon-x11-0 libxcb-cursor0 \
  libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-render-util0 libxcb-shape0 \
  libfontconfig1 libdbus-1-3 libxcb-xinerama0 libsm6 libice6
# the window: X11 + software GL (the package has no Wayland EGL plugin)
QT_QPA_PLATFORM=xcb LIBGL_ALWAYS_SOFTWARE=1 ./squashfs-root/AppRun
alias scribbler=~/scribbler/squashfs-root/usr/bin/scribbler
```

1. Build the golden printer (wizard: SPARKX i7, recipe `sparkx-stock`, Shell on),
   then `scribbler create i7-ace from=sparkx-i7-stock` and start it.
2. From this repository in WSL, copy everything in, start the fake ACE and run
   the installer (`install.sh --emulator`), then wait for Klipper:
   ```bash
   tools/emulator_setup.sh i7-ace
   ```
   By hand instead: push `install.sh`, `ace.cfg` and `extras/ace.py` to the
   printer, start `tools/fake_ace.py` there (the i7 has no `nohup`: use
   `(trap "" HUP; exec python3 ...) &`), and run `sh install.sh --emulator`.
   Restart Klipper with `/etc/init.d/klipper restart` - a `FIRMWARE_RESTART`
   keeps the old `ace.py` in memory.
3. In WSL, link the fake ACE to the i7's filament sensor and leave it running:
   `python3 tools/ace_sensor_bridge.py i7-ace 450`
4. Fluidd is at the launcher's web port (`scribbler status i7-ace`,
   `"web_port"`), e.g. http://127.0.0.1:8407/. Try `ACE_STATUS`, `T0`, `T1`,
   `ACE_CHANGE_TOOL TOOL=-1`. The ACE's side: `scribbler adb i7-ace 'tail /tmp/fake_ace.log'`.

`/tmp` is cleared when the emulated printer restarts: start the fake ACE again.
