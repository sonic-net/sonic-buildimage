# Use the same Trixie userspace as the native VS installer acceptance job.
FROM debian:trixie-20260918@sha256:9cc080028c43b27d2074d63a5f9caf7166d731494965616c1a6d2827a004585c
RUN apt-get update && apt-get install -y --no-install-recommends \
    autoconf automake binutils binutils-gold build-essential busybox ca-certificates \
    curl file git libtool patch pkg-config python3 squashfs-tools tar unzip util-linux wget zstd \
    && rm -rf /var/lib/apt/lists/*
# Match the Bazelisk version already used by the Make build. .bazelversion pins Bazel.
RUN curl -fsSL --retry 3 -o /usr/local/bin/bazel \
        https://github.com/bazelbuild/bazelisk/releases/download/v1.30.0/bazelisk-linux-amd64 \
    && echo "a248ae2b2b62b5baebb748f6fba7203bff1a27e5d01b55399a8406744cb539e8  /usr/local/bin/bazel" | sha256sum -c - \
    && chmod 0755 /usr/local/bin/bazel
