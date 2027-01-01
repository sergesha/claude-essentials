# Atlas operations

The service keeps operation bookkeeping in its external data directory. Canonical atlas identity, content, decisions and publication history remain in PoC9-compatible Git packages. Deleting an operation database does not delete canonical knowledge; portable archive recovery is a separate operation.

`atlas.create` requires an unused external destination and returns its new UUID and ontology language. The current ontology setting is `en` (default) only. Other languages are not exposed as ontology options; source text may be multilingual. The choice is retained in its canonical Git package, independent of source language; unsupported choices fail explicitly. The native proposal prompt uses that selection while raw quotations stay unchanged. `atlas.open` and `atlas.status` expose the selected language.
`archive.restore` registers the recovered UUID after projection replay succeeds.
`atlas.list` lists registered projects and their READY states. `atlas.open` verifies
the registered repository for the supplied UUID. `atlas.status` separates READY
publication, accepted content, pending candidates and active operations.

Mutations require a client-generated UUID `request_id` and the expected READY publication (null for an empty atlas). The service verifies the project and freezes its repository, graph binding and effective configuration before queueing. Repeating an identical request UUID returns the original operation; changing its payload returns `request_conflict`. This deduplicates submission, not remote model billing.

Operations transition from `queued` to `running` and then `succeeded`, `failed` or `interrupted`. Domain results such as `pending_review` and accepted-but-not-published content are distinct from operation state. Each attempt retains its request/configuration, result or error, and stage evidence in a new directory. Input source content is part of the frozen JSON request; callers supply text, not a mutable file reference.

A child worker holds the service writer lock and canonical atlas lock throughout mutation. Alias paths resolve to the same writer lock. A conflicting service receives `busy` rather than stealing an active lock. The dispatcher runs one mutation at a time across all projects. Reads continue against each project’s available READY while work runs. Before calling a handler, the worker verifies that the queued repository UUID, location and graph binding still agree with the registry. Client disconnection does not cancel accepted work.

After restart, an active attempt lock keeps an operation running; an inactive attempt becomes interrupted. Restarting the service does not replay model calls. Explicit resume requires a new request UUID, an inactive attempt and handler-specific canonical reconciliation. It uses a fresh workspace and refuses `unsafe_resume` when safe continuation cannot be established. Completed, compatible stage artifacts may be copied by the domain recovery handler; an old agent workspace is never reused blindly.

For `sources.submit`, resume checks eligibility before queueing and again under the project lock. A direct import may restart before native dispatch or continue from verified completed Wiki work on the same base. The result identifies `recovery` as `restart` or `continue`. Compatible page results pass through the native validator. External captures, uncertain provider attempts, unverified pages and work that reached relation dispatch or candidate writes require inspection and a fresh reviewed request. A resumed import still produces a candidate for review.

Explicit shutdown reports queued/running operations as `busy`. A caller may wait for the queue to drain. Forced process termination can interrupt work; lock liveness is authoritative rather than a potentially reused PID. There is no claim of arbitrary-kill recovery or exactly-once model billing.

The operation engine, public service transports and domain actions are implemented. Native host/platform qualification is recorded separately from deterministic operation tests in [verification](verification.md).

## Explicit knowledge decisions

`candidate.inspect` returns the selected candidate, its base snapshot, source text,
provenance, unresolved relations and grouped type questions. `candidate.decide`
requires `candidate`, `action` (`accept` or `reject`), `actor`, `kind` (`human` or
`synthetic`), `reason` and timezone-aware `decided_at`, in addition to the common
lower-case, hyphenated request UUID and expected READY. The UUID is the durable decision ID.

Decisions live in immutable `refs/knowledge-atlas/decisions/<UUID>` commits with
`atlas-decision.json`. Each receipt retains the candidate tree and package closure;
its parents keep the candidate, reviewed base and accepted/revised result reachable.
Rejection records a decision against that candidate. A fresh decision UUID can subsequently accept it while its base remains current. Both receipts remain in history.
Inspection survives loss of the service database. Caller-supplied attribution is
recorded as supplied; a `human` flag is not proof of human identity.

Each accepted review records its original actor, decision kind, reason, time,
request identity, digest and arrival channel. An interrupted operation can leave
`accepted_pending_decision` after the review, or `accepted_pending_publication`
after its decision receipt. Replaying the identical mutation through another
client returns the original operation and attempt count. Once the worker is
inactive, call `operation.resume` with its operation ID and a fresh canonical
request UUID. Resume accepts only this UUID and the target operation ID.
Reconciliation uses the recorded acceptance in the original
project. Retrying that same resume UUID returns the same operation. When the
recorded effect cannot establish safe continuation, resume reports `unsafe_resume`.

Each new candidate records its base publication, including an explicit null for the first candidate. Regenerate and inspect a pre-upgrade candidate that lacks this binding. A stale base returns `stale_proposal` or `stale_publication`. Backdated acceptances return `invalid_acceptance_time`. Earlier source versions that lack a per-source recording time use the retained Wiki compilation time where available.
History reads and archive restore require the recorded acceptance to follow its
predecessor and fall within the five-minute allowance at publication.

