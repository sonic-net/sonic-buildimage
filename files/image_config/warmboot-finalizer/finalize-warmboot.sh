#! /bin/bash

VERBOSE=${VERBOSE:-no}

# read SONiC immutable variables
[ -f /etc/sonic/sonic-environment ] && . /etc/sonic/sonic-environment
PLATFORM=${PLATFORM:-`sonic-cfggen -H -v DEVICE_METADATA.localhost.platform`}

[ -f /usr/share/sonic/device/$PLATFORM/asic.conf ] && . /usr/share/sonic/device/$PLATFORM/asic.conf
NUM_ASIC=${NUM_ASIC:-1}

# Define components that needs to reconcile during warm
# boot:
#       The key is the name of the service that the components belong to.
#       The value is list of component names that will reconcile.
declare -A RECONCILE_COMPONENTS=( \
                        ["swss"]="orchagent neighsyncd" \
                        ["bgp"]="bgp"                   \
                        ["nat"]="natsyncd"              \
                        ["mux"]="linkmgrd"              \
                       )

for reconcile_file in $(find /etc/sonic/ -iname '*_reconcile' -type f); do
    file_basename=$(basename $reconcile_file)
    docker_container_name=${file_basename%_reconcile}
    RECONCILE_COMPONENTS[$docker_container_name]=$(cat $reconcile_file)
done

EXP_STATE="reconciled"

ASSISTANT_SCRIPT="/usr/local/bin/neighbor_advertiser"


function debug()
{
    local message="$1"
    if [[ -n $DEV ]]; then
        message="asic$DEV: $message"
    fi
    if [[ x"${VERBOSE}" == x"yes" ]]; then
        echo `date` "- $message"
    fi
    /usr/bin/logger "WARMBOOT_FINALIZER : $message"
}

# Determines if a given service has per-ASIC scope.
function is_asic_service()
{
    local -r service=$1
    local -r has_per_asic_scope=$(sonic-db-cli CONFIG_DB hget "FEATURE|$service" has_per_asic_scope)
    [[ x"${has_per_asic_scope,,}" == x"true" ]] && echo 1 || echo 0
}

# Determines if a given service has global scope.
function is_global_service()
{
    local -r service=$1
    local -r has_global_scope=$(sonic-db-cli CONFIG_DB hget "FEATURE|$service" has_global_scope)
    [[ x"${has_global_scope,,}" == x"true" ]] && echo 1 || echo 0
}

# Outputs a list of services that have per-ASIC scope.
function get_asic_service_list()
{
    local asic_service_list=""
    for service in ${!RECONCILE_COMPONENTS[@]}; do
        is_asic_service=$(is_asic_service $service)
        if (( is_asic_service )); then
            asic_service_list="${asic_service_list} ${service}"
        fi
    done
    echo ${asic_service_list}
}

# Outputs a list of services that have global scope.
function get_global_service_list()
{
    local global_service_list=""
    for service in ${!RECONCILE_COMPONENTS[@]}; do
        is_global_service=$(is_global_service $service)
        if (( is_global_service )); then
            global_service_list="${global_service_list} ${service}"
        fi
    done
    echo ${global_service_list}
}

ASIC_SERVICE_LIST="$(get_asic_service_list)"
GLOBAL_SERVICE_LIST="$(get_global_service_list)"

function get_component_list()
{
    SVC_LIST="$1"
    COMPONENT_LIST=""
    for service in ${SVC_LIST}; do
        components=${RECONCILE_COMPONENTS[${service}]}
        status=$(sonic-db-cli CONFIG_DB HGET "FEATURE|${service}" state)
        if [[ x"${status}" == x"enabled" || x"${status}" == x"always_enabled" ]]; then
            COMPONENT_LIST="${COMPONENT_LIST} ${components}"
        fi
    done
}

