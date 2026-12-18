#!/usr/bin/env bash

# For linux host namespace, in both single and multi ASIC platform use the loopback interface
# For other namespaces, use eth0 interface which is connected to the docker0 bridge in the host.
if [[ $NAMESPACE_ID == "" ]]
then
    INTFC=lo
else
    INTFC=eth0
fi

# Get the ip address of the interface
# if the ip address was not retrieved correctly, put localhost(127.0.0.1) as the default.
host_ip=$(ip -4 -o addr show $INTFC | awk '{print $4}' | cut -d'/' -f1 | head -1)
if [[ $host_ip == "" ]]
then
    host_ip=127.0.0.1
fi

redis_port=6379

if [[ $DATABASE_TYPE == "dpudb" ]]; then
    host_ip="169.254.200.254"
    if ! ip -4 -o addr | awk '{print $4}' | grep $host_ip; then
        host_ip=127.0.0.1
    fi
    DPU_ID=`echo $DEV | tr -dc '0-9'`
    redis_port=`expr 6381 + $DPU_ID`
fi

if [[ $IS_DPU_DEVICE == "true" ]]
then
    midplane_ip=$( ip -4 -o addr show eth0-midplane | awk '{print $4}' | cut -d'/' -f1  )
    if [[ $midplane_ip != "" ]]
    then
        export DATABASE_TYPE="dpudb"
        export REMOTE_DB_IP="169.254.200.254"
        # Determine the DB PORT from midplane IP
        IFS=. read -r a b c d <<< $midplane_ip
        export REMOTE_DB_PORT=$((6380 + $d))
    fi
fi


export BMP_DB_PORT=6400

REDIS_DIR=/var/run/redis$NAMESPACE_ID
mkdir -p $REDIS_DIR/sonic-db
mkdir -p /etc/supervisor/conf.d/

db_cfg_file="/var/run/redis/sonic-db/database_config.json"
db_cfg_file_tmp="$db_cfg_file.tmp"
local_db_cfg_file="$REDIS_DIR/sonic-db/database_config.json"
database_override="/etc/sonic/database_config$NAMESPACE_ID.json"
redis_auth_required=${REDIS_AUTH_REQUIRED:-0}
config_output=""
if [[ "$redis_auth_required" == "1" ]]; then
    db_cfg_file_tmp=$(mktemp "${db_cfg_file}.XXXXXX") || exit 1
    trap 'rm -f -- "$db_cfg_file_tmp"' EXIT
    config_output="$db_cfg_file_tmp"
fi

if [ -f "$database_override" ]; then
    config_output=${config_output:-"$local_db_cfg_file.new"}
    cp "$database_override" "$config_output" || [[ "$redis_auth_required" != "1" ]] || exit 1
else
    config_output=${config_output:-"$local_db_cfg_file.tmp"}
    database_template=database_config.json.j2
    if [ -f /etc/sonic/enable_multidb ]; then
        database_template=multi_database_config.json.j2
    fi
    HOST_IP=$host_ip REDIS_PORT=$redis_port DATABASE_TYPE=$DATABASE_TYPE BMP_DB_PORT=$BMP_DB_PORT \
        include_system_eventd=$INCLUDE_SYSTEM_EVENTD jinjanate "/usr/share/sonic/templates/$database_template" > "$config_output" \
        || [[ "$redis_auth_required" != "1" ]] || exit 1
fi

# Legacy chassis startup still needs its original map. Publish the enforced
# map only after validating it and rendering the corresponding server config.
if [[ "$redis_auth_required" != "1" ]]; then
    mv "$config_output" "$local_db_cfg_file"
fi

