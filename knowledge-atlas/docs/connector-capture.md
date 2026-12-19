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

## Admission and publication

For numeric MCP capture, keep both the route ID and `configured_route_ref`
stable and unique within the project. The pair identifies a single provider
revision namespace. Changing credentials, transport, the display name or
deployment location must preserve both keys. Reusing either key of a disputed
route with a different partner blocks admission. Assigning **both** new keys
declares an independent namespace and is only appropriate for an independent
provider. Atlas cannot detect an operator misrepresenting the provider behind
a trusted configuration. There is no automatic provider reset or renumbering.

Complete, bound observations are compared by item, canonical decimal revision
(a nonnegative integer of at most 128 digits) and semantic evidence before applying identity
checks. Different envelope bytes alone are immaterial. The highest contradictory
revision for each item becomes a durable floor even if the whole attempt fails.
This covers disagreements with the selected version and conflicts within one
delivery. Two successful unpublished deliveries that never meet are not compared.
Partial or malformed deliveries cannot establish a correction.

Retry the complete delta from the selected checkpoint. Revisions must be
nondecreasing **per item**, including replay below the floor. An already
recorded conflict may be replayed en route to a correction. Every disputed
item on a progressing route must have a proven final revision strictly above
its floor, even for an empty or checkpoint-only delta. For a never-accepted
item, supply a new upsert with a verified identity. A newer tombstone requires
a known item. A newer rename requires a known live item with the same logical
identity. Neither operation infers identity from discarded evidence.

Atlas keeps published source rows, originals, checksums, checkpoints and
review history in their existing Git snapshots. A separate schema-1 JSON blob
at `refs/knowledge-atlas/control` in the project root holds the project UUID,
numeric route bindings, item maxima, unresolved legacy fingerprints and any
operator rebaseline. A corrected capture never decreases a maximum. Candidate
edits, acceptance and publication compare the proposed transition to the actual
base publication. Reinstatement counts as admission. An unchanged previously
accepted version may still be read and carried through unrelated work.
`atlas.status` reports `capture_admission`, including restricted recovery mode
and current rows equal to a known maximum. Earlier disputed revisions cannot
be enumerated from a maximum. Corrections require the usual explicit review.

Review and publication verify the validated control object and expected READY
in one Git ref transaction. A new conflicting floor can stop an accepted,
pending publication, including a resume. A previously successful publication
can still be acknowledged. Historical reads and projection rebuilds use their
original pins and receipts.

## Persistence and recovery

The worker holds the Atlas writer lock. It writes all discovered floors together
with Git object and reference fsync enabled, syncs containing directories on
local filesystems, and verifies the installed snapshot before reporting the
failure. A stale writer reloads and merges maxima by compare-and-swap. A process
crash leaves the prior or next complete snapshot. Durability after success
depends on storage honoring fsync, directory fsync and atomic rename. These
process-crash tests do not establish host power-loss or network-storage safety.

Attempt workspaces retain native raw files and diagnostics separately from
portable control metadata. A crash before the control update can lose a newly
observed dispute. After an interrupted write, stop ingestion, preserve local
evidence, and replay the complete contradictory delivery from the unchanged
checkpoint where available. If completeness cannot be verified, recover from
an authoritative copy or explicitly establish a new baseline before resuming.
See [Portable archives](archives.md) for transfer and migration.
