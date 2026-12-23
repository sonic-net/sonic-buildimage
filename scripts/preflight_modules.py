#!/usr/bin/env python3
"""Pre-flight check for host kernel modules the SONiC build container needs.

The slave container runs its own dockerd, and the slave image selects
iptables-legacy (sonic-slave-*/Dockerfile.j2). A container shares the host
kernel, so that dockerd needs the legacy xtables modules in the *host* kernel.
Hosts that only load nf_tables (newer distributions) fail late, in docker-start,
with "Table does not exist", after the slave image has already been built.

Each module is reported as one of:
  loaded     loaded now, or built into the kernel
  available  shipped for the running kernel but not loaded: fine, the build mounts
             /lib/modules/<release> into the slave and its iptables runs modprobe itself
  missing    not present for the running kernel: it needs a different kernel
  unknown    /lib/modules/<release> is missing, so nothing can be checked;
             usually a kernel upgrade without a reboot

Standard library only; run it with ``python3 -I``.
"""

import argparse
import os
import sys

# Evidence: a build on a host without these failed in docker-start with
# "Table does not exist" and succeeded once they were loaded.
#
# What loads them, measured with a privileged container whose iptables is legacy:
#   - ip_tables is the module that serves the iptables socket calls, so the kernel
#     cannot autoload it on demand. If it is absent the container's iptables runs
#     modprobe itself, which only works when the host's /lib/modules/<release> is visible
#     in the container (Makefile.work mounts it). Tested on Arch 7.3 and Ubuntu 24.04
#     (6.8): both fail with "Table does not exist" without the mount and ip_tables.
#   - iptable_nat and iptable_filter are autoloaded by the kernel once ip_tables is
#     loaded. Hosted CI agents (7.0.0-azure) have ip_tables loaded at boot and
#     iptable_nat/iptable_filter unloaded, and the build passes, so "available but
#     not loaded" is not a failure.
# They stay in the list so that a kernel which does not provide them is caught.
REQUIRED = ["ip_tables", "iptable_nat", "iptable_filter"]

# Deliberately NOT checked, with the reason:
#   ip6_tables, ip6table_nat, ip6table_filter
#       A full build succeeded with ip6table_nat and ip6table_filter unloaded, and a
#       kernel trace of the build (the `module` trace events, which include
#       module_get for already-loaded modules) shows no use of them. The build's dockerd runs with stock Debian defaults, which do not
#       enable IPv6 in Docker. This says nothing about IPv6 support in the SONiC image.
#   xt_addrtype, xt_conntrack, xt_MASQUERADE, nf_nat, ip_set
#       The trace shows the build's dockerd using them while it sets up bridge
#       networking, but they were already loaded on the machine that was traced, so
#       it is untested whether the build needs them preloaded. The assumption is that
#       Docker's iptables rules cause the kernel to auto-load them on a host that does
#       not preload them. A clean-room run on a distro that preloads nothing would
#       confirm or refute that.

LOADED, AVAILABLE, MISSING, UNKNOWN = "loaded", "available", "missing", "unknown"


def normalise(name):
    return name.replace("-", "_")


def module_name(path):
    """kernel/net/ipv4/netfilter/ip_tables.ko.zst -> ip_tables"""
    base = os.path.basename(path.strip())
    return normalise(base.split(".ko")[0])


def read_lines(path):
    try:
        with open(path) as f:
            return f.read().splitlines()
    except OSError:
        return None


def module_states(required, release, root="/"):
    """Return {module: state}. root only exists so tests can use a fake tree."""
    def p(*parts):
        return os.path.join(root, *[x.lstrip("/") for x in parts])

    proc = read_lines(p("proc/modules")) or []
    loaded = {normalise(line.split()[0]) for line in proc if line.strip()}
    libdir = p("lib/modules", release)
    builtin = read_lines(os.path.join(libdir, "modules.builtin"))
    dep = read_lines(os.path.join(libdir, "modules.dep"))
    builtin_names = {module_name(l) for l in builtin or []}
    dep_names = {module_name(l.split(":", 1)[0]) for l in dep or []}
    have_tree = os.path.isdir(libdir)

    states = {}
    for m in required:
        if m in loaded or os.path.isdir(p("sys/module", m)) or m in builtin_names:
            states[m] = LOADED
        elif not have_tree:
            states[m] = UNKNOWN
        elif m in dep_names:
            states[m] = AVAILABLE
        else:
            states[m] = MISSING
    return states


def report(states, release):
    print("Kernel modules shared with the build container (kernel %s):" % release)
    for m, s in states.items():
        print("  %-16s %s" % (m, s if s in (LOADED, AVAILABLE) else s.upper()))
    bad = {m: s for m, s in states.items() if s not in (LOADED, AVAILABLE)}
    if not bad:
        return True

    print("\nThe slave container's dockerd uses legacy iptables, which needs these modules in the")
    print("host kernel. Without them the build fails in docker-start with 'Table does not exist'.")
    gone = [m for m, s in bad.items() if s == MISSING]
    if gone:
        print("\nNot provided by this kernel: %s" % " ".join(gone))
        print("It was built without legacy iptables (xtables) support. Boot or install a kernel that has it.")
    unknown = [m for m, s in bad.items() if s == UNKNOWN]
    if unknown:
        print("\n/lib/modules/%s does not exist, so %s cannot be checked or loaded." % (release, " ".join(unknown)))
        print("The kernel was probably upgraded since boot. Reboot, then run the build again.")
    print("\nTo run the build anyway:  SONIC_SKIP_PREFLIGHT=y make ...   (skip all pre-build checks)")
    print("                          SONIC_PREFLIGHT_WARN_ONLY=y make ...   (report, but do not stop)")
    return False


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--warn-only", action="store_true", help="report a problem but exit 0")
    ap.add_argument("--root", default="/", help=argparse.SUPPRESS)
    ap.add_argument("--release", default=os.uname().release, help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    ok = report(module_states(REQUIRED, a.release, a.root), a.release)
    return 0 if ok or a.warn_only else 1


if __name__ == "__main__":
    sys.exit(main())
