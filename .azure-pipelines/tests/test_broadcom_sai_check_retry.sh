#!/usr/bin/env bash
# Run the pipeline's Broadcom SAI check step through the real top-level Makefile
# and scripts/run_with_retry. Only Makefile.work and sleep are stubs.
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
pipeline="${repo_root}/.azure-pipelines/azure-pipelines-build.yml"
step_name="Check Broadcom XGS and legacy-TH SAI API versions"
check_target="target/broadcom-sai-api-version-check"
other_target="target/other"

command -v make >/dev/null || { echo "make is required" >&2; exit 1; }

work="$(mktemp -d)"
trap 'rm -rf "${work}"' EXIT

awk -v name="displayName: \"${step_name}\"" '
    function flush() { if (found) { count++; printf "%s", body } body = ""; found = 0 }
    /^      - / { flush(); in_body = ($0 == "      - bash: |"); next }
    in_body && /^          / { body = body substr($0, 11) "\n"; next }
    { in_body = 0; if (index($0, name)) found = 1 }
    END { flush(); exit count != 1 }
' "${pipeline}" > "${work}/check.sh" && [ -s "${work}/check.sh" ] || {
    echo "Expected exactly one non-empty bash step named: ${step_name}" >&2
    exit 1
}

mkdir -p "${work}/scripts" "${work}/tools/bazel" "${work}/bin"
cp "${repo_root}/Makefile" "${work}/"
cp "${repo_root}/scripts/run_with_retry" "${work}/scripts/"
cp "${repo_root}/tools/bazel/direct_image_goals.mk" "${work}/tools/bazel/"

cat > "${work}/Makefile.work" <<'EOF'
.PHONY: bookworm docker-cleanup
bookworm docker-cleanup:
	@:

target/broadcom-sai-api-version-check: failures = $(CHECK_FAILURES)
target/other: failures = $(OTHER_FAILURES)
target/broadcom-sai-api-version-check target/other:
	@echo "$@" >> runs.log
	@[ "$$(grep -cx "$@" runs.log)" -gt "$(failures)" ] || { echo "stub failure: $@" >&2; exit 1; }
EOF

cat > "${work}/bin/sleep" <<'EOF'
#!/usr/bin/env bash
echo "$*" >> sleeps.log
EOF
chmod +x "${work}/bin/sleep"

{
    cat "${work}/check.sh"
    echo "make \$BUILD_OPTIONS ${other_target}"
} > "${work}/check_then_other.sh"

# run_case NAME SCRIPT CHECK_FAILURES OTHER_FAILURES TARGET RUNS SLEEPS EXIT
# Each case prints one line so that all of them fit in a short output tail.
run_case() {
    local name="$1" script="$2" target="$5" expected="runs=$6 sleeps=[$7] exit=$8"
    local status=0 result=zero runs sleeps actual message

    : > "${work}/runs.log"
    : > "${work}/sleeps.log"
    (
        cd "${work}"
        PATH="${work}/bin:${PATH}" BUILD_OPTIONS="SONIC_CONFIG_BUILD_JOBS=1" \
            SONIC_BUILD_RETRY_COUNT=3 SONIC_BUILD_RETRY_INTERVAL=600 \
            CHECK_FAILURES="$3" OTHER_FAILURES="$4" bash "${script}"
    ) > "${work}/output.log" 2>&1 || status=$?

    [ "${status}" -eq 0 ] || result=nonzero
    runs="$(grep -cx "${target}" "${work}/runs.log" || true)"
    sleeps="$(paste -sd ' ' "${work}/sleeps.log")"
    message="$(grep -m 1 -x "stub failure: ${target}" "${work}/output.log" || true)"
    actual="runs=${runs} sleeps=[${sleeps}] exit=${result}"

    if [ "${actual}" != "${expected}" ] || { [ "${result}" = nonzero ] && [ -z "${message}" ]; }; then
        echo "FAIL ${name}: got ${actual} (status ${status}), expected ${expected}, message '${message}'" >&2
        exit 1
    fi
    echo "ok ${name}: ${actual} (status ${status}), message '${message}'"
}

always=99
run_case "check fails" check.sh "${always}" 0 "${check_target}" 1 "" nonzero
run_case "check passes" check.sh 0 0 "${check_target}" 1 "" zero
run_case "other target fails after check" check_then_other.sh 0 "${always}" "${other_target}" 4 "600 600 600" nonzero
run_case "other target recovers after check" check_then_other.sh 0 1 "${other_target}" 2 "600" zero
