#!/bin/bash

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
SCRIPT="${SCRIPT_DIR}/gnmi-native.sh"
TEST_ROOT="$(mktemp -d)"
TEST_SCRIPT="${TEST_ROOT}/gnmi-native.sh"
STUB_BIN="${TEST_ROOT}/bin"
TEMPLATE_FILE="${TEST_ROOT}/telemetry_vars.j2"
BLACKLIST_FILE="${TEST_ROOT}/paths_blacklist.txt"
trap 'rm -rf "${TEST_ROOT}"' EXIT

mkdir -p "${STUB_BIN}"
touch "${TEMPLATE_FILE}"

# Run the production launcher with only its fixed template, paths blacklist and
# telemetry paths redirected to test fixtures. If any of those production lines
# change, these checks fail instead of silently testing a different
# implementation.
# shellcheck disable=SC2016
sed \
    -e "s|^TELEMETRY_VARS_FILE=.*$|TELEMETRY_VARS_FILE=${TEMPLATE_FILE}|" \
    -e "s|^PATHS_BLACKLIST_FILE=.*$|PATHS_BLACKLIST_FILE=${BLACKLIST_FILE}|" \
    -e 's|^exec /usr/sbin/telemetry ${TELEMETRY_ARGS}$|printf "telemetry args:%s\\n" "${TELEMETRY_ARGS}"|' \
    "${SCRIPT}" > "${TEST_SCRIPT}"
chmod +x "${TEST_SCRIPT}"

cat > "${STUB_BIN}/sonic-cfggen" <<'EOF'
#!/bin/bash
printf '%s\n' "${GNMI_TEST_CONFIG}"
EOF

cat > "${STUB_BIN}/sonic-db-cli" <<'EOF'
#!/bin/bash
exit 0
EOF

chmod +x "${STUB_BIN}/sonic-cfggen" "${STUB_BIN}/sonic-db-cli"

assert_contains_once() {
    local description="$1"
    local output="$2"
    local expected="$3"
    local count

    count="$(grep -o -- "${expected}" <<< "${output}" | wc -l)"
    if [[ "${count}" != "1" ]]; then
        printf "FAIL: %s: expected one '%s', got %s\n%s\n" \
            "${description}" "${expected}" "${count}" "${output}" >&2
        exit 1
    fi
}

assert_not_contains() {
    local description="$1"
    local output="$2"
    local unexpected="$3"

    if grep -q -- "${unexpected}" <<< "${output}"; then
        printf "FAIL: %s: unexpected '%s'\n%s\n" \
            "${description}" "${unexpected}" "${output}" >&2
        exit 1
    fi
}

run_launcher() {
    if (( $# == 0 )); then
        GNMI_TEST_CONFIG="$(jq -cn '{
            certs: {
                server_crt: "/server.crt",
                server_key: "/server.key",
                ca_crt: "/ca.crt"
            },
            gnmi: {port: "50052", client_auth: "false"}
        }')"
    else
        GNMI_TEST_CONFIG="$(jq -cn --arg user_auth "$1" '{
            certs: {
                server_crt: "/server.crt",
                server_key: "/server.key",
                ca_crt: "/ca.crt"
            },
            gnmi: {
                port: "50052",
                client_auth: "false",
                user_auth: $user_auth
            }
        }')"
    fi
    run_launcher_config "${GNMI_TEST_CONFIG}" | tail -n 1
}

run_launcher_config() {
    GNMI_TEST_CONFIG="$1"
    export GNMI_TEST_CONFIG
    PATH="${STUB_BIN}:${PATH}" "${TEST_SCRIPT}" 2>&1
}

output="$(run_launcher)"
assert_contains_once "missing user_auth uses the secure default" \
    "${output}" "--client_auth cert"
assert_contains_once "missing user_auth configures certificate lookup" \
    "${output}" "--config_table_name GNMI_CLIENT_CERT"

output="$(run_launcher '')"
assert_contains_once "empty user_auth uses the secure default" \
    "${output}" "--client_auth cert"

output="$(run_launcher 'none')"
assert_contains_once "explicit none is forwarded" \
    "${output}" "--client_auth none"
assert_not_contains "explicit none does not configure certificate lookup" \
    "${output}" "--config_table_name GNMI_CLIENT_CERT"

output="$(run_launcher 'cert')"
assert_contains_once "explicit cert is forwarded" \
    "${output}" "--client_auth cert"
assert_contains_once "explicit cert configures certificate lookup" \
    "${output}" "--config_table_name GNMI_CLIENT_CERT"

output="$(run_launcher 'password')"
assert_contains_once "explicit password is forwarded" \
    "${output}" "--client_auth password"
assert_not_contains "explicit password does not configure certificate lookup" \
    "${output}" "--config_table_name GNMI_CLIENT_CERT"

config="$(jq -cn '{
    gnmi: {
        port: "50052",
        client_auth: "false",
        user_auth: "password",
        vrf: "mgmt"
    }
}')"
output="$(run_launcher_config "${config}")"
args_output="$(tail -n 1 <<< "${output}")"
assert_contains_once "certificate-free fallback remains plaintext loopback" \
    "${args_output}" "--noTLS --bind_address 127.0.0.1"
