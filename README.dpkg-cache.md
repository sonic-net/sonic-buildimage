# DPKG build caching and cache-key validation

SONiC's build cache reuses previously built artifacts to reduce build time.
A correct cache key must capture the inputs that affect the artifact: source
and patch content, build flags, dependencies, and relevant build tooling.
Otherwise, changing an input can reuse an artifact built with the old input.

This guide complements the [SONiC Buildimage Guide](README.buildsystem.md).
The implementation is in [Makefile.cache](Makefile.cache), with package
declarations in `rules/*.dep` and `platform/**/*.dep`.

## What the PR gate does

The Azure Pipelines check **dpkg cache-key completeness (PR gate)** runs
[`scripts/audit_dep_completeness.sh`](scripts/audit_dep_completeness.sh).
It statically checks that build inputs are represented in cache dependency
declarations. Despite its name, the audit also covers Docker images, Python
packages, and the host root filesystem.

The gate does not build an image or compare binaries. It runs in parallel
with platform builds. In PR mode (`--base <target-branch-ref>`), it uses the
PR diff and finding provenance to identify blocking gaps. A pre-existing gap
can become blocking when a PR touches the relevant build-input file; a failure
does not necessarily mean the PR introduced the original omission. An exported
variable counts as touched when any line the PR adds or removes exports or
references it, including a line that is only edited or moved; if such a
variable provably cannot reach a cached artifact, record that in a waiver.

| Result | Meaning |
| --- | --- |
| P0 | Blocking cache-key finding; audit exits with status 1. |
| P1/P2 | Non-blocking risk findings requiring investigation. |
| P3 | Informational finding, including documented waivers. |
| Script/setup error | Investigate checkout, dependencies, or script execution rather than adding a cache waiver. |

A successful static audit is not proof that all cached artifacts are equivalent
to fresh builds.

## Find and reproduce a failure

1. Open the PR's failed Azure Pipelines check.
2. Open **dpkg cache-key completeness (PR gate)**, then
   **Audit PR for untracked build-cache inputs**.
3. Read the P0 rows and their explanations and suggested fixes. Identify the
   target, the input being consumed, and the file that should track it.

Run the same audit from the repository root on your PR branch:

```bash
# Use the remote for sonic-net/sonic-buildimage, not an out-of-date fork.
# Substitute the PR's actual target branch when it is not master.
git fetch upstream master
git submodule update --init --recursive
bash scripts/audit_dep_completeness.sh --verbose --base upstream/master
```

Here `upstream` must point to `sonic-net/sonic-buildimage`; use `origin` if
that is your upstream remote. A full-history checkout and initialized submodules
are important, particularly for rules owned by submodules. Resolve missing-base
or checkout warnings before trusting the result.

PR-diff scoping compares committed changes through `HEAD`. Commit the proposed
fix before the final `--base` run so its changed-file scope matches CI.
For investigation, a whole-tree scan also reads current working-tree content:

```bash
bash scripts/audit_dep_completeness.sh --verbose
bash scripts/audit_dep_completeness.sh --json > /tmp/cache-key-audit.json
```

Without `--base`, the audit is a backlog report, not the PR gate. A zero exit
status in that mode does not mean all findings have been fixed.

## Fix the input tracking, not just the check

Trace the input from the build recipe to the cache key. Prefer the narrowest
existing package-specific mechanism:

| Finding | Typical fix |
| --- | --- |
| Build flag changes package content | Track its value in the owning target's `_DEP_FLAGS`. |
| Recipe, helper, or template is not hashed | Add its path to the appropriate `_DEP_FILES` list. |
| Package source is not hashed | Follow the existing `_SMDEP_FILES` and `_SMDEP_PATHS` pattern for that source tree. |
| Source-built package lacks cache declarations | Add a `.dep` file using a comparable package as the reference, and ensure the build includes it. |
| Derived package is missing from saved artifacts | Register it under the correct top-level package with `add_derived_package`. |
| Built artifact is consumed without a dependency edge | Declare the appropriate build dependency in the owning `.mk` file. |
| Host rootfs input is not tracked | Inspect `RFS_DEP_FILES` or the RFS-specific flag wiring in `Makefile.cache`. |

For example, if `MY_FEATURE` changes a package's build output, its owning
`.dep` file can include:

```make
$(MY_PACKAGE)_DEP_FLAGS += $(MY_FEATURE)
```

If a helper script affects that package's output:

```make
$(MY_PACKAGE)_DEP_FILES += scripts/my_package_helper.sh
```

These are illustrative declarations: use the actual package variable and check
that no later `:=` assignment overwrites them. Preserve existing common flags,
file lists, source tracking, and dependency declarations. A `.dep` file must be
wired into the build, not merely exist.

