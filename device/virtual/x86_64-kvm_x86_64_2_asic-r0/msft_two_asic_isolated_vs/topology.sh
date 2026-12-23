#!/bin/bash
# Topology script for 2 ASIC PLATFORM
# 2 frontend asic, no backend asic.
# The two ASICs are isolated: there are no internal links between them.
# 64 front-panel interfaces, 32 per ASIC:
#   eth1  - eth32: asic0
#   eth33 - eth64: asic1
# The interfaces keep their names inside the ASIC namespace so that they
# match the lanemap.ini of each ASIC.
NUM_ASIC=2
NUM_INTERFACES_PER_ASIC=32

start () {
    for ASIC in `seq 0 $(($NUM_ASIC - 1))`; do
        for NUM in `seq 1 $NUM_INTERFACES_PER_ASIC`; do
            INTF="eth$(($NUM_INTERFACES_PER_ASIC * $ASIC + $NUM))"
            echo "$ASIC : $INTF"
            ip link set dev $INTF down
            ip link set dev $INTF netns asic$ASIC
            ip netns exec asic$ASIC ip link set dev $INTF mtu 9100
            ip netns exec asic$ASIC ip link set dev $INTF up
        done
    done
}

stop() {
    for ASIC in `seq 0 $(($NUM_ASIC - 1))`; do
        for NUM in `seq 1 $NUM_INTERFACES_PER_ASIC`; do
            INTF="eth$(($NUM_INTERFACES_PER_ASIC * $ASIC + $NUM))"
            ip netns exec asic$ASIC ip link set dev $INTF down
            ip netns exec asic$ASIC ip link set dev $INTF netns 1
            ip link set dev $INTF up
        done
    done
}

case "$1" in
    start|stop)
        $1
        ;;
    *)
        echo "Usage: $0 {start|stop}"
        ;;
esac
