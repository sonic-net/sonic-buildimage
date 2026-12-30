"""Stage the source-built FIPS OpenSSL headers and shared libraries into a TreeArtifact."""

def _openssl_sysroot_impl(ctx):
    out_dir = ctx.actions.declare_directory(ctx.label.name)
    ctx.actions.run_shell(
        inputs = [ctx.file.dev_tar, ctx.file.runtime_tar],
        outputs = [out_dir],
        command = """
set -euo pipefail
out="$1"
dev_tar="$2"
runtime_tar="$3"
stage="$(mktemp -d)"
trap 'rm -rf "$stage"' EXIT
mkdir -p "$out/include" "$out/lib"
tar -xf "$dev_tar" -C "$stage"
tar -xf "$runtime_tar" -C "$stage"
cp -a "$stage/usr/include/openssl" "$out/include/"
if [ -d "$stage/usr/include/x86_64-linux-gnu/openssl" ]; then
    cp -a "$stage/usr/include/x86_64-linux-gnu/openssl/." "$out/include/openssl/"
fi
cp -a "$stage/usr/lib/x86_64-linux-gnu"/libssl.so* "$out/lib/"
cp -a "$stage/usr/lib/x86_64-linux-gnu"/libcrypto.so* "$out/lib/"
""",
        arguments = [out_dir.path, ctx.file.dev_tar.path, ctx.file.runtime_tar.path],
        mnemonic = "StageOpensslSysroot",
        progress_message = "Staging OpenSSL sysroot for openssl-sys",
    )
    return [DefaultInfo(files = depset([out_dir]))]

openssl_sysroot = rule(
    implementation = _openssl_sysroot_impl,
    attrs = {
        "dev_tar": attr.label(allow_single_file = True, mandatory = True),
        "runtime_tar": attr.label(allow_single_file = True, mandatory = True),
    },
)