Keep flags package-specific unless they genuinely affect every target. Do not
put raw credentials in `_DEP_FLAGS`; use an existing secret-fingerprint mechanism
where applicable. Sibling in-repository quilt patch directories are tracked
generically by `Makefile.cache`; inspect that wiring before adding duplicate
package-specific enumeration.

After fixing the declaration, rerun the PR-mode audit and perform the relevant
package validation. For a cache-correctness change, verify that changing the input
changes the affected key, and that cache restore or rebuild produces the intended
artifact. Merely clearing the cache or building once with caching disabled does
not fix an incomplete key.

Sedutil uses a private, target-specific shell wrapper with a `0022` umask so
directory permissions do not depend on the worker's umask. Its `.dep` tracks
the wrapper and the configured umask value, invalidating older cached packages
without changing shared build recipes or other packages' cache keys.

NVIDIA BlueField applies the same wrapper and tracked umask to the SDK and SAI
packages it downloads. Downloaded and cache-restored `.deb` files then have the
same mode, while the packages stay cached and keep contributing their keys to
dependents such as the OFED kernel modules and syncd.

## Scheduled cache-equivalence validation

The separate `Azure.sonic-buildimage.cache-equivalence` pipeline builds two
uncached trees (A/B) and one cache-reading tree (C), then compares their artifacts
using an A/B non-determinism baseline. Its default weekly run covers all eight
platform legs. For an initial manual validation, select `vsOnly: true`; this
runs the VS A/B/C jobs, comparison, and independent whole-tree audit.

To keep a separately validated VS result and validate only the other seven
platform legs, use `vsOnly: false` and `skipVs: true`. This excludes VS from
all A/B/C and comparison matrices; it does not import or relabel the earlier VS
artifacts. Record that result's original source and run separately.
`vsOnly: true` takes precedence over `skipVs`. The default remains all eight legs.

For targeted recovery after a platform-specific fix, set
`platformFilter: [mellanox, nvidia-bluefield]` (or another list of cache
namespaces). It filters every A/B/C/comparison matrix, intersected with the
VS selectors, without weakening provenance or comparison checks. An empty
list preserves the normal matrix; invalid or empty effective selections fail
the run. Use a new immutable package source for code changes, not fresh-A
outputs from the previous source. JSON-encode the list as a string when passing
it in Runs REST API `templateParameters`.

If some fresh A jobs have already completed, `reuseFreshA` can map their cache
namespaces to the original build IDs. Only those A jobs are skipped; B/C consume
the original immutable slave locks, and comparison downloads the original A
trees directly. Both artifacts must exist. Set `buildSourceVersion` to that
original full source SHA so new A/B/C jobs use the same package source while
the comparison tools come from the new run. All transferred-artifact, source,
platform, architecture and generated-input checks still apply; nothing is
republished or relabeled. For example:

```yaml
vsOnly: false
skipVs: true
buildSourceVersion: <original-full-source-sha>
reuseFreshA:
  broadcom: <completed-build-id>
  mellanox: <completed-build-id>
```

To produce missing A trees while retained A jobs are still running elsewhere,
set `freshAOnly: true` and exclude those retained namespaces with `reuseFreshA`.
This deliberately skips B/C and comparison: it is not equivalence evidence.
Once all A trees and locks are available, run normally with the completed A
build IDs in `reuseFreshA`. When using the Runs REST API, JSON-encode the
`reuseFreshA` object as a string inside `templateParameters`.

A, B, and C run in separate, sequential stages with a 24-hour budget per build
and clean workspaces. This avoids spending one shared job timeout on three
image builds, without increasing concurrent demand on the shared agent pools.
Package concurrency retains the build system's CPU/memory-based default; inner
Make concurrency is limited to four. A four-CPU worker therefore builds one
package at a time rather than risking memory exhaustion with parallel packages.
Initialization receives the selected platform and architecture as well:
otherwise `make init` defaults to amd64 and leaves an extra amd64 mirror input
that changes native ARM slave tags even after subsequent ARM configuration.

Completed jobs transfer only comparison inputs (debs/udebs, wheels, Docker
archives, and installers), preserving their target-relative paths. Compilation
workspaces are not copied. The comparison job downloads artifacts from the
current run and verifies every transferred file's SHA256, source revision,
platform/architecture, generated slave inputs, and immutable slave image IDs.
Input drift fails validation instead of being misclassified as cache drift.
The actual executed revision matters: `files/build/versions` points to
`versions-public`, so updated merge-branch version locks can change slave tags.
Every job explicitly detaches HEAD at `Build.SourceVersion` before running
repository scripts; build and audit jobs then initialize submodules at that
commit's pins. This corrects agent checkouts that resolve a moving PR merge ref
after a long queue delay. Expected, agent-selected, and pinned revisions are
recorded in `diagnostics/checkout.txt`.

