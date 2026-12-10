#!/bin/sh
# ACE Pro for the Creality SPARKX i7 - installer.
# Run ON THE PRINTER as root, from a copy of this repository:
#
#   sh install.sh               install (or update) and restart Klipper
#   sh install.sh -u            uninstall
#
# Options:
#   --emulator       keep "serial_override: /tmp/ttyACE0" (the fake ACE in scribbler)
#   --force-config   overwrite an existing ace.cfg (it is backed up first)
#   --no-restart     don't restart Klipper
#
# Paths can be overridden for testing: EXTRAS_DIR, CONFIG_DIR, KLIPPER_SERVICE.

set -e

VERSION=0.1
SRCDIR=$(cd "$(dirname "$0")" && pwd)
EXTRAS_DIR=${EXTRAS_DIR:-/usr/share/klipper/klippy/extras}
CONFIG_DIR=${CONFIG_DIR:-/mnt/UDISK/printer_data/config}
KLIPPER_SERVICE=${KLIPPER_SERVICE:-/etc/init.d/klipper}
PRINTER_CFG="$CONFIG_DIR/printer.cfg"
PIN="nozzle_mcu:PA1"
INCLUDE="[include ace.cfg]"
STAMP=$(date +%Y%m%d-%H%M%S)

MODE=install
EMULATOR=0
FORCE_CFG=0
RESTART=1

say()  { echo "[ace] $*"; }
fail() { echo "[ace] ERROR: $*" >&2; exit 1; }

usage() {
    sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'
    exit "${1:-0}"
}

while [ $# -gt 0 ]; do
    case "$1" in
        -u|--uninstall) MODE=uninstall ;;
        --emulator)     EMULATOR=1 ;;
        --force-config) FORCE_CFG=1 ;;
        --no-restart)   RESTART=0 ;;
        -h|--help)      usage 0 ;;
        *)              echo "unknown option: $1" >&2; usage 1 ;;
    esac
    shift
done

say "ACE Pro for SPARKX i7 installer v$VERSION ($MODE)"

# ------------------------------------------------------------------ checks
[ -d "$EXTRAS_DIR" ] || fail "Klipper extras folder not found: $EXTRAS_DIR (is this a SPARKX i7?)"
[ -f "$PRINTER_CFG" ] || fail "printer.cfg not found: $PRINTER_CFG"
[ -w "$PRINTER_CFG" ] || fail "can't write $PRINTER_CFG (run as root)"
if [ "$MODE" = install ]; then
    [ -f "$SRCDIR/extras/ace.py" ] || fail "missing $SRCDIR/extras/ace.py"
    [ -f "$SRCDIR/ace.cfg" ] || fail "missing $SRCDIR/ace.cfg"
fi

# Rewrite printer.cfg through a temporary file (busybox sed/awk friendly).
edit_cfg() {   # edit_cfg AWK_PROGRAM [awk -v args...]
    prog=$1; shift
    awk "$@" "$prog" "$PRINTER_CFG" > "$PRINTER_CFG.ace-tmp" \
        && mv "$PRINTER_CFG.ace-tmp" "$PRINTER_CFG"
}

cp "$PRINTER_CFG" "$PRINTER_CFG.ace-backup-$STAMP"
say "backed up printer.cfg -> printer.cfg.ace-backup-$STAMP"

