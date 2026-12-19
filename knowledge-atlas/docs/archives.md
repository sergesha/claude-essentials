# Portable archives

`archive.export` writes a new ZIP at payload `path`, using the registered atlas
and its current `expected_publication`. `archive.restore` takes payload `archive`
and an unused destination `path`. Both are durable worker operations. Submission
retains a private copy of restore input bytes in attempt evidence. Use a regular
file with a single hard link outside service and atlas directories, for example `/data/exports/atlas.zip`
in Docker. Keep the compressed file within 512 MiB. The service checks the ZIP
directory and requires an `archive.json` entry before accepting a restore. Queued,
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

Format 4 includes Git bundles, hashed runtime assets and a versioned decision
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
have moved. Restore resolves these bindings by UUID inside the bundled repositories.
Original project paths, submodule checkouts and remote access are unnecessary.
A missing wrapper or a mismatch between its reviewed content, UUID and gitlink
causes restore to fail before the destination becomes visible.

Restore validates hashes and package/decision closure before exposing canonical
files. It then reuses PoC9's oldest-to-newest native projection rebuild, verifies
profile, counts and vector artifacts against each original publication, and
atomically writes `rebuilt-projections.json`. Canonical publication OIDs and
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
the service, and remove only that operation's staged `archive-v3.zip` before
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

## Upgrade and continuation

1. Stop older writers before upgrading. They ignore the new ref and can
   admit disputed content. Do not downgrade a protected project. Preserve
   legacy `capture-disputes/` files with the project during the upgrade.
2. New projects start with an explicit known-empty control. Missing control
   history and format-3 restores are restricted for MCP admission. Historical
   reads, projection recovery and unrelated direct updates remain available.
   On writer access Atlas imports valid legacy maps under lock, matching the
   original SHA-256 of JSON `[project_id, route_id, configured_route_ref]`
   against trusted bindings. Unmatched fingerprints and their complete floors
   remain in the control. Repeated imports take maxima and keep original files
   intact. An absent directory provides no evidence of an empty history.
3. Before continuing an identity, establish which copy has the latest controls.
   A complete backup is authoritative only at its cut. An older archive cannot
   know about subsequent conflicts elsewhere. Keep the restored service offline
   until current controls have been merged or an operator has explicitly
   accepted the recovery point. Restoring a UUID already registered with this
   service sets `capture_restricted` even if the old directory is gone. A fresh
   service has no registry evidence of later writes and resumes at the archive
   cut. The recovery function below takes both writer locks, checks the UUID,
   joins compatible maxima and records the operator,
   UTC time and reason. Supply verified bindings for all unknown fingerprints.
   If there is no newer copy, omit `newer` only for a deliberate rebaseline.
   The function never removes known floors or guesses an unknown binding.

```python
from knowledge_atlas.core.capture_control import recover_control

recover_control(
    "/data/restored",
    newer="/data/latest",
    bindings=[("documents", "documents-v1")],
    actor="operator-id",
    reason="Verified provider history and merged the last active project",
)
```

A plain Git clone or branch-only fetch can omit the control ref. Use the
portable archive to resume. For offline replication preserve the complete
package closure and all refs, including `refs/knowledge-atlas/control`, with
a mirror or all-refs bundle. Never overwrite a continuing project's ref with
an older fetch. Git mirrors and bundles expose item IDs, route references
and recovery attribution to their readers. Keep those fields non-secret and
protect archives and credentials separately. Only import trusted backups.
A consistent digest inventory cannot prove a backup's authenticity or age.
