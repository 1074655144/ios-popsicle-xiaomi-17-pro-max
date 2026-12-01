#!/bin/bash
# boot_ios26_skeleton.sh — boot the iOS 26 STRUCTURAL SKELETON in RAM and capture logs.
#
#   bash tools/boot_ios26_skeleton.sh [--seconds N] [--no-serial] [--dry-run]
#
# This boots xnu26-out/boot/loader-boot-ios26.img via `fastboot boot` (RAM only):
# NO partition write, NO unlock, NO AVB change, NO phone files touched.
#
# HONEST EXPECTATION: the image carries a STOCK VMAPPLE/RELEASE xnu-12377 kernel
# with no byron PANDORA patches and no iOS 26 rootfs in the boot chain. It is
# expected to panic early and NOT reach the iOS desktop. The value of this run
# is to learn WHERE it stops. See docs/byron/IOS26_BOOT_EXPERIMENT.md.
#
# SERIAL CAVEAT: the iOS 16 USB console (VID 1209 PID 316D) exists only because
# PANDORA added QcomXnuUsbDebug. The stock VMAPPLE kernel has NO such driver,
# so the serial port may never enumerate. That is expected, not a failure of
# this script. Use the screen / reboot behaviour as the primary signal.
set -uo pipefail

M="$(cd "$(dirname "$0")/.." && pwd)"
IMG="$M/xnu26-out/boot/loader-boot-ios26.img"
EXPECT_SHA='ab9a1c4f97f261f51e281551d4aef8432c580b00ca7b260a09065e48ee6d689d'
SECS=90
NOSERIAL=0
DRY=0
while [ $# -gt 0 ]; do
	case "$1" in
		--seconds) SECS=${2:?seconds}; shift 2 ;;
		--no-serial) NOSERIAL=1; shift ;;
		--dry-run) DRY=1; shift ;;
		*) echo "unknown arg: $1" >&2; exit 2 ;;
	esac
done

# Tool locations (overridable). Git Bash needs Windows paths for the .exe tools.
ADB_BIN=${ADB_BIN:-"D:/Android/platform-tools/adb.exe"}
FASTBOOT_BIN=${FASTBOOT_BIN:-"D:/Android/platform-tools/fastboot.exe"}
PWSH=${PWSH:-powershell.exe}
CAPTURE_PS="$M/tools/usbserial_capture2.ps1"
LOGDIR="$M/xnu26-out/boot/logs"
mkdir -p "$LOGDIR"

fail() { echo "REFUSED: $*" >&2; exit 1; }

echo "== 0. preflight"
[ -f "$IMG" ] || fail "missing $IMG (run tools/ios26_boot_skeleton.py first)"
[ -x "$FASTBOOT_BIN" ] || [ -f "$FASTBOOT_BIN" ] || fail "fastboot not found: $FASTBOOT_BIN"
[ -f "$ADB_BIN" ] || fail "adb not found: $ADB_BIN"
got=$(sha256sum "$IMG" | awk '{print $1}')
[ "$got" = "$EXPECT_SHA" ] || fail "image sha256 $got != expected $EXPECT_SHA"
echo "image OK ($(stat -c%s "$IMG") B, sha256 $got)"

if [ "$DRY" = 1 ]; then
	echo "dry run: preflight passed, not touching the phone"
	exit 0
fi

echo "== 1. phone must be in Android (adb) or already in fastboot"
in_fastboot=0
"$FASTBOOT_BIN" devices 2>/dev/null | grep -qi fastboot && in_fastboot=1
if [ "$in_fastboot" = 1 ]; then
	echo "already in fastboot; skipping reboot"
else
	model=$("$ADB_BIN" shell getprop ro.product.model 2>/dev/null | tr -d '\r')
	[ -n "$model" ] || fail "no device on adb and none in fastboot; connect the phone first"
	echo "adb device: $model — rebooting to bootloader"
	"$ADB_BIN" reboot bootloader
	in_fastboot=0
	for _ in $(seq 1 40); do sleep 1; "$FASTBOOT_BIN" devices 2>/dev/null | grep -qi fastboot && { in_fastboot=1; break; }; done
	[ "$in_fastboot" = 1 ] || fail "no fastboot device after 40 s"
fi

product=$("$FASTBOOT_BIN" getvar product 2>&1 | sed -n 's/^product: //p' | tr -d '\r')
echo "fastboot product: ${product:-<unknown>} (informational only; skeleton is board-agnostic at this stage)"

echo "== 2. start serial capture (background) if requested"
CAP_PID=""
if [ "$NOSERIAL" = 0 ] && [ -f "$CAPTURE_PS" ]; then
	STAMP=$(date +%Y%m%d-%H%M%S)
	SERLOG="$LOGDIR/serial-$STAMP.txt"
	"$PWSH" -NoProfile -ExecutionPolicy Bypass -File "$(cygpath -w "$CAPTURE_PS")" \
		-Out "$(cygpath -w "$SERLOG")" -Seconds $((SECS + 30)) >"$LOGDIR/serial-$STAMP.out" 2>&1 &
	CAP_PID=$!
	echo "serial capture -> $SERLOG (expect VID 1209 PID 316D to NOT appear on stock VMAPPLE kernel)"
else
	echo "serial capture skipped"
fi

echo "== 3. fastboot boot (RAM only) at $(date +%H:%M:%S)"
WIMG=$(cygpath -w "$IMG")
"$FASTBOOT_BIN" boot "$WIMG"
RC=$?
echo "fastboot boot returned rc=$RC at $(date +%H:%M:%S)"

echo "== 4. observe for ${SECS}s (screen: logo? black? reboot?)"
echo "PRIMARY SIGNAL = screen + whether the phone reboots back to Android."
echo "This kernel ignores pandora_reboot_after, so it will NOT auto-return to Android."
sleep "$SECS"

if [ -n "$CAP_PID" ]; then
	kill "$CAP_PID" 2>/dev/null || true
	wait "$CAP_PID" 2>/dev/null || true
	echo "serial capture stopped: $SERLOG ($(stat -c%s "$SERLOG" 2>/dev/null || echo 0) B)"
fi

echo "== 5. recovery"
echo "Hold Power + Volume Down ~10 s to force reboot back to Android if needed."
echo "Logs in $LOGDIR"
