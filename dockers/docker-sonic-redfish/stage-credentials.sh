#!/bin/bash
#
# stage-credentials.sh - bring externally provisioned certificates into the
# locations bmcweb expects, and fail closed once the unit has been
# provisioned.
#
# bmcweb reads a single combined server PEM and a hashed CA truststore, only at
# startup, and its paths are compile-time rather than arguments. The configured
# paths are therefore where certificates are delivered; this script reshapes
# them into what bmcweb reads and restarts it when they change.
#
# Configuration (CONFIG_DB). With no server_crt, server_key and ca_crt
# configured, nothing is staged and bmcweb serves its self-signed certificate:
#   REDFISH|certs   server_crt              server certificate path
#   REDFISH|certs   server_key              server private key path
#   REDFISH|certs   ca_crt                  CA certificate path
#   REDFISH|certs   client_crt_cname        trusted client common names,
#                                           read at startup by sonic-dbus-bridge
#
# Three modes (driven by supervisord):
#   --once   Stage what is already present, then exit. Runs before bmcweb, so a
#            box that boots with certificates installed serves them directly.
#   --guard  Gate every bmcweb start: re-stage from source when the staged files
#            are missing or invalid, refuse to start when the unit is
#            provisioned and none are valid, otherwise exec bmcweb-start.sh.
#   --watch  Watch the source and staged locations; restage and bounce bmcweb on
#            install, rotation or tampering. Reconciles every
#            ${BMCWEB_WATCH_INTERVAL}s and publishes status to STATE_DB.

set -u

# --- Configuration ---------------------------------------------------------
# Destinations bmcweb reads. Compile-time in bmcweb; the overrides exist for
# testing only.
HTTPS_DIR="${BMCWEB_HTTPS_DIR:-/etc/ssl/certs/https}"
AUTH_DIR="${BMCWEB_AUTH_DIR:-/etc/ssl/certs/authority}"
SERVER_PEM="${HTTPS_DIR}/server.pem"
BMCWEB_START="${BMCWEB_START:-/usr/bin/bmcweb-start.sh}"

# Set on the first successful staging and never removed here, so the unit
# stays marked as provisioned once it has been.
MARKER="${BMCWEB_MARKER:-/var/lib/bmcweb/provisioned}"

# Fingerprint of the last applied source set, to avoid redundant bmcweb bounces.
STAMP="${BMCWEB_STAMP:-/var/lib/bmcweb/.staged-credentials.stamp}"

# Upper bound on how long a change can sit unapplied when inotify events are
# missed.
INTERVAL="${BMCWEB_WATCH_INTERVAL:-60}"

# Certificate status (STATE_DB).
STATUS_KEY="REDFISH_CERT_STATUS|global"

# A failure returns non-zero and an empty result, which reads as unconfigured.
db_cmd() {
    local db="$1"
    shift
    sonic-db-cli -s "${db}" "$@" 2>/dev/null
}

log() { logger -t stage-credentials "$*"; echo "stage-credentials: $*"; }

# --- Configuration loading -------------------------------------------------

# There are no default paths: certificates are taken only from where CONFIG_DB
# says they are delivered. A read failure looks unconfigured, which stages
# nothing; the guard checks the staged copy alone, so a provisioned unit still
# starts on what it staged before.
load_config() {
    SERVER_CRT="$(db_cmd CONFIG_DB HGET 'REDFISH|certs' server_crt)"
    SERVER_KEY="$(db_cmd CONFIG_DB HGET 'REDFISH|certs' server_key)"
    CA_CRT="$(db_cmd CONFIG_DB HGET 'REDFISH|certs' ca_crt)"
}

# All three paths are set. A partial entry is treated as unconfigured.
configured() {
    [ -n "${SERVER_CRT}" ] && [ -n "${SERVER_KEY}" ] && [ -n "${CA_CRT}" ]
}

# Parents of the configured paths, deduplicated: the server pair and the CA may
# be delivered into different directories. Empty when unconfigured.
source_dirs() {
    configured || return 0
    printf '%s\n' "$(dirname "${SERVER_CRT}")" "$(dirname "${SERVER_KEY}")" \
                  "$(dirname "${CA_CRT}")" | sort -u
}

# --- Helpers ---------------------------------------------------------------

