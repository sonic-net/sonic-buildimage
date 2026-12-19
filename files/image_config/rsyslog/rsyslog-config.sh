#!/bin/bash

PLATFORM=$(sonic-db-cli CONFIG_DB HGET 'DEVICE_METADATA|localhost' platform)

# Parse the device specific asic conf file, if it exists
ASIC_CONF=/usr/share/sonic/device/$PLATFORM/asic.conf
if [ -f "$ASIC_CONF" ]; then
    source $ASIC_CONF
fi

# On Multi NPU platforms we need to start  the rsyslog server on the docker0 ip address
# for the syslogs from the containers in the namespaces to work.
# on Single NPU platforms we continue to use loopback adddres

if [[ ($NUM_ASIC -gt 1) ]]; then
    udp_server_ip=$(ip -o -4 addr list docker0 | awk '{print $4}' | cut -d/ -f1)
else
    udp_server_ip=$(ip -j -4 addr list lo scope host | jq -r -M '.[0].addr_info[0].local')
fi

bridged_syslog_features="dhcp_server"
for feature in $bridged_syslog_features; do
    if [ -n "$(sonic-db-cli CONFIG_DB keys "FEATURE|$feature")" ]; then
        docker0_ip=$(ip -o -4 addr list docker0 | awk '{print $4}' | cut -d/ -f1)
        break
    fi
done

syslog_with_osversion=$(sonic-db-cli CONFIG_DB hget "DEVICE_METADATA|localhost" "syslog_with_osversion")
if [ -z "$syslog_with_osversion" ]; then
    syslog_with_osversion="false"
fi

os_version=$(sonic-cfggen -y /etc/sonic/sonic_version.yml -v build_version)
if [ -z "$os_version" ]; then
    os_version="Unknown"
fi

syslog_counter=$(sonic-db-cli CONFIG_DB hget "DEVICE_METADATA|localhost" "syslog_counter")
if [ -z "$syslog_counter" ]; then
    syslog_counter="false"
fi

