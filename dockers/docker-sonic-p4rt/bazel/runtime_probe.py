#!/usr/bin/env python3
"""Exercise the installed P4RT startup and software RPCs with private Redis."""

import argparse
from functools import partial
import hashlib
import json
import os
from pathlib import Path
import signal
import socket
import ssl
import subprocess
import time

P4RT_PROGRAMS = {
    "p4rt": "--p4rt_grpc_port",
    "p4rt_program_table": "--input_file",
    "p4rt_read": "--table_ids",
    "p4rt_route_measurement_test": "--server_address",
    "p4rt_set_forwarding_pipeline": "--forwarding_action",
    "p4rt_write": "--ir_write_request_file",
}


def require(value, message):
    if not value:
        raise AssertionError(message)


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def source_debug_pairs(report, native, debug):
    common = {path for path in native if path.startswith("usr/lib/x86_64-linux-gnu/libswsscommon.so.")}
    require(len(common) == 1, "expected the inherited Common library")
    if not debug and report.get("debug_enabled") is False:
        return []
    selected = common
    if debug:
        sai = {"usr/lib/x86_64-linux-gnu/" + name for name in
               ("libsairedis.so.0.0.0", "libsaimeta.so.0.0.0", "libsaimetadata.so.0.0.0")}
        require(sai <= set(native), "missing debug SAI runtime libraries")
        selected = common | sai
    pairs = [item for item in report["source_debug_pairs"] if item["path"] in selected]
    require(len(pairs) == len(selected) and {item["path"] for item in pairs} == selected,
            "missing or duplicate selected source debug pairs")
    return pairs


def p4rt_debug_pairs(report, native, debug):
    if not debug:
        return []
    expected = {"usr/local/bin/" + name for name in P4RT_PROGRAMS}
    require(expected <= set(native), "missing installed P4RT runtime binaries")
    pairs = [item for item in report["source_debug_pairs"] if item["path"] in expected]
    require(len(pairs) == len(expected) and {item["path"] for item in pairs} == expected,
            "missing or duplicate P4RT .build-id debug pairs")
    return pairs


def wait_for(check, *, children, retry_errors, seconds=60):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        require(all(child.poll() is None for child in children.values()), "a private service exited")
        try:
            result = check()
            if result:
                return result
        except retry_errors:
            pass
        time.sleep(0.2)
    raise AssertionError("timed out waiting for the installed service")


def p4rt_executed(argv):
    command = argv.read_bytes().split(b"\0")
    return command if command[:1] == [b"/usr/local/bin/p4rt"] else None


def require_startup_rejection(command, reason):
    result = subprocess.run(command, text=True, capture_output=True, timeout=15)
    require(result.returncode > 0 and reason in result.stdout + result.stderr,
            "P4RT startup did not reject invalid configuration: " + result.stdout + result.stderr)


def negotiate_tls(identity=None):
    context = ssl.create_default_context(cafile="/probe/tls/ca.crt")
    # TLS 1.2 reports client certificate rejection during the handshake.
    context.maximum_version = ssl.TLSVersion.TLSv1_2
    context.set_alpn_protocols(["h2"])
    if identity is not None:
        context.load_cert_chain(f"/probe/tls/{identity}.crt", f"/probe/tls/{identity}.key")
    with socket.create_connection(("127.0.0.1", 9559), timeout=2) as connection:
        with context.wrap_socket(connection, server_hostname="127.0.0.1") as channel:
            return channel.selected_alpn_protocol()


