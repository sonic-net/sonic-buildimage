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

To regenerate the Python lock, run the following command in `python/` with
uv 0.12.18 and the build's Python 3.13 interpreter. The constraints identify
distributions supplied by the VS host.

```sh
uv pip compile --python 3.13 --python-platform x86_64-unknown-linux-gnu \
    --only-binary :all: --no-header --no-annotate --generate-hashes \
    --constraint constraints.txt requirements.in -o requirements_lock.txt
```
