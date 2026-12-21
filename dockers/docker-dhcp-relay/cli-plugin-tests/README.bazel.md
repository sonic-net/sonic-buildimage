# DHCP relay CLI tests

`//dockers/docker-dhcp-relay/cli-plugin-tests:upstream_tests` executes all eight
existing CLI test files and their original mocks. This preserves the checks in
the legacy Docker recipe when Make selects the Bazel image path.

Run the target in the matching Trixie environment. It uses Common's existing
native test runtime, the published SONiC utilities wheel, and config-engine's
already locked Make SDK source and MockRedis inputs. The five additional test
imports have a separate lock; none is installed into the DHCP image by this
target. Tests run against a private installed utilities wheel and writable
copies of declared CLI fixtures, retaining pytest.ini's coverage reports.

The utilities wheel includes its original database fixtures. The host-services
`mock_configdb.py` fixture is a SHA256-verified `http_file` at Make's unchanged
gitlink `b9cbca03cd08313438b742f3eff87a9416e70d14`; the suite uses these original
fixtures rather than replacement mocks or undeclared neighboring checkouts.

Update the additional test lock by editing `requirements.in` and regenerating
it from the repository root:

```sh
python3 -B -m tools.bazel.ci.check_python_locks --write
```

It uses the `uv` on `PATH`; use the version that the `Python locks` workflow pins.

Keep `=` between each option and its value in the lock's header. Renovate
regenerates the lock from that command and reads only that form.

The standard rules_python source-wheel handling uses the matching runner's GCC
for the external Netifaces test dependency, as config-engine already does for
its source-only external wheels. No DEB package is generated.
