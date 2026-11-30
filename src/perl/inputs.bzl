"""Fetch the reviewed stable module package without changing the interpreter lock."""

def _perl_backport_input_impl(ctx):
    package = json.decode(ctx.read(ctx.attr.manifest))["trixie"]
    ctx.download(
        url = package["url"],
        sha256 = package["sha256"],
        output = "perl-modules.deb",
    )
    ctx.file("BUILD.bazel", "exports_files([\"perl-modules.deb\"], visibility = [\"//visibility:public\"])\n")

perl_backport_input = repository_rule(
    implementation = _perl_backport_input_impl,
    attrs = {"manifest": attr.label(mandatory = True, allow_single_file = True)},
)
