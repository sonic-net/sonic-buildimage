#!/bin/bash

DEV=$2

# Same allow-list as docker_image_ctl.j2 / topology.sh: PLATFORM/HWSKU/DEV
# come from CONFIG_DB or argv and are expanded into device paths used by this
# root script. Require an alphanumeric first character and only alphanumeric,
# dot, underscore or dash after it. Empty DEV is allowed (single-ASIC).
function is_safe_hwsku()
{
    [[ "$1" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]]
}

function reject_unsafe_path_component()
{
    if [ -n "$2" ] && ! is_safe_hwsku "$2"; then
        echo "Error: invalid $1 value; expected a path component matching [A-Za-z0-9][A-Za-z0-9._-]*. Refusing to run swss.sh." >&2
        exit 1
    fi
}

reject_unsafe_path_component DEV "$DEV"

SERVICE="swss"
PEER="syncd"
DEBUGLOG="/tmp/swss-syncd-debug$DEV.log"
LOCKFILE="/tmp/swss-syncd-lock$DEV"
NAMESPACE_PREFIX="asic"
ETC_SONIC_PATH="/etc/sonic/"
TSA_TSB_SERVICE="startup_tsa_tsb.service"
FLOCK_BUSY_RC=100

. /usr/local/bin/asic_status.sh

function debug()
{
    # Use --id=$$ so all messages from this script share the parent shell's PID,
    # preventing rsyslog imuxsock ratelimiter memory growth.
    /usr/bin/logger --id=$$ -- "$1"
    /bin/echo `date` "- $1" >> ${DEBUGLOG}
}

function read_dependent_services()
{
    # Update dependent list based on other packages requirements
    if [[ -f ${ETC_SONIC_PATH}/${SERVICE}_dependent ]]; then
        DEPENDENT="${DEPENDENT} $(cat ${ETC_SONIC_PATH}/${SERVICE}_dependent)"
    fi

    if [[ -f ${ETC_SONIC_PATH}/${SERVICE}_multi_inst_dependent ]]; then
        MULTI_INST_DEPENDENT="${MULTI_INST_DEPENDENT} $(cat ${ETC_SONIC_PATH}/${SERVICE}_multi_inst_dependent)"
    fi
}

function lock_service_state_change()
{
    debug "Locking ${LOCKFILE} from ${SERVICE}$DEV service"

    exec {LOCKFD}>${LOCKFILE}
    /usr/bin/flock -x ${LOCKFD}
    trap "/usr/bin/flock -u ${LOCKFD}" EXIT

    debug "Locked ${LOCKFILE} (${LOCKFD}) from ${SERVICE}$DEV service"
}

function unlock_service_state_change()
{
    debug "Unlocking ${LOCKFILE} (${LOCKFD}) from ${SERVICE}$DEV service"
    /usr/bin/flock -u ${LOCKFD}
}

function check_warm_boot()
{
    SYSTEM_WARM_START=`$SONIC_DB_CLI -s STATE_DB hget "WARM_RESTART_ENABLE_TABLE|system" enable`
    SERVICE_WARM_START=`$SONIC_DB_CLI -s STATE_DB hget "WARM_RESTART_ENABLE_TABLE|${SERVICE}" enable`
    if [[ x"$SYSTEM_WARM_START" == x"true" ]] || [[ x"$SERVICE_WARM_START" == x"true" ]]; then
        WARM_BOOT="true"
    else
        WARM_BOOT="false"
    fi
}

function check_fast_boot()
{
    SYSTEM_FAST_REBOOT=`$SONIC_DB_CLI -s STATE_DB hget "FAST_RESTART_ENABLE_TABLE|system" enable`
    if [[ x"${SYSTEM_FAST_REBOOT}" == x"true" ]]; then
        FAST_BOOT="true"
    else
        FAST_BOOT="false"
    fi
}