def main():
    import redis
    import runtime_smoke

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--validation", type=Path, required=True)
    parser.add_argument("--debug", action="store_true")
    args = parser.parse_args()
    for name in ("LD_PRELOAD", "LD_LIBRARY_PATH", "LD_AUDIT", "PYTHONPATH"):
        os.environ.pop(name, None)
    report = json.loads(args.validation.read_text())
    require(report["status"] == "passed" and report["architecture"] == "amd64", "unvalidated image")
    native = report["native"] if args.debug else report["runtime_native"]
    for name, expected in native.items():
        path = Path("/") / name
        info = path.stat()
        require(digest(path) == expected["sha256"], "installed source differs: " + name)
        require((info.st_uid, info.st_gid, info.st_mode & 0o7777) ==
                (expected["uid"], expected["gid"], expected["mode"]),
                "installed source metadata differs: " + name)
    p4rt_pairs = p4rt_debug_pairs(report, native, args.debug)
    selected_pairs = source_debug_pairs(report, native, args.debug) + p4rt_pairs
    probe = runtime_smoke.probe({
        "architecture": "amd64",
        "elfs": [item for item in report["elfs"] if item["path"] in native],
        "debug_pairs": selected_pairs,
        "policy": {
            "python_imports": ["swsscommon.swsscommon"],
            "commands": [{"argv": ["/usr/bin/vim", "--version"], "output_pattern": "Huge version"}]
            if args.debug else [],
        },
    }, "debug" if args.debug else "runtime")
    require(probe["passed"], json.dumps(probe))

    for name, flag in P4RT_PROGRAMS.items():
        binary = Path("/usr/local/bin") / name
        result = subprocess.run([str(binary), "--helpshort"], text=True, capture_output=True, timeout=30)
        require(result.returncode in (0, 1) and flag in result.stdout + result.stderr,
                "installed CLI differs: " + name)
        require(not binary.with_name(name + ".dwp").exists(), "image contains unexpected DWP: " + name)

    root = Path("/run/p4rt-fixture")
    root.mkdir()
    settings = json.loads(Path("/probe/services/database_config.json").read_text())
    settings["INSTANCES"]["redis"].update(hostname="127.0.0.1", port=6379,
                                         unix_socket_path="/run/redis/redis.sock")
    require(settings["DATABASES"]["CONFIG_DB"]["id"] == 4 and
            settings["DATABASES"]["APPL_DB"]["id"] == 0, "inherited Redis database identities changed")
    db = Path("/run/redis/sonic-db")
    db.mkdir(parents=True)
    (db / "database_config.json").write_text(json.dumps(settings))
    for name in ("/var/log/supervisor", "/var/spool/rsyslog"):
        Path(name).mkdir(parents=True, exist_ok=True)
    children, logs = {}, []
    connection = redis.Redis(unix_socket_path="/run/redis/redis.sock", db=4, decode_responses=True,
                             socket_timeout=2, socket_connect_timeout=2)

    def start(name, command):
        log = (root / (name + ".log")).open("wb")
        logs.append(log)
        children[name] = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log,
                                          stderr=subprocess.STDOUT, start_new_session=True)

    wait = partial(wait_for, children=children, retry_errors=(OSError, redis.exceptions.RedisError))

    def states():
        if not Path("/run/supervisor.sock").exists():
            return {}
        return {item["name"]: item for item in runtime_smoke.supervisor_processes()}

    try:
        start("redis", ["/probe/services/usr/lib/x86_64-linux-gnu/ld-linux-x86-64.so.2",
                        "--library-path", "/probe/services/usr/lib/x86_64-linux-gnu",
                        "/probe/services/usr/bin/redis-server", "--bind", "127.0.0.1", "--port", "6379",
                        "--unixsocket", "/run/redis/redis.sock", "--unixsocketperm", "700",
                        "--notify-keyspace-events", "KEA", "--save", "", "--appendonly", "no"])
        wait(connection.ping)
        connection.set("CONFIG_DB_INITIALIZED", "1")
        connection.hset("FEATURE|p4rt", mapping={"state": "enabled", "auto_restart": "enabled"})
        connection.hset("NODE_CFG|integrated_circuit0", mapping={"node-id": "1"})
        connection.hset("P4RT|p4rt_app", mapping={"port": "9559", "use_genetlink": "false",
                                                 "use_port_ids": "false", "p4rt_unix_socket": "/run/p4rt.sock"})
        require_startup_rejection(["/usr/bin/p4rt.sh"], "P4Runtime requires TLS credentials")
        connection.hset("P4RT|certs", mapping={"server_crt": "/probe/tls/server.crt",
                                               "server_key": "/probe/tls/server.key",
                                               "ca_crt": "/probe/tls/ca.crt"})
        start("supervisor", ["/usr/local/bin/supervisord"])

        def ready():
            current = states()
            dependency = current.get("dependent-startup", {})
            startup = current.get("start", {})
            started = startup.get("statename") == "EXITED" and startup.get("exitstatus") == 0
            ordered = dependency.get("statename") == "RUNNING" or (
                dependency.get("statename") == "EXITED" and dependency.get("exitstatus") == 0)
            running = all(current.get(name, {}).get("statename") == "RUNNING" for name in
                          ("p4rt", "rsyslogd", "supervisor-proc-exit-listener"))
            return current if started and ordered and running else None

        before = wait(ready)
        require(Path("/var/sonic/config_status").read_text() == "# Config files managed by sonic-config-engine\n",
                "original start.sh did not create its configuration marker")
        pid = before["p4rt"]["pid"]
        argv = Path("/proc") / str(pid) / "cmdline"
        command = wait(lambda: p4rt_executed(argv))
        for value in (b"/usr/local/bin/p4rt", b"--p4rt_grpc_port=9559", b"--use_genetlink=false",
                      b"--p4rt_unix_socket=/run/p4rt.sock", b"--server_certificate_file=/probe/tls/server.crt",
                      b"--server_key_file=/probe/tls/server.key", b"--ca_certificate_file=/probe/tls/ca.crt"):
            require(value in command, "p4rt.sh did not render the ConfigDB setting: " + value.decode())
        require(b"--use_insecure_server_credentials" not in command, "P4RT launcher opted into plaintext")
        require(wait(lambda: negotiate_tls("client")) == "h2", "P4Runtime TLS endpoint did not negotiate HTTP/2")
        for identity in (None, "untrusted"):
            try:
                negotiate_tls(identity)
            except (ssl.SSLError, ConnectionError):
                pass
            else:
                raise AssertionError("P4Runtime TLS accepted a client without a trusted certificate")

        wait(lambda: Path("/run/p4rt.sock").exists())
        client = ["/usr/local/bin/p4rt_set_forwarding_pipeline", "--p4rt_server_address=unix:/run/p4rt.sock",
                  "--p4rt_device_id=1", "--use_insecure_credentials", "--default_fbr_p4info"]
        # VERIFY exercises controller arbitration and real server-side P4Info
        # validation without programming an absent ASIC/Orchagent peer.
        verified = subprocess.run([*client, "--forwarding_action=VERIFY"],
                                  text=True, capture_output=True, timeout=60)
        require(verified.returncode == 0 and "Completed successfully." in verified.stdout,
                "installed P4Runtime VERIFY failed: " + verified.stdout + verified.stderr)
        rejected = subprocess.run([*client, "--forwarding_action=VERIFY_AND_SAVE"],
                                  text=True, capture_output=True, timeout=60)
        require(rejected.returncode == 12 and "UNIMPLEMENTED" in rejected.stdout + rejected.stderr,
                "installed P4Runtime did not reject the unsupported operation")
        after = ready()
        require(after and after["p4rt"]["pid"] == pid, "P4Runtime requests disrupted the installed daemon")
        print(json.dumps({"status": "passed", "architecture": "amd64", "source_elf_count": len(native),
                          "loader_checks": len(probe["loader_checks"]),
                          "debug_checks": len(probe["debug_pairs"]),
                          "debug_tool_checks": len(probe["commands"]),
                          "build_id_debug_checks": len(p4rt_pairs), "supervisor_states": {
                              name: item["statename"] for name, item in after.items()},
                          "p4runtime_verify": "passed", "p4runtime_unsupported_action": "rejected",
                          "configdb_rendered_startup": True,
                          "limits": "Software startup, arbitration and P4Info validation; no ASIC or forwarding claim"}))
    except Exception as error:
        diagnostics = {path.name: path.read_text(errors="replace")[-12000:] for path in root.glob("*.log")}
        raise AssertionError(str(error) + "\n" + json.dumps(diagnostics)) from error
    finally:
        connection.close()
        for process in reversed(list(children.values())):
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)
        for process in children.values():
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
        for log in logs:
            log.close()


if __name__ == "__main__":
    main()
