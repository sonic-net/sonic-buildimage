#!/usr/bin/env bash

RESTAPI_ARGS=""
while true
do
    has_client_auth=$(sonic-cfggen -d --redis-unix-socket -v "1 if RESTAPI and RESTAPI['config']")
    if [ "$has_client_auth" == "1" ]; then
        client_auth=$(sonic-cfggen -d --redis-unix-socket -v "RESTAPI['config']['client_auth'] if RESTAPI and RESTAPI['config'] else ''")
    fi
    if [[ $client_auth == 'true' ]]; then
        certs=`sonic-cfggen -d --redis-unix-socket -v "RESTAPI['certs'] if RESTAPI and RESTAPI['certs'] else ''"`
        allow_insecure=`sonic-cfggen -d --redis-unix-socket -v "RESTAPI['config']['allow_insecure'] if RESTAPI and RESTAPI['config'] else ''"`
        if [[ $allow_insecure == 'true' ]]; then
            RESTAPI_ARGS=" -enablehttp=true"
        else
            RESTAPI_ARGS=" -enablehttp=false"
        fi
        if [[ -n "$certs" ]]; then
                SERVER_CRT=`sonic-cfggen -d --redis-unix-socket -v "RESTAPI['certs']['server_crt'] if RESTAPI and RESTAPI['certs'] else ''"`
                SERVER_KEY=`sonic-cfggen -d --redis-unix-socket -v "RESTAPI['certs']['server_key'] if RESTAPI and RESTAPI['certs'] else ''"`
                CA_CRT=`sonic-cfggen -d --redis-unix-socket -v "RESTAPI['certs']['ca_crt'] if RESTAPI and RESTAPI['certs'] else ''"`
                CLIENT_CRT_CNAME=`sonic-cfggen -d --redis-unix-socket -v "RESTAPI['certs']['client_crt_cname'] if RESTAPI and RESTAPI['certs'] else ''"`
                if [[ -f $SERVER_CRT && -f $SERVER_KEY && -f $CA_CRT ]]; then
                    RESTAPI_ARGS+=" -enablehttps=true -servercert=$SERVER_CRT -serverkey=$SERVER_KEY -clientcert=$CA_CRT -clientcertcommonname=$CLIENT_CRT_CNAME"
                    break
                fi
        fi
    fi
    logger "Waiting for certificates..."
    sleep 60
done

LOG_LEVEL=`sonic-cfggen -d --redis-unix-socket -v "RESTAPI['config']['log_level'] if RESTAPI and RESTAPI['config'] else ''"`
if [ ! -z $LOG_LEVEL ]; then
    RESTAPI_ARGS+=" -loglevel=$LOG_LEVEL"
else
    RESTAPI_ARGS+=" -loglevel=trace"
fi 

logger "RESTAPI_ARGS: $RESTAPI_ARGS"
exec /usr/sbin/go-server-server ${RESTAPI_ARGS}