function validate_restore_count()
{
    if [[ x"$WARM_BOOT" == x"true" ]]; then
        RESTORE_COUNT=`$SONIC_DB_CLI -s STATE_DB hget "WARM_RESTART_TABLE|orchagent" restore_count`
        # We have to make sure db data has not been flushed.
        if [[ -z "$RESTORE_COUNT" ]]; then
            WARM_BOOT="false"
        fi
    fi
}

function wait_for_database_service()
{
    # The database service checks all instances. Wait for this namespace's ConfigDB.
    until [[ $($SONIC_DB_CLI -s CONFIG_DB PING) == True ]]; do
      sleep 1;
    done

    # Wait for configDB initialization
    until [[ $($SONIC_DB_CLI -s CONFIG_DB GET "CONFIG_DB_INITIALIZED") -eq 1 ]];
        do sleep 1;
    done
}

# This function cleans up the tables with specific prefixes from the database
# $1 the index of the database
# $2 the string of a list of table prefixes
function clean_up_tables()
{
    $SONIC_DB_CLI --authenticate -s $1 EVAL "
    local tables = {$2}
    for i = 1, table.getn(tables) do
        local matches = redis.call('KEYS', tables[i])
        for j,name in ipairs(matches) do
            redis.call('DEL', name)
        end
    end" 0
}

# This function attempts to delete entries using a specified delete function, retrying up to a maximum number of times if the deletion fails.
# Arguments:
#   $1 - delete_func: Name of the function to call for deleting the entry.
#   $2 - host: Host identifier for the deletion operation.
#   $3 - asic: ASIC identifier for the deletion operation.
#   $4 - entry_name: Name of the entry being deleted (used for logging).
#
# Behavior:
#   - Calls the delete function with host and asic as arguments.
#   - If the deletion succeeds (exit code 0), prints the result and exits.
#   - If the deletion fails, logs the attempt and retries up to max_retries times (default: 6).
#   - Waits 10 seconds between retries.
#   - If all attempts fail, logs an error and returns 1.
function retry_delete_entries() {
    local delete_func=$1
    local host=$2
    local asic=$3
    local max_retries=3
    local attempt=1
    local result
    while true; do
        result=$($delete_func "$host" "$asic")
        if [[ $? -eq 0 ]]; then
            echo $result
            break
        else
            debug "retrying $delete_func failed host=$host asic=$asic(attempt $attempt/$max_retries)"
            if [[ $attempt -ge $max_retries ]]; then
                debug "Error: $delete_func failed after $max_retries attempts for host=$host asic=$asic"
                return 1
            fi
            attempt=$((attempt+1))
            sleep 10
        fi
    done
}
# Function to delete SYSTEM_NEIGH entries for a given host and asic
function delete_system_neigh_entries() {
    local_host=$1
    local_asic=$2
    $SONIC_DB_CLI CHASSIS_APP_DB EVAL "
    local nn = 0
    local host = string.gsub(ARGV[1], '%-', '%%-')
    local dev = ARGV[2]
    local ps = 'SYSTEM_NEIGH*|' .. host .. '|' .. dev
    local keylist = redis.call('KEYS', 'SYSTEM_NEIGH*')
    for j,key in ipairs(keylist) do
        if string.match(key, ps) ~= nil then
            redis.call('DEL', key)
            nn = nn + 1
        end
    end
    return nn" 0 $local_host $local_asic
}
# Function to delete SYSTEM_INTERFACE entries for a given host and asic
function delete_system_interface_entries() {
    local_host=$1
    local_asic=$2
    $SONIC_DB_CLI CHASSIS_APP_DB EVAL "
    local nsi = 0
    local host = string.gsub(ARGV[1], '%-', '%%-')
    local dev = ARGV[2]
    local ps = 'SYSTEM_INTERFACE*|' .. host .. '|' .. dev
    local keylist = redis.call('KEYS', 'SYSTEM_INTERFACE*')
    for j,key in ipairs(keylist) do
        if string.match(key, ps) ~= nil then
            redis.call('DEL', key)
            nsi = nsi + 1
        end
    end
    return nsi" 0 $local_host $local_asic
  }
