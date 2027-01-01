# Portable archives

`archive.export` writes a new ZIP at payload `path`, using the registered atlas
and its current `expected_publication`. `archive.restore` takes payload `archive`
and an unused destination `path`. Both are durable worker operations. Submission
retains a private copy of restore input bytes in attempt evidence. Use a regular
file with a single hard link outside service and atlas directories, for example `/data/exports/atlas.zip`
in Docker. Keep the compressed file within 512 MiB. The service checks the ZIP
directory and requires integer `format: 5` in `archive.json` before queuing a restore.
Older archive formats return `unsupported_atlas_format`. The worker repeats this check before creating the destination. Queued,
running and interrupted restores share a 1 GiB staging budget. When the budget
is full, submission returns HTTP 507 (`archive_staging_full`). A worker deletes
its private input after success or failure and retains the operation record,
diagnostics and caller's original file. At startup and during admission, the
service reclaims copies left by terminal attempts and abandoned submissions.

The restore limits are
1,024 ZIP entries, 512 KiB of central directory metadata, 256 MiB per member,
8 MiB for `archive.json`, and 1 GiB across all expanded members including the
manifest. Each filename must occur once, and the hash inventory must match the
package bundles and runtime assets. Export checks the same limits before making the destination file visible.

Format 5 includes Git bundles, hashed runtime assets and a versioned decision
inventory keyed by the UUID of each bundled atlas. A project with no decisions
has an empty list. Source and knowledge leaves carry their own Git history.
Every bundled revision requires integer `atlas_format: 3` in `package.json`.
Restore verifies the decisions, child selections and publication vectors in
staging. The service uses the qualified formatter and tokenizer to reconstruct
the distinct document inputs for each publication and verifies their retained
vectors before exposing the destination. The storage, package and source
manifest formats are unchanged.

The required `controls` inventory has one entry for each Atlas UUID, even
when its numeric floor map is known empty. Each entry includes the scope,
schema version, ref, exact blob OID, SHA-256 and restriction status. Export
holds the participating Atlas writer locks while capturing the package and
control refs. It verifies the staged bundles before exposing the ZIP.
Restore checks the inventory against the actual bundled object types, canonical
bytes, project identities and refs before installing the project. Incompatible
bindings for one UUID abort export. Compatible local copies contribute the
maximum for each identical route, configured reference and item. Unknown
history remains restricted. Child controls are independent. Restoring a parent
preserves included child history and controls but does not register the children
or claim to have captured independent writes outside the included copies.

Before the first READY, use the same export and restore operations with no
expected publication and the qualified runtime assets available. The restored
project is registered as `unpublished`. No graph rebuild, acceptance or
publication is synthesized.

An export is a full-history backup. It can include additional child history,
unpublished proposals and records beyond the selected parent publication.
Every reviewed child inclusion carries its exact publication wrapper and content
commit, including nested selections and earlier parent layouts. Child READY may
have moved or be absent. Verified parent publications and their exact transitive
pins authorize a detached child membership ref. Candidate history is retained
for review. It grants no additional published memberships. Restore resolves
these bindings by UUID inside the bundled repositories.
Original project paths, submodule checkouts and remote access are unnecessary.
A missing wrapper or a mismatch between its reviewed content, UUID and gitlink
causes restore to fail before the destination becomes visible.

Restore validates hashes and package/decision closure before exposing canonical
files. It then reuses PoC9's oldest-to-newest native projection rebuild, verifies
profile, counts, chunk membership and vector artifacts against each original
publication, and atomically activates the new directory of per-publication
bindings. Canonical publication OIDs and
READY remain unchanged. The service registers the restored atlas as ready only
after rebuild succeeds.

Archive-provided hashes establish internal consistency, not authority to run
code. Projection requires the embedding profile to equal the independently
packaged qualified profile and checks restored tokenizer/formatter digests
against that profile. Only the packaged formatter is executed; an archive
cannot authorize its own Python formatter by supplying a matching hash.

A rebuild failure retains the restored canonical files and failed attempt
evidence. The destination is never overwritten. Correct missing prerequisites
and restore the same archive into another unused destination. Automatic replay
of an interrupted restore requires a registered recovery handler. The standard
service returns HTTP 409 (`unsafe_resume`) and preserves the original attempt
and staged input. Inspect the canonical result before starting a fresh restore.
If interrupted inputs fill the staging budget,
confirm the operation is interrupted, preserve a copy of the input outside
the service, and remove only that operation's staged `restore-input.zip` before
submitting the fresh restore.

The prepared runtime must have the pinned tokenizer, formatter, native graph
and embedding bridge configured against this restored atlas's vector cache.
Retained document embeddings replay without inference; a fresh query still needs
the matching live Gemma endpoint. Prepared-runtime recovery does not demonstrate
clean-machine installation or retrieval quality.

Native qualification runs with:

```sh
uv run pytest tests/integration/test_archive_runtime.py -q --runtime-config CONFIG.json
```

The JSON selects the prepared `runtime_root`. With an optional compatible
`archive`, the test replays its current and historical publications. With
only the runtime configured, it creates two reviewed parent publications
pinning different child versions, exports the parent, and removes its temporary
source repositories before recovery. Recovery uses a fresh graph database
and the restored vector cache, verifies both publication slices, checks zero document
inference during replay, and runs one fresh query inference.

## Continuing a restored project

Atlas creates an explicit empty control when it creates a project. A missing
ref on an existing project blocks MCP admission and export. Historical reads
and projection rebuilds remain available. Every copy included in an export
must have a valid control ref.

A backup covers the time of export. Later disputes on another copy cannot
be inferred from it. A fresh service resumes at the archive's recovery point.
Restoring a UUID already registered with the service sets `capture_restricted`
even if the original directory has disappeared.

Before continuing a project, stop its writers and identify the latest trusted
copy. To recover missing or restricted controls, supply that copy as `newer`.
Atlas takes both writer locks, verifies the project UUID and control, and
merges compatible item maxima. A missing, corrupt or restricted source cannot
clear the restriction. If no current copy can be verified, keep MCP capture
disabled.

```python
from knowledge_atlas.core.capture_control import recover_control

recover_control("/data/restored", newer="/data/latest")
```

A plain Git clone or branch-only fetch can omit the control ref. Use the
portable archive to resume. For offline replication preserve the complete
package closure and all refs, including `refs/knowledge-atlas/control`, with
a mirror or all-refs bundle. Never overwrite a continuing project's ref with
an older fetch. Git mirrors and bundles expose item IDs and route references
to their readers. Keep those fields non-secret and protect archives and
credentials separately. Only import trusted backups.
A consistent digest inventory cannot prove a backup's authenticity or age.