function check_warm_boot()
{
    WARM_BOOT=`sonic-db-cli -n "$NETNS" STATE_DB hget "WARM_RESTART_ENABLE_TABLE|system" enable`
}

function check_fast_reboot()
{
    debug "Checking if fast-reboot is enabled..."
    FAST_REBOOT=`sonic-db-cli -n "$NETNS" STATE_DB hget "FAST_RESTART_ENABLE_TABLE|system" enable`
    if [[ x"${FAST_REBOOT}" == x"true" ]]; then
       debug "Fast-reboot is enabled..."
    else
       debug "Fast-reboot is disabled..."
    fi
}


function wait_for_database_service()
{
    debug "Wait for database to become ready..."

    local timeout_sec=${DB_READY_TIMEOUT_SEC:-120}
    local poll_sec=${DB_READY_POLL_INTERVAL_SEC:-1}
    local elapsed=0

    [[ "$timeout_sec" =~ ^[0-9]+$ ]] || timeout_sec=120
    [[ "$poll_sec" =~ ^[0-9]+$ ]] || poll_sec=1
    if (( poll_sec <= 0 )); then
        poll_sec=1
    fi

    # Wait for redis server start before database clean
    while [[ $(sonic-db-cli -n "$NETNS" PING | grep -c PONG) -le 0 ]]; do
        if (( elapsed >= timeout_sec )); then
            debug "Timed out waiting for redis PING after ${elapsed}s in namespace '${NETNS:-default}' (timeout=${timeout_sec}s)"
            return 1
        fi
        sleep "$poll_sec"
        elapsed=$((elapsed + poll_sec))
    done

    elapsed=0
    # Wait for configDB initialization
    while [[ $(sonic-db-cli -n "$NETNS" CONFIG_DB GET "CONFIG_DB_INITIALIZED") -ne 1 ]]; do
        if (( elapsed >= timeout_sec )); then
            debug "Timed out waiting for CONFIG_DB_INITIALIZED after ${elapsed}s in namespace '${NETNS:-default}' (timeout=${timeout_sec}s)"
            return 1
        fi
        sleep "$poll_sec"
        elapsed=$((elapsed + poll_sec))
    done

    debug "Database is ready..."
}


function get_component_state()
{
    sonic-db-cli -n "$NETNS" STATE_DB hget "WARM_RESTART_TABLE|$1" state
}


function check_list()
{
    RET_LIST=''
    for comp in $@; do
        state=`get_component_state ${comp}`
        if [[ x"${state}" != x"${EXP_STATE}" ]]; then
            RET_LIST="${RET_LIST} ${comp}"
        fi
    done

    echo ${RET_LIST}
}

function set_cpufreq_governor() {
    local -r governor="$1"
    echo "$governor" | tee /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor 1> /dev/null \
        && debug "Set CPUFreq scaling governor to $governor" \
        || debug "Failed to set CPUFreq scaling governor to $governor"
}

