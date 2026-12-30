#!/bin/bash

#
# common functions used by "syncd" scipts (syncd.sh, gbsyncd.sh, etc..)
# scripts using this must provide implementations of the following functions:
#
# startplatform
# waitplatform
# stopplatform1 and stopplatform2
#
# For examples of these, see gbsyncd.sh and syncd.sh.
#

. /usr/local/bin/asic_status.sh

function debug()
{
    # Use --id=$$ so all messages from this script share the parent shell's PID,
    # preventing rsyslog imuxsock ratelimiter memory growth.
    /usr/bin/logger --id=$$ -- "$1"
    /bin/echo `date` "- $1" >> ${DEBUGLOG}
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
    SYSTEM_WARM_START=`$SONIC_DB_CLI STATE_DB hget "WARM_RESTART_ENABLE_TABLE|system" enable`
    SERVICE_WARM_START=`$SONIC_DB_CLI STATE_DB hget "WARM_RESTART_ENABLE_TABLE|${SERVICE}" enable`
    # SYSTEM_WARM_START could be empty, always make WARM_BOOT meaningful.
    if [[ x"$SYSTEM_WARM_START" == x"true" ]] || [[ x"$SERVICE_WARM_START" == x"true" ]]; then
        WARM_BOOT="true"
    else
        WARM_BOOT="false"
    fi
}

function check_fast_boot()
{
    SYSTEM_FAST_REBOOT=`$SONIC_DB_CLI STATE_DB hget "FAST_RESTART_ENABLE_TABLE|system" enable`
    if [[ x"${SYSTEM_FAST_REBOOT}" == x"true" ]]; then
        FAST_BOOT="true"
    else
        FAST_BOOT="false"
    fi
}

function wait_for_config_db_initialization()
{
    until [[ $($SONIC_DB_CLI CONFIG_DB GET "CONFIG_DB_INITIALIZED") == "1" ]]; do
        sleep 1
    done
}

function wait_for_database_service()
{
    local ping_cli="$SONIC_DB_CLI"

    if [[ "$SERVICE" == "syncd" && -z "$NET_NS" ]]; then
        # Wait for the device metadata before selecting the aggregate probe.
        wait_for_config_db_initialization
        # A SmartSwitch DPU's aggregate PING includes a TCP-only midplane Redis instance.
        if [[ $($SONIC_DB_CLI CONFIG_DB HGET 'DEVICE_METADATA|localhost' switch_type) == "dpu" ||
              $($SONIC_DB_CLI CONFIG_DB HGET 'DEVICE_METADATA|localhost' type) == "SmartSwitchDPU" ]]; then
            ping_cli="sonic-db-cli"
        fi
    fi

    # Wait for redis server start before database clean
    until [[ $($ping_cli PING | grep -c PONG) -gt 0 ]]; do
      sleep 1;
    done

    wait_for_config_db_initialization
}

function getBootType()
{
    # same code snippet in files/build_templates/docker_image_ctl.j2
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
        # check that the key exists
        SYSTEM_FAST_REBOOT=`$SONIC_DB_CLI STATE_DB hget "FAST_RESTART_ENABLE_TABLE|system" enable`
        if [[ x"${SYSTEM_FAST_REBOOT}" == x"true" ]]; then
            TYPE='fast'
        else
            TYPE='cold'
        fi
        ;;
    *)
        TYPE='cold'
    esac
    echo "${TYPE}"
}

start() {
    debug "Starting ${SERVICE}$DEV service..."

    lock_service_state_change

    mkdir -p /host/warmboot$DEV

    wait_for_database_service
    check_warm_boot

    debug "Warm boot flag: ${SERVICE}$DEV ${WARM_BOOT}."

    if [[ x"$WARM_BOOT" == x"true" ]]; then
        # Leave a mark for syncd scripts running inside docker.
        touch /host/warmboot$DEV/warm-starting
    else
        rm -f /host/warmboot$DEV/warm-starting
    fi

    startplatform

    # On supervisor card, skip starting asic related services here. In wait(),
    # wait until the asic is detected by pmon and published via database.
    if ! is_chassis_supervisor; then
        # start service docker
        /usr/bin/${SERVICE}.sh start $DEV
        debug "Started ${SERVICE}$DEV service..."
    fi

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

    waitplatform

    /usr/bin/${SERVICE}.sh wait $DEV
}

# A warm or fast boot cannot survive the loss of this service before it is
# finalized: while the warm/fast flags are set, swss neither flushes ASIC_DB nor
# starts this service again, so the ASIC stays down until warmboot-finalizer
# gives up. Abandon the warm/fast boot instead, so that the swss restart issued
# at the end of stop() is a cold one.
function abandon_advanced_boot_on_exit()
{
    ABANDONED_ADVANCED_BOOT="false"

    # systemd sets EXIT_CODE for ExecStop only when the main process has
    # already exited on its own, for example after the service crashed. A
    # requested stop, including the one issued by warm-reboot and
    # fast-reboot, leaves it unset. systemd runs ExecStop after such an exit
    # only if the main process exited successfully; after a failed exit it
    # skips ExecStop, and with it this fallback.
    [[ -n "${EXIT_CODE}" ]] || return 0
    [[ "$(systemctl is-active warmboot-finalizer)" == "activating" ]] || return 0

    check_warm_boot
    check_fast_boot
    [[ x"$WARM_BOOT" == x"true" || x"$FAST_BOOT" == x"true" ]] || return 0

    debug "${SERVICE}$DEV exited (${EXIT_CODE} ${EXIT_STATUS}) before warm/fast boot was finalized, falling back to cold start"

    local key
    for key in $($SONIC_DB_CLI STATE_DB keys "WARM_RESTART_ENABLE_TABLE|*"); do
        $SONIC_DB_CLI STATE_DB hset "${key}" enable false > /dev/null
    done
    $SONIC_DB_CLI STATE_DB hset "FAST_RESTART_ENABLE_TABLE|system" enable false > /dev/null

    ABANDONED_ADVANCED_BOOT="true"
}

stop() {
    debug "Stopping ${SERVICE}$DEV service..."

    lock_service_state_change
    abandon_advanced_boot_on_exit
    check_warm_boot
    check_fast_boot
    debug "Warm boot flag: ${SERVICE}$DEV ${WARM_BOOT}."
    debug "Fast boot flag: ${SERVICE}$DEV ${FAST_BOOT}."

    if [[ x"$WARM_BOOT" == x"true" ]]; then
        TYPE=warm
    elif [[ x"$FAST_BOOT" == x"true" ]]; then
        TYPE=fast
    else
        TYPE=cold
    fi

    stopplatform1

    /usr/bin/${SERVICE}.sh stop $DEV
    debug "Stopped ${SERVICE}$DEV service..."

    stopplatform2

    unlock_service_state_change

    # swss may have read the warm/fast flags before they were cleared and keep
    # waiting, so restart it explicitly. --no-block: swss stops this service
    # as part of its restart, and this stop job has not finished yet.
    if [[ x"$ABANDONED_ADVANCED_BOOT" == x"true" ]]; then
        debug "Restarting swss${DEV:+@$DEV} to recover ${SERVICE}$DEV with a cold start..."
        /bin/systemctl --no-block restart "swss${DEV:+@$DEV}"
    fi
}
