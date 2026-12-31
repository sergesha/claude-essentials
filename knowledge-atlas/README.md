# Knowledge Atlas

For Codex and Claude Code, start with the [operator guide](skills/knowledge-atlas/SKILL.md)
and [MCP examples](docs/api.md#working-through-mcp) for reading complete sources,
checking citations, reviewing imports and recovering interrupted work.

Reviewed, versioned knowledge for Codex and Claude Code. Reuses PoC9's native
Wiki/Utopia pipeline, canonical Git packages, publication-selected graph/search,
knowledge application and portable historical vectors. The plugin adds durable
operations and shared authenticated HTTP, Python and MCP interfaces.

The **0.1.0** backend has passing native runtime and full lifecycle checks with both
Codex and Claude Code on macOS ARM64 and Ubuntu 24.04 ARM64. Local Docker
deployment also passed fresh runtime preparation, both provider lifecycles and
restore/search checks. See the verification report for evidence and limits.
Windows and ACP are outside this version; no external image release is claimed.

Version **0.2.0** adds the authenticated localhost [viewer](docs/viewer.md),
publication-bound questions and explicit clarification review. Docker is the
recommended qualified ARM64 deployment; native remains supported. Viewer-specific
verification is recorded separately from the established backend qualification.

[OpenWiki](docs/openwiki-integration.md) prepares draft pages and source
citations. Utopia extracts statements from those pages. Atlas shows signed
relations in the graph and can use the original documents when answering
questions. Indexing reports progress while the selected revision is being
prepared.

**Known limitations.** Generated Wiki pages can omit conditions or exceptions.
Graph labels can be broader or narrower than the statements they describe.
Check the cited source when the distinction affects a decision. Several search
results can refer to the same passage and provide no independent support.

Start with [installation](docs/installation.md), then [provider configuration](docs/providers.md)
and [API usage](docs/api.md). See [operations and review](docs/operations.md),
[package composition](docs/composition.md), [archives](docs/archives.md) and
[verification limits](docs/verification.md).

PoC source identities and adaptations are recorded in
`runtime/source-manifest.json`. Exact source, model and patch pins are packaged;
data, model weights, native builds and host credentials stay outside the plugin.
Redis, PostgreSQL and a full Utopia server are not dependencies of this backend.

## Install the plugin

Claude Code:

```text
/plugin marketplace add sergesha/claude-essentials
/plugin install knowledge-atlas@claude-essentials
```

Codex:

```sh
codex plugin marketplace add sergesha/claude-essentials
codex plugin add knowledge-atlas@claude-essentials
```

Plugin installation registers the skill and MCP launcher; it does not download
models, prepare TerminusDB, or authenticate your processing provider. Complete
[Docker setup](docker/README.md) or [native setup](docs/installation.md), set the
external configuration, and restart the host to use it. Keep credentials and
knowledge data outside the plugin. For later updates, use the repository's
[plugin update procedure](../docs/plugin-updates.md).

## Connect and select a project

For an existing Docker deployment, call `atlas_atlas_connect` with
`{"payload":{"container_name":"EXACT_CONTAINER_NAME"}}` on a fresh MCP connection.
For native use, call `atlas_atlas_list` without arguments to attach on demand.
List registered projects with `atlas_atlas_list` and verify a project with
`atlas_atlas_open` and `{"atlas_id":"REGISTERED_PROJECT_UUID"}`. Supply that UUID
on project calls. Connect separately to use another service.

Launch the local viewer with a registered project UUID. The sidebar **Project** chooser
switches between registered projects in the same service. It asks before
discarding unsent form text, and submitted background work continues in its
original project. [Local viewer usage](docs/viewer.md)

## Development

Use Python 3.12.16 and `uv sync --locked`, then `uv run pytest`. Native checks are
explicitly configured. See the [integrated qualification procedures](docs/verification.md#integrated-qualification)
for the prepared runtimes, exact ARM64 image and installed-wheel viewer. Run
`uv run knowledge-atlas --help` for service and runtime commands.

### Component boundaries

Knowledge Atlas composes third-party components. Atlas coordinates their work,
validates integration contracts, and manages review and publication. Implementing
a component’s domain logic inside Atlas requires separate explicit approval.

For each proposed change, check the following in order.

1. Check what the installed component version supports.
2. Check what the current upstream version supports.
3. Test whether configuration alone can meet the requirement.
4. Check whether changing how existing components work together is sufficient.
5. If a capability is missing, identify which upstream component should provide it.

Identifying where to extend a component does not authorize modifying it or
submitting changes upstream.

### Default relation selection

The default profile asks Utopia to check each proposed meaning against the
same participants, conditions, time and scope, including when reusing a type.
For example, one failed identity check does not establish that the check can
never guarantee identity. If the available types lose that distinction, the
statement can remain untyped with its supporting quote intact.

A local type must support a distinct search, grouping or comparison.
Both automatic review and manual acceptance require a sign-neutral meaning.
Review the actual definitions as well as the keys. A misleading name can
hide a denial. Explicitly configured profiles keep their own instructions.

### Relation polarity (D26)

A binary relation uses a single type for affirmation and denial. For example,
both “A supplies B” and “B is not supplied by A” use `supplies`, with A as
the provider. The latter has `polarity: negative` and appears as `NOT supplies`
in the graph. Explicit exclusion and contradiction remain distinct actions.

The existing Utopia phrase call offers signed choices for each eligible
relation. The adapter decodes only a validated selection. The temporary keys
stay in the call trace. There is no separate model call to classify the sign.
Larger requests and abstentions can affect runtime and ordinary fallback costs.
When the scope is unclear or a literal cannot faithfully express a denial,
leave the statement untyped with its supporting evidence.

Build a fresh atlas from the sources. The shared catalog drops six negated
entries. Existing unsigned catalogs and admission decisions are not migrated.
Keep the old instance available separately until the new one has been checked.

### Source coverage (D27)

Keep one extraction path from source documents through OpenWiki to Utopia.
Check the Wiki against the originals for missing claims, alternatives and
conditions that change the meaning. Record the supporting source passages
and check whether OpenWiki can restore the missing content. Citation span
coverage alone does not measure how much meaning was preserved.

If OpenWiki cannot recover a material omission, document the gap for review.
Running a second extraction directly on the originals requires a separate
decision.

## License

Knowledge Atlas uses the repository-wide MIT License. The bundled [LICENSE](LICENSE) is a copy for standalone distribution. Third-party components retain their own licenses and notices.