# Objects re-created during warm boot get new VIDs, leaving counter entries of the
# previous VIDs without an owner. VIDs are never reused, so once the view is applied
# any counter entry whose VID is not in ASIC_DB VIDTORID is dead.
function remove_stale_counters()
{
    local candidates live stale db

    candidates=$(
        for db in COUNTERS_DB FLEX_COUNTER_DB; do
            sonic-db-cli -n "$NETNS" "$db" KEYS '*oid:0x*' | sed "s/^/$db /"
        done
        for map in $(sonic-db-cli -n "$NETNS" COUNTERS_DB KEYS 'COUNTERS_*_MAP'); do
            sonic-db-cli -n "$NETNS" COUNTERS_DB HKEYS "$map" | grep '^oid:0x' | sed "s/^/COUNTERS_DB $map /"
        done
    )

    # VIDTORID must be read after listing candidates, so objects created in between are never seen as stale.
    live=$(sonic-db-cli -n "$NETNS" ASIC_DB HKEYS VIDTORID)
    if [[ -z "$live" ]]; then
        debug "No VIDs in ASIC_DB, skipping stale counter cleanup"
        return
    fi

    # Keep only the candidates whose OID is not a live VID.
    # awk stores the live VIDs (first input, NR == FNR) as keys of an array, then prints each
    # candidate whose OID, taken from its last field, is not one of those keys.
    stale=$(awk 'NR == FNR { live[$1]; next }
                 match($NF, /oid:0x[0-9a-f]+/) && !(substr($NF, RSTART, RLENGTH) in live)' \
                <(echo "$live") <(echo "$candidates"))
    if [[ -z "$stale" ]]; then
        debug "No stale counter entries found"
        return
    fi

    for db in COUNTERS_DB FLEX_COUNTER_DB; do
        awk -v db="$db" '$1 == db && NF == 2 { print $2 }' <<< "$stale" |
            xargs -r -n 500 sonic-db-cli -n "$NETNS" "$db" DEL > /dev/null
    done
    awk 'NF == 3 { print $2, $3 }' <<< "$stale" | while read -r map field; do
        sonic-db-cli -n "$NETNS" COUNTERS_DB HDEL "$map" "$field" > /dev/null
    done

    debug "Removed $(wc -l <<< "$stale") stale counter entries"
}

function finalize_warm_boot()
{
    debug "Finalizing warmboot..."
    if [[ x"$(get_component_state orchagent)" == x"${EXP_STATE}" ]]; then
        remove_stale_counters
    fi
    sudo config warm_restart disable -n "$NETNS"
}

function finalize_fast_reboot()
{
    debug "Finalizing fast-reboot..."
    sonic-db-cli -n "$NETNS" STATE_DB hset "FAST_RESTART_ENABLE_TABLE|system" "enable" "false" &>/dev/null
    sonic-db-cli -n "$NETNS" CONFIG_DB DEL "WARM_RESTART|teamd" &>/dev/null
}

# Finalize warm/fast boot in an ASIC namespace.
# This function is called for each ASIC namespace on a Multi-ASIC device.
# For Single-ASIC devices, this function is called as well in global namespace context.
function finalize_boot()
{
    if [ x"${FAST_REBOOT}" == x"true" ]; then
        finalize_fast_reboot
    fi

    if [ x"${WARM_BOOT}" == x"true" ]; then
        finalize_warm_boot
    fi
}

# Gets the last cpufreq.default_governor= before SONIC_BOOT_TYPE= in the given command line.
function get_boot_loader_cpufreq_governor() {
    local -a args
    local arg governor=""
    read -r -a args <<< "${1%%SONIC_BOOT_TYPE=*}"
    for arg in "${args[@]}"; do
        if [[ "$arg" == cpufreq.default_governor=* ]]; then
            governor="${arg#cpufreq.default_governor=}"
        fi
    done
    echo "$governor"
}

# Restore the governor a cold boot selects: boot-loader cmdline, else kernel-config default.
function restore_cpufreq_governor() {
    local governor
    governor=$(get_boot_loader_cpufreq_governor "$(cat /proc/cmdline)")
    if [[ -z "$governor" ]]; then
        governor=$(cat "/boot/config-$(uname -r)" | grep -E 'CONFIG_CPU_FREQ_DEFAULT_GOV_.*=y' | sed -E 's/CONFIG_CPU_FREQ_DEFAULT_GOV_(.*)=y/\1/')
    fi
    set_cpufreq_governor "$governor"
}

# Finalize warm/fast boot in global namespace.
function finalize_global() {
    local -r asic_type=${ASIC_TYPE:-`sonic-cfggen -y /etc/sonic/sonic_version.yml -v asic_type`}

    finalize_boot

    if [[ "$asic_type" == "mellanox" ]]; then
        restore_cpufreq_governor
    fi
}

function stop_control_plane_assistant()
{
    if [[ -x ${ASSISTANT_SCRIPT} ]]; then
        debug "Tearing down control plane assistant ..."
        ${ASSISTANT_SCRIPT} -m reset
    fi
}

function restore_counters_permissions()
{
    local cache_root=$1
    local cache_entry
    local cache_uid

    chmod 0777 "$cache_root"
    find "$cache_root" -mindepth 1 -maxdepth 1 -type d -exec chmod 0777 {} +

    # UserCache names each per-user entry <uid> or <uid>-<tag>.
    while IFS= read -r -d '' cache_entry; do
        cache_uid=$(basename "$cache_entry")
        cache_uid=${cache_uid%%-*}
        if [[ "$cache_uid" =~ ^[0-9]+$ ]]; then
            chown -R "$cache_uid" "$cache_entry"
        fi
    done < <(find "$cache_root" -mindepth 2 -maxdepth 2 -print0)
}

function restore_counters_folder()
{
    debug "Restoring counters folder after warmboot..."

    cache_counters_folder="/host/counters"
    if [[ -d $cache_counters_folder/cache ]]; then
        cp -rf $cache_counters_folder/cache /tmp/
        chown -R admin:admin /tmp/cache
        restore_counters_permissions /tmp/cache
        rm -rf $cache_counters_folder
    fi
}

function check_warm_boot_and_fast_boot_or_exit()
{
    check_fast_reboot
    check_warm_boot
    if [[ x"${WARM_BOOT}" != x"true" ]]; then
        debug "warmboot is not enabled ..."
        if [[ x"${FAST_REBOOT}" != x"true" ]]; then
            debug "fastboot is not enabled ..."
            exit 0
        fi
    fi
}

# Wait until a given list of components reach the reconciled state or timeout after 5 minutes.
function wait_for_components_to_reconcile() {
    local -r service_list="$1"
    get_component_list "${service_list}"

    debug "Waiting for components: '${COMPONENT_LIST}' to reconcile ..."

    list=${COMPONENT_LIST}

    # Wait up to 5 minutes
    for i in `seq 60`; do
        list=`check_list ${list}`
        debug "Waiting for components to reconcile: ${list}"
        if [[ -z "${list}" ]]; then
            break
        fi
        sleep 5
    done

    if [[ -n "${list}" ]]; then
        debug "Some components didn't finish reconcile: ${list} ..."
    fi
}

wait_for_database_service || exit 1
check_warm_boot_and_fast_boot_or_exit

if [[ (x"${WARM_BOOT}" == x"true") && (x"${FAST_REBOOT}" != x"true") ]]; then
    restore_counters_folder
fi

# Wait for asic services to reconcile.
# Spawns a separate process for each ASIC to run finalization in parallel.
for dev in `seq 0 $((NUM_ASIC - 1))`; do
    (
        if [[ $NUM_ASIC -gt 1 ]]; then
            export DEV=$dev
            export NETNS=asic$dev
        fi

        # For multi-ASIC devices, wait for the namespace database to be ready
        # and check if warm/fast boot is enabled.
        if [[ -n $NETNS ]]; then
            wait_for_database_service || exit 1
            check_warm_boot_and_fast_boot_or_exit
        fi

        wait_for_components_to_reconcile "${ASIC_SERVICE_LIST}"

        # For multi-ASIC devices, finalize the warm/fast boot flags in the namespace database.
        if [[ -n $NETNS ]]; then
            finalize_boot
        fi
    ) &
done

# Wait for global services to reconcile.
# Spawns a separate process to run finalization in parallel.
(
    wait_for_components_to_reconcile "${GLOBAL_SERVICE_LIST}"
) &

# Block till all processes complete.
wait

finalize_global

if [[ (x"${WARM_BOOT}" == x"true") && (x"${FAST_REBOOT}" != x"true") ]]; then
    stop_control_plane_assistant
fi

# Save DB after stopped control plane assistant to avoid extra entries
debug "Save in-memory database after warm/fast reboot ..."
config save -y
