import os
from pathlib import Path
import subprocess
import sys

import pytest


REPO_ROOT = Path(__file__).resolve().parents[4]
SYSTEMD_DIR = REPO_ROOT / "files" / "image_config" / "systemd"
SET_EPOCH_SH = SYSTEMD_DIR / "set-epoch.sh"
SET_EPOCH_SERVICE = SYSTEMD_DIR / "set-epoch.service"
SET_EPOCH_SHUTDOWN_SERVICE = SYSTEMD_DIR / "set-epoch-shutdown.service"
DEBIAN_EXT_J2 = REPO_ROOT / "files" / "build_templates" / "sonic_debian_extension.j2"


def _write_exe(path, body):
    path.write_text("#!/bin/bash\n" + body + "\n")
    path.chmod(0o755)


def _make_sandbox(tmp_path, *, date_ts=1750000000, chrony_out=None, chrony_rc=0,
                  chrony_sleep=0, touch_fail=False, sync_fail_path=False,
                  sync_fail_all=False, include_chronyc=True, include_flock=True,
                  include_timeout=True):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    call_log = tmp_path / "calls.log"
    warn_log = tmp_path / "logger.log"

    # Provide date stub that returns deterministic epoch for `date +%s` and
    # delegates formatting calls (-u -d / -u -r) to real Python for portability.
    _write_exe(
        bin_dir / "date",
        f"""
if [[ "$1" == "+%s" ]]; then
    echo "{date_ts}"
    exit 0
fi
exec "{sys.executable}" -c '
import datetime, sys
args = sys.argv[1:]
ts = None
for i, a in enumerate(args):
    if a == "-d" and i + 1 < len(args) and args[i + 1].startswith("@"):
        ts = int(args[i + 1][1:])
    elif a == "-r" and i + 1 < len(args):
        ts = int(args[i + 1])
if ts is None:
    sys.exit(1)
dt = datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc)
print(dt.strftime("%Y%m%d%H%M.%S"))
' "$@"
""",
    )

    if include_chronyc:
        body = f'echo "chronyc $*" >> "{call_log}"\n'
        if chrony_sleep > 0:
            body += f"sleep {chrony_sleep}\n"
        if chrony_out is not None:
            body += f"printf '%s\\n' '{chrony_out}'\n"
        body += f"exit {chrony_rc}\n"
        _write_exe(bin_dir / "chronyc", body)

    if include_timeout:
        _write_exe(
            bin_dir / "timeout",
            f"""
echo "timeout $*" >> "{call_log}"
exec "{sys.executable}" -c '
import os, signal, subprocess, sys
args = sys.argv[1:]
sig = signal.SIGTERM
i = 0
while i < len(args) and args[i].startswith("-"):
    if args[i] in ("-s", "--signal"):
        sig_name = args[i + 1].upper()
        if not sig_name.startswith("SIG"):
            sig_name = "SIG" + sig_name
        sig = getattr(signal, sig_name)
        i += 2
    else:
        i += 1
secs = float(args[i])
cmd = args[i + 1:]
p = subprocess.Popen(cmd, start_new_session=True)
try:
    sys.exit(p.wait(timeout=secs))
except subprocess.TimeoutExpired:
    try:
        os.killpg(p.pid, sig)
    except ProcessLookupError:
        pass
    p.wait()
    sys.exit(124)
' "$@"
""",
        )

    if include_flock:
        _write_exe(
            bin_dir / "flock",
            f"""
echo "flock $*" >> "{call_log}"
exec "{sys.executable}" -c '
import fcntl, os, sys, time
args = sys.argv[1:]
wait_sec = 0.0
fd = None
i = 0
while i < len(args):
    a = args[i]
    if a in ("-x", "--exclusive"):
        i += 1
    elif a in ("-w", "--wait", "--timeout"):
        wait_sec = float(args[i + 1])
        i += 2
    else:
        fd = int(a)
        i += 1
if fd is None:
    sys.exit(2)
deadline = time.monotonic() + wait_sec
while True:
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        sys.exit(0)
    except BlockingIOError:
        if time.monotonic() >= deadline:
            sys.exit(1)
        time.sleep(0.02)
' "$@"
""",
        )

    if touch_fail:
        _write_exe(
            bin_dir / "touch",
            f'echo "touch $*" >> "{call_log}"\necho "touch: Read-only file system" >&2\nexit 1\n',
        )
    else:
        _write_exe(
            bin_dir / "touch",
            f"""
echo "touch $*" >> "{call_log}"
exec /usr/bin/touch "$@"
""",
        )

    sync_body = f'echo "sync $*" >> "{call_log}"\n'
    if sync_fail_all:
        sync_body += 'echo "sync: I/O error" >&2\nexit 1\n'
    elif sync_fail_path:
        sync_body += 'if [[ $# -gt 0 ]]; then echo "sync: invalid option" >&2; exit 1; fi\nexit 0\n'
    else:
        sync_body += 'exit 0\n'
    _write_exe(bin_dir / "sync", sync_body)

    _write_exe(
        bin_dir / "logger",
        f'echo "logger $*" >> "{warn_log}"\nexit 0\n',
    )

    env = os.environ.copy()
    env["PATH"] = str(bin_dir) + os.pathsep + "/usr/bin:/bin"
    return env, call_log, warn_log