# Profiles whose PEMs host-services copied to /etc/sonic/ssl-certs/<id>/.
# The Jinja template only emits TLS omfwd for ids listed here so missing certs
# never fall back to cleartext. The JSON is built with jq so directory names
# are safely encoded.
ssl_profiles_json="{}"
if [ -d /etc/sonic/ssl-certs ]; then
    for d in /etc/sonic/ssl-certs/*/; do
        [ -d "$d" ] || continue
        id=$(basename "$d")
        if [ -f "${d}ca-bundle.pem" ] && [ -f "${d}cert.pem" ] && [ -f "${d}key.pem" ]; then
            ssl_profiles_json=$(jq -c --arg id "$id" '. + {($id): true}' <<< "$ssl_profiles_json")
        fi
    done
fi

ssl_profile_ready() {
    local id="$1"
    local d="/etc/sonic/ssl-certs/${id}"
    [ -n "$id" ] && [ -f "${d}/ca-bundle.pem" ] && [ -f "${d}/cert.pem" ] && [ -f "${d}/key.pem" ]
}

# Publish STATE_DB SYSLOG_SERVER|<addr> applied_transport_security and
# failure_reason for every configured server, from the outcome of this run.
# It runs on every rsyslog-config run, including the ones that are not caused
# by a SYSLOG_SERVER change (boot, a profile update from ssl_profile).
#
# "applied" means that rsyslog.conf was rendered with the TLS action and rsyslog
# restarted successfully. It does not mean that the collector is reachable or
# that the TLS handshake passed.
#
# $1 is "true" if rsyslog.conf was installed and rsyslog restarted, else "false".
#
# Redis errors are logged, not hidden. If CONFIG_DB or STATE_DB cannot be read,
# nothing is deleted or rewritten, so an earlier state is not wiped by a
# transient error. The function returns non-zero if any read or write failed;
# the caller logs it and does not fail the unit because of it.
publish_syslog_tls_apply_state() {
    local apply_ok="$1"
    local rc=0
    local key proto ts profile peers applied reason proto_lc ts_lc k found out
    local cfg_keys=() state_keys=()

    if ! out=$(sonic-db-cli CONFIG_DB KEYS "SYSLOG_SERVER|*" 2>/dev/null); then
        echo "rsyslog-config: cannot read CONFIG_DB SYSLOG_SERVER keys; STATE_DB not updated" >&2
        return 1
    fi
    [ -z "$out" ] || mapfile -t cfg_keys <<< "$out"

    # Drop state of servers that are no longer configured.
    if out=$(sonic-db-cli STATE_DB KEYS "SYSLOG_SERVER|*" 2>/dev/null); then
        [ -z "$out" ] || mapfile -t state_keys <<< "$out"
        for k in "${state_keys[@]}"; do
            [ -n "$k" ] || continue
            found=0
            for key in "${cfg_keys[@]}"; do
                if [ "$k" = "$key" ]; then
                    found=1
                    break
                fi
            done
            if [ "$found" -eq 0 ] && ! sonic-db-cli STATE_DB DEL "$k" >/dev/null 2>&1; then
                echo "rsyslog-config: cannot delete STATE_DB $k" >&2
                rc=1
            fi
        done
    else
        echo "rsyslog-config: cannot read STATE_DB SYSLOG_SERVER keys; stale entries not removed" >&2
        rc=1
    fi

    for key in "${cfg_keys[@]}"; do
        [ -n "$key" ] || continue
        if ! proto=$(sonic-db-cli CONFIG_DB HGET "$key" protocol 2>/dev/null) || \
           ! ts=$(sonic-db-cli CONFIG_DB HGET "$key" transport_security 2>/dev/null) || \
           ! profile=$(sonic-db-cli CONFIG_DB HGET "$key" tls_profile_id 2>/dev/null) || \
           ! peers=$(sonic-db-cli CONFIG_DB HGET "$key" tls_permitted_peers 2>/dev/null); then
            echo "rsyslog-config: cannot read CONFIG_DB $key; its STATE_DB entry is not updated" >&2
            rc=1
            continue
        fi
        applied="false"
        reason="NONE"
        proto_lc=$(printf '%s' "$proto" | tr '[:upper:]' '[:lower:]')
        ts_lc=$(printf '%s' "$ts" | tr '[:upper:]' '[:lower:]')
        if [ "$proto_lc" = "tls" ] || [ "$ts_lc" = "true" ] || [ "$ts_lc" = "tls" ] || \
           [ "$ts_lc" = "enabled" ] || [ "$ts_lc" = "1" ]; then
            if [ -z "$profile" ]; then
                reason="NO_PROFILE"
            elif [ -z "$peers" ]; then
                reason="NO_PERMITTED_PEERS"
            elif ! ssl_profile_ready "$profile"; then
                reason="NO_CERTIFICATE"
            elif [ "$apply_ok" != "true" ]; then
                reason="RSYSLOG_APPLY_FAILED"
            else
                applied="true"
                reason="NONE"
            fi
        fi
        if ! sonic-db-cli STATE_DB HSET "$key" applied_transport_security "$applied" >/dev/null 2>&1 || \
           ! sonic-db-cli STATE_DB HSET "$key" failure_reason "$reason" >/dev/null 2>&1; then
            echo "rsyslog-config: cannot write STATE_DB $key" >&2
            rc=1
        fi
    done
    return $rc
}

publish_state_or_log() {
    publish_syslog_tls_apply_state "$1" || \
        echo "rsyslog-config: STATE_DB SYSLOG_SERVER state may be incomplete" >&2
}

# Generate temporary config to validate output before overwriting
# /etc/rsyslog.conf
TMPFILE=$(mktemp /tmp/rsyslog.conf.XXXXXX)
trap 'rm -f "$TMPFILE"' EXIT

# Build the -a argument with jq so that runtime values (which can
# contain quotes, backslashes, or other JSON-breaking characters) are
# safely encoded, rather than interpolated as raw strings into a
# hand-built JSON literal. The rsyslog.conf.j2 template also strips
# newlines/quotes/backslashes/percent signs from values rendered into
# $template directives; this jq encoding ensures the JSON itself is
# well-formed so sonic-cfggen can parse it in the first place.
json_args=$(jq -n \
    --arg udp_server_ip "$udp_server_ip" \
    --arg docker0_ip "$docker0_ip" \
    --arg forward_with_osversion "$syslog_with_osversion" \
    --arg os_version "$os_version" \
    --arg syslog_counter "$syslog_counter" \
    --argjson ssl_profiles "$ssl_profiles_json" \
    '{udp_server_ip: $udp_server_ip, docker0_ip: $docker0_ip, forward_with_osversion: $forward_with_osversion, os_version: $os_version, syslog_counter: $syslog_counter, ssl_profiles: $ssl_profiles}')

# Do not install a config that failed to render: keep the running one and
# report that the new configuration was not applied.
if ! sonic-cfggen -d -t /usr/share/sonic/templates/rsyslog.conf.j2 \
        -a "$json_args" \
        > "$TMPFILE" || [ ! -s "$TMPFILE" ]; then
    echo "Failed to render rsyslog.conf; keeping /etc/rsyslog.conf" >&2
    publish_state_or_log false
    exit 1
fi

# Keep the docker0 inputs in /run, empty at boot, so the rsyslogd started
# before docker0 exists does not try to bind them; the restart below loads them.
DOCKER0_INPUTS_DIR=/run/sonic-rsyslog
DOCKER0_INPUTS="$DOCKER0_INPUTS_DIR/docker0-inputs.conf"
docker0_inputs_failed=false
if [ -n "$docker0_ip" ] && [ "$docker0_ip" != "$udp_server_ip" ]; then
    docker0_inputs=$(printf 'input(type="imudp" address="%s" port="514")\ninput(type="imrelp" address="%s" port="2514")' \
        "$docker0_ip" "$docker0_ip")
    if [ "$(cat "$DOCKER0_INPUTS" 2>/dev/null)" != "$docker0_inputs" ]; then
        if ! { mkdir -p "$DOCKER0_INPUTS_DIR" && \
               printf '%s\n' "$docker0_inputs" > "$DOCKER0_INPUTS"; }; then
            rm -f "$DOCKER0_INPUTS"
            echo "Failed to update $DOCKER0_INPUTS; docker0 inputs not configured" >&2
            docker0_inputs_failed=true
        fi
    fi
else
    rm -f "$DOCKER0_INPUTS"
fi

if ! cp "$TMPFILE" /etc/rsyslog.conf; then
    echo "Failed to update /etc/rsyslog.conf; not restarting rsyslog" >&2
    publish_state_or_log false
    exit 1
fi

systemctl restart rsyslog
rsyslog_status=$?

# The TLS state depends on the restart only, not on the docker0 inputs below.
if [ "$rsyslog_status" -eq 0 ]; then
    publish_state_or_log true
else
    publish_state_or_log false
fi

# Fail the unit only after the restart above, so loopback logging keeps working.
if $docker0_inputs_failed; then
    exit 1
fi
exit $rsyslog_status
