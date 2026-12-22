#!/bin/bash
# This script is invoked by topology.service only
# for multi-asic virtual platform. For multi-asic platform
# multiple Database instances are present
# and HWKSU information is retrieved from first database instance.
#

get_platform() {
    python3 -c '
from sonic_py_common import device_info

platform = device_info.get_platform(config_db=None) or device_info.get_localhost_info(
    "platform", use_tcp=False)
print(platform or "")
'
}

get_hwsku() {
    # Get HWSKU from config_db. If HWSKU is not available in config_db
    # get HWSKU from minigraph.xml if minigraph file exists.
    HWSKU=`sonic-cfggen -d --redis-unix-socket -v 'DEVICE_METADATA["localhost"]["hwsku"]' 2>&1`
    if [[ $? -ne 0 || $HWSKU == "" ]]; then
            if [[ -f "/etc/sonic/minigraph.xml" ]]; then
                HWSKU=`sonic-cfggen -m /etc/sonic/minigraph.xml -v "DEVICE_METADATA['localhost']['hwsku']" 2>&1`
                if [[ $? -ne 0 || $HWSKU == "" ]]; then
                    HWSKU=""
                fi
            else
                HWSKU=""
            fi
    fi
    echo "${HWSKU}"
}

# PLATFORM/HWSKU come from CONFIG_DB and are expanded into the device path of a
# script that runs as root, so reject anything that is not a single path
# component: '/' would allow traversal and a space would split the command.
reject_unsafe_path_component() {
    if [ -n "$2" ] && { [[ "$2" == -* ]] || [[ "$2" == "." ]] || [[ "$2" == ".." ]] || ! [[ "$2" =~ ^[A-Za-z0-9._-]+$ ]]; }; then
        echo "Error: invalid $1 value; expected a directory name matching [A-Za-z0-9._-]" >&2
        exit 1
    fi
}

# Validate the complete environment file before sourcing it. It can persist
# across an upgrade from an image whose installer did not validate its output.
source_sonic_environment() {
    local env_file="$1"
    if [ -f "$env_file" ]; then
        if ! python3 -I - "$env_file" <<'PY'
import sys
from utilities_common.helper import get_sonic_environment_keys, is_sonic_environment_safe

env_path = sys.argv[1]
template_path = "/usr/share/sonic/templates/sonic-environment.j2"
try:
    with open(env_path, encoding="ascii") as env_file:
        rendered = env_file.read()
    allowed_keys = get_sonic_environment_keys(template_path)
except (OSError, UnicodeError):
    sys.exit(1)
sys.exit(0 if is_sonic_environment_safe(rendered, allowed_keys) else 1)
PY
        then
            # start()/stop() obtain PLATFORM/HWSKU from CONFIG_DB as a
            # fallback. Ignore a legacy unsafe file rather than executing it.
            echo "Warning: ignoring unsafe SONiC environment file: $env_file" >&2
        else
            . "$env_file"
        fi
    fi
    return 0
}

