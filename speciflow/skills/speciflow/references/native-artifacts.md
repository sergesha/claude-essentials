# Native artifacts and granularity

Use selected tools to the extent the work needs:

| Concern | Native representation |
| --- | --- |
| Committed product initiative | A Backlog task expressing outcomes, scope, high-level requirements, DoD, NFRs, constraints, and priority. No implementation recipe. |
| Specification and technical refinement | An OpenSpec change describing the technical solution, architecture, interfaces, derived requirements, scenarios, design, and authorized design-time plan/checklist. |
| Concrete implementation | Beads issues decomposing that solution into independently verifiable results, with executable dependencies and references to the approved OpenSpec source. |
| Multi-session Wayfinder work | A Beads parent/index and bounded child work linked to Backlog scope and current OpenSpec questions; semantic questions, answers, and rationale remain in OpenSpec. |

When Backlog is selected for a committed initiative, search for and reuse its
framing task; if missing, create it through the native CLI under the applicable
approval. A brief supports that task and does not replace it. Product subtasks
are useful for separately accepted outcomes, not copies of engineering steps.
Use the installed task types and statuses; no custom epic type is required.
For a question or mechanical edit, do not manufacture a three-tool hierarchy.

Link the OpenSpec change to its Backlog task using native references or an
artifact path and revision. Decompose by need, not one-to-one: a framing task
may have several changes, and a specification task several implementation
issues. Links carry provenance; the source owner keeps authority.

Backlog never dictates the implementation: classes, algorithms, call sequences,
batch sizes, and engineering steps belong in OpenSpec. Allowed change locations
or architectural patterns may constrain the solution space without prescribing
the solution. Missing implementation detail in Backlog is intentional, not a gap
requiring a user decision. OpenSpec chooses and explains the solution within
those boundaries, keeping technical contracts and scenarios in specifications
and implementation details in its design/plan artifacts. Beads decomposes that
approved solution; an atomic task has one independently verifiable result, not
a fixed file count or a copied specification checklist.

A native tool's optional plan field or default workflow does not change this
allocation. Use a reference to OpenSpec where needed, not a second plan in
Backlog. Do not silently remove or relocate an existing approved constraint
because it was recorded at the wrong level; apply the [amendment route](ownership.md#parent-contract-amendments)
when its meaning would change.

An external prerequisite does not erase the product commitment. Retain its
reference and entry condition in the framing task using native fields or
description. Use an existing appropriate Backlog status; when none expresses
the condition, keep the task open and explain it in the description. This is
product context, not a second executable blocker graph. If the user excludes
upstream work from project scope, do not create an upstream task or Bead.

Inspect what the user's restriction covers: creating implementation issues,
authoring specification tasks, and starting work are distinct actions. A gate
on one does not imply a gate on all. Retain unmet product intent while
respecting each explicit restriction; never infer projection approval.

Native tool edits remain authoritative. Never copy owner content into a SpeciFlow schema.
Use native IDs or typed references when available; otherwise use an artifact
path plus commit SHA, or the current user's approval of a dirty snapshot.
Missing stable links are manual confirmed operations, not SpeciFlow IDs.

## Organizing Backlog work

For mixed-topic work, choose relevant native fields using the installed
Backlog instructions and existing project conventions:

| Need | Native Backlog field |
| --- | --- |
| Recognizable topic and intended outcome | Descriptive task title |
| Durable product or workstream grouping | Configured project |
| Topics and other cross-cutting facets | Labels |
| A finite delivery outcome or stage shared by tasks | Milestone |
| A separately accepted part of a larger product outcome | Parent task, following the granularity above |

Use the fields that serve the request and are supported and configured;
a simple backlog may need only descriptive titles and labels. Product grouping
stays in Backlog; executable dependencies stay with their selected owner.
For topic queries, use the corresponding native filters and views. Include the
title or topic with an ID when a bare ID would obscure which work is meant,
for example `TASK-3 — SpeciFlow: improve procedure reliability`.

## Approved refinement

Every cross-owner result must remain a refinement of the applicable approved
upstream intent. Provenance identifies the source but does not prove complete
coverage. The downstream owner may add detail within its authority, but may not
narrow an outcome, discard required work at a blocker or intermediate
milestone, or conceal an unresolved dependency.

An exclusion, deferral, substitution, or new obligation requires the decision
defined by [parent contract amendments](ownership.md#parent-contract-amendments), recorded
with the upstream owner. Validation, review, downstream acceptance, and
implementation evidence do not supply that decision. Use the ephemeral comparison in
[transitions.md](transitions.md); never persist a coverage table or SpeciFlow
traceability record.

In Wayfinder, Beads owns the map relationship, dependency, readiness, claim,
and completion of bounded decision work. Its native assignee identifies the
claimant, not the semantic owner. A map and its resolution comments are indexes
to owner results; neither may become a second product scope or design-answer
store. Apply [wayfinding.md](wayfinding.md) after explicit human invocation.