# Function to delete SYSTEM_LAG_MEMBER_TABLE entries for a given host and asic
function delete_system_lag_member_entries() {
    local_host=$1
    local_asic=$2
    $SONIC_DB_CLI CHASSIS_APP_DB EVAL "
    local nlm = 0
    local host = string.gsub(ARGV[1], '%-', '%%-')
    local dev = ARGV[2]
    local ps = 'SYSTEM_LAG_MEMBER_TABLE*|' .. host .. '|' .. dev
    local keylist = redis.call('KEYS', 'SYSTEM_LAG_MEMBER_TABLE*')
    for j,key in ipairs(keylist) do
        if string.match(key, ps) ~= nil then
            redis.call('DEL', key)
            nlm = nlm + 1
        end
    end
    return nlm" 0 $local_host $local_asic
}

function delete_system_lag_entries() {
    local_host=$1
    local_asic=$2
    $SONIC_DB_CLI CHASSIS_APP_DB EVAL "
    local nsl = 0
    local host = string.gsub(ARGV[1], '%-', '%%-')
    local dev = ARGV[2]
    local ps = 'SYSTEM_LAG_TABLE*|' .. '(' .. host .. '|' .. dev ..'.*' .. ')'
    local keylist = redis.call('KEYS', 'SYSTEM_LAG_TABLE*')
    for j,key in ipairs(keylist) do
        local lagname = string.match(key, ps)
        if lagname ~= nil then
            redis.call('DEL', key)
            local lagid = redis.call('HGET', 'SYSTEM_LAG_ID_TABLE', lagname)
            redis.call('SREM', 'SYSTEM_LAG_ID_SET', lagid)
            redis.call('HDEL', 'SYSTEM_LAG_ID_TABLE', lagname)
            redis.call('rpush', 'SYSTEM_LAG_IDS_FREE_LIST', lagid)
            nsl = nsl + 1
        end
    end
    return nsl" 0 $local_host $local_asic
}

