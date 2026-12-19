"""Generated inputs of a runtime lock's uv header, checked against its plan (runtime_requires.py)."""

_FILES = ["roots", "requires", "provided", "lock"]

def _workspace_file(file, attribute):
    if not file.is_source or file.owner.workspace_name:
        fail("%s must be a file committed in this repository, which Renovate reads: %s" % (attribute, file))
    return file.short_path

def _check_impl(ctx):
    output = ctx.actions.declare_file(ctx.label.name + "/requirements_lock.txt")
    args = ctx.actions.args()
    args.add("check")
    args.add("--plan", ctx.file.plan)
    for field in _FILES:
        file = getattr(ctx.file, field)
        args.add("--" + field, file)
        args.add("--%s-path" % field, _workspace_file(file, field))
    for file in ctx.files.constraints:
        args.add("--constraint", file)
        args.add("--constraint-path", _workspace_file(file, "constraints"))
    args.add("--output", output)
    args.add("--update-command", ctx.attr.update_command)
    ctx.actions.run(
        executable = ctx.executable._tool,
        arguments = [args],
        inputs = [ctx.file.plan] + [getattr(ctx.file, field) for field in _FILES] + ctx.files.constraints,
        outputs = [output],
        mnemonic = "PythonRuntimeRequiresCheck",
        progress_message = "Checking %{label}'s generated requires.in, provided.txt and lock header",
    )
    return [DefaultInfo(files = depset([output]))]

_ATTRS = {
    "plan": attr.label(allow_single_file = True, mandatory = True),
    "roots": attr.label(allow_single_file = True, mandatory = True),
    "requires": attr.label(allow_single_file = True, mandatory = True),
    "provided": attr.label(allow_single_file = True, mandatory = True),
    "lock": attr.label(allow_single_file = True, mandatory = True),
    "constraints": attr.label_list(allow_files = True),
}

_runtime_requires_check = rule(
    implementation = _check_impl,
    attrs = dict(_ATTRS, **{
        "update_command": attr.string(mandatory = True),
        "_tool": attr.label(default = ":runtime_requires", executable = True, cfg = "exec"),
    }),
)

def _runfile(ctx, file):
    return file.short_path[3:] if file.short_path.startswith("../") else ctx.workspace_name + "/" + file.short_path

def _quote(value):
    return "'" + value.replace("'", "'\"'\"'") + "'"

def _update_impl(ctx):
    output = ctx.actions.declare_file(ctx.label.name)
    tool = ctx.attr._tool[DefaultInfo]
    arguments = ["update", "--plan", '"$runfiles"/' + _quote(_runfile(ctx, ctx.file.plan))]
    for field in _FILES:
        path = _quote(_workspace_file(getattr(ctx.file, field), field))
        arguments += ["--" + field, path, "--%s-path" % field, path]
    for file in ctx.files.constraints:
        path = _quote(_workspace_file(file, "constraints"))
        arguments += ["--constraint", path, "--constraint-path", path]
    ctx.actions.write(output, """#!/bin/sh
set -eu
self=$0
case "$self" in /*) ;; *) self="$PWD/$self" ;; esac
runfiles=$self.runfiles
if [ ! -d "$runfiles" ]; then runfiles=${RUNFILES_DIR:?Missing runfiles}; fi
export RUNFILES_DIR="$runfiles"
: "${BUILD_WORKSPACE_DIRECTORY:?Run this with bazel run}"
exec "$runfiles"/%s %s "$@"
""" % (_quote(_runfile(ctx, tool.files_to_run.executable)), " ".join(arguments)), is_executable = True)
    runfiles = ctx.runfiles(files = [ctx.file.plan, tool.files_to_run.executable])
    return [DefaultInfo(executable = output, runfiles = runfiles.merge(tool.default_runfiles).merge(tool.data_runfiles))]

_runtime_requires_update = rule(
    implementation = _update_impl,
    executable = True,
    attrs = dict(_ATTRS, **{
        "_tool": attr.label(default = ":runtime_requires", executable = True, cfg = "exec"),
    }),
)

def runtime_requires(name, plan, roots = "roots.in", requires = "requires.in", provided = "provided.txt", lock = "requirements_lock.txt", constraints = [], **kwargs):
    """`name` is the lock, passed on only while requires.in, provided.txt and its header match the plan.

    `name + ".update"` (bazel run, `-- --uv <uv>`) rewrites them and the lock. `constraints` are parent locks
    the header names before provided.txt.
    """
    common = dict(plan = plan, roots = roots, requires = requires, provided = provided, lock = lock, constraints = constraints)
    _runtime_requires_update(name = name + ".update", **dict(common, **kwargs))
    _runtime_requires_check(
        name = name,
        update_command = "bazel run //%s:%s.update -- --uv \"$(command -v uv)\"" % (native.package_name(), name),
        **dict(common, **kwargs)
    )
