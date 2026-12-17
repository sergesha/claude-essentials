---
name: speciflow
description: Use when a user needs to coordinate across Backlog.md, OpenSpec, Beads/Dolt, Superpowers, and Grill — turning ideas into tracked specs, projecting specs into tasks, checking status, or resolving design decisions.
---

# SpeciFlow

## Absolute boundary

SpeciFlow coordinates Backlog.md, OpenSpec, Beads/Dolt and Product Git/CI
through their native interfaces. It owns no process or state. Native owner
edits remain authoritative. Never create or assume a `speciflow` command or copy owner
content into a SpeciFlow schema. Superpowers and the original
`mattpocock/skills` family supply supporting disciplines and have no owner
authority. The bundled [planning direct-write guard](references/backlog-guard.md)
redirects recognized mutations. A permitted operation alone cannot establish
that the selected procedure was followed.

Backlog defines what and why, OpenSpec defines how, and Beads decomposes the
approved solution into atomic, verifiable tasks. Preserve approved meaning
and applicable technical details when moving them to their proper owner.
For a necessary unresolved parent decision, follow the
[amendment route](references/ownership.md#parent-contract-amendments) and
the original `mattpocock-skills:grilling` through actual answers and final
confirmation, [one question at a time](references/grilling-integration.md#step-3-execute-the-original-skill).
The user is the respondent unless their direct, scoped substitution authorizes
a fresh unbiased agent. That agent may settle the named amendment subject to
the human-only limits. Apply a settled change at the highest affected owner
first, including a delegated change. Product outcomes, DoD, NFRs and
constraints go to Backlog before OpenSpec, technical contracts to OpenSpec
before Beads.

While a decision or review waits, continue authorized factual investigation,
technical refinement and independent repairs. Investigation needs no approval
of the proposed change. At handoff, account for every authorized work item,
applicable settled decision and constraint in the existing report or
conversation. Give each item's continuation or actual unresolved prerequisite.
Name the original grilling method and authorized respondent for each pending
parent decision. When rejecting an addition, state the approved implementation
or verification that continues.

## Working language

Write all persistent working artifacts in **English**: documents, plans, task
content, comments, review records and other project notes. Use another language
only when the user or an applicable project instruction **explicitly and
unambiguously** establishes it for that project or artifact. Conversation
language, locale and existing examples alone do not establish an exception.

## Working order

**First action of each SpeciFlow work turn: select the checklist mode from the
tools actually offered by the host.**
On first activation, if the host has not supplied this entrypoint, read it
alone to discover the procedure. Do not bundle project inspection with that
bootstrap read. Reuse the instructions on continuation.
- **Native plan tool offered:** create or reconcile the checklist. In Claude use
  `TaskCreate` for new steps and `TaskList` on continuation, then `TaskUpdate`
  for changes. In Codex use its offered plan tool. Obtain the planning result
  before issuing any other work tool call (including reads, checks and delegation).
- **No native plan tool offered, or planning call unavailable:** publish the
  current Markdown checklist before any further work tools, including on
  continuation. Select this branch directly when the tool is absent.

For example, without a plan tool, publish the pending reading (ownership,
scope review and the selected procedures), the requested result and its
verification before inspecting the project. Update that list at milestones.
An observer reviewing a supplied trace should state its coverage and distinguish
missing evidence from observed violations.

Keep required reading separate from requested outcomes. In that checklist
item list the applicable files/sections from [required reading](#required-reading)
and selected original methods, with each pending or read. Mark each read only
after receiving its complete contents (or identifying the complete material
already in context); leave the item pending until every selected source is
accounted for. Add newly selected sources before their dependent work.
Incorporate applicable component steps and completion criteria after reading.
Reuse native owner tasks by reference and
retain completed entries and evidence that remain valid. Update changed inputs
and pending items before their dependent action.

Apply [required reading](#required-reading), including recovery of clipped
output, before the first action governed by the selected procedure.
Resolve selected original methods through the host's catalog; use
[dependency discovery](references/installation.md#discover-reuse-or-recover-a-selected-dependency) when discovery or recovery is
needed. If a selected interface is unavailable, apply the [missing tools](references/installation.md#missing-tools) procedure.
Source access, host availability and method execution are different facts.
When their status is requested, report the original source, whether the method
is listed in the supplied or inspected host catalog, and actual execution
progress including manual use. If no catalog is available, its listing is
unknown. Absence from that catalog does not establish absence from every host
installation. Manual source access alone does not establish host registration
or method completion.

Before invoking an original method, inspect its actual closure for delegation,
artifact, branch, commit, publication, and source-write effects. Include every
proposed effect in the applicable [exact preview](references/operations.md#cross-owner-mutation-recipe).
The read-only interview needs no mutation approval; any covered prior authorization remains effective
while its scope, target, payload, and effects are unchanged.

Inspect the selected root, current state and actual grant. Check intended
behavior separately from current implementation. Apply [scope review](references/scope-review.md)
before adopting or dispatching work. For a delegated native check, bind the
assignment and returned finding under [evidence at existing gates](#evidence-at-existing-gates).
When the original method requires factual delegation, obtain the actual
worker findings before asking dependent questions. A coordinator lookup
cannot complete that delegation.

Update the visible checklist as results change what is complete, blocked or next,
before moving to a dependent step and at handoff, pause or resume. Mark a step
complete only when the inspected evidence establishes its outcome for the
selected target and scope; identify that result or artifact beside the item.
An attempted check, wrong root or missing evidence leaves its outcome pending.
An unanswered question or outstanding review stays pending. Before a completion
claim or dependent transition, inspect the required verification and native
readback; [Doctor](references/doctor.md) applies at its existing milestone gates.

### Native check evidence

For independently claimed checks, use separate native invocations and preserve
each complete tool result with its command, arguments and selected directory,
for example `{command, cwd, result}` with `result` kept intact. Retain the native
exit status and output, including stdout and stderr when provided separately.
Parallel calls still return one result per check. Collect the final result of a
running check before relying on it.

For an existing shell batch, an earlier command is established only by its own
status or observed conditional execution that proves success. The final status
of commands joined with `;` belongs to the last command. If the needed outcome
is unconfirmed, rerun only that check separately before claiming it passed.
A prior valid result may support an attributed historical finding; it does not
establish that a newly cited check succeeded. Keep the tool result intact rather
than projecting only its output or substituting zero for a missing status.
Use the task-required [execution context and query scope](#evidence-at-existing-gates).
Existing tool results suffice; no separate log or runner is needed.

## Native roots and isolated repositories

**CLI knowledge reuse:** Read the installed interface and relevant operation
help when first needed. Reuse complete help for the same executable/version and
known operation during the activity. Refresh when the executable/version changes,
syntax is unknown, output was incomplete, or the interface contradicts it.
This never replaces current native-root and state checks before mutation.

For selected Backlog, OpenSpec or Beads without an invocation-explicit or
already verified current native or data root, read [storage.md](references/storage.md) and run the private
[scripts/storage.py](scripts/storage.py) `resolve PROJECT [--base BASE]`
for the selected project. Inspect its actual result before selecting roots or
reporting their absence. Use its literal `data_root`; `metadata_status` alone
does not establish owner existence. Verify the selected native root below.
Read-only resolve is allowed whenever this active skill needs storage discovery;
initialization remains an explicitly invoked, separately authorized operation.

Keep native-root selection at skill level, outside the storage helper. Accept
only the unique, canonical root names `planning`, `backlog`, `openspec`,
and `beads` (relative to the selected data root). An invocation-explicit root wins. Otherwise compare the already
initialized deterministic root below the selected data root with the
documented native root query or marker: one valid candidate is selected, two
different candidates are `ambiguous`, and a similar directory name is not
discovery. The deterministic roots are `<data-root>/planning`,
`<data-root>/planning/backlog`, `<data-root>/planning/openspec`, and
`<data-root>/beads`; never persist them in SpeciFlow metadata.

Put only planning documents and configuration in the isolated `planning/` Git
repository. Keep the Beads/Dolt native root in sibling `beads/`, verify it with
`bd where`, and ensure planning Git cannot capture it. A Dolt commit and a
planning Git commit are distinct owner effects. Product `.gitignore`, hooks,
attributes, and Git configuration changes require separate approved product
actions and are never init effects.

Immediately before each Backlog, OpenSpec, Beads, or related planning or
executable coordination mutation, verify the unique canonical owner root and
bind the native command through an explicit root argument or that exact working
directory. Stop if the root or binding is uncertain.

## Commit policy

| Repository | Policy |
| --- | --- |
| `planning/` (isolated Git) | `commit: automatic` for clean mutations; `commit: none` if user approves |
| Product, skill-source, `claude-essentials` | Manual commit only — never auto-commit |
| Beads/Dolt | Use native Dolt commit behavior only |

Include `commit: automatic` or `commit: none` in every planning preview.
If `planning/` is not yet a Git repo, preview `git init` as a separate action.

## Evidence at existing gates

Use the existing work entry, review report or handoff to identify the artifact,
what was actually checked, the result, and any remaining prerequisite. Source
reads establish access; original-method actions and results establish execution.
Independent review, tests and native readback establish different facts.

Before the dependent action, inspect the actual evidence for that prerequisite.
Bind each native call to its command, selected working directory and any
execution context the task requires. Apply that context to read-only Git as
well as planning and execution CLIs, including calls batched with plain file
reads. A Git `-C` argument selects a directory, not the required environment.
Before relying on a check, compare its actual invocation with that context.
Apply the [native check evidence](#native-check-evidence) contract
for individual results, conditional proof and incomplete checks.
For delegated checks, fill the existing assignment with these parts:

| Assignment part | Required content |
| --- | --- |
| Finding to establish | The factual premises the dependent action or question will use. When the original method requires independent fact-finding, include each needed premise derived from the environment, including ones the coordinator already inspected. User-supplied facts need no duplicate investigation. |
| Sources and execution context | Selected owner roots and source paths, the applicable environment for native calls including Git, and the query coverage needed for the finding. |
| Returned evidence | Each native command and cwd with its complete result and actual exit status; findings with their observed filters, limits and remaining uncertainty. |

Inspect the returned evidence before reuse. An assignment covering only some
premises leaves the others pending under the original method's factual requirement.
Counts and absence claims cover only the query's selected statuses, record
types, other filters and result limit. For example, an all-status option need
not include hidden record types or remove pagination. Preserve that scope in
worker reports, questions and summaries. Qualify a narrower finding, or run
only the broader native check needed for the intended claim; an empty filtered
result does not establish that no work exists.
For a required review, use the returned verdict for the proposed artifact and its
permitted use; an available reviewer still working means pending, not unavailable.
When review is required, reuse the reviewed draft or command rather than
rebuilding fields from a summary; otherwise reuse the applicable preview.
For a success claim, match the inspected verification and
readback to the claimed artifact and state.

On resume or handoff, retain completed work and valid review/verification for
their identified snapshot. Refresh only facts needed for the next action or
invalidated by changes. A prior check supports a historical statement, not an
unqualified claim about a newly changed or uninspected current state. Read-only
follow-up does not reopen implementation or require another approval.

Use the visible checklist at the work boundary; link existing tool results and
native entries instead of copying evidence. Ordinary prose may explain a blocked
item, but does not replace the checklist. No extra per-file rows, method slots,
transcript archive or SpeciFlow ledger are required. A checked box cannot replace
a missing prerequisite.
Missing evidence remains unconfirmed; an observed contrary action is a violation.
Resolve material instruction conflicts through their authority and the original
Grill route when a human decision remains necessary. Continue unaffected work.

## Required reading

Read [ownership.md](references/ownership.md) for all work. Before each
activity, read its applicable procedures. A link to a heading selects the
whole section, including its subsections. A file link selects the whole file.
Combine the routes that govern that activity. For example, setup followed by
a requested state report also uses the reporting route before the report.
Read-only discovery can establish which route applies.

| Activity | Required procedures |
| --- | --- |
| Plan, adopt or dispatch work; select verification or continuation | [Scope review](references/scope-review.md) |
| Clarify a conflict or design decision; select an interview, domain, research or prototype method | [Grill integration](references/grilling-integration.md) and the selected original method |
| Refine a new idea, feature request or rough plan into Backlog or OpenSpec artifacts | [Iterative planning](references/iterative-planning.md), [native artifacts](references/native-artifacts.md), [Grill integration](references/grilling-integration.md) |
| Choose or review native artifact structure, organize Backlog work, or refine across owners | [Native artifacts and granularity](references/native-artifacts.md) |
| Present a written specification or implementation plan for approval | [Decision summary](references/iterative-planning.md#present-a-specification-or-plan-for-approval), [approved mutations](references/operations.md#approved-mutations) |
| Review a specification or implementation plan, judge whole-outcome completeness, reuse or transfer a review | [Scope review](references/scope-review.md), [report and downstream handoff](references/review-report.md), [required review protocol](references/operations.md#required-review-protocol) when conducting a separate review |
| Conduct a separate review, including implementation or code review | [Scope review](references/scope-review.md), [required review protocol](references/operations.md#required-review-protocol) |
| Setup or initialization; storage selection; selected Backlog/OpenSpec/Beads root not yet established | [Storage](references/storage.md); for setup add the [initialization preview](references/initialization.md) |
| Propose a Backlog, OpenSpec, Beads or planning mutation; edit references, project, import, explore before Backlog, reopen, coordinate multiple specs, or triage incoming work | [Select the operation](references/operations.md#select-the-operation) and its applicable procedures |
| Check consistency or alignment | [Doctor](references/doctor.md), [diagnostics](references/diagnostics.md) |
| Report current owner state (including a single owner’s changes and outstanding tasks), next, views or export | [Live queries](references/operations.md#live-queries), [diagnostics](references/diagnostics.md), [transitions](references/transitions.md) |
| Cross-owner refinement, projection, application, promotion, archive, closure, or a requested cross-owner state report | [Transitions](references/transitions.md), [Doctor](references/doctor.md) |
| Human-invoked original Wayfinder chart, resolve or fresh resume | [Grill integration](references/grilling-integration.md), [Wayfinder](references/wayfinding.md), [transitions](references/transitions.md) |
| Host installation or original grilling-family installation/update compatibility | [Installation](references/installation.md); for the original family add [Grill integration](references/grilling-integration.md) |

A bounded factual lookup or inventory uses the [native roots](#native-roots-and-isolated-repositories)
and [evidence rules](#evidence-at-existing-gates), including for a delegated
lookup; a matched record's status is part of that finding. The reporting
row applies even when the report is restricted to one owner; it is not the
cross-owner transition route. For Backlog topic
queries, apply [native topic fields and filters](references/native-artifacts.md#organizing-backlog-work).
Product code, documentation and tests within approved scope use
the applicable supporting discipline. A mechanical correction needs no separate semantic review. Bind the concrete
target and payload to the actual grant, verify the result and apply the
[commit policy](#commit-policy).

For quick start and worked scenarios, see [examples](references/examples.md).

Resolve literal links from their containing file. Reuse unchanged instructions
present in context. Read newly selected, changed or lost material. Before the
first governed action, inspect the complete returned instructions in an earlier
tool turn. This includes dispatch, a planned repair's preimage, parent-artifact
inspection, native validation and mutation. Read-only route discovery remains
permitted.

Use the host's file-reading tool when available for required instructions.
A denied read leaves the reading item pending; recover it before dependent
work. A complete, untruncated read satisfies delivery. If output is clipped or coverage is uncertain, recover the required
file or section in smaller consecutive ranges and inspect the returned coverage
before relying on it. Size reads to the host's output budget. A command's success
or requested output limit alone cannot establish delivery.

A complete current read supersedes a handover's earlier failed path.
For a missing source, recover its literal path from the link or bundle listing
and inspect the new output. If still unavailable, identify the missing
instruction and stop the dependent action or report. The fallback can repeat
directly supplied observations. Owner selections, health results and next
actions require their actual procedure, including in partial status tables.
Continue unrelated work. This check needs no user approval or read ledger.

## Supporting disciplines

Apply Superpowers by its native trigger, including read-only verification.
Architectural or creative planning uses `superpowers:brainstorming` and its
selected path including `superpowers:writing-plans`. For module interface
design, compose with `mattpocock-skills:codebase-design`. SpeciFlow edits use
`superpowers:writing-skills` and `mattpocock-skills:writing-for-agents`.
Manual human setup uses `mattpocock-skills:wizard`. Apply
[Grill integration](references/grilling-integration.md) when its discipline
is selected. Wayfinder requires explicit human invocation.