# on VoQ system, we only publish redis_chassis instance and CHASSIS_APP_DB when
# either chassisdb.conf indicates starts chassis_db or connect to chassis_db,
# and redis_chassis instance is started in different container.
# in order to do that, first we save original database config file, then
# call update_chasissdb_config to remove chassis_db config from
# the original database config file and use the modified config file to generate
# supervisord config, so that we won't start redis_chassis service.
# then we will decide to publish modified or original database config file based
# on the setting in chassisdb.conf
start_chassis_db=0
chassis_db_address=""
chassis_db_port=""
chassisdb_config="/usr/share/sonic/platform/chassisdb.conf"
[ -f $chassisdb_config ] && source $chassisdb_config
chassisdb_address_file="/etc/sonic/chassisdb_address"
# source the chassisdb_address_file, if the file exists
[ -f $chassisdb_address_file ] && source $chassisdb_address_file

if [[ "$redis_auth_required" != "1" ]]; then
    cp "$db_cfg_file" "$db_cfg_file_tmp"
fi

if [[ $DATABASE_TYPE == "chassisdb" ]]; then
    [[ "$redis_auth_required" != "1" ]] || exit 1
    # Docker init for database-chassis
    echo "Init docker-database-chassis..."
    VAR_LIB_REDIS_CHASSIS_DIR="/var/lib/redis_chassis"
    mkdir -p $VAR_LIB_REDIS_CHASSIS_DIR   
    update_chassisdb_config -j $db_cfg_file_tmp -k -p $chassis_db_port
    # Set protected mode based on the hostname
    additional_data_json=$(jq -c '{INSTANCES: .INSTANCES | map_values({is_protected_mode: (.hostname == "127.0.0.1")})}' "$db_cfg_file_tmp")
    # generate all redis server supervisord configuration file
    sonic-cfggen -j $db_cfg_file_tmp -a "$additional_data_json" \
    -t /usr/share/sonic/templates/supervisord.conf.j2,/etc/supervisor/conf.d/supervisord.conf \
    -t /usr/share/sonic/templates/critical_processes.j2,/etc/supervisor/critical_processes
    rm $db_cfg_file_tmp
    chown -R redis:redis $VAR_LIB_REDIS_CHASSIS_DIR
    chown -R redis:redis $REDIS_DIR
    exec /usr/local/bin/supervisord
    exit 0
fi

# copy/generate the database_global.json file if this is global database service in multi asic/smart switch platform.
if [[ $NAMESPACE_ID == "" && $DATABASE_TYPE == "" && ( $NAMESPACE_COUNT -gt 1 || $NUM_DPU -gt 1) ]]
then
    if [ -f /etc/sonic/database_global.json ]; then
        cp /etc/sonic/database_global.json $REDIS_DIR/sonic-db/database_global.json
    else
        # Render into a temp file first and atomically move it into place, so that any
        # process racing to read database_global.json never observes a truncated file.
        jinjanate /usr/share/sonic/templates/database_global.json.j2 > $REDIS_DIR/sonic-db/database_global.json.tmp
        mv $REDIS_DIR/sonic-db/database_global.json.tmp $REDIS_DIR/sonic-db/database_global.json
    fi
fi
# delete chassisdb config to generate supervisord config
update_chassisdb_config -j $db_cfg_file_tmp -d

# On Switch-BMC systems, bind the BMC-side 'redis' instance to the bmc-link IP in addition to loopback.
# This is used by Switch-Host to push data into BMC-side DB (e.g. thermalctld publishing thermals).
bmc_link_ip=""
bmc_link_if=""
if [ -f /usr/share/sonic/platform/platform_env.conf ] && \
   grep -q '^switch_bmc=1' /usr/share/sonic/platform/platform_env.conf 2>/dev/null && \
   [ -f /etc/sonic/bmc.json ]; then
    bmc_link_ip=$(jq -r '.bmc_addr // empty' /etc/sonic/bmc.json)
    bmc_link_if=$(jq -r '.bmc_if_name // empty' /etc/sonic/bmc.json)
fi

