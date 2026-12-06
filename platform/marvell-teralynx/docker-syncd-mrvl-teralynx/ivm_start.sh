#!/usr/bin/env bash

TOPO_CONF=/usr/share/sonic/platform/topo.conf
if [ -f ${TOPO_CONF} ]; then
 topo=`cat ${TOPO_CONF}`
else
 topo="none"
fi

if [ ${topo} != "none" ]; then
    BUFFER_CONFIG=/usr/share/sonic/hwsku/buffers.json.j2
    QOS_CONFIG=/usr/share/sonic/hwsku/qos.json.j2

    if [ "$(/usr/local/bin/sonic-cfggen -d --redis-unix-socket -v TC_TO_PRIORITY_GROUP_MAP)" ] || \
       [ "$(/usr/local/bin/sonic-cfggen -d --redis-unix-socket -v MAP_PFC_PRIORITY_TO_QUEUE)" ] || \
       [ "$(/usr/local/bin/sonic-cfggen -d --redis-unix-socket -v TC_TO_QUEUE_MAP)" ] || \
       [ "$(/usr/local/bin/sonic-cfggen -d --redis-unix-socket -v DSCP_TO_TC_MAP)" ] || \
       [ "$(/usr/local/bin/sonic-cfggen -d --redis-unix-socket -v SCHEDULER)" ] || \
       [ "$(/usr/local/bin/sonic-cfggen -d --redis-unix-socket -v PFC_PRIORITY_TO_PRIORITY_GROUP_MAP)" ] || \
       [ "$(/usr/local/bin/sonic-cfggen -d --redis-unix-socket -v PORT_QOS_MAP)" ] || \
       [ "$(/usr/local/bin/sonic-cfggen -d --redis-unix-socket -v WRED_PROFILE)" ] || \
       [ "$(/usr/local/bin/sonic-cfggen -d --redis-unix-socket -v QUEUE)" ] || \
       [ "$(/usr/local/bin/sonic-cfggen -d --redis-unix-socket -v CABLE_LENGTH)" ] || \
       [ "$(/usr/local/bin/sonic-cfggen -d --redis-unix-socket -v BUFFER_POOL)" ] || \
       [ "$(/usr/local/bin/sonic-cfggen -d --redis-unix-socket -v BUFFER_PROFILE)" ] || \
       [ "$(/usr/local/bin/sonic-cfggen -d --redis-unix-socket -v BUFFER_PG)" ] || \
       [ "$(/usr/local/bin/sonic-cfggen -d --redis-unix-socket -v BUFFER_QUEUE)" ]; then
        echo "Database has QoS settings, skip loading defaults"
    elif [ -f "$BUFFER_CONFIG" ] && [ -f "$QOS_CONFIG" ]; then
        /usr/local/bin/sonic-cfggen -d --redis-unix-socket -t $BUFFER_CONFIG -a "{\"default_topo\": \"$topo\"}" >/tmp/buffers.json
        /usr/local/bin/sonic-cfggen -d --redis-unix-socket -t $QOS_CONFIG -a "{\"default_topo\": \"$topo\"}" -y /etc/sonic/sonic_version.yml >/tmp/qos.json
        /usr/local/bin/sonic-cfggen -j /tmp/buffers.json --write-to-db
        /usr/local/bin/sonic-cfggen -j /tmp/qos.json --write-to-db
    else
        echo "File not found (${BUFFER_CONFIG} and/or ${QOS_CONFIG})"
    fi
else
   echo "Skip QoS config"
fi
