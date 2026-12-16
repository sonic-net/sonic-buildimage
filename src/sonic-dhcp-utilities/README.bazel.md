# DHCP utilities source wheel

`//src/sonic-dhcp-utilities:sonic_dhcp_utilities_wheel` produces the existing
`sonic-dhcp-utilities` version 1.0 distribution. It preserves the three package
directories, DHCP option CSV, both console scripts, and setup.py metadata.
It does not build a DEB or resolve the image's runtime dependencies.

Build and test with the repository's Bazel 8.5.1 and Trixie configuration:

```sh
bazel build //src/sonic-dhcp-utilities:sonic_dhcp_utilities_wheel
bazel test //src/sonic-dhcp-utilities:upstream_tests \
  //src/sonic-dhcp-utilities:installed_wheel_test
```

The full upstream pytest suite runs through the existing component test runner
and Common's declared native runtime in the matching Trixie userspace. The
declared pytest-cov plugin retains setup.cfg's 80% coverage threshold. The installed-wheel test checks source
bytes, distribution metadata, CSV contents, entry-point imports and validation
behavior from the installed wheel, excluding the component source directory.

`requirements.in` and `requirements_lock.txt` pin build/test imports only.
The wheel retains setup.py's `psutil` and `freezegun` runtime requirements;
the Docker owner resolves the complete image closure from wheel metadata.
Unpinned entries take their version from the lock. To update the test lock,
edit `requirements.in` and regenerate it from the repository root, which keeps
the existing locked versions:

```sh
python3 -B -m tools.bazel.ci.check_python_locks --write
```

It uses the `uv` on `PATH`; use the version that the `Python locks` workflow pins.

Keep `=` between each option and its value in the lock's header. Renovate
regenerates the lock from that command and reads only that form.

Docker consumers install this wheel through the shared `wheel_layer` rule and
validate its runtime closure. No parallel direct-source installation is needed.
