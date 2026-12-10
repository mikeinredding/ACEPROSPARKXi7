#!/bin/bash
# Set up the ACE on an emulated SPARKX i7 in scribbler (run in WSL/Linux, not on the printer).
#
#   tools/emulator_setup.sh [PRINTER_ID] [install.sh options...]
#
# Copies this repository's driver, ace.cfg and installer into the running printer,
# starts the fake ACE (slots: red PLA, blue PETG, white PLA, empty), runs
# install.sh --emulator and waits for Klipper to be ready.
# Afterwards start the sensor link:  python3 tools/ace_sensor_bridge.py PRINTER_ID
set -e

ID=${1:-i7-ace}
shift || true
REPO=$(cd "$(dirname "$0")/.." && pwd)
S=${SCRIBBLER:-$HOME/scribbler/squashfs-root/usr/bin/scribbler}
[ -x "$S" ] || { echo "scribbler not found at $S (set SCRIBBLER=...)" >&2; exit 1; }

say() { echo "[setup] $*"; }

say "checking that $ID is running"
"$S" adb "$ID" 'echo ok' | grep -q ok || { echo "can't reach $ID over adb - is it started?" >&2; exit 1; }

say "copying files (over the printer's serial line: takes a moment)"
"$S" adb "$ID" 'mkdir -p /tmp/ace-install/extras'
"$S" push "$ID" "$REPO/install.sh" "$REPO/ace.cfg" /tmp/ace-install/ >/dev/null
"$S" push "$ID" "$REPO/extras/ace.py" /tmp/ace-install/extras/ >/dev/null
"$S" push "$ID" "$REPO/tools/fake_ace.py" /tmp/ >/dev/null

say "starting the fake ACE"
"$S" adb "$ID" 'p=$(cat /tmp/fake_ace.pid 2>/dev/null)
if [ -n "$p" ] && tr "\000" " " < /proc/$p/cmdline 2>/dev/null | grep -q fake_ace.py; then
  echo "fake ACE already running (pid $p) on /tmp/ttyACE0"
else
  rm -f /tmp/ttyACE0
  (trap "" HUP; exec python3 /tmp/fake_ace.py --no-console --link /tmp/ttyACE0 \
     --slot 0:PLA:255,0,0 --slot 1:PETG:0,0,255 --slot 2:PLA:255,255,255 \
     --state-file /tmp/fake_ace_state.json) </dev/null >/tmp/fake_ace.log 2>&1 &
  echo $! > /tmp/fake_ace.pid
  i=0; while [ $i -lt 30 ] && [ ! -e /tmp/ttyACE0 ]; do sleep 1; i=$((i+1)); done
  [ -e /tmp/ttyACE0 ] && echo "fake ACE up on /tmp/ttyACE0" || { echo "fake ACE did not start:"; cat /tmp/fake_ace.log; }
fi'

say "running the installer"
"$S" adb "$ID" "sh /tmp/ace-install/install.sh --emulator $*"

say "waiting for Klipper (a few minutes under emulation)"
for i in $(seq 1 30); do
    sleep 10
    state=$("$S" adb "$ID" 'python3 -c "import urllib.request as u,json; r=json.load(u.urlopen(\"http://127.0.0.1:7125/printer/info\"))[\"result\"]; print(r[\"state\"], r[\"state_message\"].splitlines()[0])" 2>/dev/null' || true)
    case "$state" in
        ready*) say "Klipper: $state"; break ;;
        error*|shutdown*) say "Klipper: $state"; exit 1 ;;
    esac
done
case "$state" in ready*) ;; *) say "Klipper not ready yet: ${state:-no answer}"; exit 1 ;; esac

say "done. Next: python3 $REPO/tools/ace_sensor_bridge.py $ID   (leave it running), then T0 in Fluidd"
