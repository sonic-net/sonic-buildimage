#!/usr/bin/env bash

EXIT_P4RT_VARS_FILE_NOT_FOUND=1
readonly P4RT_VARS_FILE=/usr/share/sonic/templates/p4rt_vars.j2

if [ ! -f "${P4RT_VARS_FILE}" ]; then
    echo "P4rt vars template file not found"
    exit ${EXIT_P4RT_VARS_FILE_NOT_FOUND}
fi

# Read P4RT and certificate configuration from ConfigDB.
if ! P4RT_VARS=$(sonic-cfggen -d --redis-unix-socket -t "${P4RT_VARS_FILE}"); then
    echo "Failed to read P4Runtime configuration" >&2
    exit 1
fi
readonly P4RT_VARS=${P4RT_VARS//[\']/\"}

if ! CERTS=$(jq -ce '
    (if .certs == "" or .certs == null then .x509 else .certs end) | objects
' <<< "${P4RT_VARS}"); then
    echo "P4Runtime requires TLS credentials in ConfigDB" >&2
    exit 1
fi

readonly SERVER_CRT=$(jq -r '.server_crt | strings' <<< "${CERTS}")
readonly SERVER_KEY=$(jq -r '.server_key | strings' <<< "${CERTS}")
readonly CA_CRT=$(jq -r '.ca_crt | strings' <<< "${CERTS}")
if [ -z "${SERVER_CRT}" ] || [ -z "${SERVER_KEY}" ] || [ -z "${CA_CRT}" ]; then
    echo "P4Runtime mutual TLS requires a server certificate, private key, and client CA certificate" >&2
    exit 1
fi
P4RT_ARGS=("--server_certificate_file=${SERVER_CRT}" "--server_key_file=${SERVER_KEY}"
           "--ca_certificate_file=${CA_CRT}")
readonly CRL=$(jq -r '.cert_crl_dir // empty' <<< "${CERTS}")
if [ -n "${CRL}" ]; then
    P4RT_ARGS+=("--cert_crl_dir=${CRL}")
fi
if ! P4RT=$(jq -ce '
    .p4rt | if . == "" or . == null then {} else objects end
' <<< "${P4RT_VARS}"); then
    echo "Invalid P4Runtime application configuration in ConfigDB" >&2
    exit 1
fi

# Try to read P4RT authorization config from ConfigDB.
readonly AUTHZ_FILE=$(jq -r '.authz_policy // empty' <<< "${P4RT}")
if [ ! -z "${AUTHZ_FILE}" ]; then
    P4RT_ARGS+=(--authz_policy_enabled "--authorization_policy_file=${AUTHZ_FILE}")
fi

# Try to read P4RT port config from ConfigDB.
readonly PORT=$(jq -r '.port // empty' <<< "${P4RT}")
if [ ! -z "${PORT}" ]; then
    P4RT_ARGS+=("--p4rt_grpc_port=${PORT}")
fi

# Try to read P4RT genetlink config from ConfigDB.
readonly GENETLINK=$(jq -r '.use_genetlink // empty' <<< "${P4RT}")
if [ ! -z "${GENETLINK}" ]; then
    P4RT_ARGS+=("--use_genetlink=${GENETLINK}")
fi

# Try to read P4RT port ID config from ConfigDB.
readonly PORT_ID=$(jq -r '.use_port_ids // empty' <<< "${P4RT}")
if [ ! -z "${PORT_ID}" ]; then
    P4RT_ARGS+=("--use_port_ids=${PORT_ID}")
fi

# Try to read P4RT save forwarding config from ConfigDB.
readonly SAVE_FORWARDING_CONFIG=$(jq -r '.save_forwarding_config_file // empty' <<< "${P4RT}")
if [ ! -z "${SAVE_FORWARDING_CONFIG}" ]; then
    P4RT_ARGS+=("--save_forwarding_config_file=${SAVE_FORWARDING_CONFIG}")
fi

# Try to read P4RT unix socket config from ConfigDB.
readonly UNIX_SOCKET=$(jq -r '.p4rt_unix_socket // empty' <<< "${P4RT}")
if [ ! -z "${UNIX_SOCKET}" ]; then
    SOCK_DIR="$(dirname "$UNIX_SOCKET")"
    if [ ! -d "$SOCK_DIR" ]; then
        mkdir -p "$SOCK_DIR"
    fi
    P4RT_ARGS+=("--p4rt_unix_socket=${UNIX_SOCKET}")
fi

exec /usr/local/bin/p4rt "${P4RT_ARGS[@]}"
