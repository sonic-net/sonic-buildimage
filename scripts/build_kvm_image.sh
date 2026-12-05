#!/bin/bash -e

login_password=$PASSWD
unset PASSWD
set -x

#  Copyright (C) 2014 Curt Brune <curt@cumulusnetworks.com>
#
#  SPDX-License-Identifier:     GPL-2.0

MEM=16384
DISK=$1
ONIE_RECOVERY_ISO=$2
INSTALLER=$3
DISK_SIZE=$4
BOOT_FIRMWARE=$5

INSTALLER_DISK="./sonic-installer.img"

# VM will listen on telnet port $KVM_PORT
KVM_PORT=9000

on_exit()
{
    rm -f $kvm_log
}

on_error()
{
    netstat -antp
    ps aux
    echo "============= kvm_log =============="
    cat $kvm_log
}

create_disk()
{
    echo "Creating SONiC kvm disk : $DISK of size $DISK_SIZE GB"
	qemu-img create -f qcow2 $DISK ${DISK_SIZE}G
}

prepare_installer_disk()
(
    local installer_bytes installer_mib disk_mib tmpdir
    installer_bytes=$(stat -L -c '%s' -- "$INSTALLER")
    installer_mib=$(( (installer_bytes + 1048575) / 1048576 ))
    # Allow room for ext2 metadata and reserved blocks.
    disk_mib=$(( installer_mib + (installer_mib + 4) / 5 + 128 ))
    if (( disk_mib < 6144 )); then
        disk_mib=6144
    fi
    echo "Installer: ${installer_mib} MiB; installer disk: ${disk_mib} MiB"
    tmpdir=$(mktemp -d)
    trap 'rm -rf -- "$tmpdir"' EXIT
    # Match the ext2 root directory instead of mktemp's private mode.
    chmod 0755 "$tmpdir"
    cp --reflink=auto -- "$INSTALLER" "$tmpdir/onie-installer.bin"

    fallocate -l "${disk_mib}M" "$INSTALLER_DISK"
    # Populate directly so this step does not require a host loop device.
    mkfs.ext2 -d "$tmpdir" "$INSTALLER_DISK"
)

wait_kvm_ready()
{
    local count=30
    local waiting_in_seconds=2.0
    for ((i=1; i<=$count; i++)); do
        sleep $waiting_in_seconds
        echo "$(date) [$i/$count] waiting for the port $KVM_PORT ready"
        if netstat -l | grep -q ":$KVM_PORT"; then
          break
        fi
    done
}

apt-get install -y net-tools
create_disk
prepare_installer_disk

echo "Prepare memory for KVM build: $vs_build_prepare_mem"
mount proc /proc -t proc || true
free -m
if [[ "$vs_build_prepare_mem" == "yes" ]]; then
    # Force o.s. to drop cache and compact memory so that KVM can get 2G memory
    bash -c 'echo 1 > /proc/sys/vm/drop_caches'
    # Not all kernels support compact_memory
    if [[ -w '/proc/sys/vm/compact_memory' ]]
    then
        bash -c 'echo 1 > /proc/sys/vm/compact_memory'
    fi
    free -m
fi

kvm_log=$(mktemp)
trap on_exit EXIT
trap on_error ERR

echo "Installing SONiC"


if [[ "$BOOT_FIRMWARE" == "UEFI" ]]; then
    efi_vars=${DISK%.img}_vars.fd
    cp /usr/share/OVMF/OVMF_VARS_4M.fd $efi_vars
    uefi_options="-drive if=pflash,format=raw,readonly=on,file=/usr/share/OVMF/OVMF_CODE_4M.secboot.fd -drive if=pflash,format=raw,file=$efi_vars"
fi

/usr/bin/kvm -m $MEM \
    -machine "q35,smm=on" \
    -name "onie" \
    -boot "order=cd,once=d" -cdrom "$ONIE_RECOVERY_ISO" \
    ${uefi_options} \
    -device virtio-net,netdev=onienet \
    -netdev user,id=onienet \
    -nographic \
    -drive file=$DISK,media=disk,if=virtio,index=0 \
    -drive file=$INSTALLER_DISK,if=virtio,index=1 \
    -serial telnet:127.0.0.1:$KVM_PORT,server > $kvm_log 2>&1 &

kvm_pid=$!

wait_kvm_ready

[ -d "/proc/$kvm_pid" ] || {
        echo "ERROR: kvm died."
        cat $kvm_log
        exit 1
}

echo "to kill kvm:  sudo kill $kvm_pid"

./install_sonic.py

kill $kvm_pid

if [ -n "${SONIC_IMAGE_TIMING_FILE:-}" ]; then
    python3 ./scripts/image_timing.py switch boot-checks "${SONIC_IMAGE_TIMING_CONTEXT:-}" 2>/dev/null || true
fi
echo "Booting up SONiC"

/usr/bin/kvm -m $MEM \
    -machine "q35,smm=on" \
    -name "onie" \
    ${uefi_options} \
    -device virtio-net,netdev=onienet \
    -netdev user,id=onienet,hostfwd=:0.0.0.0:3041-:22 \
    -nographic \
    -snapshot \
    -drive file=$DISK,media=disk,if=virtio,index=0 \
    -serial telnet:127.0.0.1:$KVM_PORT,server > $kvm_log 2>&1 &

kvm_pid=$!

wait_kvm_ready

[ -d "/proc/$kvm_pid" ] || {
        echo "ERROR: kvm died."
        cat $kvm_log
        exit 1
}

echo "to kill kvm:  sudo kill $kvm_pid"

set +x
SONIC_PASSWORD="$login_password" ./check_install.py -u "$SONIC_USERNAME" -p "$KVM_PORT"
unset login_password
set -x

kill $kvm_pid

if [[ "$BOOT_FIRMWARE" == "UEFI" ]]; then
    # Only handling the simpler developer signing mode here. If using
    # production signing mode for secure boot, then the secure-boot-enabled
    # UEFI variable file will not be created.
    if [[ ${sonic_su_mode} = "dev" ]]; then
        tmpdir=$(mktemp -d)
        for i in PK KEK; do
            openssl req -new -x509 -newkey rsa:4096 -subj "/CN=SONiC ${i} certificate/" -keyout "${tmpdir}/${i}.key" -out "${tmpdir}/${i}.crt" -days 3 -noenc -sha512 
        done
        sb_efi_vars=${efi_vars%vars.fd}sb-vars.fd
        virt-fw-vars --input "${efi_vars}" --set-pk 8c7f3d10-9b67-4e17-8d8a-73e6f9725b1d "${tmpdir}/PK.crt" --add-kek 8c7f3d10-9b67-4e17-8d8a-73e6f9725b1d "${tmpdir}/KEK.crt" --add-db d719b2cb-3d3a-4596-a3bc-dad00e67656f "${sonic_su_signing_cert}" --secure-boot --output "${sb_efi_vars}"
    fi
fi

if [ -n "${SONIC_IMAGE_TIMING_FILE:-}" ]; then
    python3 ./scripts/image_timing.py switch assembly "${SONIC_IMAGE_TIMING_CONTEXT:-}" 2>/dev/null || true
fi

exit 0