# This function cleans up the chassis db table entries created ONLY by this asic
# This is used to do the clean up operation when the line card / asic reboots
# When the asic/lc is RE-booting, the chassis db server is supposed to be running
# in the supervisor.  So the clean up is done when only the chassis db connectable.
# Otherwise no need to do the clean up since both the supervisor and line card may be
# rebooting (the whole chassis scenario)
# The clean up operation is required to delete only those entries created by
# the asic that is rebooted. Entries from the following tables are deleted in the order
# given below
#   (1) SYSTEM_NEIGH
#   (2) SYSTEM_INTERFACE
#   (3) SYSTEM_LAG_MEMBER_TABLE
#   (4) SYSTEM_LAG_TABLE
#   (5) The corresponding LAG IDs of the entries from SYSTEM_LAG_TABLE
#       SYSTEM_LAG_ID_TABLE and SYSTEM_LAG_ID_SET are adjusted appropriately
function clean_up_chassis_db_tables()
{

    switch_type=`$SONIC_DB_CLI -s CONFIG_DB  hget 'DEVICE_METADATA|localhost' 'switch_type'`
    platform=`$SONIC_DB_CLI -s CONFIG_DB  hget 'DEVICE_METADATA|localhost' 'platform'`

    # Run clean up only in swss running for voq switches
    if is_chassis_supervisor || [[ $switch_type != 'voq' ]]; then
        return
    fi

    chassis_config="/usr/share/sonic/device/$platform/chassisdb.conf"
    if [ ! -e $chassis_config ]; then
       debug "No chassis config found"
       return
    fi

    until [[ $($SONIC_DB_CLI CHASSIS_APP_DB PING | grep -c True) -gt 0 ]]; do
        sleep 1
    done

    lc=`$SONIC_DB_CLI -s CONFIG_DB  hget 'DEVICE_METADATA|localhost' 'hostname'`
    until [[ -n "${lc}" ]]; do
        lc=`$SONIC_DB_CLI -s CONFIG_DB  hget 'DEVICE_METADATA|localhost' 'hostname'`
        sleep 1
    done
    debug "Chassis db clean up for ${SERVICE}$DEV. hostname=$lc"

    asic=`$SONIC_DB_CLI -s CONFIG_DB  hget 'DEVICE_METADATA|localhost' 'asic_name'`
    until [[ -n "${asic}" ]]; do
        asic=`$SONIC_DB_CLI -s CONFIG_DB  hget 'DEVICE_METADATA|localhost' 'asic_name'`
        sleep 1
    done
    debug "Chassis db clean up for ${SERVICE}$DEV. asic=$asic"

    # First, delete SYSTEM_NEIGH entries using a dedicated function
    num_neigh=$(retry_delete_entries delete_system_neigh_entries "$lc" "$asic")

    debug "Chassis db clean up for ${SERVICE}$DEV. Number of SYSTEM_NEIGH entries deleted: $num_neigh"

    # Wait for some time before deleting system interface so that the system interface's "object in use"
    # is cleared in both orchangent and in syncd. Without this delay, the orchagent clears the refcount
    # but the syncd (meta) still has no-zero refcount. Because of this, orchagent gets "object still in use"
    # error and aborts.
    # This delay is needed only if some system neighbors were deleted.

    if [[ $num_neigh > 0 ]]; then
        sleep 30
    fi

    # Next, delete SYSTEM_INTERFACE entries 
    num_sys_intf=$(retry_delete_entries delete_system_interface_entries "$lc" "$asic")

    debug "Chassis db clean up for ${SERVICE}$DEV. Number of SYSTEM_INTERFACE entries deleted: $num_sys_intf"
    if [[ $num_sys_intf > 0 ]]; then
        sleep 15
    fi

    # Next, delete SYSTEM_LAG_MEMBER_TABLE entries using a dedicated function
    num_lag_mem=$(retry_delete_entries delete_system_lag_member_entries "$lc" "$asic")

    debug "Chassis db clean up for ${SERVICE}$DEV. Number of SYSTEM_LAG_MEMBER_TABLE entries deleted: $num_lag_mem"

    # Wait for some time before deleting system lag so that the all the memebers of the
    # system lag will be cleared.
    # This delay is needed only if some system lag members were deleted

    if [[ $num_lag_mem > 0 ]]; then
        sleep 15
    fi

    # Finally, delete SYSTEM_LAG_TABLE entries and deallot LAG IDs
    num_sys_lag=$(retry_delete_entries delete_system_lag_entries "$lc" "$asic")

    debug "Chassis db clean up for ${SERVICE}$DEV. Number of SYSTEM_LAG_TABLE entries deleted: $num_sys_lag"

}

is_feature_enabled()
{
    s=$1
    service=${s%@*}
    state=$(sonic-db-cli -s CONFIG_DB hget "FEATURE|${service}" "state")
    if [[ $state == "enabled" ]]; then
        echo "true"
    else
        echo "false"
    fi
}
start_peer_and_dependent_services() {
    check_warm_boot

    if [[ x"$WARM_BOOT" != x"true" ]]; then
        SERVICES_CONF="/usr/share/sonic/device/$PLATFORM/services.conf"
        if [[ -f $SERVICES_CONF ]] && grep -q "^startup_tsa_tsb.service$" $SERVICES_CONF; then
            echo "${SERVICE}$DEV: starting TSA-TSB service"
            /bin/systemctl restart $TSA_TSB_SERVICE
        fi

        for peer in ${PEER}; do
            if [[ ! -z $DEV ]]; then
                /bin/systemctl start ${peer}@$DEV
            else
               /bin/systemctl start ${peer}
            fi
        done
        for dep in ${DEPENDENT}; do
            if [[ $dep == "dhcp_relay" ]]; then
                state=$(is_feature_enabled $dep)
                if [[ $state == "true" ]]; then
                    /bin/systemctl start ${dep}
                fi
            else
                /bin/systemctl start ${dep}
            fi
        done
        for dep in ${MULTI_INST_DEPENDENT}; do
            if [[ ! -z $DEV ]]; then
                /bin/systemctl start ${dep}@$DEV
            else
                /bin/systemctl start ${dep}
            fi
        done
    fi
}