# The certificate parses and is inside its validity window. bmcweb rejects an
# expired or not yet valid certificate (for example on a BMC whose clock is
# behind).
cert_current() {
    openssl x509 -noout -checkend 0 -in "$1" >/dev/null 2>&1 || return 1
    local not_before start
    not_before="$(openssl x509 -noout -startdate -in "$1" 2>/dev/null | cut -d= -f2)"
    start="$(date -u -d "${not_before}" +%s 2>/dev/null)" || return 1
    [ "${start}" -le "$(date -u +%s)" ]
}

# A certificate and private key bmcweb will accept: the certificate is current,
# the key passes OpenSSL's consistency check (bmcweb runs the same check,
# EVP_PKEY_check), and the two correspond. The public key derived from each is
# compared, which works for RSA and EC. Both arguments may name one combined PEM.
pair_ok() {
    cert_current "$1" || return 1
    openssl pkey -in "$2" -check -noout >/dev/null 2>&1 || return 1
    local cert_pub key_pub
    cert_pub="$(openssl x509 -in "$1" -noout -pubkey 2>/dev/null)"
    key_pub="$(openssl pkey -in "$2" -pubout 2>/dev/null)"
    [ -n "${cert_pub}" ] && [ "${cert_pub}" = "${key_pub}" ]
}

# All files present and usable. Separate from staging so the watcher can test
# readiness before stopping a healthy bmcweb.
certs_ready() {
    configured || return 1
    [ -f "${SERVER_CRT}" ] && \
    [ -f "${SERVER_KEY}" ] && \
    [ -f "${CA_CRT}" ]     || return 1
    openssl x509 -noout -in "${CA_CRT}" >/dev/null 2>&1 || return 1

    # Mid-rotation the cert and key are replaced in two separate operations, so
    # they can briefly disagree; the pass is skipped until they correspond.
    pair_ok "${SERVER_CRT}" "${SERVER_KEY}"
}

# Combined fingerprint of the three source files (content-based).
fingerprint() {
    cat "${SERVER_CRT}" "${SERVER_KEY}" "${CA_CRT}" 2>/dev/null \
        | sha256sum | awk '{print $1}'
}

# The staged output is complete and valid. Checked on the destination only, so
# the answer does not depend on the source paths. Issuer differing from subject
# is what separates a provisioned cert from bmcweb's self-signed fallback.
# bmcweb replaces a server.pem it rejects with a self-signed certificate and
# starts anyway, so anything it would reject must fail here, before the guard
# lets it start.
staged_ok() {
    pair_ok "${SERVER_PEM}" "${SERVER_PEM}" || return 1
    local issuer subject
    issuer="$(openssl x509 -noout -issuer -in "${SERVER_PEM}" 2>/dev/null)"
    subject="$(openssl x509 -noout -subject -in "${SERVER_PEM}" 2>/dev/null)"
    [ -n "${issuer}" ] && [ "${issuer#issuer=}" != "${subject#subject=}" ] || return 1
    [ -f "${AUTH_DIR}/CA-cert.pem" ] || return 1
    local hash
    hash="$(openssl x509 -hash -noout -in "${AUTH_DIR}/CA-cert.pem" 2>/dev/null)"
    [ -n "${hash}" ] && [ -e "${AUTH_DIR}/${hash}.0" ] || return 1
}

# The unit has been provisioned at least once.
provisioned() {
    [ -f "${MARKER}" ]
}

# Record the provisioned state. The file explains itself to an operator.
mark_provisioned() {
    provisioned && return 0
    mkdir -p "$(dirname "${MARKER}")" 2>/dev/null
    cat > "${MARKER}" <<EOF
# Redfish certificate provisioning marker.
#
# While this file exists, bmcweb never falls back to a self-signed certificate:
# with no valid provisioned certificate staged it does not start at all, and it
# recovers on its own once valid certificates return.
#
# Do not delete this file except to return this BMC to the unprovisioned state.
provisioned_at=$(date -u '+%Y-%m-%dT%H:%M:%SZ')
EOF
    log "recorded provisioned state in ${MARKER}"
}

