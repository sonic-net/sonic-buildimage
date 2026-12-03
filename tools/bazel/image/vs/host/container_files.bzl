"""Host-side commands and Monit configuration shipped by installed VS containers."""

load("@tar.bzl//tar:tar.bzl", "tar")

def _commands(names):
    return [(name, "usr/bin/" + name, "0755") for name in names]

def _monit(name):
    return [(name, "etc/monit/conf.d/" + name, "0644")]

# Source names are relative to the owning container's base_image_files/. The
# Make installer copies these after installing packages (including swssloglevel).
_FILES = {
    "docker-database": _commands(["redis-cli"]),
    "docker-fpm-frr": _commands(["vtysh", "rvtysh", "TSA", "TSB", "TSC", "TS", "platform_utils", "idf_isolation", "prefix_list"]),
    "docker-lldp": _commands(["lldpctl", "lldpcli"]),
    "docker-nat": [("natctl", "usr/bin/natctl", "0644")],
    "docker-orchagent": _commands(["swssloglevel"]),
    "docker-platform-monitor": [
        ("cmd_wrapper", "usr/bin/sensors", "0755"),
        ("cmd_wrapper", "usr/sbin/iSmart", "0755"),
        ("cmd_wrapper", "usr/sbin/SmartCmd", "0755"),
    ],
    "docker-sflow": _commands(["psample", "sflowtool"]),
    "docker-snmp": _monit("monit_snmp"),
    "docker-sonic-bmp": _monit("monit_bmp"),
    "docker-sonic-gnmi": _monit("monit_gnmi"),
    "docker-sonic-mgmt-framework": _commands(["sonic-cli"]),
    "docker-sonic-otel": _monit("monit_otel"),
    "docker-teamd": _commands(["teamdctl"]),
}

def container_host_file_archives():
    """Create a small host overlay from each owner's checked-in files."""
    sources = []
    for owner, records in _FILES.items():
        prefix = "//dockers/%s:base_image_files/" % owner
        archive_sources = sorted({prefix + source: True for source, _, _ in records}.keys())
        sources.extend(archive_sources)
        tar(
            name = owner + "_host_files",
            srcs = archive_sources,
            mtree = [
                "./%s type=file uid=0 gid=0 mode=%s time=0 content=$(location %s%s)" % (dest, mode, prefix, source)
                for source, dest, mode in records
            ],
        )

    native.filegroup(name = "container_file_sources", srcs = sources, testonly = True)

def selected_container_host_files(images):
    """Debug images reuse their runtime owner's files, just like the Make installer."""
    return ["//tools/bazel/image/vs/host:%s_host_files" % owner for owner in images if owner in _FILES]