# ----------------------------------------------------------------- install
if [ "$MODE" = install ]; then
    # 1. driver
    cp "$SRCDIR/extras/ace.py" "$EXTRAS_DIR/ace.py"
    rm -f "$EXTRAS_DIR"/__pycache__/ace.*.pyc "$EXTRAS_DIR/ace.pyc"
    say "driver installed: $EXTRAS_DIR/ace.py"

    # 2. ace.cfg (keep the user's edits unless --force-config)
    if [ -f "$CONFIG_DIR/ace.cfg" ] && [ "$FORCE_CFG" = 0 ]; then
        cp "$SRCDIR/ace.cfg" "$CONFIG_DIR/ace.cfg.new"
        NEWCFG="$CONFIG_DIR/ace.cfg.new"
        say "ace.cfg exists - kept it; the new version is ace.cfg.new (use --force-config to replace)"
    else
        [ -f "$CONFIG_DIR/ace.cfg" ] && cp "$CONFIG_DIR/ace.cfg" "$CONFIG_DIR/ace.cfg.ace-backup-$STAMP"
        cp "$SRCDIR/ace.cfg" "$CONFIG_DIR/ace.cfg"
        NEWCFG="$CONFIG_DIR/ace.cfg"
        say "ace.cfg installed"
    fi
    if [ "$EMULATOR" = 0 ]; then
        # real printer: auto-detect the port by its name "ACE" (see docs/SPARKX_I7.md - USB)
        sed 's/^serial_override:/#serial_override:/' "$NEWCFG" > "$NEWCFG.tmp" && mv "$NEWCFG.tmp" "$NEWCFG"
    fi

    # 3. save_variables file
    [ -f "$CONFIG_DIR/ace_vars.cfg" ] || : > "$CONFIG_DIR/ace_vars.cfg"

    # 4. share the filament sensor pin: add it to the existing [duplicate_pin_override]
    if grep -q '^\[duplicate_pin_override\]' "$PRINTER_CFG"; then
        edit_cfg '
            /^\[/ { insec = ($0 ~ /^\[duplicate_pin_override\]/) }
            insec && /^pins[ \t]*:/ && index($0, pin) == 0 { sub(/[ \t]*$/, ""); $0 = $0 "," pin; added = 1 }
            { print }
            END { if (added) print "[ace] added " pin " to [duplicate_pin_override]" > "/dev/stderr" }
        ' -v pin="$PIN"
    else
        say "no [duplicate_pin_override] in printer.cfg - adding one"
        edit_cfg '
            /^#\*# <-/ && !done { print "[duplicate_pin_override]"; print "pins: " pin; print ""; done = 1 }
            { print }
            END { if (!done) { print ""; print "[duplicate_pin_override]"; print "pins: " pin } }
        ' -v pin="$PIN"
    fi

    # 5. include ace.cfg after the pin override, above the SAVE_CONFIG block
    if grep -qxF "$INCLUDE" "$PRINTER_CFG"; then
        say "$INCLUDE already in printer.cfg"
    else
        edit_cfg '
            /^#\*# <-/ && !done { print inc; print ""; done = 1 }
            { print }
            END { if (!done) { print ""; print inc } }
        ' -v inc="$INCLUDE"
        say "added $INCLUDE to printer.cfg"
    fi
    pin_line=$(grep -n '^\[duplicate_pin_override\]' "$PRINTER_CFG" | head -1 | cut -d: -f1)
    inc_line=$(grep -nxF "$INCLUDE" "$PRINTER_CFG" | head -1 | cut -d: -f1)
    if [ -n "$pin_line" ] && [ -n "$inc_line" ] && [ "$inc_line" -lt "$pin_line" ]; then
        say "WARNING: $INCLUDE is above [duplicate_pin_override] - move it below, or Klipper will refuse the shared pin"
    fi
fi

# --------------------------------------------------------------- uninstall
if [ "$MODE" = uninstall ]; then
    edit_cfg '
        skipblank && $0 == "" { skipblank = 0; next }
        { skipblank = 0 }
        $0 == inc { skipblank = 1; next }
        /^\[/ { insec = ($0 ~ /^\[duplicate_pin_override\]/) }
        insec && /^pins[ \t]*:/ { gsub("," pin, "") }
        { print }
    ' -v inc="$INCLUDE" -v pin="$PIN"
    rm -f "$EXTRAS_DIR/ace.py" "$EXTRAS_DIR"/__pycache__/ace.*.pyc "$EXTRAS_DIR/ace.pyc"
    say "removed the driver, $INCLUDE and $PIN from printer.cfg"
    say "kept ace.cfg and ace_vars.cfg in $CONFIG_DIR (delete them by hand if you like)"
fi

# ----------------------------------------------------------------- restart
if [ "$RESTART" = 1 ]; then
    if [ -x "$KLIPPER_SERVICE" ]; then
        say "restarting Klipper (a full restart: FIRMWARE_RESTART would keep the old driver in memory)"
        "$KLIPPER_SERVICE" restart
    else
        say "can't find $KLIPPER_SERVICE - restart Klipper yourself"
    fi
else
    say "not restarting Klipper (--no-restart): restart the klipper service before using the ACE"
fi
say "done"