# Refresh the cert files bmcweb reads. Runs on first install AND every renewal.
# The sources are read once, into temp files next to their destinations. The
# temp files are validated and fingerprinted, and only then renamed into place,
# so what is installed is exactly what was checked even if the source symlinks
# are repointed mid-pass, and the stamp describes the installed bytes.
stage_certs() {
    certs_ready || return 1
    mkdir -p "${HTTPS_DIR}" "${AUTH_DIR}"
    local pem_tmp="${SERVER_PEM}.tmp" ca_tmp="${AUTH_DIR}/CA-cert.pem.tmp"

    # Combine cert + key into the single PEM bmcweb expects. It holds the
    # private key, so it is created 0600 rather than chmod'ed afterwards. umask
    # applies only on creation, so a leftover temp file goes first, and a
    # failed write leaves no partial key behind.
    rm -f "${pem_tmp}" "${ca_tmp}"
    if ! (umask 077 && cat "${SERVER_CRT}" "${SERVER_KEY}" > "${pem_tmp}") || \
       ! cp -f "${CA_CRT}" "${ca_tmp}"; then
        rm -f "${pem_tmp}" "${ca_tmp}"
        return 1
    fi

    # A rotation that lands between the readiness check and the copy can leave
    # a cert and key from different versions here. Nothing is installed then;
    # the next reconcile sees the settled pair.
    local hash
    hash="$(openssl x509 -hash -noout -in "${ca_tmp}" 2>/dev/null)"
    if ! pair_ok "${pem_tmp}" "${pem_tmp}" || [ -z "${hash}" ]; then
        log "staged output failed validation (source changed mid-pass or unusable CA); nothing installed"
        rm -f "${pem_tmp}" "${ca_tmp}"
        return 1
    fi
    # Same bytes and order as fingerprint() over the sources.
    local staged_fp
    staged_fp="$(cat "${pem_tmp}" "${ca_tmp}" | sha256sum | awk '{print $1}')"

    # Two renames, each atomic within its directory. The hash symlink is what
    # OpenSSL's add_verify_path() looks up.
    mv -f "${pem_tmp}" "${SERVER_PEM}" || return 1
    mv -f "${ca_tmp}" "${AUTH_DIR}/CA-cert.pem" || return 1
    ln -sfn CA-cert.pem "${AUTH_DIR}/${hash}.0" || return 1

    # The stamp advances only once the whole set is in place, so a failure
    # above leaves it behind and the next reconcile retries.
    mkdir -p "$(dirname "${STAMP}")" 2>/dev/null
    echo "${staged_fp}" > "${STAMP}" 2>/dev/null
    log "staged server.pem and CA truststore from ${SERVER_CRT} and ${CA_CRT}"
}

# bmcweb reads its certificates only at startup, so changes need a bounce.
# bmcweb is always started again, even after a failed stage, and the guard
# decides whether that start is allowed. The stamp advances only on success:
# advancing it on failure would pin the old certificate silently.
apply_and_bounce() {
    certs_ready || { log "credentials not ready; skipping"; return 1; }
    log "applying credentials and bouncing bmcweb"
    supervisorctl stop bmcweb >/dev/null 2>&1
    local rc=0
    if stage_certs; then
        mark_provisioned
    else
        log "staging failed; stamp not advanced, will retry on next reconcile"
        rc=1
    fi
    supervisorctl start bmcweb >/dev/null 2>&1
    return "${rc}"
}

# Published every watcher cycle, so a rotation that fails to land is visible.
# in_sync is the field to monitor; last_update doubles as a watcher heartbeat.
publish_status() {
    local src_fp applied serial in_sync last_error now mtls
    src_fp="$(fingerprint)"
    applied="$(cat "${STAMP}" 2>/dev/null || true)"
    serial="$(openssl x509 -noout -serial -in "${SERVER_PEM}" 2>/dev/null | cut -d= -f2)"
    now="$(date -u '+%Y-%m-%dT%H:%M:%SZ')"
    if ! configured; then
        in_sync="false"
        last_error="REDFISH|certs not configured"
    elif ! certs_ready; then
        in_sync="false"
        last_error="credentials not ready (missing files, unparseable or expired cert, invalid key, or cert/key mismatch)"
    elif [ "${src_fp}" != "${applied}" ]; then
        in_sync="false"
        last_error="source changed but not applied (staging pending or failing)"
    elif ! staged_ok; then
        in_sync="false"
        last_error="staged output missing, invalid, or self-signed"
    else
        in_sync="true"
        last_error=""
    fi
    if staged_ok; then
        mtls="true"
    else
        mtls="false"
    fi
    sonic-db-cli -s --authenticate STATE_DB HSET "${STATUS_KEY}" \
        source_fingerprint "${src_fp}" \
        applied_fingerprint "${applied}" \
        served_serial "${serial}" \
        in_sync "${in_sync}" \
        mtls_enforced "${mtls}" \
        last_update "${now}" \
        last_error "${last_error}" >/dev/null 2>&1 || \
        log "WARNING: could not publish cert status to STATE_DB"
}

