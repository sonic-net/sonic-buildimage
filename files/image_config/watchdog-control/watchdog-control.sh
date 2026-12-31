#! /bin/bash

VERBOSE=no
WATCHDOG_UTIL="/usr/local/bin/watchdogutil"
WATCHDOG_SERVICE="watchdog.service"
WATCHDOG_DEFAULT="/etc/default/watchdog"
WATCHDOG_CONFIG="/etc/watchdog.conf"
WATCHDOG_TABLE="WATCHDOG|config"
DEFAULT_WATCHDOG_DEVICE="/dev/watchdog0"
DEFAULT_WATCHDOG_TIMEOUT="600"
DEFAULT_WATCHDOG_PRETIMEOUT="300"
WATCHDOG_CONFIG_OVERRIDE=""
WATCHDOG_CONFIRM_SERVICE_ACTIVATION=no
WATCHDOG_START_WAIT=10

# read SONiC immutable variables
[ -f /etc/sonic/sonic-environment ] && . /etc/sonic/sonic-environment
PLATFORM=${PLATFORM:-$(sonic-db-cli -s CONFIG_DB HGET 'DEVICE_METADATA|localhost' platform)}
PLATFORM_JSON="/usr/share/sonic/device/$PLATFORM/platform.json"

function debug()
{
    /usr/bin/logger "$0 : $1"
    if [[ x"${VERBOSE}" == x"yes" ]]; then
        echo "$(date) $0: $1"
    fi
}

function getBootType()
{
    # same code snippet in files/scripts/syncd.sh
    case "$(cat /proc/cmdline)" in
    *SONIC_BOOT_TYPE=warm*)
        TYPE='warm'
        ;;
    *SONIC_BOOT_TYPE=fastfast*)
        TYPE='fastfast'
        ;;
    *SONIC_BOOT_TYPE=express*)
        TYPE='express'
        ;;
    *SONIC_BOOT_TYPE=fast*|*fast-reboot*)
        TYPE='fast'
        ;;
    *)
        TYPE='cold'
    esac
    echo "${TYPE}"
}

function get_watchdog_config()
{
    local field="$1"

    if [[ -n "${WATCHDOG_CONFIG_OVERRIDE}" ]]; then
        jq -r --arg field "${field}" '.[$field] // empty' <<< "${WATCHDOG_CONFIG_OVERRIDE}"
        return
    fi

    sonic-db-cli CONFIG_DB HGET "${WATCHDOG_TABLE}" "${field}" 2> /dev/null || true
}

function config_error()
{
    debug "$1"
    echo "$1" >&2
    return 1
}

