#!/bin/bash
set -e

# RESOLV_CONFIG_* overrides are test hooks; production uses the defaults.
WD=${RESOLV_CONFIG_WORKDIR:-/var/run/resolvconf}
CONFIG_DIR=${WD}/interface
STATIC_CONFIG_FILE=mgmt.static
OPTIONS_CONFIG_FILE=mgmt.options
SEARCH_CONFIG_FILE=mgmt.search
DYNAMIC_STATE=${WD}/mgmt-dns
DYNAMIC_CURRENT=${DYNAMIC_STATE}/current
DYNAMIC_CONFIG_FILE_TEMPLATE=*.dhclient
RESOLVCONF=${RESOLV_CONFIG_RESOLVCONF:-/sbin/resolvconf}
RESOLV_CONF=${RESOLV_CONFIG_RESOLV_CONF:-/etc/resolv.conf}
RESOLV_CONF_TARGET=${RESOLV_CONFIG_RESOLV_CONF_TARGET:-/run/resolvconf/resolv.conf}
TEMPLATE=${RESOLV_CONFIG_TEMPLATE:-/usr/share/sonic/templates/resolv.conf.j2}
updates_disabled=false
static_mode=false
record_tmp=
staged_dir=
writer_locked=false

cleanup_on_exit()
{
    local status=$?
    if [[ -n ${record_tmp} ]]; then
        rm -f "${record_tmp}" || true
    fi
    if [[ ${writer_locked} == true ]]; then
        rm -f "${DYNAMIC_STATE}/next-link" || true
        # A signal after the pointer moved must not remove the active files.
        if [[ -n ${staged_dir} && ${DYNAMIC_STATE}/$(readlink "${DYNAMIC_CURRENT}") != "${staged_dir}" ]]; then
            rm -f "${staged_dir}/${SEARCH_CONFIG_FILE}" "${staged_dir}/${OPTIONS_CONFIG_FILE}" || true
        fi
    fi
    if [[ ${status} -eq 0 ]]; then
        return
    fi
    if [[ ${static_mode} == true ]]; then
        # Match the update state to whichever resolver record survived.
        if [[ -f ${CONFIG_DIR}/${STATIC_CONFIG_FILE} ]]; then
            "${RESOLVCONF}" --disable-updates || true
        else
            # A failed first static install may have already moved DHCP aside.
            restore_dhcp_records || true
            "${RESOLVCONF}" --enable-updates || true
        fi
    elif [[ ${updates_disabled} == true && ! -f ${CONFIG_DIR}/${STATIC_CONFIG_FILE} ]]; then
        "${RESOLVCONF}" --enable-updates || true
    fi
}

trap cleanup_on_exit EXIT
trap 'exit 1' INT TERM

update_symlink()
{
    ln -sf "${RESOLV_CONF_TARGET}" "${RESOLV_CONF}"
}

restore_dhcp_records()
(
    # Debian resolvconf uses this lock when recording lease updates and releases.
    flock -w 10 9 || exit 1
    shopt -s nullglob
    local saved active
    for saved in "${WD}"/${DYNAMIC_CONFIG_FILE_TEMPLATE}; do
        active="${CONFIG_DIR}/${saved##*/}"
        if [[ -e ${active} ]]; then
            rm -f "${saved}" || exit 1
        else
            mv "${saved}" "${active}" || exit 1
        fi
    done
) 9>"${WD}/run-lock"

render_record()
{
    local output=$1
    shift
    sonic-cfggen -d -t "${TEMPLATE},${output}" "$@"
    chmod 644 "${output}"
}

replace_dynamic_link()
{
    rm -f "${DYNAMIC_STATE}/next-link"
    ln -s "$1" "${DYNAMIC_STATE}/next-link"
    mv -Tf "${DYNAMIC_STATE}/next-link" "$2"
}

prepare_dynamic_records()
{
    flock -w 10 9 || return 1
    local record target
    mkdir -p -m 755 "${DYNAMIC_STATE}"
    # A running system may have regular records from the previous script.
    # Seed the first slot with those bytes before replacing the files with links.
    if [[ ! -L ${DYNAMIC_CURRENT} && ( -f ${CONFIG_DIR}/${SEARCH_CONFIG_FILE} || -f ${CONFIG_DIR}/${OPTIONS_CONFIG_FILE} ) ]]; then
        mkdir -p -m 755 "${DYNAMIC_STATE}/a"
        for record in "${SEARCH_CONFIG_FILE}" "${OPTIONS_CONFIG_FILE}"; do
            if [[ -f ${CONFIG_DIR}/${record} ]]; then
                cp -p "${CONFIG_DIR}/${record}" "${DYNAMIC_STATE}/a/${record}"
            else
                rm -f "${DYNAMIC_STATE}/a/${record}"
            fi
        done
        if [[ ! -f ${DYNAMIC_STATE}/a/${SEARCH_CONFIG_FILE} && -f ${DYNAMIC_STATE}/a/${OPTIONS_CONFIG_FILE} ]]; then
            # The original record included both search and options. Keep its
            # search priority if the first render after migration fails.
            awk '/^search / {
                for (i = 2; i <= NF; i++)
                    if ($i == ".") $i = ".."
                print
            }' "${DYNAMIC_STATE}/a/${OPTIONS_CONFIG_FILE}" > "${DYNAMIC_STATE}/a/${SEARCH_CONFIG_FILE}"
            chmod 644 "${DYNAMIC_STATE}/a/${SEARCH_CONFIG_FILE}"
        fi
        replace_dynamic_link a "${DYNAMIC_CURRENT}"
    fi
    for record in "${SEARCH_CONFIG_FILE}" "${OPTIONS_CONFIG_FILE}"; do
        target="../mgmt-dns/current/${record}"
        if [[ $(readlink "${CONFIG_DIR}/${record}") != "${target}" ]]; then
            replace_dynamic_link "${target}" "${CONFIG_DIR}/${record}"
        fi
    done
} 9>"${WD}/run-lock"

