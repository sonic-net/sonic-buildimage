# Image macro naming regression

Run with the repository's pinned Bazel version:

```sh
bazel query //tools/bazel/image/vs/macro_test:passed
```

Package loading invokes the **real** `sonic_vs_image` and its loaded rules for
three differently named VS/VPP instances plus one legacy-named instance. It
checks all declared targets and explicit intermediate output names, rejects
unscoped internal references, and compares all rule attributes after normalizing
only the instance namespace and the two platform-dependent filenames. This includes source-control targets, ordered host
layers, initramfs output groups, kdump's nested audit filegroup and installer
references. Two of the names use the same platform to catch platform-only output
namespacing. Duplicate targets or assertion failures make package loading fail.

This is a loading-only regression: fixture inputs intentionally do not exist.
Do not build the image targets in this package. The query neither analyzes nor
executes image, package or container producers; it does not qualify image builds
or runtime behavior. The `passed` filegroup has no dependencies.

The existing `//tools/bazel/image/vs:sonic-vs.bin` explicitly opts into
`legacy_names = True`, preserving its historical intermediate labels **and**
artifact filenames for product, initramfs and kdump consumers. Only one instance
per package may use that compatibility option. New callers should omit it so
all macro-owned names are derived from the caller's `name`. Installed paths and
the final installer filename remain unchanged.