bind_ports_to_ns() {
    PLATFORM="$1"
    HWSKU="$2"
    BIND="$3"

    # Check if the directory exists
    if [[ ! -d "/usr/share/sonic/device/$PLATFORM/$HWSKU" ]]; then
        echo "Directory /usr/share/sonic/device/$PLATFORM/$HWSKU does not exist"
        exit 1
    fi

    # Read NUM_ASIC from asic.conf file
    asic_conf="/usr/share/sonic/device/$PLATFORM/asic.conf"
    if [[ ! -f "$asic_conf" ]]; then
        echo "Error: $asic_conf file not found"
        exit 1
    fi

    # Read NUM_ASIC from asic.conf file
    num_asic=$(awk -F "=" '/^NUM_ASIC=/ {print $2}' "$asic_conf")
    if [[ -z $num_asic ]]; then
        echo "NUM_ASIC not found in $asic_conf"
        exit 1
    fi

    for ((asic_num = 0; asic_num < num_asic; asic_num++)); do
        echo "Processing $PLATFORM/$HWSKU/$asic_num"
        asic_dir="/usr/share/sonic/device/$PLATFORM/$HWSKU/$asic_num"

        # Check if the directory exists for the ASIC number
        if [[ ! -d "$asic_dir" ]]; then
            echo "Directory $asic_dir does not exist"
            exit 1
        fi

        lanemap_ini="$asic_dir/lanemap.ini"

        if [[ ! -f "$lanemap_ini" ]]; then
            echo "lanemap.ini not found in $asic_dir"
            exit 1
        fi

        # Loop through each line of lanemap.ini
        while IFS= read -r line; do
            # Extract interface before ":"
            intf=$(echo "$line" | cut -d ":" -f 1)
            if [[ $BIND == true ]]; then
                echo "Moving interface $intf to asic$asic_num"
                if [[ $intf == "Cpu0" ]]; then
                    # Extract the numeric part of the interface name
                    num="${prev#eth}"
                    # Increment the numeric part
                    ((num++))
                    # Construct the new interface name
                    cur="eth$num"
                    echo "Renaming $cur to $intf"
                    ip link sev dev $cur down
                    ip link set dev $cur name $intf
                fi
                ip link set dev $intf netns asic$asic_num
                sudo ip netns exec asic$asic_num ip link set dev $intf mtu 9100
                sudo ip netns exec asic$asic_num ip link set $intf up
            else
                echo "Moving interface $intf back to default ns"
                sudo ip netns exec asic$asic_num ip link set dev $intf netns 1
                if [[ $intf == "Cpu0" ]]; then
                    # Extract the numeric part of the interface name
                    num="${prev#eth}"
                    # Increment the numeric part
                    ((num++))
                    # Construct the new interface name
                    cur="eth$num"
                    echo "Renaming $intf to $cur"
                    ip link set dev $intf down
                    ip link set dev $intf name $cur
                    ip link set dev $cur up
                fi
            fi
            prev=$intf
            done < "$lanemap_ini"
    done
    exit 0  # Exit script with success
}


start() {
    TOPOLOGY_SCRIPT="topology.sh"
    reject_unsafe_path_component PLATFORM "$PLATFORM"
    reject_unsafe_path_component HWSKU "$HWSKU"
    if [[ $HWSKU == "msft_"* ]]; then
        "/usr/share/sonic/device/${PLATFORM}/${HWSKU}/${TOPOLOGY_SCRIPT}" start
    elif [[ $HWSKU != "" ]]; then
        bind_ports_to_ns "$PLATFORM" "$HWSKU" true
    else
        echo "Failed to get HWSKU"
        exit 1
    fi
}

stop() {
    TOPOLOGY_SCRIPT="topology.sh"
    reject_unsafe_path_component PLATFORM "$PLATFORM"
    reject_unsafe_path_component HWSKU "$HWSKU"
    if [[ $HWSKU == "msft_"* ]]; then
        "/usr/share/sonic/device/${PLATFORM}/${HWSKU}/${TOPOLOGY_SCRIPT}" stop
    elif [[ $HWSKU != "" ]]; then
        bind_ports_to_ns "$PLATFORM" "$HWSKU" false
    else
        echo "Failed to get HWSKU"
        exit 1
    fi
}

# Read SONiC immutable variables only after validating the complete file.
if ! source_sonic_environment /etc/sonic/sonic-environment; then
    exit 1
fi

case "$1" in
    start|stop)
        if ! PLATFORM=$(get_platform) || [[ -z "$PLATFORM" ]]; then
            echo "Failed to get platform" >&2
            exit 1
        fi
        HWSKU=$(PLATFORM="$PLATFORM" get_hwsku)
        "$1"
        ;;
    *)
        echo "Usage: $0 {start|stop}"
        ;;
esac
