"""Source trees for the VS debug installer's /src/sonic_src.tar.gz."""

_EXTENSIONS = ["c", "cpp", "h", "hpp"]

def _index_tree(ctx, root, destination, roots):
    # Source repositories can contain nested BUILD files. Link only selected
    # leaf files into a single package, preserving their debugger paths.
    pending = [(root.realpath, destination)]
    for _ in range(128):
        if not pending:
            return
        directories = []
        for directory, prefix in pending:
            for item in directory.readdir():
                name = item.basename
                if name.startswith(".") or name.startswith("bazel-"):
                    continue
                output = prefix + "/" + name
                if output in roots:
                    continue
                if item.is_dir:
                    if item == item.realpath:
                        directories.append((item, output))
                elif name.rsplit(".", 1)[-1] in _EXTENSIONS and item.exists:
                    ctx.symlink(item, output)
        pending = directories
    fail("Debug source directory nested more than 128 levels: " + str(root))

def _checkout_sources(ctx):
    roots = {path: True for path in ctx.attr.checkout_dirs + ctx.attr.modules.values()}
    for subdir in ctx.attr.checkout_dirs:
        _index_tree(ctx, ctx.workspace_root.get_child(subdir), subdir, roots)
    for marker, destination in ctx.attr.modules.items():
        _index_tree(ctx, ctx.path(marker).dirname, destination, roots)
    ctx.file("BUILD.bazel", 'filegroup(name = "files", srcs = glob(["src/**"]), visibility = ["//visibility:public"])\n')

checkout_sources = repository_rule(
    implementation = _checkout_sources,
    attrs = {"checkout_dirs": attr.string_list(), "modules": attr.label_keyed_string_dict()},
    local = True,
)

def _archive_impl(ctx):
    mapping = {}
    inputs = {}
    for target, prefix in ctx.attr.groups.items():
        _add_files(mapping, inputs, target.files.to_list(), prefix)
    manifest = ctx.actions.declare_file(ctx.label.name + ".json")
    output = ctx.actions.declare_file("sonic_src.tar.gz")
    ctx.actions.write(manifest, json.encode(mapping))
    ctx.actions.run(
        executable = ctx.executable._tool,
        inputs = [manifest] + inputs.values(),
        outputs = [output],
        arguments = [manifest.path, output.path],
        mnemonic = "VsDebugSources",
    )
    return [DefaultInfo(files = depset([output]))]

def _add_files(mapping, inputs, files, prefix):
    for file in files:
        if file.extension not in _EXTENSIONS:
            continue
        path = file.short_path
        if path.startswith("../"):
            path = path.split("/", 2)[2]
        dest = prefix + "/" + path if prefix else path
        if dest in mapping and mapping[dest] != file.path:
            fail("Multiple debug sources for " + dest + ": " + mapping[dest] + ", " + file.path)
        mapping[dest] = file.path
        inputs[file.path] = file

source_archive = rule(
    implementation = _archive_impl,
    attrs = {
        "groups": attr.label_keyed_string_dict(allow_files = [".c", ".cpp", ".h", ".hpp"]),
        "_tool": attr.label(default = Label(":archive"), executable = True, cfg = "exec"),
    },
)