publish_dynamic_records()
{
    prepare_dynamic_records
    local slot=a
    if [[ $(readlink "${DYNAMIC_CURRENT}") == a ]]; then
        slot=b
    fi
    staged_dir="${DYNAMIC_STATE}/${slot}"
    mkdir -p -m 755 "${staged_dir}"
    render_record "${staged_dir}/${OPTIONS_CONFIG_FILE}" -a '{"resolv_options_only": true}'
    # Only search suffixes get priority. Keep the full options record after
    # other interface records. Debian deduplicates the configured suffixes.
    sed -n '/^search /p' "${staged_dir}/${OPTIONS_CONFIG_FILE}" > "${staged_dir}/${SEARCH_CONFIG_FILE}"
    chmod 644 "${staged_dir}/${SEARCH_CONFIG_FILE}"

    # Both records follow the same link. Change it once while holding the
    # lock used by resolvconf readers, so they see one complete generation.
    {
        flock -w 10 9 || return 1
        replace_dynamic_link "${slot}" "${DYNAMIC_CURRENT}"
    } 9>"${WD}/run-lock"
}

clear_dynamic_records()
{
    flock -w 10 9 || return 1
    rm -f "${DYNAMIC_CURRENT}"
    rm -f "${CONFIG_DIR}/${OPTIONS_CONFIG_FILE}" "${CONFIG_DIR}/${SEARCH_CONFIG_FILE}"
    rm -f "${DYNAMIC_STATE}"/{a,b}/{"${OPTIONS_CONFIG_FILE}","${SEARCH_CONFIG_FILE}"}
} 9>"${WD}/run-lock"

start()
{
    update_symlink

    redis_failed=false
    has_static_mgmt_ip=false
    mgmt_ip_cfg=$(sonic-db-dump -t unix_socket -n CONFIG_DB -k "MGMT_INTERFACE|eth0|*") || { mgmt_ip_cfg="{}"; redis_failed=true; }
    if [[ ${mgmt_ip_cfg} != "{}" ]]; then
        has_static_mgmt_ip=true
    fi

    has_static_dns=false
    dns_cfg=$(sonic-db-dump -t unix_socket -n CONFIG_DB -k "DNS_NAMESERVER*") || { dns_cfg="{}"; redis_failed=true; }
    if [[ ${dns_cfg} != "{}" ]]; then
        has_static_dns=true
    fi

    has_dns_options=false
    options_cfg=$(sonic-db-dump -t unix_socket -n CONFIG_DB -k "DNS_OPTIONS*") || { options_cfg="{}"; redis_failed=true; }
    if [[ ${options_cfg} != "{}" ]]; then
        has_dns_options=true
    fi

    # An incomplete DB snapshot must not replace the last working resolver.
    if [[ ${redis_failed} == true ]]; then
        echo "resolv-config: Redis lookup failed; keeping current resolver configuration" >&2
        exit 1
    fi

    if [[ ${has_static_mgmt_ip} == true || ${has_static_dns} == true ]]; then
        # Apply static DNS configuration and disable updates
        static_mode=true
        updates_disabled=true
        "${RESOLVCONF}" --disable-updates
        # Render before moving DHCP records so a render error keeps the old DNS.
        record_tmp=$(mktemp "${WD}/${STATIC_CONFIG_FILE}.XXXXXX")
        render_record "${record_tmp}"
        mv "${record_tmp}" "${CONFIG_DIR}/${STATIC_CONFIG_FILE}"
        record_tmp=
        clear_dynamic_records
        pushd "${CONFIG_DIR}" >/dev/null
        # Backup dynamic configuration to restore it when the static configuration is removed
        mv ${DYNAMIC_CONFIG_FILE_TEMPLATE} "${WD}" 2>/dev/null || true

        "${RESOLVCONF}" --enable-updates
        updates_disabled=false
        "${RESOLVCONF}" -u
        updates_disabled=true
        "${RESOLVCONF}" --disable-updates
        updates_disabled=false
        popd >/dev/null
    else
        # Dynamic DNS configuration. Enable updates. It is expected to receive configuraution for DHCP server
        updates_disabled=true
        "${RESOLVCONF}" --disable-updates
        # Restore leases first so a renewal or release during cfggen updates
        # the active record. Keep static DNS until the new render succeeds.
        restore_dhcp_records
        if [[ ${has_dns_options} == true ]]; then
            publish_dynamic_records
        else
            clear_dynamic_records
        fi
        rm -f "${CONFIG_DIR}/${STATIC_CONFIG_FILE}"

        "${RESOLVCONF}" --enable-updates
        updates_disabled=false
        "${RESOLVCONF}" -u
    fi
}

clean-dynamic-conf()
{
    [[ -d ${WD} ]] || return 0
    # Network reconfiguration clears saved leases while DNS can restore them.
    {
        flock -w 10 9 || return 1
        rm -f "${WD}"/${DYNAMIC_CONFIG_FILE_TEMPLATE} "${WD}/postponed-update"
    } 9>"${WD}/run-lock"
}

case $1 in
    start)
        mkdir -p "${WD}"
        exec 8>"${WD}/sonic-dns-lock"
        flock -w 10 8 || exit 1
        writer_locked=true
        start
        ;;
    cleanup)
        clean-dynamic-conf
        ;;
    *)
        echo "Usage: $0 {start|clean-dynamic-conf}"
        exit 2
        ;;
esac
