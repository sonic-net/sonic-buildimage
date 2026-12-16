#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
pipeline="${repo_root}/.azure-pipelines/azure-pipelines-build.yml"

else_block="$({
    awk '
        /elif \[ \$\(GROUP_NAME\) == alpinevs \]; then/ { seen_alpine = 1; next }
        seen_alpine && /^[[:space:]]*else[[:space:]]*$/ { in_else = 1; next }
        in_else && /^[[:space:]]*fi[[:space:]]*$/ && /^          fi$/ { exit }
        in_else { print }
    ' "${pipeline}"
})"

line_of() {
    grep -Fn "$1" <<< "${else_block}" | head -n1 | cut -d: -f1
}

docker_rpc_line="$(line_of 'if [ $(docker_syncd_rpc_image) == yes ]; then')"
syncd_rpc_line="$(line_of 'if [ $(syncd_rpc_image) == yes ]; then')"
cleanup_line="$(line_of 'if [ $(docker_syncd_rpc_image) == yes ] || [ $(syncd_rpc_image) == yes ]; then')"
dbg_line="$(line_of 'if [ $(dbg_image) == yes ]; then')"
swi_line="$(line_of 'if [ $(swi_image) == yes ]; then')"
bin_line="$(line_of 'make $BUILD_OPTIONS target/sonic-$(GROUP_NAME).bin')"

for v in docker_rpc_line syncd_rpc_line cleanup_line dbg_line swi_line bin_line; do
    if [[ -z "${!v}" ]]; then
        echo "Missing expected statement for ${v}" >&2
        exit 1
    fi
done

if ! (( docker_rpc_line < syncd_rpc_line && syncd_rpc_line < cleanup_line && cleanup_line < dbg_line && dbg_line < swi_line && swi_line < bin_line )); then
    echo "Unexpected build order in hardware else-block: docker_rpc=${docker_rpc_line}, syncd_rpc=${syncd_rpc_line}, cleanup=${cleanup_line}, dbg=${dbg_line}, swi=${swi_line}, bin=${bin_line}" >&2
    exit 1
fi

syncd_rpc_block="$({
    awk '
        index($0, "if [ $(syncd_rpc_image) == yes ]; then") { in_block = 1 }
        in_block { print }
        in_block && /^[[:space:]]*fi[[:space:]]*$/ { exit }
    ' <<< "${else_block}"
})"

if ! grep -Fq 'pushd ./src/sonic-sairedis/SAI' <<< "${syncd_rpc_block}" || ! grep -Fq 'git stash' <<< "${syncd_rpc_block}"; then
    echo "syncd_rpc_image block is missing SAI git stash cleanup" >&2
    exit 1
fi

cleanup_body="$({
    awk '
        index($0, "if [ $(docker_syncd_rpc_image) == yes ] || [ $(syncd_rpc_image) == yes ]; then") { in_block = 1; next }
        in_block && /^[[:space:]]*fi[[:space:]]*$/ { exit }
        in_block { print }
    ' <<< "${else_block}"
})"

tmpdir="$(mktemp -d)"
trap 'rm -rf "${tmpdir}"' EXIT

mkdir -p "${tmpdir}/target/debs/trixie" \
         "${tmpdir}/target/debs/bookworm" \
         "${tmpdir}/target/versions/dockers/docker-syncd-brcm" \
         "${tmpdir}/target/versions/dockers/docker-syncd-brcm-rpc" \
         "${tmpdir}/target/versions/dockers/docker-syncd-dnx" \
         "${tmpdir}/target/versions/dockers/docker-syncd-dnx-rpc" \
         "${tmpdir}/target/versions/dockers/docker-syncd-mlnx" \
         "${tmpdir}/target/versions/dockers/docker-syncd-mlnx-rpc" \
         "${tmpdir}/target/versions/dockers/docker-gbsyncd-broncos"

touch \
    "${tmpdir}/target/debs/trixie/syncd_1.0.0_amd64.deb" \
    "${tmpdir}/target/debs/trixie/syncd-dbgsym_1.0.0_amd64.deb" \
    "${tmpdir}/target/debs/bookworm/syncd_1.0.0_amd64.deb" \
    "${tmpdir}/target/debs/trixie/syncd-rpc_1.0.0_amd64.deb" \
    "${tmpdir}/target/debs/trixie/syncd-rpc-dbgsym_1.0.0_amd64.deb" \
    "${tmpdir}/target/debs/trixie/libsairedis_1.0.0_amd64.deb" \
    "${tmpdir}/target/docker-syncd-brcm.gz" \
    "${tmpdir}/target/docker-syncd-dnx.gz" \
    "${tmpdir}/target/docker-syncd-mlnx.gz" \
    "${tmpdir}/target/docker-gbsyncd-broncos.gz" \
    "${tmpdir}/target/docker-syncd-brcm-rpc.gz" \
    "${tmpdir}/target/docker-syncd-brcm-dnx-rpc.gz" \
    "${tmpdir}/target/docker-syncd-mlnx-rpc.gz" \
    "${tmpdir}/target/sonic-mellanox-rpc.bin"

(
    cd "${tmpdir}"
    eval "${cleanup_body}"
)

for removed in \
    "target/debs/trixie/syncd_1.0.0_amd64.deb" \
    "target/debs/trixie/syncd-dbgsym_1.0.0_amd64.deb" \
    "target/debs/bookworm/syncd_1.0.0_amd64.deb" \
    "target/docker-syncd-brcm.gz" \
    "target/docker-syncd-dnx.gz" \
    "target/docker-syncd-mlnx.gz" \
    "target/docker-gbsyncd-broncos.gz" \
    "target/versions/dockers/docker-syncd-brcm" \
    "target/versions/dockers/docker-syncd-dnx" \
    "target/versions/dockers/docker-syncd-mlnx" \
    "target/versions/dockers/docker-gbsyncd-broncos"
do
    if [[ -e "${tmpdir}/${removed}" ]]; then
        echo "RPC cleanup failed to remove ${removed}" >&2
        exit 1
    fi
done

for kept in \
    "target/debs/trixie/syncd-rpc_1.0.0_amd64.deb" \
    "target/debs/trixie/syncd-rpc-dbgsym_1.0.0_amd64.deb" \
    "target/debs/trixie/libsairedis_1.0.0_amd64.deb" \
    "target/docker-syncd-brcm-rpc.gz" \
    "target/docker-syncd-brcm-dnx-rpc.gz" \
    "target/docker-syncd-mlnx-rpc.gz" \
    "target/sonic-mellanox-rpc.bin" \
    "target/versions/dockers/docker-syncd-brcm-rpc" \
    "target/versions/dockers/docker-syncd-dnx-rpc" \
    "target/versions/dockers/docker-syncd-mlnx-rpc"
do
    if [[ ! -e "${tmpdir}/${kept}" ]]; then
        echo "RPC cleanup unexpectedly removed ${kept}" >&2
        exit 1
    fi
done
