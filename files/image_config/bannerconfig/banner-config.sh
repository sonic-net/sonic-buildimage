#!/bin/bash -e

STATE=$(sonic-db-cli -s CONFIG_DB HGET 'BANNER_MESSAGE|global' state)
LOGIN=
MOTD=
LOGOUT=

if [[ $STATE == "enabled" ]]; then
    LOGIN=$(sonic-db-cli -s CONFIG_DB HGET 'BANNER_MESSAGE|global' login)
    MOTD=$(sonic-db-cli -s CONFIG_DB HGET 'BANNER_MESSAGE|global' motd)
    LOGOUT=$(sonic-db-cli -s CONFIG_DB HGET 'BANNER_MESSAGE|global' logout)

    echo -e "$LOGIN" > /etc/issue.net
    echo -e "$LOGIN" > /etc/issue
    echo -e "$MOTD" > /etc/motd
    echo -e "$LOGOUT" > /etc/logout_message
else
    # The feature is disabled or 'BANNER_MESSAGE|global' was deleted: put the image default banners back
    for BANNER_FILE in /etc/issue.net /etc/issue /etc/motd /etc/logout_message; do
        if [[ -f "${BANNER_FILE}_factory_default" ]]; then
            cp "${BANNER_FILE}_factory_default" "$BANNER_FILE"
        fi
    done
fi
