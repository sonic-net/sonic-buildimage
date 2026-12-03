#!/usr/bin/env bash
# Publish the direct Bazel installer's KVM artifacts under Azure's existing names.
set -euo pipefail

vs=//tools/bazel/image/vs
identity=target/bazel-inputs/vs-build-identity.json

if [[ ${1:-} != --worker ]]; then
    cache_dir=${XDG_CACHE_HOME:-$HOME/.cache}/sonic-azure-vs
    mkdir -p "$cache_dir"
    python3 tools/bazel/ci/vs_build_identity.py "$identity"
    source ./functions.sh
    SONIC_IMAGE_VERSION=${SONIC_IMAGE_VERSION:-$(sonic_get_version)}
    export SONIC_IMAGE_VERSION
    image=$(docker build -q - < tools/bazel/ci/azure-vs.Dockerfile | tail -1)
    uid=$(id -u)
    gid=$(id -g)
    # The utilities generator uses bubblewrap to mount only its declared inputs.
    # Start the worker in a user namespace where root maps to the Azure agent.
    # Linux requires SETFCAP when bubblewrap maps that root into its own namespace.
    # Bazel expands ~ using the mapped root account's home. Mount the Azure
    # cache there so Bazel and Bazelisk resolve the same writable directory.
    runner=(--rm --entrypoint /usr/bin/unshare --cap-drop=ALL
            --cap-add=SETUID --cap-add=SETGID --cap-add=SETFCAP --cap-add=SYS_ADMIN
            --security-opt=no-new-privileges --security-opt seccomp=unconfined
            --security-opt apparmor=unconfined --security-opt systempaths=unconfined
            -e "USER=${USER:-$uid}" -e HOME=/root
            --volume "$cache_dir:/root" --volume "$PWD:/workspace" --workdir /workspace)
    mapping=(--user "--map-users=0:$uid:1" "--map-groups=0:$gid:1" --setuid=0 --setgid=0)
    worker=(bash "$0" --worker "$@")
    if [[ -c /dev/kvm ]]; then
        runner+=(--device=/dev/kvm)
        kvm_gid=$(stat -c %g /dev/kvm)
        if [[ $kvm_gid != "$gid" ]]; then
            mapping+=("--map-groups=1:$kvm_gid:1" --setgroups=allow)
            worker=(/usr/bin/setpriv --groups=1 "${worker[@]}")
        fi
    fi
    for option in SONIC_IMAGE_VERSION BUILD_NUMBER ENABLE_FIPS INCLUDE_DHCP_SERVER \
                  BUILD_MULTIASIC_KVM ENABLE_SBOM SBOM_FORMAT SBOM_STRICT ENABLE_SOURCE_ARCHIVE; do
        runner+=(--env "$option")
    done
    exec docker run "${runner[@]}" "$image" "${mapping[@]}" -- "${worker[@]}"
fi
shift

debug=false
kubernetes=false
vhdx=false
for product in "$@"; do
    case "$product" in
        --debug) debug=true ;;
        --kubernetes) kubernetes=true ;;
        --vhdx) vhdx=true ;;
        *) echo "Unknown VS disk option: $product" >&2; exit 2 ;;
    esac
done

work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
python3 -S tools/bazel/ci/source_mirrors.py --output "$work/mirrors.cfg"
options=(--config=syncd-dash "--downloader_config=$work/mirrors.cfg"
         "--$vs:build_identity=//:$identity" "--//tools/bazel/oci:image_version=$SONIC_IMAGE_VERSION")
[[ ${ENABLE_FIPS:-n} != y ]] || options+=("--$vs:enable_fips=true")
[[ ${INCLUDE_DHCP_SERVER:-n} != y ]] || options+=("--$vs:include_dhcp_server=true")

stage() {
    # Use a sibling temporary so a failed copy never leaves a partial public disk.
    local staged
    staged=$(mktemp "target/.$(basename "$2").XXXXXX")
    cp --reflink=auto -- "$1" "$staged"
    chmod 0644 "$staged"
    mv -f -- "$staged" "target/$2"
}

build_profile() {
    local profile=$1
    local -a flags=("${options[@]}") products=() labels=()
    local primary=sonic-vs.img.gz
    case "$profile" in
        runtime)
            products=(sonic-vs.img.gz sonic-vs.img-uefi.img.gz sonic-vs.bin)
            [[ ${BUILD_MULTIASIC_KVM:-n} != y ]] || products+=(sonic-4asic-vs.img.gz sonic-6asic-vs.img.gz)
            "$vhdx" && products+=(sonic-vs.vhdx)
            labels+=("$vs:uefi_vars") ;;
        debug)
            flags+=("--$vs:variant=debug")
            products=(sonic-vs.img.gz)
            primary=sonic-vs-dbg.img.gz ;;
        kubernetes)
            flags+=("--$vs:include_kubernetes_master=true")
            products=(sonic-vs-k8s.vhdx.gz)
            primary=sonic-vs-k8s.vhdx.gz ;;
    esac
    local file
    for file in "${products[@]}"; do labels+=("$vs:$file"); done
    labels+=("$vs:disk_scan_inputs" "$vs:squashfs")
    bazel build "${flags[@]}" "${labels[@]}"
    local bin=bazel-bin/tools/bazel/image/vs
    for file in "${products[@]}"; do
        if [[ $file == sonic-vs.img.gz ]]; then stage "$bin/$file" "$primary"
        else stage "$bin/$file" "$file"; fi
    done
    local -a companion=()
    if [[ $profile == runtime ]]; then
        companion=(--companion target/sonic-vs.bin "$vs:sonic-vs.bin")
        stage "$bin/sonic-vs.img-uefi_vars.fd" sonic-vs.img-uefi_vars.fd
    fi
    local execroot
    execroot=$(bazel info execution_root)
    python3 tools/bazel/ci/vs_disk_metadata.py --disk "target/$primary" \
        --store "$bin/docker_store.inputs.json" --execroot "$execroot" \
        --catalog tools/bazel/image/vs/metadata/containers.json --squashfs "$bin/sonic-vs.squashfs" \
        --unsquashfs /usr/bin/unsquashfs --bazel-target "$vs:${products[0]}" "${companion[@]}"
    if [[ ${ENABLE_SOURCE_ARCHIVE:-n} == y ]]; then
        bazel cquery "${flags[@]}" --notool_deps --output=files "kind('source file', deps($vs:sonic-vs.bin))" |
            python3 tools/bazel/ci/vs_analysis_sources.py "$execroot" target/sonic-buildimage-source/bazel
    fi
}

if "$debug"; then build_profile debug; fi
if "$kubernetes"; then build_profile kubernetes; fi
build_profile runtime
