# GitHub Actions workflows

- [Minigraph retirement gate](#minigraph-retirement-gate)
- [Existing protection](#protected-configuration-files)
- [Auto-cherry-pick workflow](#auto-cherry-pick-workflow)

## Auto-cherry-pick workflow

The following examples use the `202205` branch.
1. pr_cherrypick_prestep:
```mermaid
graph
Start(Origin PR) --> A{merged?}
A -- NO --> STOP
A -- YES --> A1{Approved<br> for 202205<br> Branch?}
A1 -- NO --> STOP
A1 -- YES --> A2(pr_cherrypick_prestep)
B(pr_cherrypick_prestep)
B --> B1{cherry pick<br>conflict?}
B1 -- YES --> B2(Add tag:<br>Cherry Pick Confclit_202205) --> B3(Add comment:<br>refer author code conflict) --> STOP1(STOP)
B1 -- NO --> B4(Create New PR) -- success --> B5(New PR add tag:<br> automerge) --> B6(New PR add comment:<br>Origin PR link) --> B7(Origin PR add tag:<br>Created PR to 202205 Branch) --> B8(Origin PR add comment:<br>New PR link)
B4 -- fail --> STOP1
```

2. automerge:
```mermaid
graph
Start(PR azp finished successfully) --> A{author:<br>mssonicbld?}
A -- NO --> STOP
A -- YES --> B{tag:<br>automerge?} -- YES --> C(Merge PR)
B -- NO --> STOP
```

3. pr_cherrypick_poststep:
```mermaid
graph
A(PR is Merged) --> B{tag:<br>automerge?}
B -- YES --> B1{author:<br>mssonicbld?}
B1 -- YES --> B2{"title starts:<br>[action] [PR:123]"}
B2 -- YES --> C(Origin PR remove tag:<br> Created PR to 202205 Branch) --> D(Origin PR add tag:<br> Included in 202205 Branch)
B -- NO --> STOP
B1 -- NO --> STOP
B2 -- NO --> STOP
```

## Minigraph retirement gate

**Applies to pull requests targeting `master` in `sonic-buildimage`.**

The goal is to stop adding policy and dependencies to the legacy minigraph
configuration path while existing usage is migrated. A new parser default
or XML-based setup step adds more work to that migration and can introduce
another source of desired configuration.

**This check does not remove minigraph, change device behavior, or prove that
a configuration path is parser-free.** Existing consumers still need to work
until their replacements are qualified. Adding this workflow also does not,
by itself, make the check mandatory for merging.

### If your PR fails this check

1. Open the `minigraph-freeze` job and read the affected file and reason in
   **Check minigraph retirement policy**. The log links to this guide at your
   PR's exact revision; it does not post a separate PR comment.
2. For a frozen-file change, undo an accidental edit or request review of a
   necessary compatibility or retirement change. For an added dependency,
   replace the legacy usage with the appropriate configuration path described
   below. Do not move it to another file just to avoid the check.
3. If the finding looks incorrect, keep the relevant log and explain the
   intended behavior on the PR. An analysis error, checkout failure, or
   failing detector test is not evidence that your PR added a dependency;
   it must be investigated rather than treated as a successful check.

Do not weaken the detector, disable the workflow, or hide a legacy call to
make a PR pass. See [Questions and review](#questions-and-review) if you need
help choosing a replacement or explaining a finding.

### Protected paths and examples

Any addition, edit, deletion, rename, or mode change to these paths fails:

- `src/sonic-config-engine/minigraph.py`
- `src/sonic-config-engine/minigraph_ext.py`
- `src/sonic-config-engine/minigraph_custom.py`

The last path is an optional adapter and need not exist in a checkout.
Adding it is also checked; an adapter must not become a substitute place
for new parser policy.

| Proposed change | Expected result from this check |
| --- | --- |
| Add a platform-specific default to `minigraph.py`, or change a parser adapter. | Flagged: the parser and adapters are frozen. |
| Add a script that runs `sonic-cfggen -m` or `config load_minigraph`. | Flagged when statically recognized: this adds a legacy dependency. |
| Move an existing minigraph caller to a new file. | Flagged: new references are compared per file, not netted across the repository. |
| Remove an existing caller outside the frozen files without adding another legacy dependency. | Allowed by the detector; the replacement behavior still needs review and qualification. |
| Update Markdown documentation or an unrelated part of a non-frozen file without changing its detected dependencies. | No dependency violation; an analysis error can still fail the check. |

### Where should the change go instead?

- **Deployment-specific desired settings:** use the deployment's approved
  configuration producer and the desired CONFIG_DB JSON it supplies, often
  called golden configuration. Do not add a second default in the parser.
- **Lab-specific generation:** use the appropriate `sonic-mgmt` golden
  configuration generator rather than embedding lab policy in the image's
  parser. Existing lab generators may still consume minigraph; moving policy
  there is not, on its own, a parser-free migration.
- **Image or platform defaults:** obtain a separate ownership and application
  decision. This check does not require moving every default into golden
  configuration or removing `init_cfg.json.j2`. Do not use another image
  template or adapter merely to relocate the same competing policy.

For context on separating configuration policy from its consumer, see
[issue #28305](https://github.com/sonic-net/sonic-buildimage/issues/28305).

### Compatibility fixes, regression tests, and parser removal

A freeze must not prevent a necessary fix or the eventual removal of the
parser. However, these changes are not automatically exempt: even deleting
a frozen parser file fails, as does adding a recognized legacy call in a test.

Explain the exact change, why a legacy dependency is unavoidable or safe to
remove, the affected platforms/topologies, and the qualification evidence on
the PR. Qualification means preserving the relevant setup, expected
configuration, control/data-plane checks, and lifecycle/recovery behavior.
Skipping coverage or retaining an undisclosed minigraph fallback is not a
replacement.

**This patch provides no automatic exception mechanism.** Exception approvers
and a revision-scoped administrative process must be designated before the
check becomes mandatory. A contact's reply or a PR label does not make a
failed check pass or authorize a bypass.

### Questions and review

Use the PR discussion for technical questions and review decisions so the
context stays with the change. Include the failing job link, affected file,
reported reason, and intended behavior. If there is no PR yet, use a
[repository issue](https://github.com/sonic-net/sonic-buildimage/issues).

**Questions-only contacts:**

- Rithvick: [rimunagala@microsoft.com](mailto:rimunagala@microsoft.com)
- Vaibhav: [Vaibhav.Dixit@microsoft.com](mailto:Vaibhav.Dixit@microsoft.com)

These contacts can help clarify the guidance and route questions. Listing
them does not designate exception approvers or grant merge/bypass authority.
For code-review routing, see the repository's
[CODEOWNERS](https://github.com/sonic-net/sonic-buildimage/blob/master/.github/CODEOWNERS).
Keep any resulting technical decision on the PR; do not post secrets or
private operational data in public discussions.

<details>
<summary>Maintainer reference: exact coverage, limitations, and enforcement</summary>

### Detector behavior

For other changed files, `scripts/check_minigraph_freeze.py` compares counts
per file and reference between the checked-out test merge and its first
parent. Both guard jobs pin checkout to the event's merge SHA and verify
that its second parent is the expected PR head. This avoids comparing a
newer test merge against an older event base or unrelated upstream changes.
Missing or mismatched revisions fail the comparison.

The workflow subscribes to `opened`, `synchronize`, `reopened`, and `edited`.
An edit that changes the target branch therefore reevaluates the policy.
The minigraph job still runs only for `master`; release branches retain
the separate existing protected-file policy.

The detector recognizes named Python parser imports/aliases (including
relative imports), literal
`importlib.import_module` imports and simple bindings of their results,
literal file APIs and their imported aliases (including `Path`/`PurePath`
receivers), simple literal bindings and argument-list concatenation.
File calls select their path/source/destination arguments; pathlib methods
select the receiver (or explicit `self` for unbound calls). Write payloads,
encodings, error handlers and other non-path options are not file paths.
Literal `Path` components use POSIX joining rules, including replacement
of earlier components by a later absolute path.
Command extraction preserves the input's execution context:

| Input | Recognized command context |
| --- | --- |
| Python | Known `subprocess`/`os` command APIs and imported aliases use POSIX argument and shell semantics, including literal `shell` and `executable` options. `shell`/`exec_command` helpers take shell source; `command`/`run_command` split command strings into arguments. `getstatusoutput_noshell`, `check_output_pipe`, and `getstatusoutput_noshell_pipe` preserve executable strings and argument lists without shell splitting; all explicit pipeline stages and `cmd0` are checked. |
| Shell | Bash syntax trees identify executable positions, substitutions, quotes, continuations and here-documents. Common options of `sudo`, `env`, `command`, `exec`, `timeout`, `nice` and `nohup` are recognized. `bash`/`sh`/`dash` command strings support combined and separate options before `-c`, including ordered `-n`/`+n` and `-o`/`+o noexec`; following positional arguments are not commands. |
| YAML | YAML decoding preserves scalar quoting and folding. Command fields in root fragments and job/stage/step/task structures include namespaced Ansible `shell`/`command`, `cmd`/`argv`, and POSIX Azure `Bash@3`/`CmdLine@2` scripts. `Bash@3` honors `targetType`, defaulting to `filePath`: inline mode analyzes `script`; file mode analyzes the script-path operand and shell-expanded `arguments`, not unused inline text. Referenced script files are not loaded or followed. Azure `${{ if ... }}`, `${{ elseif ... }}`, `${{ else }}`, and `${{ each ... }}` wrappers are traversed within these command structures, preserving inherited interpreters and task context. GitHub `run` bodies honor step, job, then workflow shell precedence: `bash`/`sh` use shell analysis and `python` uses Python analysis. Simple explicit `bash {0}`, `sh {0}`, `dash {0}`, `python {0}`, and `python3 {0}` templates are also recognized. Display names, variables, environment values and shell selectors are not command bodies. |
| Jinja templates | The Jinja lexer distinguishes comments, control directives, expressions and raw blocks, including quoted delimiters and explicit whitespace control. Literal shell/YAML output alternatives preserve `if`/`elif`/`else` branches and inline fragments, including implicit empty branches. A `for` body is considered once as a static source occurrence, separately from its empty/`else` alternative. Expressions remain unknown; conditions, iteration counts, filters and included templates are not evaluated. This does not render templates. |

Literal bytes retain their type until a supported API boundary. POSIX
subprocess arguments, `executable`, `os.system`, the direct-argv helpers
above, and common byte-compatible file APIs normalize UTF-8 bytes for
analysis. Byte arguments are not shell-split unless that API invokes a
shell. `Path`/`PurePath` and `importlib.import_module` do not accept bytes;
byte literals are not converted into valid inputs for those APIs.

Jinja alternatives are not concatenated into one command. A single
dependency-bearing alternative supplies its reference counts; if multiple
alternatives contain references, counts are ambiguous and analysis fails.
This includes identical dependency-bearing alternatives and shared commands
outside a conditional: summing or taking a maximum could conceal added
source references. There is a limit of 64 output alternatives and 64 nested
control blocks, with no silent truncation. Unrelated mixed-format templates
retain best-effort relevance filtering, including identifiers assembled
across branch boundaries. Some existing conditional consumers may therefore
require manual investigation when edited.

Quoted shell punctuation, multiline literal diagnostics, and here-document
data supplied to commands such as `cat` are not treated as commands.
Literal heredocs and here-strings consumed as stdin by `bash`/`sh`/`dash`
are analyzed as shell source, even when the heredoc delimiter is quoted.
Direct redirection order, `-s`, noexec options and `-c` data-only input are
respected. Executable substitutions within expandable text are still checked.
For example, on POSIX,
`subprocess.run("sonic-cfggen -m")` names one executable; it does not invoke
a shell. Use an argument list or explicit `shell=True` in examples intended
to demonstrate an actual minigraph command.

`sonic-cfggen` option extraction uses its known option spellings and arities,
including short bundles such as `-Hm` and unique long abbreviations such as
`--minig`. Option values such as `--var=-m` are not minigraph flags. Keep this
option model synchronized with `src/sonic-config-engine/sonic-cfggen`; it
extracts dependencies, not all runtime argument validation or behavior.

It also checks literal minigraph XML access, including shell file-existence
and readability tests, and new shipped `minigraph.xml`
files, including symlinks, outside paths containing a `tests` component.
Literal XML operands remain a conservative signal, not proof of a runtime
file open.

Mixed-purpose files are not frozen wholesale. Markdown/RST documentation and
Python comments/docstrings are ignored. Unused Python fixture/assertion
strings are not executed commands, but actual new imports/calls in tests are
not exempt. XML fixture exclusion is not a blanket exemption for test code.

### Running the checker locally

Use Python 3.10 or later. These pinned packages, including the Jinja lexer
and its MarkupSafe dependency, are checker-only dependencies; they are not
installed into SONiC images by this change.

```sh
python3 -m pip install -r scripts/requirements-minigraph-freeze.txt
python3 -m unittest discover -s tests -p test_minigraph_freeze.py
python3 scripts/check_minigraph_freeze.py --base BASE_REVISION --head HEAD_REVISION
```

### Limits of a passing check

This is a static guard, not a full call graph or proof of unchanged behavior.
Changes behind an existing reference, or moves within a file that keep
reference counts unchanged, may pass. Dynamic commands, complex data flow,
alternate parser implementations, binary artifacts, and submodule contents
are not fully covered. Arbitrary custom wrapper contracts, other YAML task
schemas, advanced shell expansions, and template evaluation are outside
the supported command model. Imported API aliases and shell bindings are
conservative and do not provide scope/control-flow analysis. Other text
formats are best-effort shell inputs, not fully parsed languages: a
minigraph-related Makefile or other mixed-format file may fail analysis.

Unsupported Python syntax, unparseable shell/YAML input, unsupported or
ambiguous cfggen options, unsupported minigraph-related wrapper options,
unresolved execution options on literal
minigraph subprocess calls, decoding errors, or unavailable Git objects fail
analysis rather than return a clean result. Non-scalar YAML `cmd` arguments
and recursive/excessively expanded command structures also fail analysis.
YAML merge keys in command structures/defaults, unsupported Azure command
task versions, unresolved Bash `targetType` values and conditional mode
overrides fail analysis rather than silently dropping commands or guessing
an interpreter. These are explicit unsupported boundaries, not exemptions.
Unresolved shell/wrapper options with visible legacy references also fail
analysis; subprocess relevance includes its explicit executable override,
not only its argument list.
Non-UTF-8 byte arguments at supported API boundaries and byte arguments to
helpers with unsupported byte contracts fail analysis rather than disappearing.
Minigraph-related `run` bodies or interpreter selectors fail analysis when
the selected interpreter is unsupported or unresolved, instead of being
interpreted as Bash. Other languages and arbitrary custom interpreter
templates are not analyzed.
Unresolved expansion of executable stdin, indirect stdin routing through
pipelines/compound commands or nested shells, interactive stdin, read/write
descriptor aliases, and script descriptor indirection fail analysis.
Shell syntax outside the tree-sitter grammar
(including some escaped heredocs and descriptor forms) also fails analysis,
even when valid in Bash. This is not a complete model of stdin consumption
by arbitrary commands. Malformed Jinja lexical/control regions, excessive
branch expansion and ambiguous Jinja reference counts fail analysis.
Standard YAML escapes are
decoded as YAML, not as JSON. Investigate analysis failures separately from
policy violations; do not silently skip a file or disable the guard.

Utilities CLI/migration and `sonic-mgmt` generation/setup/facts need companion
checks in their own repositories. This master-only check does not enforce
their policies or add release-branch coverage.

### Enabling mandatory enforcement

Before treating the freeze as a merge requirement, repository administrators
must:

1. Designate exception approvers and a controlled process tied to the exact
   reviewed revision, not all future pushes to the PR.
2. Protect workflow definitions, the detector and its dependency manifest,
   and policy/exception controls
   using a trusted required workflow or appropriate required review rules.
   A checker executed from the PR checkout is not independently tamper-proof.
3. Require **`minigraph-freeze` from GitHub Actions on `master` only**.
   Do not also require `check-file` on the assumption that its scope is the
   same; the image-default policy is separate.
4. Verify both an allowed PR and a deliberately blocked PR, and account for
   direct-push controls, bypass permissions, and any merge queue.

This patch leaves repository settings in place. Administrators configure
whether the `minigraph-freeze` PR check is required for merging.

</details>

## Protected configuration files

**Existing protection:** The `check-file` job remains separate. It retains
protection of `init_cfg.json.j2` and, on release branches, `minigraph.py`.
On pushes to master or release branches, `check-file` compares the new tip
with the event's `before` SHA and checks both files.
This minigraph rollout proposes requiring only `minigraph-freeze` on master;
it does not decide image-default ownership or introduce mandatory enforcement
of `check-file`.