# Returns true (0) when the peer's state-change lock is currently held,
# meaning the peer is in the middle of its own start or stop sequence.
# syncd_common.sh acquires /tmp/swss-syncd-lock$DEV at the top of start()
# and holds it across the entire ExecStartPre (syncd_common.sh:107-133).
# swss has already released its own copy of the lock before reaching this
# function, so a held lock can only mean the peer is changing state on its
# own and must not be interrupted.
peer_state_change_in_progress() {
    local lockfile="/tmp/swss-${1}-lock${DEV}"
    local rc=0
    [[ -e ${lockfile} ]] || return 1
    /usr/bin/flock -n -E "${FLOCK_BUSY_RC}" "${lockfile}" -c true || rc=$?
    [[ ${rc} -eq ${FLOCK_BUSY_RC} ]]
}

stop_peer_and_dependent_services() {
    # if warm/fast start enabled or peer lock exists, don't stop peer service docker
    if [[ x"$WARM_BOOT" != x"true" ]] && [[ x"$FAST_BOOT" != x"true" ]]; then
        for dep in ${MULTI_INST_DEPENDENT}; do
            if [[ ! -z $DEV ]]; then
                /bin/systemctl stop ${dep}@$DEV
            else
                /bin/systemctl stop ${dep}
            fi
        done
        for dep in ${DEPENDENT}; do
            /bin/systemctl stop ${dep}
        done
        for peer in ${PEER}; do
            local peer_service="${peer}${DEV:+@$DEV}"

            # Primary guard: if the peer holds its state-change lock it is
            # already running its own start or stop sequence — do not interfere.
            if peer_state_change_in_progress "${peer}"; then
                debug "${peer_service} holds the state change lock, start or stop in progress; not stopping it"
                continue
            fi

            # Backstop for the probe-to-stop gap: if the peer enters
            # 'activating' (ExecStartPre starts) between the lock probe above
            # and the stop below, systemd refuses the stop atomically instead
            # of canceling the pending start job and killing ExecStartPre.
            if ! stop_err=$(/bin/systemctl stop --job-mode=fail "${peer_service}" 2>&1); then
                debug "Stop of ${peer_service} refused: ${stop_err}"
            fi
        done
    fi
}

