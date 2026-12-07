# Worked examples

These show SpeciFlow responding to natural requests. The user never names
internal tools; SpeciFlow detects the SDLC phase and proposes actions.

## Quick start

SpeciFlow coordinates your installed planning and execution tools through
their native interfaces. Start with what you have:

| What you have | What SpeciFlow can do |
| --- | --- |
| Nothing installed yet | Show a setup outline, help install tools one at a time |
| Backlog.md | Track product intent, capture requirements, manage priority |
| Backlog.md + OpenSpec | Add spec authoring, requirement refinement, design review |
| All three + Beads/Dolt | Full cross-owner flow: spec → decomposition → executable graph |
| + Superpowers | TDD, code review, verification, implementation discipline |
| + Grill | Design interviews, domain modeling, research, prototyping |

Invoke SpeciFlow when you need to coordinate across these tools — for
example, turning a product idea into a tracked spec, or projecting an
approved design into implementation tasks. Ask for `status` to see what
is available and what is missing.

## Example 1 — New feature request

**User:** "We need OAuth2 support in our API."

**SpeciFlow detects:** New capability → needs product scope (Backlog) and
requirements (OpenSpec). No execution work yet.

**Response:**

1. Check Backlog for an existing OAuth2 task → not found.
2. Propose: create a Backlog framing task capturing the outcome, scope, and
   acceptance criteria.
3. After approval, create the task through the Backlog CLI.
4. Propose: start an OpenSpec change linked to that task for requirements,
   threat model, and API design.
5. Wait for approval before each write.

**Key principle:** SpeciFlow selects owners by the concern, not by the user
naming a tool. "We need X" is product intent → Backlog. Requirements and
design → OpenSpec.

## Example 2 — Design is done, time to build

**User:** "The auth spec is approved. Let's break it into implementation tasks."

**SpeciFlow detects:** Cross-owner transition from spec (OpenSpec) to
execution (Beads). Intent preservation applies.

**Response:**

1. Read the approved OpenSpec change to identify requirements and tasks.
2. Verify each requirement has a clear acceptance criterion.
3. Present an item-by-item preview of proposed Beads issues with:
   - bounded work description
   - verification criteria
   - dependency edges
   - source reference back to the approved spec
4. Wait for explicit approval of the preview.
5. Create only approved items through the Beads CLI.
6. Report returned issue IDs.

**Key principle:** The transition preserves upstream intent — every approved
requirement must appear in the proposed issues. A gap stops the projection
and gets reported.

## Example 3 — Status check

**User:** "How's the auth work going?"

**SpeciFlow detects:** Status request → diagnostics. Determine which owners
are relevant from context.

**Response:**

1. Identify selected owners from the request scope — likely all three
   (Backlog, OpenSpec, Beads) since the user asks about an end-to-end feature.
2. Query each selected owner through its native interface:
   - Backlog: task status, priority, acceptance
   - OpenSpec: spec state, open changes, validation
   - Beads: issue status, blockers, dependencies, completion
3. Report per-owner results with evidence (roots, revisions, read times).
4. Derive next action from current state — advisory only, not authorization.

**Key principle:** Status is read-only and owner-separated. SpeciFlow never
aggregates into a single "percentage complete" or invents synthetic state.

## Example 4 — Stuck on a decision

**User:** "I'm not sure whether to use JWT or opaque tokens. Need to think this through."

**SpeciFlow detects:** Unresolved design decision → clarification needed.
This is where an interview method (grilling/domain-modeling) applies.

**Response:**

1. Identify the decision scope: token format is an API design choice owned
   by OpenSpec.
2. Invoke the applicable original grilling method through the host's native
   skill interface with bounded context: the approved scope, the specific
   question, and established constraints.
3. The interview explores trade-offs, challenges assumptions, and surfaces
   hidden requirements.
4. When shared understanding is reached, the decision and rationale return
   to the current OpenSpec context.
5. SpeciFlow selects the next owner action (update the spec, proceed to
   decomposition, etc.).

**Key principle:** The interview method supplies the discipline; SpeciFlow
retains cross-owner selection. The decision belongs to OpenSpec, not to the
interview tool.

