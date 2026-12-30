#!/bin/bash
# Unit tests for pmon-dev-bridge.sh
# Runs the real script against mock udevadm, docker and logger commands.
#
# Usage: bash files/image_config/pmon/tests/test_pmon_dev_bridge.sh

set -uo pipefail

PASS=0
FAIL=0
SCRIPT="$(cd "$(dirname "$0")/.." && pwd)/pmon-dev-bridge.sh"

# ----------- helpers -----------
# Colorize only when stdout is a terminal
if [[ -t 1 ]]; then
  RED=$'\033[31m' GREEN=$'\033[32m' RESET=$'\033[0m'
else
  RED="" GREEN="" RESET=""
fi

red()   { printf '%s%s%s\n' "$RED" "$*" "$RESET"; }
green() { printf '%s%s%s\n' "$GREEN" "$*" "$RESET"; }

pass() { echo "  $(green PASS): $1"; (( ++PASS )); }
fail() { echo "  $(red FAIL): $1"; (( ++FAIL )); }

assert_eq() {
  local test_name="$1" expected="$2" actual="$3"
  if [[ "$expected" == "$actual" ]]; then
    pass "$test_name"
  else
    fail "$test_name"
    echo "    expected: $(printf '%q' "$expected")"
    echo "    actual:   $(printf '%q' "$actual")"
  fi
}

# ----------- Mock environment -----------
MOCK_DIR="$(mktemp -d)"
trap 'rm -rf "${MOCK_DIR}"' EXIT

# Mock udevadm: logs every call, and answers the --tag-match export and the
# --property-match fallback from separate MOCK_TAG_* / MOCK_PROP_* settings,
# so a test can fail one and succeed the other.
cat > "${MOCK_DIR}/udevadm" <<'MOCK_UDEVADM'
#!/bin/bash
echo "$*" >> "${MOCK_STATE}/udevadm.calls"
case "$*" in
  *--tag-match=*)
    printf '%s' "${MOCK_TAG_OUT:-}"
    exit "${MOCK_TAG_RC:-0}"
    ;;
  *--property-match=*)
    printf '%s' "${MOCK_PROP_OUT:-}"
    exit "${MOCK_PROP_RC:-0}"
    ;;
  *)
    echo "mock udevadm: unexpected args: $*" >&2
    exit 99
    ;;
esac
MOCK_UDEVADM

# Mock docker: "ps" reports the running containers (pmon unless MOCK_PS_OUT is
# set); "exec" captures the script fed to the container and emits the
# configured stderr/rc.
cat > "${MOCK_DIR}/docker" <<'MOCK_DOCKER'
#!/bin/bash
subcmd="$1"; shift
case "$subcmd" in
  ps)
    printf '%s\n' "${MOCK_PS_OUT-pmon}"
    ;;
  exec)
    echo "$*" >> "${MOCK_STATE}/docker_exec.calls"
    cat > "${MOCK_STATE}/docker_exec.stdin"
    [ -n "${MOCK_EXEC_STDERR:-}" ] && printf '%s\n' "$MOCK_EXEC_STDERR" >&2
    exit "${MOCK_EXEC_RC:-0}"
    ;;
  *)
    echo "mock docker: unexpected subcommand: $subcmd $*" >&2
    exit 99
    ;;
esac
MOCK_DOCKER

# Mock logger: record "<priority> <message>" per call.
cat > "${MOCK_DIR}/logger" <<'MOCK_LOGGER'
#!/bin/bash
prio=""
while (( $# > 0 )); do
  case "$1" in
    -t) shift 2 ;;
    -p) prio="$2"; shift 2 ;;
    --) shift; break ;;
    *)  break ;;
  esac
done
echo "${prio} $*" >> "${MOCK_STATE}/logger.calls"
MOCK_LOGGER

chmod +x "${MOCK_DIR}/udevadm" "${MOCK_DIR}/docker" "${MOCK_DIR}/logger"
export PATH="${MOCK_DIR}:${PATH}"

# Reset per-test state and mock behaviour.
reset_mocks() {
  export MOCK_STATE="${MOCK_DIR}/state"
  rm -rf "$MOCK_STATE"
  mkdir -p "$MOCK_STATE"
  unset MOCK_TAG_OUT MOCK_TAG_RC
  unset MOCK_PROP_OUT MOCK_PROP_RC
  unset MOCK_PS_OUT MOCK_EXEC_STDERR MOCK_EXEC_RC
}

# stdin is /dev/null so a missing pipe into docker exec fails instead of hanging.
run_bridge() {
  bash "$SCRIPT" "$@" </dev/null >/dev/null 2>&1
  RC=$?
}

state_file() { cat "${MOCK_STATE}/$1" 2>/dev/null; }
count_lines() { [[ -f "${MOCK_STATE}/$1" ]] || { echo 0; return; }; grep -c . "${MOCK_STATE}/$1"; }

# Hand-written `udevadm info -e` output with four records. /dev/i2c-0 and /dev/mtd0
# must be mirrored; the GPIO record has no DEVNAME and /dev/x has MAJOR=0, so both
# must be skipped. As in real udevadm output, every record ends with a blank line.
IFS= read -r -d '' UDEV_EXPORT <<'EOF' || true
P: /devices/i2c-0/i2c-dev/i2c-0
E: DEVNAME=/dev/i2c-0
E: MAJOR=89
E: MINOR=0
E: TAGS=:pmon-hotplug:

