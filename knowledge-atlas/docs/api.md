# Action contracts

The shared handler registry is the domain boundary. HTTP, MCP and Python clients use the same implemented backend; these examples describe action requests.

## Working through MCP

Start with [connection and project selection](#connecting-mcp-to-a-service).
These examples show the arguments inside a tool call. Substitute the actual UUID,
full publication OID and record IDs from this service. Read fields below relative
to `structuredContent`. Check `error.code` and `error.message` before using data.
Inspect the current tool schema for optional fields.

### List everything in the selected documents

For a complete inventory, such as all dependencies named in project notes,
record the top-level `publication` returned by `atlas_atlas_open`. Use that same
value throughout. If no publication exists, inspect `atlas_atlas_status` before
trying to read published material.

1. Call `atlas_wiki_pages` with the project and pinned version.

   ```json
   {"atlas_id":"<UUID>","publication":"<OID>"}
   ```

2. Select the requested set from `data.sources`. Preserve the exact opaque
   `id` for each entry, even when two files have the same `name`. Pass each
   source record ID to `atlas_evidence_read`.

   ```json
   {"atlas_id":"<UUID>","publication":"<OID>","payload":{"record_id":"<data.sources[i].id>"}}
   ```

3. Check `publication`, `data.record["@id"]` and `data.record.kind` (`source`).
   Read `data.record.text` in full. This is canonical text. For a converted
   binary, the exact original bytes are available through the corresponding
   [candidate inspection](#source-ingestion-and-update). Decode the JSON string
   `data.record.payload` for the stable ingestion `source_id` and available
   provenance. For a direct update, reuse the stable ID in its owning project.
   If a record is mounted from a child, check `package_id` and `local_record_id`.
   Update and publish the child separately, then review the parent's updated pin.
   Refresh captured material through the configured route.
4. Keep each finding with its source name, record ID and supporting passage.
   Preserve versions, exceptions and whether a proposal was actually adopted.
   Report how many requested IDs were read out of the selected total. If the
   client clips the display, open the saved tool result or read
   `structuredContent` in an MCP client. If the full response is unavailable,
   count the text as a gap. The graph `limit` controls
   expansion, not pagination through a document.

For a **Wiki page** use `atlas_wiki_read` with the same selectors and
`payload.page_id` from `data.pages[i].id`. Read `data.page.content`.
Summaries and source records answer different questions.

### Find and check a specific claim

- For ranked evidence call `atlas_search` with the selectors above and, for
  example, `"payload":{"query":"handling expired requests","mode":"hybrid","count":5}`.
  Inspect `data.hits[].record["@id"]`, the matched span and surrounding text.
  Use `fts` for lexical matches or `vector` for semantic similarity. Search in
  the source language if a translated term misses. Several hits may share one
  passage. [Normalized filters](#experimental-normalized-value-search) support
  exact numeric, temporal and text constraints.
- For a generated answer call `atlas_question_ask` with
  `"payload":{"question":"When does a request expire?"}`. Report
  `data.coverage`, `data.unknowns` and any `data.bounds.truncated`.
  Each string in `data.citations` is a record ID. Open it to check support. Treat
  `partial` and `insufficient` as limits on the answer.
- For a linked explanation call `atlas_evidence_read` with a returned record ID.

  ```json
  {"atlas_id":"<UUID>","publication":"<OID>","payload":{"record_id":"<record ID>","expand":true,"depth":1,"limit":40}}
  ```

  Inspect `records`, `paths`, `edges` and `truncated` in `data.expansion`. Read direction,
  participants, polarity and qualifiers together. Verify the original wording
  when a compact label could change the meaning. Missing neighbours within
  this depth do not prove absence.
- For a past answer select a historical publication using `as_known_at`
  instead of `publication`. Retain the returned publication for follow-up
  reads. Use `atlas_history` and `atlas_diff` with the appropriate
  [history selectors](#published-reads-and-application).

### Import, review and recover

1. For a new project call `atlas_atlas_create` with a new `request_id` UUID
   and `payload.path` pointing to an unused absolute service-side path,
   for example `/data/projects/notes` on a writable Docker data volume.
   Poll the operation and open `result.data.atlas_id`. For an existing
   project open the registered UUID directly. Check current READY.
2. Submit authorized [source changes](#source-ingestion-and-update) through
   `atlas_sources_submit`. Use `atlas_id`, a fresh canonical UUID in
   `request_id`, the reviewed READY in `expected_publication` (null for
   first import) and the documented payload. Keep IDs stable across edits.
   Omitted sources remain. Remove only explicit IDs. For external systems
   use [configured capture routes](connector-capture.md).
3. Keep the returned `operation_id`. Poll `atlas_operation_read` on the same
   service with `{"payload":{"operation_id":"<operation ID>"}}` while
   `state` is `queued` or `running`. On success inspect `result.data`.
   On failure inspect `error` and retained evidence. Keep private logs local.
4. Call `atlas_candidate_inspect` with `atlas_id` and
   `{"payload":{"candidate":"<result.data.candidate>"}}`. Compare the snapshot
   with `data.before`. Check `data.composition_diff`, provenance, type questions,
   unresolved statements and disputed attribution. Verify that
   `data.snapshot.manifest.proposal_base_publication` exists and equals the
   current `publication`, including null on first import. For [type decisions](#type-decisions) use
   `atlas_type_decide`. For requested edits use `atlas_candidate_revise`.
   Inspect each replacement candidate before deciding.
5. Under the user's applicable authority call `atlas_candidate_decide` for
   the exact reviewed candidate with the same base and a fresh request UUID.
   Include `action` (`accept` or `reject`), candidate, actor, kind, reason and
   timezone-aware `decided_at` in the payload. This request UUID is the
   knowledge decision ID. A supplied human label does not prove identity.
   Poll and check `atlas_atlas_status` for the candidate and READY. Report
   accepted content awaiting publication separately. If `result.data.status`
   is `accepted_pending_publication`, inspect `result.data.publication_error`
   and recover the original operation without a second acceptance. If the
   candidate base is stale or missing, obtain a new candidate on the current
   base and review it before deciding.

After a disconnect, reconnect to the same deployment and check the operation
first. If its ID was lost, `atlas_atlas_status` lists queued and running
operations in `data.active_operations`. Use a known operation ID or the
exact original request and UUID for an authorized retry. A new submission
UUID could duplicate work.
For authorized recovery of eligible inactive work call `atlas_operation_resume`
with only these arguments.

```json
{"request_id":"<fresh UUID>","payload":{"operation_id":"<original operation ID>"}}
```

Poll again. A direct source import may return `result.data.recovery` of
`restart` or `continue`. On `unsafe_resume` inspect prior effects before
considering a new reviewed submission. On `wiki_blocked` use the reported
reason and local evidence. Avoid replaying an uncertain dispatch.
See [operations](operations.md) for publication recovery.

### Use and maintain reviewed knowledge

For feedback and corrections inspect `result.data.impact` and
`result.data.wiki_impact` on the completed operation.

| Goal | Tools and interpretation |
| --- | --- |
| Assess a case | `atlas_knowledge_apply` takes a record ID and context. Report status, grounds, conflicts and unknowns. `retrieval_only` means the record supplies evidence without a deterministic recommendation. |
| Report an outcome | `atlas_feedback_record` keeps the exact applied publication and report. Check [feedback and corrections](#feedback-and-corrections) for the JSON text format. |
| Correct published material | `atlas_knowledge_revise` proposes a correction. Inspect dependent impact and review the new candidate. |
| Inspect or compose packages | `atlas_packages_inspect` shows the selected closure. `atlas_packages_configure` proposes the [entire child layout](composition.md) with exact publication pins. Review removals as well as additions. |
| Move a project | `atlas_archive_export` writes a portable ZIP. `atlas_archive_restore` needs an unused destination and a prepared runtime for rebuilding projections. Follow [archive requirements](archives.md). Verify the restored project and publication. |

## Connecting MCP to a service

To use Docker, call `atlas_atlas_connect` first on a fresh MCP connection:

```json
{"payload":{"container_name":"atlas-atlas-1"}}
```

Use the exact name of an already running Atlas container as listed by
`docker ps --format '{{.Names}}'`. The call verifies the authenticated Atlas API
and matches the container's Atlas version to the plugin. It returns the full
pinned Docker ID in `data.container_id` and the Atlas version in `data.version`.
Start the deployment separately. If the container is replaced, open a new MCP
connection and attach again. Use a separate MCP connection for each service, and
poll operations on the connection that submitted them.

For native use, call `atlas_atlas_list` without arguments. The first domain call
starts or attaches to the configured native service and binds that connection.
Python and HTTP callers address the service directly. Atlas MCP replies carry
results and application errors in `structuredContent`. Any accompanying
human-readable text is for display.

## Selecting a project

Call `atlas.list` on the service you want to use. Send `{}` to the HTTP action,
call `client.atlas_list()` in Python, or call `atlas_atlas_list` in MCP without
arguments. `data.projects` contains the registered `atlas_id`, a display `name`
derived from the repository's directory name, the current `publication` ID or
null, and a `status` of `ready`, `unpublished`, or `unavailable`.

Open a registered project with `{"atlas_id":"<UUID>"}` or
`client.atlas_open(atlas_id=atlas_id)`. The service verifies that the repository
agrees with its registration, returns the UUID in `data.atlas_id`, and reports
READY in `publication` if present. Missing or malformed UUIDs return
`invalid_request` (400), an unknown UUID returns `atlas_not_found` (404), and a
changed location or repository identity returns `atlas_conflict` (409).
Use the selected UUID on every subsequent project request. Opening a second UUID
leaves the first addressable on the same service.

Supply external filesystem paths for explicit data management through
`atlas.create` and `archive.restore`.

### Experimental normalized-value search

`search` can take a `normalized_filter` without a text query (an exact selected-publication filter), or combine it with a text/vector/hybrid query. Use the returned attribute record's exact `normalized_type_scope` (package UUID, type key and admitted definition digest), not a bare type name. Numeric bounds are decimal strings and require canonical `unit` and `scale_power` (`USD`, `6` means USD million); for example `{"normalized_filter":{"type_scope":"<record.normalized_type_scope>","kind":"number","unit":"USD","scale_power":6,"ge":"100","lt":"1000"}}`. Calendar/instant predicates require the explicit precision (`year`, `month`, `day` or `hour`, `minute`, `second` respectively); instants require the source's explicit offset. Use `eq`, or lower/upper `gt`/`ge` and `lt`/`le` bounds. Exact is the default uncertainty filter; `uncertainty: "approximate"` explicitly selects qualified approximate values. Text supports equality. The backend verifies its native selected-commit graph result against retained accepted content and applies eligibility before ranking; failed or unsupported predicates never broaden to unfiltered search. Raw-only records and unresolved normalization are not typed matches. The normalized evidence and original quote are retained in the record payload.

### Ontology language at creation

`atlas.create` accepts `payload: {"path": "/path/to/new-atlas", "ontology_language": "en"}`. English (`en`) is the default and the only ontology language exposed in this increment. The setting is independent of input source language; original multilingual text and quotations remain unchanged. Unsupported choices fail explicitly rather than silently falling back. Other ontology languages require an explicit product request and demonstrated native behavior. For typed Python use `AtlasCreate(path=...)`.

## Configure a child layout

`packages.configure` requires the parent `atlas_id`, a UUID `request_id`, an
explicit `expected_publication` (null for an unpublished parent), and
`payload.includes`. Each item contains the registered child UUID `package_id`,
relative `mount`, and exact child wrapper OID `publication` as strings. Each request supplies the complete desired child list. The service derives the content commit and recording time.
The Python method is `client.packages_configure(ConfigurePackages(includes=...),
atlas_id=..., request_id=..., expected_publication=...)`.

Poll the returned operation for `data.candidate`, `data.status` and
`data.composition_diff`. Both the operation result and `candidate.inspect`
expose `added` and `removed` arrays of selections plus a `changed` array of
before/after selections at the same mount. Use `candidate.decide` to review
the whole layout. See [Reviewed package composition](composition.md) for a
complete request, clearing, moving, repinning and rolling back children.

## Source ingestion and update

`sources.submit` takes the atlas UUID, a fresh request UUID, `expected_publication` and this payload:

```json
{
  "sources": [
    {"source_id": "trial-note", "name": "note.md", "content": "Observed result; cause unknown."}
  ],
  "remove_source_ids": [],
  "recorded_at": "2026-11-13T12:00:00Z"
}
```

Supply UTF-8 text or Markdown as `content`, or an exact original as
`{"source_id":"report","name":"report.pdf","media_type":"application/pdf","original_b64":"..."}`.
The forms are mutually exclusive. For preconfigured capture routes the optional
`captures` array selects `route_id` and optional `requested_revision` and
`cursor`; these are also supported by native candidate and knowledge revisions.
Arbitrary executable commands and mutable source-file references are not part
of the action. See [connector capture](connector-capture.md) and
[OpenWiki integration](openwiki-integration.md). Source IDs are stable across updates and name changes. Different sources can have the same display name. Internally they receive safe unique filenames, with original names and IDs retained in provenance. Imported filename collisions fail explicitly.

Optional `source_time`, `valid_from` and `valid_to` retain supplied source metadata. Omitted metadata preserves the selected previous value; explicit null clears it. Recording time does not supply unknown source or validity time.

Omitting a source preserves it. Connector absence is not a tombstone; partial/conflicting capture cannot advance the selected checkpoint. Unsupported originals are explicitly unadmitted. Explicit removal excludes the raw source from the fresh native workspace and asks the native Wiki agent to reconcile body text, summaries and frontmatter against remaining support. Native extraction and alignment then run against the resulting complete pages. Historical Git versions remain intact. A completed Wiki stage cannot be reused for an incompatible removal.

The result identifies an immutable `candidate` with `status: pending_review`, unresolved assertions and retained attempt evidence. It does not accept knowledge or publish READY. Candidate inspection retains the existing canonical text fields and exposes exact binary originals as digest-keyed `original_b64` objects, plus source lineage and Claim proofs. Native Wiki edits and unchanged Utopia parsing/alignment retain their separate responsibilities. Exact extraction reuse and compatible page updates use PoC9's retained profile/native-binary/codec identities and complete-current-page statement-reference behavior.

## Type decisions

`data.type_questions` includes past decisions. From the inspected candidate
choose an entry with nonempty `indices`. Look up every index in
`data.snapshot.relations.relations`. Each row or its pending `typed_refinement`
must have `status: needs_human` and a `decision_id` matching the entry's `id`.
Pass that ID as `payload.decision_id`. If the service reports
`type_decision_unavailable`, inspect the current candidate again.

`type.decide` takes a candidate OID, current `decision_id`, `action` (`accept`, `reuse` or `reject`), actor, reason and recording time. `reuse` names an existing `type_id`. It calls the retained catalogue decision and native realignment path, creating a new candidate. Shared disputed types remain grouped; admitting a type does not accept underlying knowledge. Unmapped assertions remain unresolved, and rejected assertions remain visible.

Actor labels and local access credentials are not proof of a human decision. Deterministic fixture exercises are test evidence, not human acceptance. Knowledge review and publication are separate actions.

Failures retain request, stage and model evidence. `runtime_unavailable` means the native runtime must be configured; incompatible runtime artifacts are explicit failures. Native subprocess stdout/stderr are retained under the attempt. A valid explicit Codex Wiki stop returns `wiki_blocked` with a safe reason if unresolved. A verified initial stop before planning allows one correction within the configured budget. Missing or invalid completion and uncertain delivery do not authorize a Wiki correction. Raw provider messages stay in local evidence.

## Published reads and application

`wiki.pages`, `wiki.read`, `question.ask`, `search`, `evidence.read`, `knowledge.apply`, `history` and `diff` share PoC9's
publication-selected reader. Omit the selector for READY, supply a full
`publication` OID, or use timezone-aware `as_known_at` for recorded acceptance
history. `valid_at` evaluates applicability within that selected publication; it
does not select another publication. Unknown validity remains unknown.

New publications include a prepared knowledge state. Ordinary READY and exact
publication reads use that state and verify its recorded decisions, including
composed publication pins. History, comparison and time-based selection can
read the retained publication history.

Search accepts `query`, `mode` (`vector`, `fts`, `hybrid`), `count` (1–1000), optional
`eligible` record IDs and `purpose` (`research` or `application`). Eligibility is
applied before native ranking. An empty array returns `no_eligible_records` without
a global query. Distances are ranking values, not confidence or truth scores.
`no_matches` is distinct from `projection_unavailable` (503); unavailable historical
projections never fall back to current content.

Search ranks published knowledge in FTS, vector and hybrid modes. When
`eligible` contains both visible knowledge and visible sources, only the
knowledge records are ranked. A selection containing visible sources and no
visible knowledge returns `unsupported_operation` (422). A selection containing
only hidden or unknown IDs returns `no_eligible_records`.

Use `wiki.pages` to find source IDs and `evidence.read` to verify a retained
original. Source verification reports `source_archive` as `available` or
`unavailable`. Questions use published Wiki and linked knowledge evidence.

Evidence reads require `record_id`. Optional `expand: true` selects native graph
expansion with `depth` (0–10, default 1) and `limit` (1–1000, default 100). Results
carry actual relation roles, paths, selected publication and explicit truncation;
absence is not proven by a bounded result.

With a source ID, `source_archive: true` requests its retained canonical rendering.
This is the default for an individual evidence read. Expanded reads default to
source provenance. When verification is unavailable, the response retains
provenance and identifies `source_archive: "unavailable"`.

Only structured knowledge entries from reviewed `knowledge.revise` or `feedback.record` proposals, including entries imported through package composition, qualify for deterministic assessment. Source, wiki and extracted statement or relation records remain available as evidence. Applying one returns `retrieval_only`. The `declared_opposition` field reports visible inbound and outbound declarations with their statuses. The `conflicts` field identifies conflicts established in the supplied context.

Application requires `record_id` and an object `context`. It returns deterministic
conditions, grounds, independent episodes, conflicts, unknowns and reasons. Statuses
include `supported`, `conditional`, `insufficient`, `inapplicable`, `conflict`,
`needs_review`, `withdrawn` and `retrieval_only`. Missing support does not imply
falsehood. Optional `explain: true` invokes the configured `grounded_answer` stage
using the retained PoC9 instructions and supplied published evidence. Its separate
`explanation` cannot replace the deterministic status or assessment. Citations must
refer to supplied records; model failure is explicit and never retried silently.

History accepts an optional `record_id`; otherwise it lists actual published
history. Diff requires exact `before` and `after` publication OIDs and optionally a
record ID. Different IDs do not create an inferred cross-ID narrative.

## Feedback and corrections

`feedback.record` requires the current expected READY plus `record_id`, exact
`applied_publication`, `actor`, timezone-aware `recorded_at`, and `raw_report` as
submitted JSON text. The report contains `case_id`, `description` and object
`context`, with optional outcome/time fields. The applied publication may be an
older retained publication: its exact claim text and content remain the outcome's
provenance while the proposal derives from current READY. Failure in one case does
not automatically refute a lesson.

`knowledge.revise` requires `record_id`, `actor`, `reason` and `recorded_at`. Supply
explicit `entries` for source-grounded record changes or a native correction with
`sources`, `remove_source_ids` and/or `instructions`. Native corrections also
require explicit `kind` (`human` or `synthetic`) for attribution. Mixed structured
and native forms are rejected rather than partially applied; the target must exist
in selected current content. Structured entries
retain PoC9's exact provenance validation, recursive grounds and withdrawal rules.
The result exposes a new candidate and explained `impact`/`wiki_impact`; accept it
through the normal knowledge-decision path. Previously published content remains
unchanged until and after the new publication is created.

## Shared HTTP, Python and MCP interfaces

The local service binds `127.0.0.1` on an available port. Read the current endpoint from
`SERVICE_ROOT/discovery.json` and token from `SERVICE_ROOT/token`. Both files are owner-only.
The token rotates on service start. The Python client handles discovery and service verification.

Custom clients first open an HTTP/1.1 connection to the discovered loopback endpoint and
send a credential-free `GET /v1/identity` with an `Atlas-Challenge` header containing
32 random bytes encoded as lowercase hexadecimal. Verify the 200 response body equals the
lowercase hex HMAC-SHA256 of the UTF-8 string `<endpoint>/<challenge>`, keyed by the
token text with surrounding whitespace removed. On that same open connection,
send the action with `Authorization: Bearer TOKEN`. Repeat discovery and verification
when reconnecting. Keep tokens private. The service rejects browser origins.

- `GET /v1/schema`: generated action-specific request models.
- `POST /v1/actions/ACTION`: JSON request; 202 for durable mutation, 200 for read.
- `GET /v1/operations/ID`: observed operation, result or retained failure.
- `GET /v1/status`, `POST /v1/stop` with `{}`: explicit service lifecycle.

Read the generated schema instead of maintaining another field catalogue.
Actions with an empty payload may omit `payload`. Mutations
carry a request UUID and expected publication; repeated identical requests return
the same operation. Invalid input is 400, missing credential 401, missing entity
404, conflict/stale/busy 409, unsupported input/configuration 422, and unavailable
service/runtime/projection 503. Asynchronous failures appear in operation state.

Python uses the same service:

```python
from uuid import uuid4
from knowledge_atlas.client import AtlasClient
from knowledge_atlas.api_models import Location, Payload

client = AtlasClient('/absolute/path/to/service')
operation = client.atlas_create(
    Location(path='/absolute/path/to/new-atlas'), request_id=str(uuid4()))
observed = client.operation(operation.operation_id)
# Poll while queued/running. Only use result after succeeded; inspect error otherwise.
if observed.state == 'succeeded':
    status = client.atlas_status(Payload(), atlas_id=observed.result.data['atlas_id'])
```

Typed payload models and `AtlasClient` wrappers share the HTTP schema model
catalogue. `client.call(ActionRequest(...))` is also available. MCP tool names are
`atlas_` plus dotted actions with dots replaced by underscores. Their input
schemas come from `GET /v1/schema`; results retain the same data/publication,
evidence and canonical effects. MCP error results preserve `code` and `status`.

Knowledge acceptance/rejection/revision uses the request UUID as its canonical
decision ID. `type.decide` has a separate native catalogue `payload.decision_id`.
Feedback context belongs inside the retained `raw_report` JSON text; no separate
context field is accepted and silently discarded.

## Wiki pages and questions

`wiki.pages` takes an empty payload and returns visible canonical page IDs and
source metadata for the selected publication, with separate ingestion and
acceptance dates. `wiki.read` takes `page_id` from that list and returns exact
page content. IDs retain package-composition identity; paths are not file access.

`question.ask` takes `question` (1–4096 characters) and optional `count` (1–10,
default 5). It uses the configured grounded-answer provider with at most 48,000
characters of retrieved evidence text/payload and reports truncation explicitly.
No hits means insufficient evidence without an LLM call. Citations must name
supplied evidence; technical failures remain errors. Historical selection never
falls through to current READY. The Python client allows 900 seconds for this
read. Raw question/model evidence remains in the private service data directory.

Publication-level `history` returns timeline metadata and publication/content commit identifiers.
It omits raw `vector_artifacts` and `native_export_excluded_ids` from the response;
those projection payloads remain intact in the Git-owned publication receipt.


### Review and answer metadata

Publication history and the selected wiki expose the caller-supplied acceptance kind and
channel. The service validates the exact decision ref, request digest, actor,
kind, reason, channel and recorded acceptance time. Missing or inconsistent
evidence makes the publication unavailable. A matching unsigned receipt
establishes internal consistency. Before serving a publication, the reader checks that its Git parents
identify the previous publication and the reviewed content. It also checks that
the accepted content descends directly from the candidate named in the review
and that the publication metadata agrees with that review. A publication that points to a
pending candidate fails this check, including during archive restore.
Publication, explicit history and comparison, time-based selection and archive
restore verify chronological acceptance order. Ordinary READY and exact-pin
reads verify the selected acceptance without opening preceding publications.

`question.ask` returns `coverage` as `answered`, `partial` or `insufficient`. Insufficient
coverage returns `status: insufficient_evidence` even when retrieval found records.
Synchronous provider failures return HTTP 503 with `provider_failed`.

`atlas.status.candidate_statuses` maps candidate commits to review status. Rejection and
subsequent acceptance are distinct retained decisions. A stale candidate must be regenerated
against the current publication. New acceptances preserve chronological ordering along the
publication chain. Acceptance checks run both when recording a review and before building
its projection. A timestamp more than five minutes ahead of the service clock returns
`invalid_acceptance_time`. For `candidate.decide` with action `accept`, this timestamp
comes from `decided_at`.

An `as_known_at` read selects the latest publication accepted by that instant.
Acceptance times must be chronological along the publication chain. A retained
acceptance more than five minutes ahead of its own publication time fails
validation. History and `wiki.pages` expose the original recorded `accepted_at`.
Domain validity remains optional.