assert_not_contains "certificate-free fallback does not bind to management VRF" \
    "${args_output}" "--gnmi_vrf"
assert_contains_once "certificate-free management VRF emits warning" \
    "${output}" "certificate-free fallback is restricted to localhost"

config="$(jq -cn '{
    gnmi: {
        port: "50052",
        client_auth: "false",
        user_auth: "password",
        vrf: "default"
    }
}')"
output="$(run_launcher_config "${config}")"
args_output="$(tail -n 1 <<< "${output}")"
assert_contains_once "certificate-free default VRF remains supported" \
    "${args_output}" "--gnmi_vrf default"
assert_not_contains "certificate-free default VRF emits no warning" \
    "${output}" "certificate-free fallback is restricted to localhost"

config="$(jq -cn '{
    certs: {
        server_crt: "/server.crt",
        server_key: "/server.key",
        ca_crt: "/ca.crt"
    },
    gnmi: {
        port: "50052",
        client_auth: "false",
        user_auth: "password",
        vrf: "mgmt"
    }
}')"
output="$(run_launcher_config "${config}")"
args_output="$(tail -n 1 <<< "${output}")"
assert_contains_once "TLS listener preserves management VRF" \
    "${args_output}" "--gnmi_vrf mgmt"
assert_not_contains "TLS listener does not use plaintext fallback" \
    "${args_output}" "--noTLS"

output="$(run_launcher)"
assert_not_contains "missing save_on_set is not passed" \
    "${output}" "--with-save-on-set"

for save_on_set in true false; do
    config="$(jq -cn --arg save_on_set "${save_on_set}" '{
        certs: {
            server_crt: "/server.crt",
            server_key: "/server.key",
            ca_crt: "/ca.crt"
        },
        gnmi: {port: "50052", client_auth: "false", save_on_set: $save_on_set}
    }')"
    output="$(run_launcher_config "${config}" | tail -n 1)"
    assert_contains_once "save_on_set ${save_on_set} is forwarded" \
        "${output}" "--with-save-on-set=${save_on_set}"
done

output="$(run_launcher)"
assert_not_contains "missing enable_stream_multiplexing is not passed" \
    "${output}" "--enable_stream_multiplexing"

for multiplexing in true false; do
    config="$(jq -cn --arg multiplexing "${multiplexing}" '{
        certs: {
            server_crt: "/server.crt",
            server_key: "/server.key",
            ca_crt: "/ca.crt"
        },
        gnmi: {port: "50052", client_auth: "false", enable_stream_multiplexing: $multiplexing}
    }')"
    output="$(run_launcher_config "${config}" | tail -n 1)"
    assert_contains_once "enable_stream_multiplexing ${multiplexing} is forwarded" \
        "${output}" "--enable_stream_multiplexing=${multiplexing}"
done

for multiplexing in '' 'yes' 'true --insecure'; do
    config="$(jq -cn --arg multiplexing "${multiplexing}" '{
        gnmi: {port: "50052", user_auth: "password", enable_stream_multiplexing: $multiplexing}
    }')"
    output="$(run_launcher_config "${config}")"
    assert_not_contains "enable_stream_multiplexing '${multiplexing}' is not passed" \
        "$(tail -n 1 <<< "${output}")" "--enable_stream_multiplexing"
    assert_not_contains "enable_stream_multiplexing '${multiplexing}' adds no other flag" \
        "$(tail -n 1 <<< "${output}")" "--insecure"
done

for gnmi in '{user_auth: "password"}' '{save_on_set: "true"}' \
    '{port: "", user_auth: "password"}' '{port: null, user_auth: "password"}'; do
    config="$(jq -cn "{gnmi: ${gnmi}}")"
    output="$(run_launcher_config "${config}" | tail -n 1)"
    assert_contains_once "missing or empty port in ${gnmi} uses the default" \
        "${output}" "--port 8080"
done

for port in abc -1 '8080 --insecure'; do
    config="$(jq -cn --arg port "${port}" '{gnmi: {port: $port, user_auth: "password"}}')"
    status=0
    output="$(run_launcher_config "${config}")" || status=$?
    if [[ "${status}" == 0 ]]; then
        printf "FAIL: invalid port '%s' was accepted\n%s\n" "${port}" "${output}" >&2
        exit 1
    fi
    assert_contains_once "invalid port '${port}' is rejected" \
        "${output}" "Incorrect port value"
    assert_not_contains "invalid port '${port}' does not start the server" \
        "${output}" "telemetry args:"
done

output="$(run_launcher)"
assert_not_contains "missing paths blacklist file is not passed" \
    "${output}" "--paths_blacklist"

touch "${BLACKLIST_FILE}"
output="$(run_launcher)"
assert_contains_once "installed paths blacklist file is passed" \
    "${output}" "--paths_blacklist ${BLACKLIST_FILE}"

echo "gnmi-native user_auth launcher tests passed"
