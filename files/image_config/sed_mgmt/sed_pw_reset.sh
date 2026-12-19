#!/bin/bash

# Reset SED password to the provided default password (e.g. from platform get_default_sed_password).
# Usage: sed_pw_reset.sh -a <tpm_bank_a> -b <tpm_bank_b>
# The default password is read from stdin as a SED_PW=<password> line, never from argv.
# stdin is handed to sed_pw_change.sh unread.

usage() {
    echo "Usage: $0 -a <tpm_bank_a> -b <tpm_bank_b>"
    echo "       SED_PW=<default_password> is read from stdin, not argv."
    exit 1
}

TPM_BANK_A=""
TPM_BANK_B=""
while getopts "a:b:" opt; do
    case $opt in
        a) TPM_BANK_A=$OPTARG ;;
        b) TPM_BANK_B=$OPTARG ;;
        *) usage ;;
    esac
done

if [ -z "$TPM_BANK_A" ] || [ -z "$TPM_BANK_B" ]; then
    usage
fi

exec /usr/local/bin/sed_pw_change.sh -a "$TPM_BANK_A" -b "$TPM_BANK_B"
