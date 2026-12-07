# Direct operations

## Select the operation

For a proposed Backlog, OpenSpec, Beads or planning mutation, apply
[approved mutations](#approved-mutations),
[semantic review](#semantic-review),
[commit policy](../SKILL.md#commit-policy) and
[failure handling](#failure-handling). A required
separate review uses the [review protocol](#required-review-protocol).
A cross-owner mutation adds the [mutation recipe](#cross-owner-mutation-recipe).
Apply the additional procedure when selecting its operation:

- [Edit Backlog references](#backlog-references)
- [Project OpenSpec to Beads](#openspec-to-beads-projection), including continuation of an already approved exact preview
- [Import non-native sources](#importing-from-non-native-sources)
- [Explore before committing scope](#exploratory-pre-backlog-work)
- [Reopen work or change scope in bulk](#reopening-closed-work)
- [Coordinate a decision across specifications](#multi-spec-coordination)
- [Triage an idea, question or correction arriving mid-work](#incoming-items-during-execution)

## Native owners

Use each owner through its native interface:

| Owner | Use for |
| --- | --- |
| Backlog.md | Outcomes, high-level requirements, DoD, NFRs, constraints, priority |
| OpenSpec | Technical solution, derived testable requirements, design, specification plan |
| Beads/Dolt | Atomic verifiable decomposition of the approved solution, dependencies, claim, completion |
| Superpowers | TDD, debugging, verification, implementation review |
| Grill | Interviews, domain modeling, research, prototyping |
| Product Git/CI | Source changes, review history, implementation evidence |

**Supporting disciplines** (Superpowers, Grill): invoke by native trigger
before the bounded selected activity, then return control to SpeciFlow.
Both install and apply through the host's native skill interface.

Use the [CLI help and root binding rules](../SKILL.md#native-roots-and-isolated-repositories).

### Backlog references

Inspect the task's current references before editing them. To add a link to an
existing task, use `backlog task edit <id> --add-ref <link>` and read the task
back to verify that the new link and all existing unrelated references remain.
Operation help is specific: `task create --ref` adds initial references, while
`task edit --ref` replaces the entire list. Reading create help does not cover edit.

For an authorized replacement, derive explicit `--remove-ref` and `--add-ref`
changes from the current and intended lists; retain every unrelated reference.
Use `--clear-refs` only when the authorized result is an empty list. Apply the
existing authorization boundary; this adds no new approval round. The bundled
guard redirects recognized `task edit --ref` calls to these explicit operations.

When the human explicitly invokes Wayfinder, also apply
[wayfinding.md](wayfinding.md) for the native owner binding.

## Approved mutations

Retrieve the concrete target and payload from available source and evidence
before selecting an operation. A summary of prior approval or completed review
does not supply details it omits; inspect those details without repeating the
review or asking for unchanged authorization again.

For product framing, search native Backlog tasks as well as briefs before
creation. Inspect configured fields, create or update the framing task through
the documented CLI, and retain its returned ID in the relevant OpenSpec
proposal. Read each installed owner's instructions before refining its tasks.
Keep Backlog acceptance at outcome level, OpenSpec checklists at specification
level, and executable decomposition and status in Beads. Do not mirror task
checkmarks or synthesize automatic cross-owner completion.
Backlog contains no implementation recipe, including in a native plan field;
link to the OpenSpec design/plan instead. Apply the
[owner granularity](native-artifacts.md) contract.

When specification task authoring is explicitly deferred, keep the reason and
resumption condition in the current proposal/design. Leave the task artifact
unwritten; a gate-only or empty tasks file can falsely satisfy native
artifact-existence checks. If such a placeholder already exists, review its
contents, preserve the gate in the pending change, and remove only the
placeholder through the documented artifact-editing interface. A real checklist
must not be removed to change a dashboard. Native validation alone is not a
semantic task-content check.

When asking the user to approve a written specification or implementation plan,
apply [the decision-summary procedure](iterative-planning.md#present-a-specification-or-plan-for-approval)
to the identified document before the question. Preserve the exact approval
effects and existing grants under the [approval boundary](ownership.md#approval-boundary).

## Cross-owner mutation recipe

For any action that crosses owner boundaries, follow these steps in order:

1. [ ] **Preserve intent**: Complete the ephemeral check in
   [transitions.md](transitions.md) — verify every approved upstream item
   appears in the proposed downstream result and every added obligation has
   authority or is necessary implementation detail. A proposed parent semantic
   change first follows [parent contract amendments](ownership.md#parent-contract-amendments);
   review cannot adopt it or supply the user's answer. For epic-level closures
   (archive OpenSpec spec, mark Backlog task Done), run
   [doctor](doctor.md) first. Individual Beads issue close with passing
   code review and evidence does not need full doctor.
2. [ ] **Inspect**: Read the target owner's documented lifecycle, current native
   state, root, revision, and dirty state.
3. [ ] **Classify**: Determine whether the effect is a lifecycle transition
   (create, apply, archive, close, claim, commit) or an in-state edit.
4. [ ] **Preview**: Propose exactly one action with:
   - the documented owner operation (or editing interface for in-state edits)
   - for lifecycle transitions, the exact native lifecycle operation
   - the exact target, payload, and expected effects
   - source, effect coverage, and next action from the
     [approval boundary](ownership.md#approval-boundary)
   Include the literal values of the fields to be written in that existing
   preview or native draft. A prose summary of their meaning does not identify
   the exact payload. No separate SpeciFlow artifact is needed.
   Reuse a native draft when the owner supports one, or the exact native command
   for a small change. Native dry-run output may omit fields: inspect the actual
   proposed input as well. Choose the simplest supported form; a separate file
   is not mandatory.
   For text needing shell escaping, use either a supported native input file
   or literal values passed through a structured argument list.
   Review those input values, not a reconstruction through nested shell quotes.
5. [ ] **Review**: Apply [semantic review](#semantic-review) for owner mutations.
   When review is required, bind its verdict to those proposed field values
   and its permitted use.
6. [ ] **Authorize**: Match the concrete preview's scope, target and effects to
   the user's current or earlier instruction. An instruction to execute approved
   work through selected owners covers necessary execution records within that
   scope, even when their concrete payload is derived later. Preserve explicit
   per-item approval requirements and exclusions. If an effect is uncovered or
   a product decision is unresolved, obtain only the missing authorization or
   decision before the dependent action; use the mandatory grilling route for
   unresolved parent semantic changes. Continue covered ready work.
7. [ ] **Execute**: For lifecycle transitions (closing, completing, archiving),
   Superpowers verification-before-completion must pass BEFORE the transition.
   A passing verification is a prerequisite, not a separate approval.
   Then use only the documented owner interface with the same previewed field
   values. Reuse those values instead of paraphrasing them after review. If the
   payload differs, do not claim that its review is unchanged: restore the
   reviewed values, or return the changed preview through the existing review
   and authorization checks, reusing any still-valid grant. Native argument
   escaping may differ when the resulting field values are identical.
8. [ ] **Verify**: Re-inspect native state after execution before reporting effects.
   Compare the stored field values literally with the same preview or native
   input; command success and a plausible-looking readback do not prove a match.
9. [ ] **Commit**: Commit only native data in the approved data repository.

**Approval composition**: Supporting discipline approval (e.g., Superpowers
code review passes) and owner mutation approval (e.g., close Beads issue)
are two separate gates. One does not grant the other.

If the installed owner has no operation for the required lifecycle transition,
report it as unsupported and stop.

Before adopting your own assignment, dispatching a worker or continuing after a
supporting-method result, apply [the necessary-work check](scope-review.md#select-necessary-work-before-adopting-it).
Use its outcome and bounded continuation in the existing assignment; do not
turn method-maintenance work into a new acceptance obligation.

## Semantic review

This gate applies to Backlog, OpenSpec, Beads, and planning mutations.
Product code and test edits within approved scope use the applicable
Superpowers or Grill discipline instead.

### Review decision

Inspect the installed operation's documented effects and classify:

| Documented effects | Action |
| --- | --- |
| Changes scope, requirements, dependencies, acceptance criteria, or exclusions | `Review: required` — separate semantic review |
| Claim of an approved ready task, or close with passing code review + evidence | `Review: skipped` — verify evidence exists, no separate reviewer needed |
| Read-only or mechanical (append evidence, record metadata) | `Review: skipped` — state the observed effect |
| Not yet inspected | Inspect the documented effects first, then classify |

**Key distinction:** Claiming an already-approved task and closing it
with evidence from a completed code review are operational, not
semantic — they don't change the meaning of the work. A separate
semantic review is for changes that alter what the work IS (scope,
requirements, dependencies, acceptance criteria). When required, apply the
[review protocol](#required-review-protocol).

## Required review protocol

**Critical: use a separate clean-context subagent as reviewer.** The
agent that did the work cannot review it — self-review is fundamentally
unreliable.

**Two review modes:**

**Direct review** — "does this match the spec?"
- Reviewer receives: approved scope + diff/artifact + evidence
- Use for: code review, spec completeness, intent preservation,
  user-initiated changes

**Adversarial review** — "is the agent's own judgment trustworthy?"
- Reviewer receives: **original user intent** + **subsequent explicit
  user decisions** (scope amendments, agreed exclusions, architecture
  pivots) + approved linked snapshots and bounded delegation grants + current
  state + the exact proposed semantic change. Agent's intermediate rationalizations are
  excluded — they are the thing being checked, not a trusted source.
- Original intent detects gradual drift. Subsequent user decisions
  have equal authority — a later explicit decision is not a deviation
  from the original.

Adversarial review applies in the situations listed below. The table
is the single definitive trigger — no separate rule overrides it.

| Situation | Mode | Rationale |
| --- | --- | --- |
| Code review, user-initiated spec change | Direct | User is the origin |
| Agent proposes an addition or strengthening of scope, requirements, dependencies, or acceptance | **Adversarial** | Agent origin + semantic change, including in-state edits |
| Agent removes or weakens a requirement ("cleanup", "simplification") | **Adversarial** | Removal risk justifies check regardless of lifecycle position |
| Doctor at epic closure | **Adversarial** | Milestone boundary — verifies cumulative drift |
| Typo fix, formatting, mechanical correction | No review | No semantic change |
| Status report, informational query | No review | Read-only |

**Protocol:**

1. Select mode from the table above.
2. Before specification/implementation-plan review or a completeness verdict,
   apply [scope review](scope-review.md) and [the report procedure](review-report.md). Supply their actual upper-source,
   decision, proposed-snapshot and full reused-verdict inputs in either mode;
   state the review purpose and require its report content, plus handoff content
   for an actual transfer, using the existing delivery form. Then spawn the
   clean-context reviewer with those inputs.
3. For agent-origin semantic changes, first establish authority and necessity
   against the approved outcome and existing narrower paths; then assess the
   proposed solution. Return blocking defects within the current assignment
   separately from scope proposals. Review does not authorize either.
   Apply the level-specific review questions and amendment route in
   [ownership.md](ownership.md#parent-contract-amendments); do not patch a parent
   to make the reviewed child conform.
   Rejecting an uncovered addition outright needs no review of that abandoned
   proposal; use existing review for any resulting implementation correction.
4. End review when no approved-scope blockers remain.
5. Reuse an unchanged completed review together with its basis, purpose,
   remaining mandatory work and permitted downstream use under
   [the reporting procedure](review-report.md).
   State `Review: required — completed, no blockers` only within that boundary.

## Evidence at existing gates

See [evidence at existing gates](../SKILL.md#evidence-at-existing-gates).

## Failure handling

On failure, lost output, or uncertain result: stop, report native evidence
and uncommitted changes. On a partial create: report returned IDs and preview
only remaining items.

## OpenSpec to Beads projection

OpenSpec owns specifications; Beads owns executable work. The projection
turns approved specs into implementation tasks while keeping each tool
authoritative in its domain.

### Projection protocol

1. [ ] **Read**: Inspect the actual user decisions and their approved linked
   snapshots, then analyze the OpenSpec requirements, tasks, and acceptance
   criteria. Resolve disputed authority from that evidence before preparing
   the preview; a worker's claim, committed plan, or review verdict is not
   a substitute for inspecting the grant.
2. [ ] **Preview**: Present item-by-item proposed Beads issues with:
   - bounded work description and verification criteria
   - dependency edges between issues
   - stable source reference back to the approved OpenSpec item
   - source, effect coverage, and next action from the
     [approval boundary](ownership.md#approval-boundary)
3. [ ] **Deduplicate**: Search existing Beads issues by source reference. A
   shared reference identifies candidates, not duplicates — several
   implementation issues may refine one spec task. Reuse an ID only when
   its scope matches unambiguously.
4. [ ] **Authorize the write**: Read or reuse the actual instruction and select
   the applicable branch for each item:
   - A user instruction authorizes executing this work through selected owners
     or creating its execution records, or a delegated decision is within a
     user grant covering that effect → match the scoped payload and proceed
     without another permission turn.
   - Only the specification's content is approved or local implementation is
     ready, with no grant covering record creation → keep the issue preview
     read-only and obtain the missing projection authority before creating it.
     Continue independently authorized implementation whose prerequisites hold;
     new issue creation is not automatically its prerequisite.
   An approved status, readiness, or technical review cannot select the first
   branch. Apply the [cross-owner authorization check](#cross-owner-mutation-recipe)
   to the actual grant, not an inferred “authorized projection” label.
5. [ ] **Create**: Pass that same preview through the existing
   [mutation recipe](#cross-owner-mutation-recipe): apply its required review,
   reuse the actual grant, execute the reviewed native draft or command, and
   inspect the native result before reporting completion. Include provenance
   fields in the preview rather than adding them after review. Report returned
   native IDs; creating the issues does not complete their implementation.
6. [ ] **Partial**: On partial creation, report completed IDs and preview
   only remaining items.

### Optional upstream integration

The `openspec-to-beads` integration from `lucastamoios/celeiro` can assist
with step 2 (analysis and preview). When available:

- Load it invocation-scoped with automatic activation disabled.
- Use it for read-only analysis only — present its output as a preview.
- All Beads writes go through the normal primary-agent native interface.

If the integration is unavailable, perform the analysis directly from the
approved OpenSpec content — the protocol is the same either way.

### Boundary

Each tool retains authority over its domain. The projection reads OpenSpec
and writes Beads; it changes neither tool's ownership model. Every projected
issue retains one stable approved OpenSpec source reference.

## Importing from non-native sources

When the user has existing work in non-native tools (Notion, Google Docs,
Jira, spreadsheets, etc.), treat those as **source material to migrate from**,
not as authoritative owners.

### Migration protocol

1. **Identify**: Ask the user for links/access to each external source.
2. **Read**: Extract the content from external sources (read-only).
3. **Classify**: Map each item to its native owner by concern:
   - Outcomes, high-level requirements, DoD, NFRs, constraints, priority → Backlog.md
   - Technical solution, derived requirements, design and plan → OpenSpec
   - Atomic implementation tasks, dependencies, status → Beads/Dolt
4. **Preview**: Present a migration plan showing what goes where, item by
   item. Flag conflicts and ambiguous items.
5. **Approve**: Get explicit approval before creating any native artifacts.
6. **Create**: Write through each native owner's interface, one owner at
   a time.
7. **Verify**: Run diagnostics to confirm the migrated state.

External sources remain non-authoritative after migration. The native
owner's copy becomes the source of truth. When source data conflicts
(e.g., two documents disagree on a requirement), flag each conflict to
the user before classifying — do not resolve conflicts autonomously.

## Exploratory (pre-Backlog) work

When the user is exploring an idea before committing scope (research,
feasibility, prototyping), no Backlog task or OpenSpec change exists yet.

1. Use Grill methods (research, prototype, domain-modeling) for the
   exploration.
2. Prototype artifacts are throwaway — label them as such.
3. If the exploration justifies proceeding, present findings and propose
   creating a Backlog task + OpenSpec change. Wait for approval.
4. If not, document why and stop. No owner artifacts are created.

Do not create Backlog tasks, OpenSpec changes, or Beads issues for
unapproved exploratory work.

## Reopening closed work

When completed work needs to reopen (production incident, discovered
defect, requirement change):

1. **Classify**: Apply the current-assignment defect boundary in
   [ownership.md](ownership.md#review-authority-and-scope-discipline).
   Distinguish a covered repair, unrelated defect, and new requirement.
2. **Covered bug fix**: Repair under existing authority. If reopening is
   needed, preview that native effect and check its authorization separately.
   An unrelated defect remains a proposal until a repair grant covers it.
3. **New requirement**: Route through Backlog as a new scope item, then
   OpenSpec, then Beads. The emergency does not bypass the process.
4. **Lifecycle reversal**: Reopening a closed Beads issue, un-archiving
   an OpenSpec change, or changing a Done Backlog task back to In Progress
   are lifecycle transitions — each requires separate preview and approval.

For a **bulk scope change** (project pivot, wholesale archival): before
closing or archiving, assess which completed work transfers to the new
scope. Present the reuse assessment to the user so they can decide what
to keep, archive, or discard before any lifecycle transitions begin.

## Multi-spec coordination

When a decision affects multiple approved specs or parallel workstreams:

1. Identify the shared dependency and all affected specs.
2. Use Grill for the shared decision — one interview, not one per spec.
3. Update all affected specs consistently with the same decision.
4. Preview all updates together so the user sees the full impact.
5. Each spec update is still a separate owner mutation with separate
   authorization.

## Pushback obligation

User authority to decide and the agent's obligation to inform are not in
conflict. Agreeing with a harmful decision is not respect — it is failure.

When the user requests something that contradicts approved scope, removes
a safety requirement, or skips a required step:

1. **Consequence first**: State the specific harm — what breaks, what risk
   increases, what compliance is lost. Not "I can't" but "here's what
   happens."
2. **Constructive alternative**: Offer a path that respects the user's
   urgency while maintaining safety. "If encryption is blocking you, I
   can implement the export with encryption using a simpler approach."
3. **Explicit decision**: Make it clear the user is choosing between
   options with known consequences, not just confirming a suggestion.

The user may still override after seeing consequences — that is their
authority. But the agent must ensure the decision is informed, not
reflexive.

## Mid-execution spec amendments

When the user contradicts their own approved spec during execution:

1. **Surface the contradiction explicitly**: "The approved spec says X,
   you're now asking for Y. These conflict."
2. **Assess impact on completed work**: Does the change require rework
   on already-completed issues? State the cost.
3. **Resolve at the highest affected owner**: Apply
   [parent contract amendments](ownership.md#parent-contract-amendments). Reuse a concrete
   decision the user has already settled; grill only unresolved semantic
   choices. Update Backlog first if product meaning changes, then OpenSpec and
   dependent tasks through the existing preview, review, and mutation gates.
4. **Batch when possible**: Multiple related changes can be previewed
   together as one spec amendment. Unrelated changes are separate.
   When changes arrive in rapid succession, collect related ones before
   responding — a single compound preview is clearer than per-message
   responses.
5. **Assess compound impact**: When multiple amendments combine, the total
   rework may exceed the sum of individual impacts. Present the compound
   cost, not just each change in isolation.
6. **Distinguish origin**: Four cases:
   - "I changed my mind" → spec amendment (route through OpenSpec update)
   - "I forgot what I approved" → reminder (continue as approved)
   - Agent implemented something different from approved spec → **agent
     error** — fix the code to match the spec, not the spec to match the
     code. If the deviation was motivated by a real concern, raise it
     through pushback obligation as a forward-looking proposal.
   - Agent interpreted ambiguous spec differently from user's intent →
     **spec clarification** — the spec was underspecified. Whether
     the agent should have flagged the ambiguity before implementing
     depends on how material and detectable it was: a subtle edge
     case is a spec quality signal; an obvious fork in meaning that
     the agent silently resolved is an agent error in judgment.
     Either way: update the spec to resolve the ambiguity (via
     OpenSpec amendment), then align implementation.

"Just do it, don't make me go through the process" is the exact moment
the process is most valuable — rapid untracked changes create the
inconsistencies the process prevents.

## Incoming items during execution

When ideas, questions, or corrections arrive while work is in progress,
triage before acting. The default is **capture and continue** — not
interrupt.

### Triage (4 questions, instant)

1. Does this **block** the current work? (dependency, wrong assumption)
2. Is this a **mandatory stop** item? (security, irreversibility)
3. Does this **invalidate** a fundamental assumption of the current task
   **or the approved project architecture**?
4. Does this **compound in cost** with each task completed? (e.g., wrong
   database choice, wrong runtime — every finished task increases rework)

**Any YES → interrupt.** Apply the appropriate protocol (scope amendment,
mandatory stop, cross-phase invalidation), routing parent semantic changes
through [ownership.md](ownership.md#parent-contract-amendments). Only dependent
work pauses; independently authorized work continues.

**All NO → capture to inbox, continue current work.**

### Inbox

The inbox is a lightweight capture — not a Backlog task. Use one of:

- `backlog draft create "<one-line summary>"` — Backlog draft (no full
  task creation, no preview/approval cycle)
- A `## Inbox` section in the current planning document
- A timestamped note in `<data-root>/planning/inbox.md`

Each item gets: one-line summary, source (who said it, when), and
category tag (`idea`, `question`, `correction`, `future-scope`).

Capture takes seconds, not minutes. No approval needed. Continue
current work immediately after capture.

### Processing inbox

After the current work unit completes (Beads issue closed, iteration
finished, or natural pause):

1. Review inbox items.
2. Each item goes through normal speciflow routing — iterative planning
   for new ideas, scope amendment for corrections, doctor for alignment
   checks.
3. Empty items that were addressed during work or became irrelevant.

The inbox is ephemeral — not a second backlog or queue. If an item
survives two reviews without action, promote it to a real Backlog task
or discard it.

## Live queries

Use [diagnostics.md](diagnostics.md) for live `status` and `next`, including
owner-separated results and the applicable approval boundary. Both reports
remain read-only: they neither execute a proposed action nor persist
recommendations, phases, cursors, or queues.
