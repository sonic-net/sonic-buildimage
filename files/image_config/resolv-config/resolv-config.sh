#!/bin/bash
set -e

# RESOLV_CONFIG_* overrides are test hooks; production uses the defaults.
WD=${RESOLV_CONFIG_WORKDIR:-/var/run/resolvconf}
CONFIG_DIR=${WD}/interface
STATIC_CONFIG_FILE=mgmt.static
OPTIONS_CONFIG_FILE=mgmt.options
DYNAMIC_CONFIG_FILE_TEMPLATE=*.dhclient
RESOLVCONF=${RESOLV_CONFIG_RESOLVCONF:-/sbin/resolvconf}
RESOLV_CONF=${RESOLV_CONFIG_RESOLV_CONF:-/etc/resolv.conf}
RESOLV_CONF_TARGET=${RESOLV_CONFIG_RESOLV_CONF_TARGET:-/run/resolvconf/resolv.conf}
TEMPLATE=${RESOLV_CONFIG_TEMPLATE:-/usr/share/sonic/templates/resolv.conf.j2}
updates_disabled=false
static_mode=false
static_tmp=

cleanup_on_exit()
{
    local status=$?
    if [[ -n ${static_tmp} ]]; then
        rm -f "${static_tmp}" || true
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
            mv "${WD}"/${DYNAMIC_CONFIG_FILE_TEMPLATE} "${CONFIG_DIR}" 2>/dev/null || true
            "${RESOLVCONF}" --enable-updates || true
        fi
    elif [[ ${updates_disabled} == true ]]; then
        "${RESOLVCONF}" --enable-updates || true
    fi
}

trap cleanup_on_exit EXIT
trap 'exit 1' INT TERM

update_symlink()
{
    ln -sf "${RESOLV_CONF_TARGET}" "${RESOLV_CONF}"
}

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
        static_tmp=$(mktemp "${WD}/${STATIC_CONFIG_FILE}.XXXXXX")
        sonic-cfggen -d -t "${TEMPLATE},${static_tmp}"
        chmod 644 "${static_tmp}"
        pushd "${CONFIG_DIR}" >/dev/null
        mv "${static_tmp}" "${STATIC_CONFIG_FILE}"
        static_tmp=
        rm -f "${OPTIONS_CONFIG_FILE}"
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
        pushd "${CONFIG_DIR}" >/dev/null
        rm -f ${STATIC_CONFIG_FILE}
        # Restore dynamic configuration if it exists
        mv "${WD}"/${DYNAMIC_CONFIG_FILE_TEMPLATE} "${CONFIG_DIR}" 2>/dev/null || true

        # Keep DHCP nameservers and render configured search, domain, and
        # options separately. Domain is written as the search suffix only
        # when search is unset. The administrator's resolvconf base file
        # is left as it is.
        if [[ ${has_dns_options} == true ]]; then
            sonic-cfggen -d -t "${TEMPLATE},${OPTIONS_CONFIG_FILE}"
        else
            rm -f "${OPTIONS_CONFIG_FILE}"
        fi

        "${RESOLVCONF}" --enable-updates
        updates_disabled=false
        "${RESOLVCONF}" -u
        popd >/dev/null
    fi
}

clean-dynamic-conf()
{
    rm -f ${WD}/${DYNAMIC_CONFIG_FILE_TEMPLATE}
    rm -f ${WD}/postponed-update
}

case $1 in
    start)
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
