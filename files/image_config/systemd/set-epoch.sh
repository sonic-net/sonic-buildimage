#!/bin/bash

set -uo pipefail

EPOCH_FILE="${CLOCK_EPOCH_FILE:-/host/clock-epoch}"
LOG_TAG="set-epoch"

log_warn() {
    local msg="$1"
    echo "${LOG_TAG}: WARNING: ${msg}" >&2
    if command -v logger >/dev/null 2>&1; then
        logger -p user.warning -t "${LOG_TAG}" -- "${msg}" 2>/dev/null || true
    fi
}

get_file_mtime() {
    local path="$1"
    local mtime=""
    if mtime=$(stat -c %Y -- "${path}" 2>/dev/null) && [[ "${mtime}" =~ ^[0-9]+$ ]]; then
        echo "${mtime}"
        return 0
    fi
    if mtime=$(stat -f %m -- "${path}" 2>/dev/null) && [[ "${mtime}" =~ ^[0-9]+$ ]]; then
        echo "${mtime}"
        return 0
    fi
    return 1
}

format_touch_timestamp() {
    local ts="$1"
    local formatted=""
    if formatted=$(date -u -d "@${ts}" +%Y%m%d%H%M.%S 2>/dev/null) && [[ -n "${formatted}" ]]; then
        echo "${formatted}"
        return 0
    fi
    if formatted=$(date -u -r "${ts}" +%Y%m%d%H%M.%S 2>/dev/null) && [[ -n "${formatted}" ]]; then
        echo "${formatted}"
        return 0
    fi
    return 1
}

get_chrony_ref_time() {
    local tracking=""
    if ! command -v chronyc >/dev/null 2>&1; then
        return 1
    fi
    if ! tracking=$(chronyc -n -c tracking 2>/dev/null) || [[ -z "${tracking}" ]]; then
        return 1
    fi

    # chronyc -n -c tracking CSV fields (1-indexed):
    #   1: Reference ID (hex, "00000000" when unsynchronised)
    #   2: Reference IP/name
    #   3: Stratum (0 or >=16 when unsynchronised)
    #   4: Ref time (UTC Unix seconds with fractional part)
    #   ...
    #   14: Leap status ("Normal", "Insert second", "Delete second", "Not synchronised")
    local ref_id stratum ref_time leap_status
    IFS=, read -r ref_id _ stratum ref_time _ _ _ _ _ _ _ _ _ leap_status _ <<< "${tracking}"

    if [[ -z "${ref_id}" || "${ref_id}" == "00000000" ]]; then
        return 1
    fi
    if [[ ! "${stratum}" =~ ^[0-9]+$ ]] || (( stratum < 1 || stratum >= 16 )); then
        return 1
    fi
    if [[ "${leap_status}" == "Not synchronised" ]]; then
        return 1
    fi

    local ref_sec="${ref_time%%.*}"
    if [[ ! "${ref_sec}" =~ ^[0-9]+$ ]] || (( ref_sec <= 0 )); then
        return 1
    fi
    echo "${ref_sec}"
    return 0
}

flush_epoch_file() {
    local path="$1"
    local err=""
    if err=$(sync -- "${path}" 2>&1); then
        return 0
    fi
    if err=$(sync 2>&1); then
        return 0
    fi
    log_warn "failed to flush ${path}: ${err}"
    return 1
}

main() {
    if [[ ! -e "${EPOCH_FILE}" ]]; then
        log_warn "epoch file does not exist: ${EPOCH_FILE}; skipping update"
        return 0
    fi
    if [[ ! -f "${EPOCH_FILE}" ]]; then
        log_warn "epoch path is not a regular file: ${EPOCH_FILE}; skipping update"
        return 0
    fi

    local existing_mtime=0
    if ! existing_mtime=$(get_file_mtime "${EPOCH_FILE}"); then
        log_warn "failed to read mtime of ${EPOCH_FILE}; skipping update"
        return 0
    fi

    local sys_time=""
    if ! sys_time=$(date +%s 2>/dev/null) || [[ ! "${sys_time}" =~ ^[0-9]+$ ]]; then
        log_warn "failed to read current system time; skipping update"
        return 0
    fi

    local candidate="${sys_time}"
    local network_time=""
    if network_time=$(get_chrony_ref_time); then
        if (( network_time > candidate )); then
            candidate="${network_time}"
        fi
    fi

    if (( candidate <= existing_mtime )); then
        return 0
    fi

    local touch_ts=""
    if ! touch_ts=$(format_touch_timestamp "${candidate}"); then
        log_warn "failed to format timestamp ${candidate}; skipping update"
        return 0
    fi

    local err=""
    if ! err=$(TZ=UTC touch -c -t "${touch_ts}" -m -- "${EPOCH_FILE}" 2>&1); then
        log_warn "failed to update mtime of ${EPOCH_FILE}: ${err}"
        return 0
    fi

    flush_epoch_file "${EPOCH_FILE}" || true
    return 0
}

main "$@"