function get_daemon_config_value()
{
    [[ -r "${WATCHDOG_CONFIG}" ]] || return 1
    awk -v key="$1" '
        { sub(/#.*/, "") }
        index($0, "=") {
            name = substr($0, 1, index($0, "=") - 1)
            value = substr($0, index($0, "=") + 1)
            gsub(/^[[:space:]]+|[[:space:]]+$/, "", name)
            gsub(/^[[:space:]]+|[[:space:]]+$/, "", value)
            if (name == key) result = value
        }
        END { print result }
    ' "${WATCHDOG_CONFIG}"
}

function canonical_watchdog_device()
{
    local device
    device="$(readlink -f -- "$1")" || return 1
    # The legacy Linux watchdog node addresses watchdog0.
    [[ "${device}" != /dev/watchdog ]] || device=/dev/watchdog0
    [[ "${device}" =~ ^/dev/watchdog[0-9]+$ ]] || return 1
    echo "${device}"
}

function validate_watchdog_keepalive_interval()
{
    local timeout="$1" pretimeout="$2" interval
    interval="$(get_daemon_config_value interval)" || {
        config_error "Cannot read watchdog keepalive interval from ${WATCHDOG_CONFIG}"
        return 1
    }
    if [[ ! "${interval}" =~ ^[0-9]{1,10}$ ]] ||
       (( 10#${interval} <= 0 || 10#${interval} > 2147483647 )); then
        config_error "Watchdog keepalive interval must be a positive integer in ${WATCHDOG_CONFIG}"
        return 1
    fi
    interval=$((10#${interval}))
    if (( timeout - pretimeout < 2 * interval )); then
        config_error "Watchdog timeout minus pretimeout must be at least twice the keepalive interval (${interval}s)"
        return 1
    fi
}

function get_managed_watchdog_device()
{
    local device
    device="$(get_daemon_config_value watchdog-device)" || return 1
    canonical_watchdog_device "${device:-${DEFAULT_WATCHDOG_DEVICE}}"
}

function watchdog_state()
{
    local sysfs state
    sysfs="$(get_watchdog_sysfs_path "$1")" || return 1
    state="$(cat "${sysfs}/state" 2> /dev/null)" || return 1
    case "${state}" in
        active|inactive) echo "${state}" ;;
        *) return 1 ;;
    esac
}

function read_watchdog_timeouts()
{
    local sysfs timeout pretimeout=0
    sysfs="$(get_watchdog_sysfs_path "$1")" || return 1
    timeout="$(cat "${sysfs}/timeout" 2> /dev/null)" || return 1
    if watchdog_supports_pretimeout "${sysfs}"; then
        pretimeout="$(cat "${sysfs}/pretimeout" 2> /dev/null)" || return 1
    fi
    [[ "${timeout}" =~ ^[0-9]{1,10}$ && "${pretimeout}" =~ ^[0-9]{1,10}$ ]] || return 1
    (( 10#${timeout} > 0 && 10#${timeout} <= 2147483647 &&
       10#${pretimeout} < 10#${timeout} )) || return 1
    validate_watchdog_keepalive_interval "$((10#${timeout}))" "$((10#${pretimeout}))" || return 1
    echo "$((10#${timeout})) $((10#${pretimeout}))"
}

function require_stoppable_watchdog()
{
    local sysfs nowayout
    sysfs="$(get_watchdog_sysfs_path "$1")" || return 1
    nowayout="$(cat "${sysfs}/nowayout" 2> /dev/null)" || {
        config_error "Cannot determine whether watchdog $1 can be stopped"
        return 1
    }
    [[ "${nowayout}" == 0 ]] || {
        config_error "Watchdog $1 cannot be safely stopped (nowayout=${nowayout})"
        return 1
    }
}

function disarm_watchdog_device()
{
    case "$(watchdog_state "$1")" in
        inactive) return 0 ;;
        active) ;;
        *) config_error "Cannot determine watchdog $1 state before disarm"; return 1 ;;
    esac
    require_stoppable_watchdog "$1" || return 1
    # Standard Linux magic-close handling; verify hardware rather than relying
    # on the write/close exit status. An existing owner makes this open fail.
    printf V > "$1" || return 1
    [[ "$(watchdog_state "$1")" == inactive ]]
}

function is_smart_switch_dpu()
{
    if [[ ! -f "$PLATFORM_JSON" ]]; then
        return 1
    fi

    if jq -e 'has("DPU")' "$PLATFORM_JSON" > /dev/null; then
        return 0
    else
        return 1
    fi
}

function report_watchdog_state()
{
    local service state
    service="$(systemctl is-active "${WATCHDOG_SERVICE}" 2> /dev/null || true)"
    state="$(watchdog_state "$1")" || state=unknown
    config_error "Watchdog state: service=${service:-unknown}; device=$1 state=${state}"
}

function require_watchdog_inactive()
{
    local service device managed
    service="$(systemctl is-active "${WATCHDOG_SERVICE}" 2> /dev/null || true)"
    case "${service}" in
        inactive|failed) ;;
        *) config_error "Disable the watchdog before changing its configuration"; return 1 ;;
    esac
    managed="$(get_managed_watchdog_device)" || return 1
    for device in "${managed}" "$1"; do
        case "$(watchdog_state "${device}")" in
            inactive) ;;
            active) config_error "Disable the watchdog before changing its configuration"; return 1 ;;
            *) config_error "Cannot confirm watchdog ${device} is disarmed"; return 1 ;;
        esac
    done
}