# --- Modes -----------------------------------------------------------------

run_once() {
    if ! configured; then
        if provisioned; then
            log "WARNING: REDFISH|certs not configured on a provisioned unit; bmcweb will start only if a valid staged certificate is present"
        else
            log "REDFISH|certs not configured; bmcweb will use its self-signed cert"
        fi
        return 0
    fi
    if ! certs_ready; then
        if provisioned; then
            # If the staged copy is gone too, the guard is about to fail closed.
            log "WARNING: no credentials at ${SERVER_CRT} on a provisioned unit; bmcweb will start only if a valid staged certificate is present"
        else
            log "no credentials at ${SERVER_CRT}; bmcweb will use its self-signed cert"
        fi
        return 0
    fi
    # bmcweb has not started yet, so no bounce is needed. Staging now means its
    # first start already uses the real certificate.
    if stage_certs; then
        mark_provisioned
        log "staged provisioned credentials before bmcweb start"
    else
        log "staging failed at container start; guard/watcher will retry"
    fi
}

# supervisord runs this as the bmcweb program, so the checks hold whoever
# restarts bmcweb. exec hands supervisord bmcweb itself.
run_guard() {
    # Self-heal first, so a healthy unit never fails the gate spuriously.
    if ! staged_ok && certs_ready; then
        log "guard: staged certificates missing or invalid; re-staging from source"
        if stage_certs; then
            mark_provisioned
        fi
    fi
    # Fail closed: a provisioned unit never falls back to self-signed.
    # supervisord retries and eventually marks bmcweb FATAL; the watcher starts
    # it again once valid certificates appear. This path must stay fast: an exit
    # after supervisord's startsecs counts as a critical-process EXIT and
    # restarts the container.
    if provisioned && ! staged_ok; then
        log "guard: unit was provisioned before and no valid staged certificate exists; refusing to start bmcweb"
        exit 1
    fi
    exec "${BMCWEB_START}"
}

run_watch() {
    log "watching for credential changes (reconcile every ${INTERVAL}s)"
    # Re-arm each pass: inotify follows inodes, so an atomic replace ends the
    # watch.
    while true; do
        # Re-read so a change to the delivered paths needs no restart.
        load_config
        local dirs
        mapfile -t dirs < <(source_dirs)
        mkdir -p "${dirs[@]}" "${HTTPS_DIR}" "${AUTH_DIR}" 2>/dev/null

        # Reconcile before blocking: inotify queues nothing while this watcher
        # is down, so a change made in that window is caught here. Restage when
        # the source changed or the staged output itself is broken.
        if certs_ready; then
            local fp
            fp="$(fingerprint)"
            if [ "${fp}" != "$(cat "${STAMP}" 2>/dev/null)" ] || ! staged_ok; then
                apply_and_bounce
            fi
        fi
        # Recover from fail-closed. FATAL ends supervisord's own retries, not
        # explicit starts. Only FATAL is recovered; an operator stop is not.
        if staged_ok && supervisorctl status bmcweb 2>/dev/null | grep -q FATAL; then
            log "bmcweb is FATAL with a valid staged certificate; starting it"
            supervisorctl start bmcweb >/dev/null 2>&1
        fi
        publish_status
        # The staged locations are watched too, so tampering raises an event
        # rather than waiting for the next reconcile.
        inotifywait -q -t "${INTERVAL}" \
            -e create -e modify -e moved_to -e close_write -e delete \
            "${dirs[@]}" "${HTTPS_DIR}" "${AUTH_DIR}" >/dev/null 2>&1
        # Settle briefly so a multi-file drop is handled as one change.
        sleep 1
    done
}

load_config

case "${1:-}" in
    --once)  run_once ;;
    --guard) run_guard ;;
    --watch) run_watch ;;
    *) echo "usage: $0 --once|--guard|--watch" >&2; exit 2 ;;
esac