Cache preflight uses the existing privileged NFS validator, matching the rootful
Docker daemon's host-path lookup rather than requiring the non-root agent to
traverse or read `/nfs/dpkg_cache/<namespace>`. The probe resolves automounts and
rejects missing or non-NFS backing filesystems. It does not create cache
directories or change their permissions; cache access inside the slave remains
the responsibility of the existing Make cache initialization. Privileged path
and mount diagnostics are preserved in `cache-source.txt`, including on failure.

The pipeline uses `MIRROR_SNAPSHOT=y`, matching the official slave publisher's
APT sources and computed image tags. The default non-snapshot profile computes
different tags that the official publisher does not supply. All A/B/C builds
use the same snapshot policy; this does not enable dpkg artifact-cache reads.

The pipeline pulls matching build-slave images and sets
`SONIC_SLAVE_REQUIRE_PREBUILT=y` to prevent memory-intensive local slave-image
builds on its workers. The flag is opt-in; other builds retain their existing
fallback behavior. If a required image is unavailable, build and publish its
computed tag on a suitably provisioned publisher using the same source,
architecture, and build options before retrying. Do not substitute an older
slave image to bypass the prerequisite. Reusing the build environment does not
enable dpkg artifact caching in A/B.

A selects the computed slave tags once, records their registry digests and
content-addressed image IDs, and publishes `cache-equivalence-slaves-<namespace>`.
B/C pull those exact digests and tag the verified content IDs locally before
configuration. Image IDs are checked again after configuration and compilation.
This prevents a publisher replacing a tag between jobs from changing the build
environment silently; matching Dockerfile/version hashes alone are insufficient.

For manual VS recovery only, `reuseBuildId` selects a prior run's completed
fresh B and cache-restoring C artifacts. Supply `reuseSourceVersion` (their full
original source SHA) and `reuseSlaveImages`, an object keyed by `bookworm` and
`trixie`; each entry contains `image` (the original computed local tag) and
`reference` (the matching registry repository followed by `@sha256:<digest>`).
Derive registry digests from the original pull logs and verify their image config
IDs match the manifests; do not resolve today's mutable tags instead.
Recovery verifies every reused file, identical B/C provenance and C cache
evidence before building anything. It rebuilds only fresh A, at the original
package source, with the supplied immutable images. Its generated inputs must
match B/C before compilation starts. Pipeline tooling stays at the new pipeline
revision; both revisions and the reused run ID are published separately.
Compare downloads the recovered A and original B/C without rewriting manifests
or relaxing any provenance/integrity checks, then creates new baseline/report
artifacts. A mismatched original A cannot be reused as a valid baseline.
Recovery does not rerun the independent audit or claim it as current-run proof.

If all three build artifacts already exist with matching provenance, also set
`reuseABuildId` to the run containing fresh A. This selects **comparison only**:
no audit, image build or package build runs. `reuseBuildId` still selects B/C;
`reuseSourceVersion` remains the original package SHA. Unlike A-only recovery,
comparison only is not limited to VS: `platformFilter`, `vsOnly` and `skipVs`
select namespaces as in a normal run, so list only namespaces the reused runs
built. The current pipeline revision supplies comparison tooling. All three
original manifests and file hashes are verified unchanged before a new fresh
A/B baseline and A/C report are generated. `reuseSlaveImages` is not needed when
no image is rebuilt. Invalid or empty effective selections still fail the run.

Comparison jobs check their extraction prerequisites before downloading build
artifacts. Missing wheel, squashfs, disk-image, partition, ext filesystem and
ELF tools are installed using noninteractive APT, then checked again. A missing
tool fails the job rather than generating an incomplete baseline. Baselines
with extraction errors are not valid proof, even if a report artifact exists.

Every Linux kernel build stamps its own identity into `vmlinux` and
`System.map`, even from identical sources: the build date, a throwaway
module-signing key generated for that build, the built-in initramfs file times
and the build-id. A different key length also moves the two symbols that mark
the end of the certificate list. `scripts/cache_kernel_identity.py` accepts a
kernel difference only when every differing byte is one of these. The signing
certificate must be a single self-signed "Build time autogenerated kernel key";
recorded sizes and moved symbol addresses must match it. Each build must use
one consistent date. Any other changed byte, including in code, data or debug
information, remains a semantic difference.

