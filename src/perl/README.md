# Archive::Tar security backport

This package-only backport fixes CVE-2026-9538 in the distribution-owned
`perl-modules-5.40` (Trixie) and `perl-modules-5.36` (Bookworm) packages.
It does not replace the interpreter, native libraries, or the module search path.
The installed Archive::Tar module version remains the distribution version;
the Debian package version gains `+sonic1`.

The tracked source patch adds the upstream 1 GiB **padded per-entry** read limit.
Unlike upstream's initial recovery behavior, an oversized entry terminates the
read without consuming its body or treating it as another header. Constructors
preserve the underlying read error. Invalid caller-supplied limits fail before
input reads. Valid archives below the limit retain their existing behavior.
Prior extraction and previously returned iterator entries cannot be rolled back.
Zero explicitly disables the limit for trusted consumers only.

`rebuild.py` verifies the pinned Debian package's SHA256, applies the source patch
without fuzz, and runs the tiny-fixture/mocked-read regressions before publishing
anything. It preserves all other package files, symlinks, dependencies and
ownership, regenerates checksums, and records the input/patch identity in
`/usr/share/sonic/security-backports/`. This is a reproducible binary-package
rebuild with an auditable source patch, not a full Perl source rebuild.
The original Debian licensing is retained.

Make builds run in the corresponding SONiC slave and check the base/host version
records against `packages.json` to prevent a stale backport downgrading a newer
vendor package. The Trixie Bazel build fetches the same hash-pinned stable input;
the existing APT lock still owns the interpreter and native libraries. Its OCI
runtime TAR and finalized controls come from the rebuilt `.deb`; the existing
owner-metadata rules record the replacement rather than leaving the old
installed package identity.
The native VS installer consumes that same runtime and the complete rebuilt
Debian control TAR. Debian version comparison refuses to downgrade either the
host or container base package. The native lock currently has older modules;
upgrading those pure modules to the reviewed stable baseline does not replace
the interpreter or native libraries. The VS product test checks the installed
module against the package receipt, not just an installed-version string.

From `src/perl`, run `make BLDENV=trixie DEST=<existing-output-directory>`
(or `BLDENV=bookworm`). The regular SONiC build installs the result into the host
image and the corresponding base image. Native Bazel targets are
`//src/perl:perl_modules`, `//src/perl:runtime_packages.json`, and
`//src/perl:rebuild_test`.

For packaging regressions, run
`python3 test_rebuild.py --input trixie=<pinned-original.deb>`
and optionally `--input bookworm=<pinned-original.deb>`. Tests verify that only the
intended module and provenance receipt change, all other payload/control fields
are preserved, builds are reproducible, and integrity/version failures do not
publish a replacement. Run each distribution's existing Archive::Tar suite
against the patched source as well.

When rebasing to a newer vendor package, update the reviewed SHA256/URL/version
in `packages.json` and the package filenames in this Makefile and `rules/perl.mk`.
Update the native VS expectation in
`tools/bazel/image/vs/expected_host_packages.json` to the final package version.
Re-evaluate and eventually remove this backport when the vendor supplies an
equivalent fix; do not silently downgrade newer security updates.

Legacy Bullseye/Centec definitions and private images are not qualified by these
Bookworm/Trixie inputs. Confirm their supported baseline and package ownership
separately before claiming complete platform or fleet coverage.

This per-entry limit does not bound aggregate archive size, entry count,
concurrency, CPU, or total service memory. Those are separate consumer policies.
Do not change kernel overcommit policy or run allocation/exhaustion payloads to
validate this fix.
