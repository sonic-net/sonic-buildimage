#!/usr/bin/env bash

RESTAPI_ARGS=""
while true
do
    # Preserve sonic-cfggen's initialization gate without loading all of CONFIG_DB.
    if [[ -z "$(sonic-db-cli -s CONFIG_DB GET CONFIG_DB_INITIALIZED)" ]]; then
        sleep 1
        continue
    fi

    client_auth=$(sonic-db-cli -s CONFIG_DB HGET 'RESTAPI|config' client_auth)
    if [[ $client_auth == 'true' ]]; then
        allow_insecure=$(sonic-db-cli -s CONFIG_DB HGET 'RESTAPI|config' allow_insecure)
        if [[ $allow_insecure == 'true' ]]; then
            RESTAPI_ARGS=" -enablehttp=true"
        else
            RESTAPI_ARGS=" -enablehttp=false"
        fi
        SERVER_CRT=$(sonic-db-cli -s CONFIG_DB HGET 'RESTAPI|certs' server_crt)
        SERVER_KEY=$(sonic-db-cli -s CONFIG_DB HGET 'RESTAPI|certs' server_key)
        CA_CRT=$(sonic-db-cli -s CONFIG_DB HGET 'RESTAPI|certs' ca_crt)
        CLIENT_CRT_CNAME=$(sonic-db-cli -s CONFIG_DB HGET 'RESTAPI|certs' client_crt_cname)
        if [[ -f $SERVER_CRT && -f $SERVER_KEY && -f $CA_CRT ]]; then
            RESTAPI_ARGS+=" -enablehttps=true -servercert=$SERVER_CRT -serverkey=$SERVER_KEY -clientcert=$CA_CRT -clientcertcommonname=$CLIENT_CRT_CNAME"
            break
        fi
    fi
    logger "Waiting for certificates..."
    sleep 60
done

LOG_LEVEL=$(sonic-db-cli -s CONFIG_DB HGET 'RESTAPI|config' log_level)
if [ ! -z $LOG_LEVEL ]; then
    RESTAPI_ARGS+=" -loglevel=$LOG_LEVEL"
else
    RESTAPI_ARGS+=" -loglevel=trace"
fi 

logger "RESTAPI_ARGS: $RESTAPI_ARGS"
exec /usr/sbin/go-server-server ${RESTAPI_ARGS}