function disable_watchdog()
{
    local device state service sysfs
    if systemctl list-unit-files "${WATCHDOG_SERVICE}" > /dev/null 2>&1; then
        device="$(get_managed_watchdog_device)" || return 1
        sysfs="$(get_watchdog_sysfs_path "${device}")" || sysfs=""
        if [[ -n "${sysfs}" ]]; then
            state="$(watchdog_state "${device}")" || {
                config_error "Cannot determine watchdog state during disable"
                return 1
            }
            service="$(systemctl is-active "${WATCHDOG_SERVICE}" 2> /dev/null || true)"
            if [[ "${state}" == active || "${service}" != inactive && "${service}" != failed ]]; then
                require_stoppable_watchdog "${device}" || return 1
            fi
            if ! systemctl stop "${WATCHDOG_SERVICE}" || ! disarm_watchdog_device "${device}"; then
                report_watchdog_state "${device}"
                config_error "Failed to stop and disarm watchdog"
                return 1
            fi
            if ! systemctl disable "${WATCHDOG_SERVICE}"; then
                report_watchdog_state "${device}"
                config_error "Watchdog is disarmed but disabling automatic startup failed"
                return 1
            fi
            return 0
        fi
        # Preserve the boot-time legacy path on platforms without a registered
        # Linux watchdog. Never assume a running/unverifiable device is safe.
        if [[ -e "${device}" ]] || systemctl is-active --quiet "${WATCHDOG_SERVICE}"; then
            config_error "Cannot verify the configured watchdog device during disable"
            return 1
        fi
        systemctl stop "${WATCHDOG_SERVICE}" || return 1
        systemctl disable "${WATCHDOG_SERVICE}" || return 1
    fi

    BOOT_TYPE="$(getBootType)"
    if [[ -x "${WATCHDOG_UTIL}" ]]; then
        debug "Disabling Watchdog during bootup after ${BOOT_TYPE}"
        "${WATCHDOG_UTIL}" disarm || return 1
    fi
    return 0
}

function enable_watchdog()
{
    if [[ -x ${WATCHDOG_UTIL} ]]; then
        debug "Enabling Watchdog"
        ${WATCHDOG_UTIL} arm
    fi
}

function watchdog_enabled()
{
    case "$(get_watchdog_config enabled | tr '[:upper:]' '[:lower:]')" in
        true|yes|1|on)
            return 0
            ;;
        *)
            return 1
            ;;
    esac
}

function select_watchdog_device()
{
    local configured_identity
    local wdt
    local identity
    local device

    configured_identity="$(get_watchdog_config identity)"
    if [[ -z "${configured_identity}" ]]; then
        if [[ -e "${DEFAULT_WATCHDOG_DEVICE}" ]]; then
            echo "${DEFAULT_WATCHDOG_DEVICE}"
            return 0
        fi

        debug "Default watchdog device ${DEFAULT_WATCHDOG_DEVICE} does not exist"
        return 1
    fi

    for wdt in /sys/class/watchdog/watchdog*; do
        [[ -e "${wdt}/identity" ]] || continue

        identity="$(cat "${wdt}/identity")"
        if [[ "${identity}" == "${configured_identity}" ]]; then
            device="/dev/$(basename "${wdt}")"
            if [[ -e "${device}" ]]; then
                echo "${device}"
                return 0
            fi

            debug "Watchdog identity ${configured_identity} matched ${wdt}, but ${device} does not exist"
            return 1
        fi
    done

    debug "No watchdog device found with identity ${configured_identity}"
    return 1
}

