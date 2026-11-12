//! The daemon binary itself.

use std::fs;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

/// Without its configuration file healthd has nothing to check. It does not open the vendor's platform (it does not
/// even import its package), and it stays up until a signal stops it: under `Restart=always`, a quick exit again and
/// again reaches systemd's start limit and leaves the unit failed.
#[test]
fn without_its_configuration_healthd_waits_for_a_stop_without_opening_the_platform() {
    let (python_path, imported) = vendor_package("healthd-without-configuration");
    let mut child = Command::new(env!("CARGO_BIN_EXE_healthd"))
        .env("PLATFORM", "x86_64-no_such_platform-r0")
        .env("PYTHONPATH", python_path)
        .stdout(Stdio::null())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();

    // Its SIGTERM handler shows that it got past the configuration check to its wait.
    let deadline = Instant::now() + Duration::from_secs(30);
    while !catches_sigterm(child.id()) {
        if child.try_wait().unwrap().is_some() {
            let output = child.wait_with_output().unwrap();
            panic!(
                "healthd stopped by itself with {}: {}",
                output.status,
                String::from_utf8_lossy(&output.stderr)
            );
        }
        if Instant::now() > deadline {
            child.kill().unwrap();
            panic!("healthd did not get to its wait in 30 s");
        }
        std::thread::sleep(Duration::from_millis(50));
    }
    std::thread::sleep(Duration::from_millis(500));
    assert!(child.try_wait().unwrap().is_none(), "healthd stopped by itself");

    assert!(Command::new("kill")
        .args(["-TERM", &child.id().to_string()])
        .status()
        .unwrap()
        .success());
    let deadline = Instant::now() + Duration::from_secs(10);
    while child.try_wait().unwrap().is_none() {
        if Instant::now() > deadline {
            child.kill().unwrap();
            panic!("healthd still runs 10 s after SIGTERM");
        }
        std::thread::sleep(Duration::from_millis(50));
    }
    let output = child.wait_with_output().unwrap();
    let stderr = String::from_utf8_lossy(&output.stderr);

    assert!(!imported.exists(), "the vendor's package was imported: {stderr}");
    assert_eq!(output.status.code(), Some(0), "{stderr}");
}

/// Without a platform name healthd cannot know which configuration file is its own. It stops with an error before it
/// opens the vendor's platform, as Python did (its `Config()` failed on the `None` platform), and systemd starts it
/// again: a wait here would last until someone restarts it by hand.
#[test]
fn without_a_platform_name_healthd_stops_with_an_error() {
    if Path::new("/host/machine.conf").exists() {
        eprintln!("skipped: this host has /host/machine.conf, so healthd finds a platform name");
        return;
    }
    let (python_path, imported) = vendor_package("healthd-without-platform");
    // No PLATFORM and no machine.conf; CONFIG_DB has no platform either (no database on the build host).
    let mut child = Command::new(env!("CARGO_BIN_EXE_healthd"))
        .env_remove("PLATFORM")
        .env("PYTHONPATH", python_path)
        .stdout(Stdio::null())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();

    let deadline = Instant::now() + Duration::from_secs(30);
    while child.try_wait().unwrap().is_none() {
        if catches_sigterm(child.id()) || Instant::now() > deadline {
            child.kill().unwrap();
            panic!("healthd waits without a platform name");
        }
        std::thread::sleep(Duration::from_millis(50));
    }
    let output = child.wait_with_output().unwrap();
    let stderr = String::from_utf8_lossy(&output.stderr);

    assert!(!imported.exists(), "the vendor's package was imported: {stderr}");
    assert_eq!(output.status.code(), Some(1), "{stderr}");
}

/// A vendor package that shows whether it was imported, and the PYTHONPATH that finds it and the platform API's
/// facade, as the binary would find them installed.
fn vendor_package(name: &str) -> (String, PathBuf) {
    let dir = Path::new(env!("CARGO_TARGET_TMPDIR")).join(name);
    let _ = fs::remove_dir_all(&dir);
    let package = dir.join("sonic_platform");
    fs::create_dir_all(&package).unwrap();
    let imported = dir.join("imported");
    fs::write(
        package.join("__init__.py"),
        format!("open('{}', 'w').close()\n", imported.display()),
    )
    .unwrap();
    let common = concat!(env!("CARGO_MANIFEST_DIR"), "/../../../sonic-platform-common");
    (format!("{}:{common}", dir.display()), imported)
}

/// True when the process has a handler for SIGTERM (signal 15: bit 14 of `SigCgt` in `/proc/<pid>/status`).
fn catches_sigterm(pid: u32) -> bool {
    fs::read_to_string(format!("/proc/{pid}/status"))
        .ok()
        .and_then(|status| {
            status
                .lines()
                .find_map(|line| line.strip_prefix("SigCgt:"))
                .and_then(|mask| u64::from_str_radix(mask.trim(), 16).ok())
        })
        .is_some_and(|mask| mask & (1 << 14) != 0)
}