def _run_set_epoch(epoch_path, env, extra_env=None):
    run_env = dict(env)
    run_env["CLOCK_EPOCH_FILE"] = str(epoch_path)
    if extra_env:
        run_env.update(extra_env)
    return subprocess.run(
        ["bash", str(SET_EPOCH_SH)],
        env=run_env,
        capture_output=True,
        text=True,
        timeout=10,
    )


def test_normal_update_and_flush_with_system_clock(tmp_path):
    epoch = tmp_path / "clock-epoch"
    epoch.write_text("")
    os.utime(epoch, (1700000000, 1700000000))

    env, call_log, warn_log = _make_sandbox(tmp_path, date_ts=1750000123, include_chronyc=False)
    res = _run_set_epoch(epoch, env)

    assert res.returncode == 0
    assert res.stderr == ""
    assert int(epoch.stat().st_mtime) == 1750000123
    calls = call_log.read_text()
    assert f"sync -- {epoch}" in calls
    assert not warn_log.exists()


def test_normal_update_with_valid_chrony_newer_than_system_clock(tmp_path):
    epoch = tmp_path / "clock-epoch"
    epoch.write_text("")
    os.utime(epoch, (1700000000, 1700000000))

    # Field 1=refid, 3=stratum(2), 4=reftime(1750000999.123), 14=Normal
    tracking = "C0A80101,192.168.1.1,2,1750000999.123456,0.001,0.002,0.003,1.2,0.1,0.01,0.02,0.03,64,Normal"
    env, call_log, _ = _make_sandbox(tmp_path, date_ts=1750000100, chrony_out=tracking)
    res = _run_set_epoch(epoch, env)

    assert res.returncode == 0
    assert int(epoch.stat().st_mtime) == 1750000999
    assert f"sync -- {epoch}" in call_log.read_text()


def test_valid_chrony_older_ref_time_uses_current_system_clock(tmp_path):
    epoch = tmp_path / "clock-epoch"
    epoch.write_text("")
    os.utime(epoch, (1700000000, 1700000000))

    # Chrony synced 1 hour ago; current system clock is newer and should be used.
    tracking = "C0A80101,192.168.1.1,2,1750000000.500000,0.001,0.002,0.003,1.2,0.1,0.01,0.02,0.03,64,Normal"
    env, _, _ = _make_sandbox(tmp_path, date_ts=1750003600, chrony_out=tracking)
    res = _run_set_epoch(epoch, env)

    assert res.returncode == 0
    assert int(epoch.stat().st_mtime) == 1750003600


@pytest.mark.parametrize("chrony_out,chrony_rc", [
    ("00000000,,0,0.000000,0.0,0.0,0.0,0.0,0.0,0.0,0.0,0.0,0,Not synchronised", 0),
    ("C0A80101,192.168.1.1,16,1760000000.000000,0.0,0.0,0.0,0.0,0.0,0.0,0.0,0.0,0,Normal", 0),
    ("C0A80101,192.168.1.1,2,1760000000.000000,0.0,0.0,0.0,0.0,0.0,0.0,0.0,0.0,0,Not synchronised", 0),
    ("C0A80101,192.168.1.1,2,1760000000.000000", 0),
    ("506 Cannot talk to daemon", 1),
    ("garbage,not,a,number", 0),
    ("", 0),
])
def test_invalid_or_unsynchronised_chrony_falls_back_to_system_clock(tmp_path, chrony_out, chrony_rc):
    epoch = tmp_path / "clock-epoch"
    epoch.write_text("")
    os.utime(epoch, (1700000000, 1700000000))

    env, _, _ = _make_sandbox(tmp_path, date_ts=1750000500, chrony_out=chrony_out, chrony_rc=chrony_rc)
    res = _run_set_epoch(epoch, env)

    assert res.returncode == 0
    assert int(epoch.stat().st_mtime) == 1750000500


