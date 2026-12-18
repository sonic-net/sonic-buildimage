#!/bin/bash
set -euo pipefail

if [[ $# != 1 || -z $1 ]]; then
    echo 'Usage: azure_acr_login.sh REGISTRY_NAME' >&2
    exit 1
fi

: "${REGISTRY_SERVER:?Set REGISTRY_SERVER to the Docker registry hostname}"
: "${REGISTRY_PORT:?Set REGISTRY_PORT to the Docker registry port}"
: "${DOCKER_CONFIG:?Set DOCKER_CONFIG to the job-private Docker configuration directory}"

# The login server is the registry name, optionally followed by a tenant suffix.
if [[ $REGISTRY_SERVER != "$1.azurecr.io" && $REGISTRY_SERVER != "$1-"?*.azurecr.io ]]; then
    printf 'REGISTRY_SERVER %s is not a login server for registry %s\n' "$REGISTRY_SERVER" "$1" >&2
    exit 1
fi

install -d -m 0700 "$DOCKER_CONFIG"

if ! command -v az > /dev/null; then
    installer=$(mktemp)
    trap 'rm -f "$installer"' EXIT
    curl --fail --location --retry 3 --proto '=https' --tlsv1.2 \
        https://aka.ms/InstallAzureCLIDeb -o "$installer"
    sudo -n bash "$installer"
fi
az version --output none
# Exchange a managed-identity token directly with the registry. This needs no
# subscription or Azure Resource Manager lookup, only registry RBAC permissions.
az login --identity --allow-no-subscriptions --output none
identity_token=$(az account get-access-token --scope https://containerregistry.azure.net/.default \
    --query accessToken --output tsv)
if [[ -z "$identity_token" ]]; then
    echo 'Azure returned an empty identity token' >&2
    exit 1
fi
exchange=$(printf '%s' "$identity_token" | curl --fail --silent --show-error --retry 3 \
    --proto '=https' --tlsv1.2 \
    --data-urlencode grant_type=access_token \
    --data-urlencode "service=$REGISTRY_SERVER" \
    --data-urlencode access_token@- \
    "https://$REGISTRY_SERVER/oauth2/exchange")
registry_token=$(printf '%s' "$exchange" | python3 -c \
    'import json, sys; print(json.load(sys.stdin).get("refresh_token") or "")')
if [[ -z "$registry_token" ]]; then
    echo 'ACR returned an empty refresh token' >&2
    exit 1
fi
printf '%s' "$registry_token" | docker login "$REGISTRY_SERVER:$REGISTRY_PORT" \
    --username 00000000-0000-0000-0000-000000000000 --password-stdin
