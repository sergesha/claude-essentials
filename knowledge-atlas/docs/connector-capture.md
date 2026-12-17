# Raw-only connector capture contract

The capture adapter uses the pinned OpenWiki connector registry's raw-only
`ingest` method, not the public Personal Wiki ingest/authoring workflow. It
requires a qualified OpenWiki `dist` directory and Node runtime. Configure routes
locally in trusted operator configuration; submissions may only select route IDs,
exact Git revisions or configured provider revision/cursor values. No provider
command, path, transport, credentials or tool name can come from a submission.

## Git (local repositories)

A route has `connector_kind: git-repo`, `configured_route_ref`, a stable
`repository_id` and `repo_path` to the trusted local repository. Optionally
`logical_source_ids` maps repository paths to explicitly shared source IDs.
The default identity is route-namespaced. Capture reads an isolated detached
clone at the exact commit (HEAD if no revision selected), obtains the native
manifest, and independently reads each Git blob by its object ID. It never
treats a dirty worktree as current evidence. Subsequent capture validates
selected checkpoint ancestry and interprets the pinned Git delta, including
Git's detected rename and explicit deletion. Reusing an old path after rename
does not reuse the renamed logical identity. Unsupported tree entries (e.g.
symlinks or submodules) leave capture unadmitted; unsupported binary originals
are retained for explicit rendering rejection, not fabricated text.
Do not edit the configured repository/checkpoint to resolve an ancestry
conflict: retry from the selected known commit or arrange a reviewed replacement.

## Custom MCP (qualified narrow contract)

A trusted route has `connector_kind: custom-mcp`, `configured_route_ref`,
`revision_order: integer`, and native `connector_config` containing enabled
stdio transport and **one explicitly configured read-only tool**. The operator
must verify its read-only semantics. Credentials are passed by environment
references only; do not place secrets in argv, operation args, locators,
documents or response envelopes. The native capture result contains the
configured operation and returned data. No automatic discovery or additional
tools are invoked.

For example, a local route (absolute executable/script paths are trusted
operator choices, not caller input):

```json
{
  "connector_kind": "custom-mcp",
  "configured_route_ref": "documents-v1",
  "revision_order": "integer",
  "checkpoint_argument": "since",
  "connector_config": {
    "enabled": true,
    "mode": "mcp-stdio",
    "transport": {
      "type": "stdio",
      "command": "/trusted/python",
      "args": ["/trusted/read_documents.py"]
    },
    "readOnlyOperations": [
      {"type": "tool", "name": "list_documents", "args": {}}
    ]
  }
}
```

The returned MCP tool result must contain a `structuredContent` object or a
single text content item containing its JSON serialization. The provider contract
is the following explicit delta envelope:

```json
{
  "previous_checkpoint": null,
  "next_checkpoint": "checkpoint-1",
  "complete": true,
  "events": [
    {
      "item_id": "document-7",
      "revision": "1",
      "logical_source_id": "policy-7",
      "operation": "upsert",
      "locator": {"document": "document-7"},
      "name": "policy.txt",
      "media_type": "text/plain",
      "original_b64": "ZmFjdA==",
      "temporal": {"valid_from": "2026-01-01"}
    }
  ]
}
```

Use canonical nonnegative decimal integer item revisions (not lexical or
timestamp ordering). The checkpoint is provider-owned and opaque. On a subsequent
capture the provider must echo the selected previous checkpoint. The complete
delta must include all changes from that checkpoint in provider order; an
incomplete page is retained as evidence, but its events and next checkpoint
are not committed. Retry from the same selected checkpoint. Optional trusted
`cursor_argument` and `revision_argument` configure the corresponding data
arguments for providers that support these selections; they do not change the
complete-delta requirement. A tombstone specifies the known item, revision,
logical ID, operation and locator, with no current asset; a rename specifies
the same known item/logical ID and its updated locator and current asset.

Exact duplicate deliveries are idempotent; ambiguous revision or cursor
transitions are unresolved rather than silently reordering events. No missing
item implies deletion. Equal raw bodies with the same explicitly declared
logical ID, media type and exact operative temporal metadata admit one source,
retaining both route records. Divergent bodies or temporal metadata block
that source rather than selecting a winner. After explicit withdrawal of one
route any compatible remaining live route still supports the source; after
withdrawal of the last route the current contribution is removed.

## Lifecycle

Each execution's native raw files and diagnostics stay in the supplied isolated
attempt workspace. The selected snapshot supplies rows, originals and checkpoints.
Under the Atlas writer lock, native intake also records the highest disputed
numeric revision per project, configured route and item in private
`capture-disputes/` files beside the Atlas repository. Preserve this local
directory across restarts. These rejection records are outside published
snapshots. A complete retry must reach a strictly newer item revision before
its checkpoint can advance. Replaying disputed history before that correction
is allowed. A partial delivery cannot resolve a dispute. An unresolved state is not an accepted
knowledge record. Connector acquisition and reconciliation alone do not publish
or approve any content; the existing source, Wiki, extraction, candidate review
and publication lifecycle governs any resulting contribution.