start() {
    debug "Starting ${SERVICE}$DEV service..."

    lock_service_state_change

    wait_for_database_service
    check_warm_boot
    validate_restore_count

    debug "Warm boot flag: ${SERVICE}$DEV ${WARM_BOOT}."

    # Don't flush DB during warm boot
    if [[ x"$WARM_BOOT" != x"true" ]]; then
        debug "Flushing APP, ASIC, COUNTER, CONFIG, and partial STATE databases ..."
        $SONIC_DB_CLI --authenticate -s APPL_DB FLUSHDB
        $SONIC_DB_CLI --authenticate -s ASIC_DB FLUSHDB
        $SONIC_DB_CLI --authenticate -s COUNTERS_DB FLUSHDB
        $SONIC_DB_CLI --authenticate -s FLEX_COUNTER_DB FLUSHDB
        $SONIC_DB_CLI --authenticate -s GB_ASIC_DB FLUSHDB
        $SONIC_DB_CLI --authenticate -s GB_COUNTERS_DB FLUSHDB
        $SONIC_DB_CLI --authenticate -s RESTAPI_DB FLUSHDB
        clean_up_tables STATE_DB "'PORT_TABLE*', 'MGMT_PORT_TABLE*', 'VLAN_TABLE*', 'VLAN_MEMBER_TABLE*', 'LAG_TABLE*', 'LAG_MEMBER_TABLE*', 'INTERFACE_TABLE*', 'MIRROR_SESSION*', 'VRF_TABLE*', 'FDB_TABLE*', 'FG_ROUTE_TABLE*', 'BUFFER_POOL*', 'BUFFER_PROFILE*', 'MUX_CABLE_TABLE*', 'ADVERTISE_NETWORK_TABLE*', 'VXLAN_TUNNEL_TABLE*', 'VNET_ROUTE*', 'MACSEC_PORT_TABLE*', 'MACSEC_INGRESS_SA_TABLE*', 'MACSEC_EGRESS_SA_TABLE*', 'MACSEC_INGRESS_SC_TABLE*', 'MACSEC_EGRESS_SC_TABLE*', 'VRF_OBJECT_TABLE*', 'VNET_MONITOR_TABLE*', 'BFD_SESSION_TABLE*', 'SYSTEM_NEIGH_TABLE*', 'FABRIC_PORT_TABLE*', 'TUNNEL_DECAP_TABLE*', 'TUNNEL_DECAP_TERM_TABLE*', 'HIGH_FREQUENCY_TELEMETRY_SESSION_TABLE*', 'PROCESS_HEALTH*', 'COPP_TRAP_TABLE*' "
        $SONIC_DB_CLI --authenticate -s APPL_STATE_DB FLUSHDB
        # Flush DPU remote databases (DPU device only)
        # Only run if this is a DPU device (type=SmartSwitchDPU or switch_type=dpu)
        DEVICE_TYPE=`$SONIC_DB_CLI -s CONFIG_DB hget "DEVICE_METADATA|localhost" type`
        SWITCH_TYPE=`$SONIC_DB_CLI -s CONFIG_DB hget "DEVICE_METADATA|localhost" switch_type`
        if [[ x"${DEVICE_TYPE}" == x"SmartSwitchDPU" || x"${SWITCH_TYPE}" == x"dpu" ]]; then
            # Check if DPU_APPL_DB remote database is reachable
            if $SONIC_DB_CLI DPU_APPL_DB PING >/dev/null 2>&1; then
                debug "Flushing DPU remote databases (DPU_APPL_DB, DPU_STATE_DB, DPU_APPL_STATE_DB, DPU_COUNTERS_DB) ..."
                $SONIC_DB_CLI DPU_APPL_DB FLUSHDB
                $SONIC_DB_CLI DPU_STATE_DB FLUSHDB
                $SONIC_DB_CLI DPU_APPL_STATE_DB FLUSHDB
                $SONIC_DB_CLI DPU_COUNTERS_DB FLUSHDB
            fi
        fi
        clean_up_chassis_db_tables
        rm -rf /tmp/cache
        MEDIA_SETTINGS_PLATFORM_PATH="/usr/share/sonic/device/$PLATFORM/media_settings.json"
        MEDIA_SETTINGS_HWSKU_PATH="/usr/share/sonic/device/$PLATFORM/$HWSKU/media_settings.json"
        if [ -f "$MEDIA_SETTINGS_PLATFORM_PATH" ] || [ -f "$MEDIA_SETTINGS_HWSKU_PATH" ]; then
            if [ "$( docker inspect -f '{{.State.Running}}' pmon )" != "true" ]; then
                debug "pmon not running so skip restarting xcvrd"
            else
                # Need to restart XCVRD on media_settings.json skus due to
                # https://github.com/sonic-net/sonic-buildimage/issues/21902
                debug "Restarting xcvrd service..."
                /usr/bin/docker exec pmon supervisorctl restart xcvrd
            fi
        fi
    fi

    # On supervisor card, skip starting asic related services here. In wait(),
    # wait until the asic is detected by pmon and published via database.
    if ! is_chassis_supervisor; then
        # start service docker
        /usr/bin/${SERVICE}.sh start $DEV
        debug "Started ${SERVICE}$DEV service..."
    fi

    # Unlock has to happen before reaching out to peer service
    unlock_service_state_change
}

