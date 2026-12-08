# Storage preparation

The private `scripts/storage.py` helper is not a public CLI and owns only
`.speciflow-project.json`.

Select the storage base in this order: an explicit base for this invocation;
the nearest ancestor `.speciflow` directory other than the account default;
then `~/.speciflow`.

The project identity is the Git common directory when the project is in Git,
or the supplied non-Git project root otherwise. The resolver returns distinct
`storage_base`, `data_root`, and `metadata_path` values:

| Resolver value | Meaning |
| --- | --- |
| `storage_base` | Shared base selected above |
| `data_root` | `<storage_base>/projects/<project-key>` — this project's data directory |
| `metadata_path` | `<data_root>/.speciflow-project.json` |

The `<data-root>` label in the other references means this returned `data_root`,
not `storage_base`. Append `planning/` or `beads/` directly to it as described in
[native roots](../SKILL.md#native-roots-and-isolated-repositories); the `projects/<project-key>` segment is already
included. Use the resolver's literal paths in an exact preview, not paths
reconstructed from labels.
When repeating an observed path or identifier, reproduce it verbatim. For a
brief continuation, refer to the unchanged approved preview instead of
shortening its values with ellipses; repeating the full preview or requesting
approval again is unnecessary.
When presenting a derived native root as a literal target, write its complete
path without ellipses. Compact outlines may instead use explicitly symbolic
targets such as `<data-root>/planning`.

The only SpeciFlow metadata is
the returned `metadata_path`, with exactly this
three-field schema:

```json
{"version":1,"project_identity":"<project identity>","project_key":"<project key>"}
```

It exists only to detect a project-identity collision at that path.

Use `resolve` when the active skill needs to locate project storage, including
read-only status, next and owner lookups. Run it for the selected project; pass
`--base` only for an invocation-explicit base. An already verified current or invocation-explicit
native or data root does not require storage discovery.

```text
storage.py resolve PROJECT [--base BASE]
storage.py init PROJECT [--base BASE]
```

`resolve` is read-only. Its successful exit establishes the returned paths and
metadata status, not the existence or health of any native owner. Missing
metadata is not proof of missing native roots; inspect the returned data root
and selected native interface. Invalid metadata blocks a conclusion from that
ambiguous binding. A failed or unavailable resolver leaves discovery unknown.

For `init`, require explicit skill invocation and the existing approval: resolve,
show the exact path and metadata, obtain approval, initialize, then continue to
the selected native owner's initialization. Storage preparation is not a terminal
lifecycle.

Never store workflow, process, or native-owner state in SpeciFlow storage.