To prepare publications created by 0.10.1 for direct reads, run
`knowledge-atlas prepare-reads --atlas <project-uuid> --config <service-config>`
where that project is registered. For the packaged container, run
`docker exec <atlas-container> /opt/knowledge-atlas/.venv/bin/python -m knowledge_atlas.cli prepare-reads --atlas <project-uuid>`.
The command checks
retained history and prepares the selected project's knowledge locally. It can
be retried and preserves publication IDs. Existing projects keep their previous
read path until preparation succeeds. Restoring an older archive prepares its
verified publication chain before registration. Native projections can be
rebuilt through the existing archive recovery workflow.

`candidate.revise` creates a new candidate with attributed receipt, using either
`entries` for explicit structured changes, or `sources`, `remove_source_ids` and/or
`instructions` through the retained native Wiki/Utopia path. It also requires actor,
kind, reason and decided_at. The original OID stays immutable. If an interrupted
revision has no completed canonical receipt, resume refuses `unsafe_resume` rather
than repeat an uncertain model effect; retained attempt evidence must be inspected.

Projection uses the prepared runtime tokenizer and formatter. Configure its local
native endpoint with `graph: {"url": "http://127.0.0.1:<port>"}`. The registry
assigns each new project a unique database derived from its UUID and reopens that
exact binding on restart. A registry with missing or ambiguous ownership stops
startup before workers run. Conflicts during project selection produce `graph_atlas_conflict` before a native projection write.
The embedding bridge and builder must share a compatible cache. Native runtime
and host qualification are recorded separately from controlled projection tests.

## Docker storage durability

Docker defaults to persistent named volumes; optional host mounts and full-backup
responsibilities are described in [the storage guide](../docker/README.md#storage-ownership-and-optional-host-folders).
Treat TerminusDB, accepted model results and pending-work evidence as durable.
An LLM rerun is regeneration, not restoration of the same accepted knowledge.
Deleting a service database loses operation bookkeeping even if canonical Git
knowledge survives; canonical exports are not a full deployment backup.

## Large source preparation

The pinned embedding profile limits each canonical record to 256 chunks of up to
256 tokens. A large article supplied as one source can exceed that limit even
when sufficient RAM is available. Before ingestion, preflight source text with
the qualified tokenizer/formatter. Partition oversized text into ordered source
parts, preserve exact text and provenance, and verify concatenation against the
original. Include each part's stable ID, source URL/version, full-document hash
and character offsets. Do not silently truncate or change the qualified profile.
Re-ingesting partitioned input generates a new candidate; it does not restore
an earlier model-generated version.

A large first index can outlast the builder's 60-second readiness deadline.
Inspect index progress and the retained publication error. Once the exact index
has completed, use explicit `operation.resume` on the original accepted operation;
do not submit another acceptance. The large-survey demo exercised this path.

When attaching another atlas to an existing demo embedding bridge, its configured
artifact cache still belongs to the original atlas. The builder requires retained
artifacts under the target atlas's `vectors` directory. This demo used SQLite's
online backup API to copy the completed cache before resuming, and the normal
builder verified every current chunk against its profile artifact and native
vector. This is a manual deployment step, not automatic multi-atlas cache routing.

## Native OpenWiki compilation (experimental W1 + W4)

The candidate branch uses pinned OpenWiki Code Brain through the configured
Codex or Claude host. See [OpenWiki integration](openwiki-integration.md) and
[connector capture](connector-capture.md) for exact source forms, supported
formats, configuration and recovery. Existing LLM Wiki snapshots remain
historical data; this runtime does not automatically fall back to LLM Wiki.

The shared prompt `runtime/openwiki-instructions.txt` guides the native
begin/plan/page/claim/finish lifecycle. The host can read only the exact
selected sources (single or paginated batch) and write only the current
native planned page through the bounded Atlas adapter. It cannot access a
source repository, arbitrary host files, unrelated tools or publication
operations. Raw-only connector capture is separate from authoring.

A resolved native Claim locator proves exact selected bytes and original
coordinates, not semantic correctness or applicability. Examine actual
assertions, attribution, scope, conditions, contradictions and missing
knowledge before review. Native completion and page count do not establish
semantic coverage. Unresolved/unsupported input, stale Claim evidence and
invalid native completion fail explicitly with retained attempt evidence.
A complete empty selection creates no synthetic factual page or Claim.

The existing `wiki.guidance` profile field accepts optional semantic task
instructions. Producer, host adapter, effective profile and source identities
are bound to each attempt; a changed binding requires a fresh authoring run.
Same exact semantic input can reuse compatible native pages, while changed raw
provenance is re-resolved without assuming semantic equivalence. Resume is
valid only for the same selected input and matching native run.

Previously accepted B0 data is not regenerated or relabeled. Prepare a fresh
runtime or Docker volume; retain the old runtime and data/auth/archive state
for recovery. A prior writer must not operate on unknown newer capture state.
This feature branch is not a production deployment authorization.