Installer inspection understands ONIE shell/tar/ZIP payloads and compressed
qcow2 disks with DOS or GPT partition tables. It never executes installer code
or mounts a filesystem. Squashfs inspection runs under `fakeroot`, retaining
ownership, permissions, hardlinks and security xattrs without root privileges.
All rootfs and ONIE payload members are checked, including nested archives; only
timestamps and container compression/layout are ignored. Original manifests,
changed member paths and extraction failures are saved under
`installer-details/` in each report. Baselines match actual changed members,
never just an image size or a
count of changed files. Unreadable/partial payloads are errors, not equivalence.
Archive decoding requires matching payload magic as well as a recognized
filename suffix. Plain-text dpkg alternatives records ending in `.gz` are
compared as raw bytes; recognized but corrupt compressed archives remain errors.
Failures identify the full nested member path. Seekable ONIE/ZIP members are
read directly rather than copying the complete ZIP payload to temporary disk.
Embedded Docker stores are compared through validated image, ordered-layer and
overlay references, not random storage IDs. Tar hardlink payload-member choice,
OverlayFS work-whiteout inode names, derived layer-size accounting and Docker's
recreated host backing-device identity are canonicalized. Payload bytes,
permissions, owners, xattrs, hardlink groups and individual image-config fields
remain checked. A redundant copy-up of an unlinked, raw regular file is cosmetic
only when its complete metadata and content match the nearest visible parent
file. Whiteouts, opaque or non-directory ancestors, xattrs, hardlink groups and
intervening changes prevent this normalization; the original copy-up and parent
paths remain in reference diagnostics. For dpkg checksum manifests, hashes of
compressed documentation
absent from the image are derived build metadata; their paths, all present-file
checksums and all non-documentation checksums remain checked; checksum-record
ordering is cosmetic. In dpkg `status` and `status-old`, numeric `Installed-Size`
is derived disk accounting, matching the package comparator's policy; package
versions, installed state, dependencies and all other fields remain checked.
Original reference hashes and storage identities are retained in each installer's
reference diagnostics without exposing image-config scalar values.

A C build with no recorded cache restores fails rather than claiming equivalence.
Missing comparison reports mean validation did not complete, not that the cache
passed. Each leg publishes build logs, resource diagnostics, cache-hit evidence,
under `cache-equivalence-diagnostics-<A|B|C>-<namespace>`. Comparison manifests
and report availability use `cache-equivalence-diagnostics-compare-<namespace>`.
Baseline and comparison reports are published only when generated; the
whole-tree audit runs once in its own job.

## Leave out a dependency that the recipe does not read

A target's key includes the packages in its dependency lists (`_DEPENDS`,
`_RDEPENDS` and the other lists that `GET_MOD_DEP_SHA` reads). If the recipe
provably does not read one of them, for example because Bazel builds the target
from registry modules, list that package in `<target>_CACHE_KEY_IGNORE_DEPS` in
the target's `.dep` file instead of deleting the dependency. Only the key
leaves the package out. The lists still order the build, install the
dependencies first and feed the images and the SBOM. The local-change check
still reads the package: when its recipe runs in the same make run, a local
change to it makes the target save to the local cache instead of the global
one. [`rules/p4rt.dep`](rules/p4rt.dep) is an example. A wrong entry serves
stale artifacts and, if the package was built in an earlier make run, can save
an artifact built from its uncommitted changes to the global cache. So explain
the entry in a comment and add a test that fails if the recipe starts reading
the package.

## Use an AI assistant to investigate

Give a repository-aware, organization-approved AI coding assistant the P0
finding, the PR diff, and the relevant `.mk`/`.dep` files. Do not include
credentials or other sensitive build values. For example:

```text
Investigate this dpkg cache-key completeness gate failure:
<paste the P0 finding and explanation>

Trace the reported input through the build recipe and Makefile.cache.
Check whether it changes the cached artifact and whether it is already
tracked directly or transitively. Propose the smallest correct fix using
existing package-specific declarations. Preserve existing dependencies.
Do not disable the gate or add a waiver just to make it pass.
Explain why the key now tracks the input, rerun the audit against the PR
target branch, and report the exact command and result.
```

Review the proposed change yourself. AI output and a passing static check are
not substitutes for understanding which artifact consumes the input.

## Suspected false positives and review

If the input is already keyed or cannot affect the cached artifact, document the
actual data flow. For example, an installer-only input consumed after cached
rootfs restoration may not belong in the first-stage rootfs key.

[`scripts/cache_key_export_waivers.tsv`](scripts/cache_key_export_waivers.tsv)
contains justified variable waivers. Waivers are not a general-purpose way to
suppress failures: check all uses covered by a waiver and explain why none create
an untracked cached-content input. If the audit fails to recognize existing
tracking, prefer a focused analyzer correction with a regression test.

Changes to the analyzer or waiver file should include the before/after findings
and evidence that genuine missing inputs are still reported. Separate broader
audit corrections from unrelated package changes when practical.

**Add `@aaronber0614` as a reviewer on PRs fixing failures from this gate,
including changes to the audit script or its waivers.** Include the finding,
the reason for the fix, and the audit command and result in the PR description.
