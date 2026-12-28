#!/bin/bash
# /usr/sbin/logrotate-wrapper.sh - serialize logrotate with ram2disk and record
# its rotations for ram2disk's replay.
#
# Installed via dpkg-divert so it transparently replaces the stock binary:
#   dpkg-divert --divert /usr/sbin/logrotate.real --rename --add /usr/sbin/logrotate
#   cp logrotate-wrapper.sh /usr/sbin/logrotate && chmod 755 /usr/sbin/logrotate
#
# While ram2disk is active (/var/log on tmpfs, DST_DISK_DIR mounted) logrotate
# runs under ram2disk_replay.py, which reads its --log output and appends what
# was renamed, compressed or removed to R2D_STATE_DIR/rotate-ops. The next
# ram2disk sync repeats that on the disk mirror. logrotate's own stdout, stderr
# and exit status are unchanged.
#
set -u
set -o pipefail
umask 077
: "${ORIG_LOGROTATE:=/usr/sbin/logrotate.real}"
: "${R2D_STATE_DIR:=/run/ram2disk}"
: "${R2D_LOCK:=${R2D_STATE_DIR}/synchronization.lock}"
: "${R2D_LOCK_WAIT:=120}"
: "${SRC_RAM_DIR:=/var/log}"
: "${DST_DISK_DIR:=/var/log.disk}"
: "${R2D_REPLAY:=/usr/local/bin/ram2disk_replay.py}"
[ -x "$ORIG_LOGROTATE" ] || { echo "logrotate : $ORIG_LOGROTATE not found" >&2; exit 127; }
if ! mkdir -p -m 700 -- "$R2D_STATE_DIR" ||
   [ -L "$R2D_STATE_DIR" ] ||
   [ "$(stat -c '%u:%a' -- "$R2D_STATE_DIR")" != 0:700 ] ||
   [ "${R2D_LOCK%/*}" != "${R2D_STATE_DIR%/}" ] ||
   [ -L "$R2D_LOCK" ]; then
   echo "logrotate: unsafe runtime directory or lock: $R2D_STATE_DIR (requires root:0700)" >&2
   exit 1
fi
# Bash defers these traps until a foreground child finishes, keeping the lock
# while original logrotate runs.
SIGNAL_RC=0
trap 'SIGNAL_RC=143' TERM
trap 'SIGNAL_RC=130' INT
if ! { mkdir -p -- "$(dirname -- "$R2D_LOCK")" &&
      exec {R2D_LOCK_FD}>>"$R2D_LOCK" &&
      flock -w "$R2D_LOCK_WAIT" "$R2D_LOCK_FD"; }; then
   echo "logrotate: cannot acquire rotation/sync lock" >&2
   exit 1
fi
[ "$SIGNAL_RC" -eq 0 ] || exit "$SIGNAL_RC"
# Record only real runs while ram2disk syncs: -d/--debug changes nothing, and
# a caller's own -l/--log would replace the one the recorder reads.
record=1
for arg in "$@"; do
   case "$arg" in
       --debug) record=0 ;;
       --log|--log=*) record=unrecorded ;;
       --*) ;;
       -*d*) record=0 ;;
       -*l*) record=unrecorded ;;
   esac
done
active=0
if [ "$(stat -f -c %T -- "$SRC_RAM_DIR" 2>/dev/null)" = tmpfs ] &&
  mountpoint -q "$DST_DISK_DIR" 2>/dev/null; then
   active=1
fi
if [ "$active" -eq 1 ] && [ "$record" = unrecorded ]; then
   mkdir -p -- "$R2D_STATE_DIR" && : >> "$R2D_STATE_DIR/rotate-ops.incomplete"
fi
if [ "$active" -eq 1 ] && [ "$record" = 1 ] &&
  [ -r "$R2D_REPLAY" ] && command -v python3 >/dev/null; then
   # Only the wrapper owns the lock, not logrotate or its hook processes.
   python3 "$R2D_REPLAY" record-rotations "$SRC_RAM_DIR" "$R2D_STATE_DIR" -- \
       "$ORIG_LOGROTATE" "$@" {R2D_LOCK_FD}>&-
   RC=$?
   # 125: the recorder could not start logrotate; run it unrecorded.
   if [ "$RC" -eq 125 ]; then
       mkdir -p -- "$R2D_STATE_DIR" && : >> "$R2D_STATE_DIR/rotate-ops.incomplete"
       "$ORIG_LOGROTATE" "$@" {R2D_LOCK_FD}>&-
       RC=$?
   fi
else
   if [ "$active" -eq 1 ] && [ "$record" = 1 ]; then
       echo "logrotate: recorder unavailable; rotations will not be recorded" >&2
       mkdir -p -- "$R2D_STATE_DIR" && : >> "$R2D_STATE_DIR/rotate-ops.incomplete"
   fi
   "$ORIG_LOGROTATE" "$@" {R2D_LOCK_FD}>&-
   RC=$?
fi
[ "$SIGNAL_RC" -eq 0 ] || RC="$SIGNAL_RC"
exit "$RC"