P: /devices/gpio/gpiochip0
E: SUBSYSTEM=gpio
E: TAGS=:pmon-hotplug:

P: /devices/virtual/x
E: DEVNAME=/dev/x
E: MAJOR=0
E: MINOR=0

P: /devices/mtd/mtd0
E: DEVNAME=/dev/mtd0
E: MAJOR=90
E: MINOR=0
E: TAGS=:pmon-hotplug:

EOF
EXPECTED_MKNODS="[ -e '/dev/i2c-0' ] || mknod '/dev/i2c-0' c 89 0
[ -e '/dev/mtd0' ] || mknod '/dev/mtd0' c 90 0"

# ----------- Test suite -----------
# Every scenario runs "pmon-dev-bridge.sh resync".
echo "pmon-dev-bridge.sh resync"
echo ""
echo "-- udev export --"
echo "=== 1. primary export succeeds ==="
reset_mocks
export MOCK_TAG_OUT="$UDEV_EXPORT"
run_bridge resync
assert_eq "pmon-dev-bridge.sh exits 0" "0" "$RC"
assert_eq "udevadm is called once, with the primary export only" \
  "info -e --tag-match=pmon-hotplug" "$(state_file udevadm.calls)"
assert_eq "only records with a device node are fed to pmon as mknods" \
  "$EXPECTED_MKNODS" "$(state_file docker_exec.stdin)"
assert_eq "docker exec runs sh in the pmon container, reading the script from stdin" \
  "-i pmon sh" "$(state_file docker_exec.calls)"
assert_eq "nothing is logged" "" "$(state_file logger.calls)"

echo ""
echo "=== 2. primary export fails, fallback export succeeds ==="
reset_mocks
export MOCK_TAG_RC=1 MOCK_PROP_OUT="$UDEV_EXPORT"
run_bridge resync
assert_eq "pmon-dev-bridge.sh exits 0" "0" "$RC"
assert_eq "fallback export is called after the primary export fails" \
  "info -e --tag-match=pmon-hotplug
info -e --property-match=TAGS=*:pmon-hotplug:* --property-match=DEVNAME=?*" \
  "$(state_file udevadm.calls)"
assert_eq "only records with a device node are fed to pmon as mknods" \
  "$EXPECTED_MKNODS" "$(state_file docker_exec.stdin)"
assert_eq "primary export failure is logged once, as a warning" \
  "user.warning udevadm tag export of pmon-hotplug failed (rc=1); retrying with a TAGS property match" \
  "$(state_file logger.calls)"

echo ""
echo "=== 3. primary and fallback exports fail ==="
reset_mocks
export MOCK_TAG_RC=1
export MOCK_PROP_RC=2 MOCK_PROP_OUT="$UDEV_EXPORT"
run_bridge resync
assert_eq "pmon-dev-bridge.sh still exits 0 (best effort)" "0" "$RC"
assert_eq "both exports are attempted" "2" "$(count_lines udevadm.calls)"
assert_eq "docker exec is not called when there is nothing to mirror" \
  "" "$(state_file docker_exec.calls)"
assert_eq \
  "primary export failure is logged as a warning, then fallback export failure as an error" \
  "user.warning udevadm tag export of pmon-hotplug failed (rc=1); retrying with a TAGS property match
user.err udevadm property export of pmon-hotplug failed (rc=2); no nodes mirrored" \
  "$(state_file logger.calls)"

echo ""
echo "-- docker exec reporting --"
echo "=== 4. docker exec fails silently, failure is still logged ==="
reset_mocks
export MOCK_TAG_OUT="$UDEV_EXPORT" MOCK_EXEC_RC=1
run_bridge resync
assert_eq "pmon-dev-bridge.sh still exits 0" "0" "$RC"
assert_eq "silent docker exec failure is logged as a warning" \
  "user.warning mirroring nodes into pmon failed (rc=1): no output" \
  "$(state_file logger.calls)"

echo ""
echo "=== 5. docker exec succeeds but writes to stderr, error is logged ==="
reset_mocks
export MOCK_TAG_OUT="$UDEV_EXPORT" MOCK_EXEC_RC=0 MOCK_EXEC_STDERR="sh: 1: mknod: not found"
run_bridge resync
assert_eq "pmon-dev-bridge.sh exits 0" "0" "$RC"
assert_eq "docker exec stderr is logged as a warning, despite exit status 0" \
  "user.warning mirroring nodes into pmon failed (rc=0): sh: 1: mknod: not found" \
  "$(state_file logger.calls)"

echo ""
echo "-- pmon container --"
echo "=== 6. pmon is not running, nothing is mirrored ==="
reset_mocks
export MOCK_PS_OUT="" MOCK_TAG_OUT="$UDEV_EXPORT"
run_bridge resync
assert_eq "pmon-dev-bridge.sh exits 0" "0" "$RC"
assert_eq "udevadm is not called" "" "$(state_file udevadm.calls)"
assert_eq "docker exec is not called" "" "$(state_file docker_exec.calls)"

# ----------- Summary -----------
echo ""
echo "=============================="
echo "Results: $(green "${PASS} passed"), $(red "${FAIL} failed")"
echo "=============================="

if (( FAIL > 0 )); then
  exit 1
fi
echo "PASS!!"
exit 0
