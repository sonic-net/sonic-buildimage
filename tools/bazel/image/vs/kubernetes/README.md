The Kubernetes master VS disk adds the control plane to the ordinary VS
profile. Its nine OCI manifests use AMD64 digests resolved from the versions
in `rules/config`, and the Docker store retains kubeadm's image names and tags.

The five Kubernetes DEBs come from the same SONiC storage endpoint as
`build_debian.sh`. Mirantis v0.3.10 predates Trixie. Its official Bookworm
AMD64 DEB runs on Trixie and declares its minimum supported glibc and
libseccomp versions. The installer keeps that package's original payload and
metadata. The remaining Debian packages use the shared VS snapshot sources and
the local `requests.json`. Run the pinned `sonic-build-infra/apt/lock.py` with
`--sources` pointing to its `apt/sources.json` and `--requests` and `--lock`
pointing to this directory's `requests.json` and `apt.lock.json`.

The Python lock records its generation command in the header. From the
repository root on Linux AMD64, use the uv version in `tools/bazel/ci/uv.toml`
to regenerate the lock and check it the same way CI does. The constraints
identify distributions supplied by the VS host.

```sh
lock=tools/bazel/image/vs/kubernetes/python/requirements_lock.txt
python3 -B -m tools.bazel.ci.check_python_locks --write "$lock"
python3 -B -m tools.bazel.ci.check_python_locks "$lock"
```