wait() {
    # On supervisor card, wait for asic to be online before starting the docker.
    if is_chassis_supervisor; then
        check_asic_status
        ASIC_STATUS=$?

        # start service docker
        if [[ $ASIC_STATUS == 0 ]]; then
            /usr/bin/${SERVICE}.sh start $DEV
            debug "Started ${SERVICE}$DEV service..."
        fi
    fi

    start_peer_and_dependent_services

    # Allow some time for peer container to start
    # NOTE: This assumes Docker containers share the same names as their
    # corresponding services
    for SECS in {1..60}; do
        ALL_PEERS_RUNNING=true
        for peer in ${PEER}; do
            if [[ ! -z $DEV ]]; then
                RUNNING=$(docker inspect -f '{{.State.Running}}' ${peer}$DEV)
            else
                RUNNING=$(docker inspect -f '{{.State.Running}}' ${peer})
            fi
            if [[ x"$RUNNING" != x"true" ]]; then
                ALL_PEERS_RUNNING=false
                break
            fi
        done
        ALL_DEPS_RUNNING=true
        for dep in ${MULTI_INST_DEPENDENT}; do
            if [[ ! -z $DEV ]]; then
                DEP_RUNNING=$(docker inspect -f '{{.State.Running}}' ${dep}$DEV)
            else
                DEP_RUNNING=$(docker inspect -f '{{.State.Running}}' ${dep})
            fi
            if [[ x"$DEP_RUNNING" != x"true" ]]; then
                ALL_DEPS_RUNNING=false
                break
            fi
        done

        if [[ x"$ALL_PEERS_RUNNING" == x"true" && x"$ALL_DEPS_RUNNING" == x"true" ]]; then
            break
        else
            sleep 1
        fi
    done

    # NOTE: This assumes Docker containers share the same names as their
    # corresponding services
    for dep in ${MULTI_INST_DEPENDENT}; do
        if [[ ! -z $DEV ]]; then
            ALL_DEPS="$ALL_DEPS ${dep}$DEV"
        else
            ALL_DEPS="$ALL_DEPS ${dep}"
        fi
    done

    if [[ ! -z $DEV ]]; then
        /usr/bin/docker-wait-any-rs -s ${SERVICE}$DEV -d `printf "%s$DEV " ${PEER}` ${ALL_DEPS}
    else
        /usr/bin/docker-wait-any-rs -s ${SERVICE} -d ${PEER} ${ALL_DEPS}
    fi
}

stop() {
    debug "Stopping ${SERVICE}$DEV service..."

    [[ -f ${LOCKFILE} ]] || /usr/bin/touch ${LOCKFILE}

    lock_service_state_change
    check_warm_boot
    debug "Warm boot flag: ${SERVICE}$DEV ${WARM_BOOT}."
    check_fast_boot
    debug "Fast boot flag: ${SERVICE}$DEV ${FAST_BOOT}."

    # For WARM/FAST boot do not perform service stop
    if [[ x"$WARM_BOOT" != x"true" ]] && [[ x"$FAST_BOOT" != x"true" ]]; then
        /usr/bin/${SERVICE}.sh stop $DEV
        debug "Stopped ${SERVICE}$DEV service..."
        $SONIC_DB_CLI --authenticate -s APPL_DB DEL PORT_TABLE:PortInitDone
        debug "Cleared PortInitDone from APPL_DB for ${SERVICE}$DEV..."
        clean_up_tables STATE_DB "'FABRIC_PORT_TABLE*'"
        debug "Cleared FABRIC_PORT_TABLE from STATE_DB for ${SERVICE}$DEV..."
    else
        debug "Killing Docker ${SERVICE}$DEV..."
        /usr/bin/docker kill ${SERVICE}$DEV &> /dev/null || debug "Docker ${SERVICE}$DEV is not running ($?) ..."
    fi

    # Flush FAST_REBOOT table when swss needs to stop. The only
    # time when this would take effect is when fast-reboot
    # encountered error, e.g. syncd crashed. And swss needs to
    # be restarted.
    if [[ x"$FAST_BOOT" != x"true" ]]; then
        debug "Clearing FAST_RESTART_ENABLE_TABLE flag..."
        $SONIC_DB_CLI --authenticate -s STATE_DB hset "FAST_RESTART_ENABLE_TABLE|system" "enable" "false"
    fi
    # Unlock has to happen before reaching out to peer service
    unlock_service_state_change

    stop_peer_and_dependent_services
}

