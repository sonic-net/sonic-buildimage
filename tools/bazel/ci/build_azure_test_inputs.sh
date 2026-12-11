#!/usr/bin/env bash
# Build the testbed's neighbor containers or VPP DUT with their native platform recipes.
set -euo pipefail

test "$(git rev-parse HEAD)" = "${GITHUB_SHA:?}"
options=(
    USERNAME=admin ENABLE_SBOM=y ENABLE_SOURCE_ARCHIVE=y ENABLE_FIPS=y
    "SONIC_BUILDER_EXTRA_CMDLINE=--label ${SONIC_CI_CONTAINER_LABEL:?}"
)

case "${1:-}" in
    vs)
        test "$(cat .platform)" = vs
        test "$(cat .arch)" = amd64
        # cSONiC uses the Bookworm non-DASH sairedis profile. Make's cache
        # skips restoring derived packages when all filenames already exist.
        # The VS disk and its validation artifacts have already been published.
        rm -f -- target/debs/bookworm/libsairedis_*.deb
        options+=(INCLUDE_PTF=y INCLUDE_DHCP_SERVER=y BUILD_MULTIASIC_KVM=y)
        images=(target/docker-sonic-vs.gz target/docker-ptf.gz)
        make "${options[@]}" "${images[@]}"
        ;;
    vpp)
        # Configure a fresh checkout. The top-level Makefile enters Bookworm and
        # Trixie slaves and picks up the pinned platform/vpp rules and packages.
        make "${options[@]}" configure PLATFORM=vpp PLATFORM_ARCH=amd64
        test "$(cat .platform)" = vpp
        test "$(cat .arch)" = amd64
        # The VPP installer is built with Make, so a fresh runner may have no
        # Bazel binary yet. Use the configured slave's Bazelisk and cache mount.
        export BAZELISK_HOME="${SONIC_BAZEL_CACHE_SOURCE:?}/bazelisk"
        if [[ ${BAZEL:-bazel} == bazel ]]; then
            bazel_sha=$(python3 -c 'from tools.bazel.ci.vs_host_base import BAZEL_DIGEST; print(BAZEL_DIGEST)')
            make "${options[@]}" -f Makefile.work BLDENV=trixie sonic-slave-run \
                "SONIC_RUN_CMDS=BAZELISK_VERIFY_SHA256=$bazel_sha bazel --version"
            BAZEL=$(python3 -c 'from tools.bazel.ci.vs_host_base import bazel_binary; print(bazel_binary())')
            export BAZEL
        fi
        make "${options[@]}" target/sonic-vpp.bin
        test -s target/sonic-vpp.bin
        sha256sum target/sonic-vpp.bin > target/sonic-vpp.bin.sha256
        # Make builds the platform installer in its slave. Boot the disk on the runner.
        python3 -B -m tools.bazel.ci.build_vs_test_disks --vpp --try-runner-kvm-group
        sha256sum --check target/sonic-vpp.bin.sha256
        images=(target/sonic-vpp.img.gz)
        ;;
    *)
        echo 'Usage: build_azure_test_inputs.sh {vs|vpp}' >&2
        exit 2
        ;;
esac

test "$(git rev-parse HEAD)" = "$GITHUB_SHA"
for image in "${images[@]}"; do
    [[ -s "$image" && ! -L "$image" ]]
    gzip --test "$image"
done