function get_watchdog_timeout()
{
    local timeout

    timeout="$(get_watchdog_config timeout)"
    if [[ -z "${timeout}" ]]; then
        echo "${DEFAULT_WATCHDOG_TIMEOUT}"
        return 0
    fi

    if [[ "${timeout}" =~ ^[0-9]{1,10}$ ]] && (( 10#${timeout} > 0 && 10#${timeout} <= 2147483647 )); then
        echo "$((10#${timeout}))"
        return 0
    fi

    config_error "Invalid watchdog timeout ${timeout}: expected a positive integer"
}

function get_watchdog_sysfs_path()
{
    local watchdog_device="$1"
    local watchdog_name
    local watchdog_sysfs_path

    watchdog_device="$(canonical_watchdog_device "${watchdog_device}")" || return 1
    watchdog_name="${watchdog_device##*/}"
    watchdog_sysfs_path="/sys/class/watchdog/${watchdog_name}"

    if [[ -d "${watchdog_sysfs_path}" ]]; then
        echo "${watchdog_sysfs_path}"
        return 0
    fi

    debug "Watchdog sysfs path ${watchdog_sysfs_path} does not exist"
    return 1
}

function watchdog_supports_pretimeout()
{
    local watchdog_sysfs_path="$1"
    local options
    local governors

    [[ -e "${watchdog_sysfs_path}/pretimeout" ]] || return 1
    options="$(cat "${watchdog_sysfs_path}/options" 2> /dev/null || true)"
    # Older kernels expose pretimeout even when the driver lacks the capability.
    if [[ "${options}" =~ ^0x[0-9a-fA-F]{1,8}$ ]] && (( options & 0x0200 )); then
        return 0
    fi
    # A kernel software pretimeout governor can also provide this capability.
    governors="$(cat "${watchdog_sysfs_path}/pretimeout_available_governors" 2> /dev/null || true)"
    [[ -n "${governors//[[:space:]]/}" ]]
}

function get_watchdog_pretimeout()
{
    local watchdog_sysfs_path="$1"
    local pretimeout

    pretimeout="$(get_watchdog_config pretimeout)"
    if [[ -z "${pretimeout}" ]]; then
        if watchdog_supports_pretimeout "${watchdog_sysfs_path}"; then
            pretimeout="${DEFAULT_WATCHDOG_PRETIMEOUT}"
        else
            pretimeout=0
        fi
    fi

    if [[ "${pretimeout}" =~ ^[0-9]{1,10}$ ]] && (( 10#${pretimeout} <= 2147483647 )); then
        echo "$((10#${pretimeout}))"
        return 0
    fi

    config_error "Invalid watchdog pretimeout ${pretimeout}: expected a nonnegative integer"
}

function validate_watchdog_settings()
{
    local limit

    watchdog_device="$(select_watchdog_device)" || {
        config_error "Unable to select the configured watchdog device"
        return 1
    }
    watchdog_sysfs_path="$(get_watchdog_sysfs_path "${watchdog_device}")" || watchdog_sysfs_path=""
    watchdog_timeout="$(get_watchdog_timeout)" || return 1
    watchdog_pretimeout="$(get_watchdog_pretimeout "${watchdog_sysfs_path}")" || return 1

    if (( watchdog_pretimeout >= watchdog_timeout )); then
        config_error "Watchdog pretimeout must be less than timeout"
        return 1
    fi
    validate_watchdog_keepalive_interval "${watchdog_timeout}" "${watchdog_pretimeout}" || return 1

    if (( watchdog_pretimeout > 0 )) && ! watchdog_supports_pretimeout "${watchdog_sysfs_path}"; then
        config_error "Watchdog ${watchdog_device} does not support pretimeout"
        return 1
    fi

    for limit in min_timeout max_timeout; do
        local value
        value="$(cat "${watchdog_sysfs_path}/${limit}" 2> /dev/null || true)"
        if [[ "${value}" =~ ^[0-9]{1,10}$ ]] && (( 10#${value} > 0 )); then
            if { [[ "${limit}" == min_timeout ]] && (( watchdog_timeout < 10#${value} )); } ||
               { [[ "${limit}" == max_timeout ]] && (( watchdog_timeout > 10#${value} )); }; then
                config_error "Watchdog timeout ${watchdog_timeout} is outside device ${limit} ${value}"
                return 1
            fi
        fi
    done
}

function configure_watchdog_timeouts()
{
    local watchdog_device="$1"
    local watchdog_timeout="$2"
    local watchdog_pretimeout="$3"
    local watchdog_sysfs_path="$4"
    local pretimeout_file="${watchdog_sysfs_path}/pretimeout"
    local timeout_file="${watchdog_sysfs_path}/timeout"

    if command -v wdctl > /dev/null; then
        if ! watchdog_supports_pretimeout "${watchdog_sysfs_path}"; then
            wdctl --settimeout "${watchdog_timeout}" "${watchdog_device}" > /dev/null 2>&1 && return 0
        # Clear the previous pretimeout before lowering the total timeout.
        elif wdctl --setpretimeout 0 "${watchdog_device}" > /dev/null 2>&1 &&
             wdctl --settimeout "${watchdog_timeout}" --setpretimeout "${watchdog_pretimeout}" "${watchdog_device}" > /dev/null 2>&1; then
            return 0
        fi
    fi

    # Some vendor drivers expose writable timeout attributes. Standard Linux
    # watchdog sysfs attributes are read-only and must be set through wdctl.
    if [[ -w "${timeout_file}" ]]; then
        if ! watchdog_supports_pretimeout "${watchdog_sysfs_path}"; then
            echo "${watchdog_timeout}" > "${timeout_file}" && return 0
        elif [[ -w "${pretimeout_file}" ]]; then
            if echo 0 > "${pretimeout_file}" &&
               echo "${watchdog_timeout}" > "${timeout_file}" &&
               echo "${watchdog_pretimeout}" > "${pretimeout_file}"; then
                return 0
            fi
        fi
    fi

    config_error "Failed to configure watchdog timeout ${watchdog_timeout}, pretimeout ${watchdog_pretimeout} for ${watchdog_device}"
}

function configure_watchdog_defaults()
{
    if [[ ! -f "${WATCHDOG_DEFAULT}" ]]; then
        return 0
    fi

    if grep -q '^run_wd_keepalive=' "${WATCHDOG_DEFAULT}"; then
        sed -i 's/^run_wd_keepalive=.*/run_wd_keepalive=0/' "${WATCHDOG_DEFAULT}" || return 1
    else
        echo 'run_wd_keepalive=0' >> "${WATCHDOG_DEFAULT}" || return 1
    fi

    if grep -q '^run_watchdog=' "${WATCHDOG_DEFAULT}"; then
        sed -i 's/^run_watchdog=.*/run_watchdog=1/' "${WATCHDOG_DEFAULT}" || return 1
    else
        echo 'run_watchdog=1' >> "${WATCHDOG_DEFAULT}" || return 1
    fi

    if grep -q '^watchdog_options=' "${WATCHDOG_DEFAULT}"; then
        sed -i "s|^watchdog_options=.*|watchdog_options=\"--config-file ${WATCHDOG_CONFIG}\"|" "${WATCHDOG_DEFAULT}" || return 1
    else
        echo "watchdog_options=\"--config-file ${WATCHDOG_CONFIG}\"" >> "${WATCHDOG_DEFAULT}" || return 1
    fi
}

function set_watchdog_config_value()
{
    local key="$1"
    local value="$2"

    sed -i "/^[[:space:]]*${key}[[:space:]]*=.*/d" "${WATCHDOG_CONFIG}" || return 1
    echo "${key} = ${value}" >> "${WATCHDOG_CONFIG}"
}

function configure_watchdog()
{
    local watchdog_device="$1"
    local watchdog_timeout="$2"

    if [[ ! -f "${WATCHDOG_CONFIG}" ]]; then
        debug "${WATCHDOG_CONFIG} does not exist"
        return 1
    fi

    set_watchdog_config_value "watchdog-device" "${watchdog_device}" || return 1
    set_watchdog_config_value "watchdog-timeout" "${watchdog_timeout}" || return 1
}

function start_watchdog_service()
{
    local deadline
    if [[ "${WATCHDOG_CONFIRM_SERVICE_ACTIVATION}" != yes ]]; then
        # watchdog-control.service is ordered Before=watchdog.service.
        systemctl start --no-block "${WATCHDOG_SERVICE}"
        return
    fi
    systemctl start "${WATCHDOG_SERVICE}" || return 1
    deadline=$((SECONDS + WATCHDOG_START_WAIT))
    while (( SECONDS < deadline )); do
        if systemctl is-active --quiet "${WATCHDOG_SERVICE}" &&
           [[ "$(watchdog_state "${watchdog_device}")" == active ]]; then
            return 0
        fi
        systemctl is-failed --quiet "${WATCHDOG_SERVICE}" && break
        sleep 0.2
    done
    config_error "Watchdog service did not become active and arm the selected device"
}

function apply_watchdog_enable()
{
    configure_watchdog "${watchdog_device}" "${watchdog_timeout}" || return 1
    configure_watchdog_defaults || return 1
    configure_watchdog_timeouts "${watchdog_device}" "${watchdog_timeout}" "${watchdog_pretimeout}" "${watchdog_sysfs_path}" || return 1
    # Read actual values without requiring an exact match: drivers may round.
    read_watchdog_timeouts "${watchdog_device}" > /dev/null || return 1
    # Vendor sysfs setters may arm the hardware; disarm it until the daemon
    # is ready to own and service it.
    disarm_watchdog_device "${watchdog_device}" || return 1
    systemctl unmask "${WATCHDOG_SERVICE}" || return 1
    systemctl enable "${WATCHDOG_SERVICE}" || return 1
    systemctl reset-failed "${WATCHDOG_SERVICE}" || return 1
    start_watchdog_service || return 1
    if [[ "${WATCHDOG_CONFIRM_SERVICE_ACTIVATION}" == yes ]]; then
        read_watchdog_timeouts "${watchdog_device}" > /dev/null || return 1
    fi
}

function cleanup_failed_watchdog_enable()
{
    local failed=no
    if ! systemctl stop "${WATCHDOG_SERVICE}"; then
        failed=yes
    elif ! disarm_watchdog_device "${watchdog_device}"; then
        failed=yes
    fi
    systemctl disable "${WATCHDOG_SERVICE}" || failed=yes
    if [[ "${failed}" == yes ]]; then
        config_error "Watchdog enable cleanup failed; the device may remain armed"
    fi
    report_watchdog_state "${watchdog_device}"
    config_error "Failed to enable watchdog; saved settings were retained"
}

function enable_linux_watchdog_service()
{
    local watchdog_device watchdog_sysfs_path watchdog_timeout watchdog_pretimeout managed
    if ! systemctl list-unit-files "${WATCHDOG_SERVICE}" > /dev/null 2>&1; then
        config_error "${WATCHDOG_SERVICE} is not installed"
        return 1
    fi
    if systemctl is-active --quiet "${WATCHDOG_SERVICE}"; then
        managed="$(get_managed_watchdog_device)" || return 1
        [[ "$(watchdog_state "${managed}")" == active ]] || {
            config_error "Watchdog service is running but its hardware is not confirmed active"
            return 1
        }
        return 0
    fi
    validate_watchdog_settings || return 1
    require_watchdog_inactive "${watchdog_device}" || return 1
    # A failed enable must be able to disarm any hardware it has opened.
    require_stoppable_watchdog "${watchdog_device}" || return 1
    if apply_watchdog_enable; then
        return 0
    fi
    cleanup_failed_watchdog_enable
    return 1
}

function show_usage()
{
    cat <<EOF
Usage:
  $0                       Apply CONFIG_DB settings during boot (asynchronous startup).
  $0 --apply               Apply CONFIG_DB settings and confirm service activation.
  $0 --validate <json>     Validate proposed settings and require an inactive watchdog.
  $0 --help                Show this usage information.

Validation does not change CONFIG_DB, files, timers or service state.
EOF
}

function validate_watchdog_config()
{
    local watchdog_device watchdog_sysfs_path watchdog_timeout watchdog_pretimeout
    if (( $# != 1 )); then
        config_error "--validate requires one JSON configuration argument"
        show_usage >&2
        return 1
    fi
    if ! jq -e 'type == "object"' > /dev/null 2>&1 <<< "$1"; then
        config_error "Watchdog configuration must be a JSON object"
        return 1
    fi
    local WATCHDOG_CONFIG_OVERRIDE="$1"
    validate_watchdog_settings || return 1
    require_watchdog_inactive "${watchdog_device}"
}

function apply_watchdog_config()
{
    if (( $# != 0 )); then
        config_error "Unexpected number of arguments."
        show_usage >&2
        return 1
    fi
    if is_smart_switch_dpu; then
        # Keep watchdog enabled for smart switch DPUs
        # Smart switch DPUs uses ARM SBSA Generic Watchdog,
        # which is capable of monitoring the system in runtime.
        enable_watchdog
    elif watchdog_enabled; then
        enable_linux_watchdog_service
    else
        disable_watchdog
    fi
}

function main()
{
    case "${1:-}" in
        "")
            apply_watchdog_config "$@"
            ;;
        --apply)
            shift
            WATCHDOG_CONFIRM_SERVICE_ACTIVATION=yes
            apply_watchdog_config "$@"
            ;;
        --validate)
            shift
            validate_watchdog_config "$@"
            ;;
        --help|-h)
            if (( $# != 1 )); then
                config_error "--help does not accept arguments"
                return 1
            fi
            show_usage
            ;;
        *)
            config_error "Unknown watchdog-control command"
            show_usage >&2
            return 1
            ;;
    esac
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    main "$@"
fi