function check_peer_gbsyncd()
{
    GEARBOX_CONFIG="/usr/share/sonic/device/$PLATFORM/$HWSKU/$DEV/gearbox_config.json"

    if [ -f "$GEARBOX_CONFIG" ]; then
        PEER="$PEER gbsyncd"
    fi
}

function check_macsec()
{
    MACSEC_STATE=`$SONIC_DB_CLI -s CONFIG_DB hget 'FEATURE|macsec' state`

    if [[ ${MACSEC_STATE} == 'enabled' ]]; then
        if [ "$DEV" ]; then
            DEPENDENT="${DEPENDENT} macsec@${DEV}"
        else
            DEPENDENT="${DEPENDENT} macsec"
        fi
    fi
}

function check_add_bgp_dependency()
{
    if ! is_chassis_supervisor; then
        if [ "$DEV" ]; then
            DEPENDENT="${DEPENDENT} bgp@${DEV}"
        else
            DEPENDENT="${DEPENDENT} bgp"
        fi
    fi
}

function check_add_hft_dependency()
{
    # countersyncd in the hft container consumes the HFT sessions published by
    # orchagent, so stop and start it together with swss, as it used to be
    # when countersyncd ran inside the swss container.
    if [[ $(is_feature_enabled hft) == "true" ]]; then
        if [ "$DEV" ]; then
            DEPENDENT="${DEPENDENT} hft@${DEV}"
        else
            DEPENDENT="${DEPENDENT} hft"
        fi
    fi
}
function check_ports_present()
{
    # Only checks for PORT entries; does not parse or validate their configuration.
    [[ -n "$($SONIC_DB_CLI -s CONFIG_DB KEYS 'PORT|*')" ]]
}

function check_service_enabled()
{
    if systemctl is-enabled "$1" >/dev/null 2>&1; then
        echo true
    else
        echo false
    fi
}

# DEPENDENT initially contains namespace independent services
# namespace specific services are added later in this script.
DEPENDENT=""
MULTI_INST_DEPENDENT=""

if [[ $(check_service_enabled radv) == "true" ]]; then
    DEPENDENT="$DEPENDENT radv"
fi

if [ "$DEV" ]; then
    NET_NS="$NAMESPACE_PREFIX$DEV" #name of the network namespace
    SONIC_DB_CLI="sonic-db-cli -n $NET_NS"
else
    NET_NS=""
    SONIC_DB_CLI="sonic-db-cli"
fi

PLATFORM=`$SONIC_DB_CLI -s CONFIG_DB hget 'DEVICE_METADATA|localhost' platform`
HWSKU=`$SONIC_DB_CLI -s CONFIG_DB hget 'DEVICE_METADATA|localhost' hwsku`
reject_unsafe_path_component PLATFORM "$PLATFORM"
reject_unsafe_path_component HWSKU "$HWSKU"

check_peer_gbsyncd
check_macsec
check_add_bgp_dependency
check_add_hft_dependency
check_ports_present
PORTS_PRESENT=$?

if [[ $PORTS_PRESENT == 0 ]] && [[ $(check_service_enabled "teamd${DEV:+@$DEV}") == "true" ]]; then
    MULTI_INST_DEPENDENT="teamd"
fi

read_dependent_services

case "$1" in
    start|wait|stop)
        $1
        ;;
    *)
        echo "Usage: $0 {start|wait|stop}"
        exit 1
        ;;
esac
