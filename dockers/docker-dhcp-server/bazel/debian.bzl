"""Independent import of the DHCP server lock at the shared Debian snapshots."""

load("@rules_distroless//apt:extensions.bzl", _apt = "apt")

apt = _apt