# Set protected mode based on the hostname; if bmc_link_ip is set, disable protected-mode on the main 'redis' instance
# and inject the extra bind IP / iface name so the supervisord template emits them on the --bind line and the
# pre-exec interface-ready wait-loop.
if [ -n "$bmc_link_ip" ] && [ -n "$bmc_link_if" ]; then
    additional_data_json=$(jq -c --arg bmc "$bmc_link_ip" --arg bmcif "$bmc_link_if" \
        '{INSTANCES: .INSTANCES | with_entries(
            if .key == "redis"
            then .value += {is_protected_mode: false, bmc_link_ip: $bmc, bmc_link_if: $bmcif}
            else .value += {is_protected_mode: (.value.hostname == "127.0.0.1")}
            end)}' \
        "$db_cfg_file_tmp")
else
    additional_data_json=$(jq -c '{INSTANCES: .INSTANCES | map_values({is_protected_mode: (.hostname == "127.0.0.1")})}' "$db_cfg_file_tmp")
fi
# For Linecard databases, disable Redis protected mode to expose them to the midplane.
if [ -f "$chassisdb_config" ] && [[ "$start_chassis_db" != "1" ]]; then
    additional_data_json=$(jq -c '{INSTANCES: .INSTANCES | map_values({is_protected_mode: false})}' "$db_cfg_file_tmp")
fi
if [[ "$redis_auth_required" == "1" ]]; then
    if [[ "$start_chassis_db" == "1" || -n "$chassis_db_address" ]]; then
        echo "Redis enforcement requires the local database layout" >&2
        exit 1
    fi
    additional_data_json=$(/usr/local/bin/redis_auth_configure.py "$db_cfg_file_tmp" "$additional_data_json" "$host_ip") || exit 1
fi
if ! sonic-cfggen -j "$db_cfg_file_tmp" -a "$additional_data_json" \
    -t /usr/share/sonic/templates/supervisord.conf.j2,/etc/supervisor/conf.d/supervisord.conf \
    -t /usr/share/sonic/templates/critical_processes.j2,/etc/supervisor/critical_processes; then
    [[ "$redis_auth_required" != "1" ]] || exit 1
fi

if [[ "$start_chassis_db" != "1" ]] && [[ -z "$chassis_db_address" ]]; then
     # $db_cfg_file is already visible to readers on the host, so rename onto it instead
     # of copying, which would leave it truncated for the duration of the copy.
     if [[ "$redis_auth_required" == "1" ]]; then
         chmod 0644 "$db_cfg_file_tmp" || exit 1
     fi
     mv "$db_cfg_file_tmp" "$db_cfg_file" || [[ "$redis_auth_required" != "1" ]] || exit 1
else
     update_chassisdb_config -j $db_cfg_file -p $chassis_db_port
fi
rm -f $db_cfg_file_tmp

# copy dump.rdb file to each instance for restoration
DUMPFILE=/var/lib/redis/dump.rdb
redis_inst_list=`/usr/bin/python3 -c "from swsscommon import swsscommon; print(' '.join(swsscommon.SonicDBConfig.getInstanceList().keys()))"`
for inst in $redis_inst_list
do
    mkdir -p /var/lib/$inst
    if [[ -f $DUMPFILE ]]; then
        # copy warmboot rdb file into each new instance location
        if [[ "$DUMPFILE" != "/var/lib/$inst/dump.rdb" ]]; then
            cp $DUMPFILE /var/lib/$inst/dump.rdb
        fi
    else
        echo -n > /var/lib/$inst/dump.rdb
    fi
    # the Redis process is operating under the 'redis' user in supervisord and make redis user own /var/lib/$inst inside db container.
    chown -R redis:redis /var/lib/$inst
done

chown -R redis:redis $REDIS_DIR
REDIS_BMP_DIR="/var/lib/redis_bmp"
if [[ -d $REDIS_BMP_DIR ]]; then
    chown -R redis:redis $REDIS_BMP_DIR
fi

exec /usr/local/bin/supervisord