def test_newer_existing_epoch_is_not_moved_backward(tmp_path):
    epoch = tmp_path / "clock-epoch"
    epoch.write_text("")
    newer_ts = 1800000000
    os.utime(epoch, (newer_ts, newer_ts))

    # System clock is untrustworthy (old) and chrony is unavailable.
    env, call_log, _ = _make_sandbox(tmp_path, date_ts=1700000000, include_chronyc=False)
    res = _run_set_epoch(epoch, env)

    assert res.returncode == 0
    assert res.stderr == ""
    assert int(epoch.stat().st_mtime) == newer_ts
    assert not call_log.exists() or "touch " not in call_log.read_text()


def test_symlink_to_newer_target_is_not_moved_backward(tmp_path):
    target = tmp_path / "clock-epoch-target"
    target.write_text("")
    os.utime(target, (1800000000, 1800000000))

    link = tmp_path / "clock-epoch-link"
    link.symlink_to(target)
    os.utime(link, (1700000000, 1700000000), follow_symlinks=False)

    env, call_log, _ = _make_sandbox(tmp_path, date_ts=1750000000, include_chronyc=False)
    res = _run_set_epoch(link, env)

    assert res.returncode == 0
    assert res.stderr == ""
    assert int(target.stat().st_mtime) == 1800000000
    assert not call_log.exists() or "touch " not in call_log.read_text()


def test_absent_epoch_file_warns_and_exits_zero(tmp_path):
    missing = tmp_path / "nonexistent-dir" / "clock-epoch"
    env, call_log, warn_log = _make_sandbox(tmp_path, date_ts=1750000000, include_chronyc=False)
    res = _run_set_epoch(missing, env)

    assert res.returncode == 0
    assert "does not exist" in res.stderr
    assert warn_log.exists() and "does not exist" in warn_log.read_text()
    assert not missing.exists()
    assert not call_log.exists()


def test_non_regular_epoch_path_warns_and_exits_zero(tmp_path):
    directory = tmp_path / "clock-epoch-dir"
    directory.mkdir()
    env, call_log, warn_log = _make_sandbox(tmp_path, date_ts=1750000000, include_chronyc=False)
    res = _run_set_epoch(directory, env)

    assert res.returncode == 0
    assert "not a regular file" in res.stderr
    assert warn_log.exists() and "not a regular file" in warn_log.read_text()
    assert not call_log.exists()


def test_write_failure_on_readonly_path_warns_and_exits_zero(tmp_path):
    epoch = tmp_path / "clock-epoch"
    epoch.write_text("")
    os.utime(epoch, (1700000000, 1700000000))

    env, _, warn_log = _make_sandbox(tmp_path, date_ts=1750000000, touch_fail=True, include_chronyc=False)
    res = _run_set_epoch(epoch, env)

    assert res.returncode == 0
    assert "failed to update mtime" in res.stderr
    assert "Read-only file system" in res.stderr
    assert warn_log.exists() and "failed to update mtime" in warn_log.read_text()


def test_flush_fallback_and_flush_failure_nonfatal(tmp_path):
    epoch = tmp_path / "clock-epoch"
    epoch.write_text("")
    os.utime(epoch, (1700000000, 1700000000))

    # Fallback from `sync -- <file>` to plain `sync` logs the original file-sync
    # error even when global sync succeeds, and still exits 0.
    env, call_log, warn_log = _make_sandbox(tmp_path, date_ts=1750000100, sync_fail_path=True, include_chronyc=False)
    res = _run_set_epoch(epoch, env)
    assert res.returncode == 0
    assert "failed to flush" in res.stderr
    assert "falling back to global sync" in res.stderr
    calls = call_log.read_text().splitlines()
    assert f"sync -- {epoch}" in calls
    assert "sync " in calls
    assert warn_log.exists() and "failed to flush" in warn_log.read_text()

    # Complete flush failure logs both file-sync and fallback errors, exits 0.
    env2, _, warn_log2 = _make_sandbox(tmp_path / "sub", date_ts=1750000200, sync_fail_all=True, include_chronyc=False)
    res2 = _run_set_epoch(epoch, env2)
    assert res2.returncode == 0
    assert "failed to flush" in res2.stderr
    assert "fallback global sync failed" in res2.stderr
    assert warn_log2.exists() and "fallback global sync failed" in warn_log2.read_text()


