"""Import the optional Kubernetes Debian collection independently of the VS host."""

load("@rules_distroless//apt:extensions.bzl", _apt = "apt")

apt = _apt