## Example 5 — Scope discipline (what NOT to do)

**During code review, the reviewer says:** "This auth flow should also
support SAML SSO and add rate limiting to the token endpoint."

**Wrong response (scope creep):** Create tasks for SAML and rate limiting,
add them to the spec, start implementation planning.

**Correct SpeciFlow response:**

1. Recognize these are **new capabilities** not in the approved Backlog scope.
2. Return them as **non-blocking scope proposals** to Backlog.
3. Assess whether each proposal **intersects** with current work:

| Proposal | Intersection | Action |
| --- | --- | --- |
| SAML SSO | None — independent auth flow | Continue current work |
| Rate limiting on token endpoint | Potential — investigate necessity against approved behavior | Seek a compliant mechanism first; a demonstrated unresolved parent change uses user grilling |

4. Continue authorized work. If investigation demonstrates a necessary parent
   change, invoke the [amendment route](ownership.md#parent-contract-amendments)
   for that branch; do not adopt a requirement because review requested it.

**Key principle:** Review can flag defects against approved scope. Anything
that adds new scope remains a proposal. Unnecessary additions can be rejected;
actual unresolved contract changes require user grilling and an answer.
Non-intersecting proposals never block current work.

## Example 6 — Mid-execution spec amendment

**Mid-implementation, the user says:** "Actually, make the API async
instead of synchronous. The approved spec says sync but I changed my mind."

**SpeciFlow response:**

1. Surface the contradiction: "The approved spec explicitly says synchronous
   processing. You're asking for async — these conflict."
2. Assess impact: "Issues #1-#2 are complete with sync implementation.
   Switching to async requires reworking both, plus the in-progress issue #3.
   Compound cost: this is a deeper redesign than changing one endpoint."
3. Route through spec: reuse the user's concrete sync→async decision and
   inspect which implementation and owner-write effects the existing grant
   covers. Do not ask the user to repeat that settled choice.
4. Present: spec diff showing sync→async change, affected requirements,
   rework scope.
5. Apply the existing review and mutation recipe to covered effects. If async
   exposes a new unresolved contract choice, grill the user about that choice
   and wait for the answer before its dependent changes.
6. Update OpenSpec first, then dependent implementation under the applicable
   grant. Obtain only any genuinely missing write authority.

**Key principle:** Reuse settled decisions while keeping specifications and
implementation aligned. An exact preview and review are not automatically
another user approval round.

## Example 7 — Delegated decision in autonomous flow

**Setup:** The user pre-authorized: "For non-security scope proposals,
a subagent can evaluate intersection and recommend continue/pause."

**During autonomous execution, a review raises:** "The token endpoint
should also validate PKCE challenge."

**SpeciFlow delegates to a clean-context subagent:**

The subagent receives original user inputs, later explicit decisions, approved
OAuth2 scope and token endpoint spec, the PKCE proposal as an unadopted proposal,
neutral facts, and the analysis-only grant. It receives no orchestrator conclusion.

The subagent evaluates:
- PKCE is a security-adjacent concern → check mandatory stop list
- Analysis is delegated; adopting any material security-boundary change
  remains human-only, including strengthening an existing boundary
- PKCE directly affects the token endpoint under construction → intersects

**Subagent returns:** "Intersecting proposal. PKCE affects the approved
token endpoint. Recommend pause on token endpoint work until scope decision."

**SpeciFlow acts:** Investigates the claimed necessity. A demonstrated unresolved
parent change pauses only dependent work and invokes user grilling before
mutation. The analysis-only grant cannot replace the user's answer. Independent
authorized work continues.

**Contrast — if the proposal were "add admin dashboard":** No intersection
with OAuth2 work. Subagent returns "non-intersecting, continue." Current
work proceeds, proposal logged for Backlog.

## Example 8 — Iterative planning from a rough idea

**User:** "I want to add a recommendation engine to our e-commerce platform.
Not sure exactly what that means yet — let's figure it out."

**SpeciFlow detects:** Rough idea, needs refinement → iterative planning.

**Iteration 1 (Backlog — broad strokes):**

Agent captures: "Add product recommendations to improve conversion."

Grill interview (adversary mode):
- "What kind of recommendations? Similar products? Frequently bought
  together? Personalized?"
- "Where do they appear? Product page? Cart? Email?"
- "What data do you have? Purchase history? Browse behavior? Ratings?"

User answers: "Personalized, on the product page, we have purchase history."

Agent switches to facilitator: refines Backlog task with these specifics.
Commit: `plan(backlog): iteration 1 — personalized product-page recs from purchase history`

Sufficiency check: Outcome ✓, Scope boundaries ✗ (no exclusions yet),
Acceptance ✗, Unknowns ✗ → next iteration.

**Iteration 2 (Backlog — filling gaps):**

Grill interview:
- "What's NOT included? Email recs? Cart cross-sell? Homepage?"
- "How do you measure success? CTR? Conversion lift? Revenue per session?"
- "What about cold-start users with no purchase history?"

User answers: "Only product page for now. Measure by CTR. Cold-start shows
trending items."

Agent refines with exclusions and acceptance criteria.
Commit: `plan(backlog): iteration 2 — scope boundaries and success metrics`

Sufficiency check: All four criteria met → transition to OpenSpec.

**Phase 2 (OpenSpec — specification):**

Grill interview stress-tests requirements:
- "You said personalized from purchase history — collaborative filtering or
  content-based? Each has different data requirements."
- "What's the latency budget? Recommendations computed on request or
  precomputed?"
- "How many recommendations per page? What if the model has low confidence?"

Agent helps formalize into testable requirements. Commit each iteration.
When spec is complete → approve → project to Beads.

**Key principle:** The user started with "I want recommendations" and through
2 Backlog iterations + OpenSpec iterations arrived at a specific, testable
spec. Each version is committed. Grill drove the exploration at every stage.

## Example 9 — Doctor catches drift before projection

**Situation:** OpenSpec spec is approved. User says "project into Beads."
Before projection, SpeciFlow runs doctor automatically.

**Doctor report:**

```
Coverage: 3/3 Backlog criteria → OpenSpec requirements ✓
Orphans:  1 OpenSpec requirement has no Backlog trace:
          "Add admin analytics dashboard" — not in approved scope
Drift:    3 Backlog criteria → 4 OpenSpec requirements (1 extra)
```

**SpeciFlow response:**

"Doctor found an orphan requirement — 'admin analytics dashboard' doesn't
trace to any Backlog acceptance criterion. This looks like scope drift.

Options:
1. Establish whether it is an unadopted agent addition or an actual approved
   contract before proposing removal; do not silently weaken an approved parent
2. Propose a corresponding Backlog criterion through
   [user grilling and answer](ownership.md#parent-contract-amendments), not a review verdict
3. Confirm it's intentional and provide the Backlog trace I missed"

**Key principle:** Doctor caught scope drift automatically, before it
propagated into Beads issues. Without doctor, the orphan requirement would
have become implementation work without approved intent.

## Example 10 — Inbox: capture and continue

**Situation:** You're implementing the Stripe webhook handler (Beads issue #2).

**User says:** "Oh, we should add Apple Pay support eventually."

**Wrong:** Stop webhook work, start researching Apple Pay, create Backlog
task with full preview/approval cycle.

**Correct — triage and capture:**

1. Triage: Blocks current work? No. Mandatory stop? No. Invalidates
   assumption? No. → **Capture to inbox.**
2. `backlog draft create "Explore Apple Pay support"` (2 seconds)
3. Continue webhook handler implementation.

**Later, user says:** "Wait — the webhook endpoint has no rate limiting!"

1. Triage: Blocks current work? No, but... Mandatory stop? **Yes** —
   security boundary (access control / DoS protection). → **Interrupt.**
2. Pause webhook work. Apply scope discipline: is rate limiting in the
   approved spec? If yes → defect, fix now. If no → scope amendment
   protocol.

**Key principle:** Most incoming items are not urgent. Capture takes
seconds. The current work gets finished. Inbox is reviewed after the
work unit completes — each item then goes through normal speciflow
routing with proper attention.
