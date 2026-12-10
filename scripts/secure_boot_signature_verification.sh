#!/bin/bash
# This Script is verifying the efi file signature by using sbverify.
# In addition, is verifying that the kernel modules in a directory, and in the .deb packages in a
# directory, contain a signature. With -m, the signature must also verify against a certificate
# in MODULE_CERTS, as the kernel checks it before loading the module.

EFI_FILE=''
KERNEL_MODULES_DIR=''
DEBS_DIR=''
MODULE_CERTS=''
CERT_PEM=''

print_usage() {
    cat <<EOF

$0: Usage
$0 -e <EFI_FILE/EFI_DIR> -c <CERT_PEM> -k <KERNEL_MODULES_DIR> -d <DEBS_DIR> -m <MODULE_CERTS>
Run Example: secure_boot_signature_verification.sh -e shimx64.efi -c pub-key.pem -k fsroot-mellanox
Run Example: secure_boot_signature_verification.sh -e /boot/efi_dir -c pub-key.pem -k fsroot-mellanox

EOF
}

verify_efi(){
    cert_pem=$1
    efi_file=$2
    echo "sbverify --cert $cert_pem $efi_file"
    sbverify --cert $cert_pem $efi_file || {
        echo "sbverify error with $efi_file"
        exit 1
    }
    echo "$efi_file signed OK."
}

# Prints why module $1 fails the check, or nothing.
module_error(){
    local mod=$1 size sig_len tmp
    tail -c 28 "$mod" | cmp -s - <(printf '~Module signature appended~\n') || {
        echo "no signature appended"
        return
    }
    [ -z "$MODULE_CERTS" ] && return
    # [module content][PKCS#7 signature, sig_len bytes][12-byte struct module_signature][28-byte magic]
    size=$(stat -c %s "$mod")
    sig_len=$(tail -c 32 "$mod" | head -c 4 | od -An -tu4 --endian=big | tr -d ' ')
    if [ "$sig_len" -eq 0 ] || [ $((size - 40 - sig_len)) -lt 0 ]; then
        echo "malformed signature"
        return
    fi
    tmp=$(mktemp -d)
    head -c $((size - 40 - sig_len)) "$mod" > $tmp/content
    tail -c $((40 + sig_len)) "$mod" | head -c $sig_len > $tmp/sig
    openssl cms -verify -binary -inform DER -in $tmp/sig -content $tmp/content -certfile "$MODULE_CERTS" \
                -nointern -noverify -out /dev/null 2>/dev/null || echo "signature does not verify against $MODULE_CERTS"
    rm -rf $tmp
}

export -f module_error

# Checks the *.ko files under $1 in parallel, naming them $2<path under $1> in errors. A module
# that isn't reported OK counts as failed.
check_modules(){
    local dir=$1 label=$2 line total ok=0
    total=$(find "$dir" -name "*.ko" -type f | wc -l)
    while read -r line; do
        case "$line" in
            *": OK") ok=$((ok+1)) ;;
            *) echo "Error: kernel module=${label}${line}" ;;
        esac
    done < <(find "$dir" -name "*.ko" -type f -print0 | MODULE_CERTS="$MODULE_CERTS" xargs -0 -r -n 16 -P "$(nproc)" \
                 bash -c 'for mod; do err=$(module_error "$mod"); echo "${mod#$0}: ${err:-OK}"; done' "$dir")
    kernel_modules_cnt=$((kernel_modules_cnt+total))
    kernel_modules_failed=$((kernel_modules_failed+total-ok))
}

while getopts 'e:k:d:m:c:h' flag; do
  case "${flag}" in
    e) EFI_FILE="${OPTARG}" ;;
    k) KERNEL_MODULES_DIR="${OPTARG}" ;;
    d) DEBS_DIR="${OPTARG}" ;;
    m) MODULE_CERTS="${OPTARG}"
       [ -f "$MODULE_CERTS" ] || {
           echo "Error: option '-m' incorrect, file: certificates=$MODULE_CERTS does not exist"
           exit 1
       } ;;
    c) CERT_PEM="${OPTARG}" ;;
    h) print_usage
       exit 1 ;;
  esac
done
if [ $OPTIND -eq 1 ]; then echo "no options were pass"; print_usage; exit 1 ;fi

if [ -d "$EFI_FILE" ];then
    [ -f "$CERT_PEM" ] || {
        echo "Error: option '-c' incorrect, file: certificate=$CERT_PEM does not exist"
        print_usage
        exit 1
    }

    # find all efi files.
    efi_file_list=$(sudo find ${EFI_FILE} -name "*.efi")
    for efi_file in $efi_file_list
    do
        echo "verifying efi_file named: ${efi_file} .."
        verify_efi $CERT_PEM ${efi_file}
    done
    echo "$0: All EFI files SIGNED OK."
fi

if [ -f "$EFI_FILE" ]; then
    [ -f "$CERT_PEM" ] || {
        echo "Error: option '-c' incorrect, file: certificate=$CERT_PEM does not exist"
        print_usage
        exit 1
    }
    verify_efi $CERT_PEM $EFI_FILE
fi

kernel_modules_cnt=0
kernel_modules_failed=0
if [ ! -z "$KERNEL_MODULES_DIR" -a -d "$KERNEL_MODULES_DIR" ]; then
    check_modules "$KERNEL_MODULES_DIR" "$KERNEL_MODULES_DIR"
fi

if [ ! -z "$DEBS_DIR" -a -d "$DEBS_DIR" ]; then
    # Symlinked .debs (e.g. per-platform links into platform/common) are checked via their target.
    while read -r deb; do
        tmp=$(mktemp -d)
        dpkg-deb -x "$deb" $tmp || exit 1
        check_modules $tmp "$deb:"
        rm -rf $tmp
    done < <(find "$DEBS_DIR" -name "*.deb" -type f)
fi

if [ -n "$KERNEL_MODULES_DIR$DEBS_DIR" ]; then
    if [ $kernel_modules_failed -ne 0 ]; then
        echo "$0: Error: $kernel_modules_failed of $kernel_modules_cnt kernel modules failed the signature check."
        exit 1
    fi
    echo "Num of kernel modules signed: kernel_modules_cnt=$kernel_modules_cnt"
    echo "$0: All Kernel Modules SIGNED OK."
fi
