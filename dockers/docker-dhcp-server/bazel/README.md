The DHCP server uses the Debian snapshots declared by the buildimage pin of
`sonic-build-infra`. The shared lock does not yet include Kea. The local request
adds its server and tcpdump, and the generated lock records their transitive
dependencies. To update it, use a checkout of the pinned infrastructure module
and the same Bazel binary used for buildimage.

```sh
dhcp_lock=dockers/docker-dhcp-server/bazel
python3 "$SONIC_BUILD_INFRA/apt/lock.py" update \
    --sources "$SONIC_BUILD_INFRA/apt/sources.json" \
    --requests "$dhcp_lock/requests.json" --lock "$dhcp_lock/apt.lock.json" \
    --registry https://raw.githubusercontent.com/sonic-net/sonic-bazel-registry/main \
    --registry https://bcr.bazel.build
python3 "$SONIC_BUILD_INFRA/apt/lock.py" check \
    --sources "$SONIC_BUILD_INFRA/apt/sources.json" \
    --requests "$dhcp_lock/requests.json" --lock "$dhcp_lock/apt.lock.json"
```