def test_stalled_chronyc_times_out_and_falls_back_to_system_clock(tmp_path):
    epoch = tmp_path / "clock-epoch"
    epoch.write_text("")
    os.utime(epoch, (1700000000, 1700000000))

    tracking = "C0A80101,192.168.1.1,2,1750009999.000000,0.0,0.0,0.0,0.0,0.0,0.0,0.0,0.0,0,Normal"
    env, call_log, _ = _make_sandbox(
        tmp_path,
        date_ts=1750000777,
        chrony_out=tracking,
        chrony_sleep=5,
    )
    res = _run_set_epoch(epoch, env, extra_env={"CLOCK_EPOCH_CHRONY_TIMEOUT": "1"})

    assert res.returncode == 0
    assert int(epoch.stat().st_mtime) == 1750000777
    calls = call_log.read_text()
    assert "timeout -s KILL 1 chronyc -n -c tracking" in calls
    assert f"sync -- {epoch}" in calls


def test_lock_contention_skips_nonfatally(tmp_path):
    import fcntl

    epoch = tmp_path / "clock-epoch"
    epoch.write_text("")
    os.utime(epoch, (1700000000, 1700000000))

    env, call_log, warn_log = _make_sandbox(tmp_path, date_ts=1750000500, include_chronyc=False)
    with open(epoch, "rb") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            res = _run_set_epoch(epoch, env, extra_env={"CLOCK_EPOCH_LOCK_TIMEOUT": "1"})
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)

    assert res.returncode == 0
    assert "failed to acquire lock" in res.stderr
    assert warn_log.exists() and "failed to acquire lock" in warn_log.read_text()
    assert int(epoch.stat().st_mtime) == 1700000000
    assert "touch " not in call_log.read_text()


def test_concurrent_writers_never_move_epoch_backward(tmp_path):
    epoch = tmp_path / "clock-epoch"
    epoch.write_text("")
    os.utime(epoch, (1700000000, 1700000000))

    # Writer 1 (newer) holds lock while chronyc takes 0.5s; writer 2 (older) starts
    # concurrently and waits on flock, then re-reads mtime and must not overwrite.
    env_new, _, _ = _make_sandbox(
        tmp_path / "new",
        date_ts=1760000000,
        chrony_out="C0A80101,192.168.1.1,2,1760000000.0,0,0,0,0,0,0,0,0,0,Normal",
        chrony_sleep=0.5,
    )
    env_old, _, _ = _make_sandbox(
        tmp_path / "old",
        date_ts=1750000000,
        include_chronyc=False,
    )

    p_new = subprocess.Popen(
        ["bash", str(SET_EPOCH_SH)],
        env={**env_new, "CLOCK_EPOCH_FILE": str(epoch), "CLOCK_EPOCH_LOCK_TIMEOUT": "5"},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    p_old = subprocess.Popen(
        ["bash", str(SET_EPOCH_SH)],
        env={**env_old, "CLOCK_EPOCH_FILE": str(epoch), "CLOCK_EPOCH_LOCK_TIMEOUT": "5"},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    out_new, err_new = p_new.communicate(timeout=10)
    out_old, err_old = p_old.communicate(timeout=10)

    assert p_new.returncode == 0, err_new
    assert p_old.returncode == 0, err_old
    assert int(epoch.stat().st_mtime) == 1760000000


def test_systemd_units_and_image_wiring():
    service = SET_EPOCH_SERVICE.read_text()
    assert "ExecStart=/usr/local/sbin/set-epoch.sh" in service
    assert "TimeoutStartSec=" in service

    shutdown_unit = SET_EPOCH_SHUTDOWN_SERVICE.read_text()
    assert "DefaultDependencies=no" in shutdown_unit
    assert "RequiresMountsFor=/host" in shutdown_unit
    assert "After=host.mount local-fs.target" in shutdown_unit
    assert "Before=shutdown.target" in shutdown_unit
    assert "Conflicts=shutdown.target" in shutdown_unit
    assert "RemainAfterExit=yes" in shutdown_unit
    assert "TimeoutStopSec=" in shutdown_unit
    assert "ExecStart=/bin/true" in shutdown_unit
    assert "ExecStop=/usr/local/sbin/set-epoch.sh" in shutdown_unit
    assert "WantedBy=sysinit.target" in shutdown_unit

    ext = DEBIAN_EXT_J2.read_text()
    assert "set-epoch-shutdown.service" in ext
    assert "systemctl enable set-epoch-shutdown.service" in ext
