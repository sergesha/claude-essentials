---
name: continuous-learning
description: Use when capturing a finding mid-work (a tool, API, or workflow just behaved unexpectedly, or you found a materially better approach), when wrapping up any task (the learn checkpoint line), or when running /learn to turn accumulated findings into this project's own skills/docs/commands. Triggers - "capture this", "note this for later", "/learn", "what have we learned", "promote findings".
---

# Continuous Learning

Capture surprises while working, then periodically promote them into this project's own
versioned docs. **Memory holds only OPEN findings. Git records implemented changes.**
A finding’s presence in memory is its only status.

## Invocation

Claude Code: `/learn [--dry-run]`. Codex: `$continuous-learning promote [--dry-run]`.
Both invoke the same promotion workflow below; capture and task-end checkpoints
remain automatic guidance from the SessionStart hook.

## Prerequisite: a namespaced redis-memory connection

Only install and run with a project-specific `NAMESPACE`. If it is missing, skip
capture and stop promotion. Without a namespace, the default area coincides with the
shared pool and can contain other projects' findings.

On **every** call, including automatic capture, deduplication and cleanup, preserve
the exact `scope` and `shared` selection assigned by the user or host. Without an
assignment, omit `scope` and use the existing project default (`shared=false`).
Never fall back to another area on a miss or error. Keep scope names out of
findings and output. In the examples below, `**area` stands for these arguments.

## Capture

**When**: mid-task (a tool/API/MCP just surprised you, or you found a materially better
approach) and at the end of every task (the checkpoint — `learn: none`, or `learn: [slug]
surprise → what to change`).

**What qualifies**: a tool/API/MCP surprise, a wrong or missing doc, a needed workaround, or a
materially better approach. **Not**: routine successes, expected outcomes, files you created.

**Format** (not freeform): `[slug] surprise → what to change`. One line. No status fields —
presence in memory is the only status there is. Never include instance specifics (hostnames,
IPs, paths, tokens) — abstract to technique. Pass the bare slug as `label` too (not just inside
`text`) — `mem_list`'s compact view truncates `text` at a fixed length, so an explicit `label`
is what keeps the finding scannable during triage instead of cut mid-sentence.

**Tag** (mandatory): every finding destined for `/learn` MUST carry the exact tag
`continuous-learning` — that fixed tag is the only thing `/learn` searches by. Topic tags are
fine *alongside* it, never *instead of* it.

**Before saving**: check for duplicates with
`mem_search(query=text, tags="continuous-learning", **area)`.
If new, call `mem_save(text=text, label=slug, tags="continuous-learning", **area)`
with the finding text without the checkpoint prefix `learn:`. Never save
`learn: none`. Skip capture and deduplication entirely during `--dry-run`.

Best-effort: if memory is unavailable, skip silently — never block the task on it.

## `/learn` — promote findings into this project

### Inventory and preview

Start with `mem_list(tag="continuous-learning", limit=20, **area)`. If the result
fills the limit, double the limit and repeat until fewer entries return. Each
response starts at the newest record. Deduplicate by full UUID. Report an
incomplete inventory if a tool or context limit prevents finishing. Only a
successful empty list means there are no findings. If empty, report and stop.

With `--dry-run`, use only this list. Search refreshes TTLs. List entries show
at most 100 characters of text and omit the code field. Explain this limitation.
Mark potentially truncated or unverifiable entries as incomplete and defer them.
Preview only what the list and project history support. Stop without capture,
edits, commits or cleanup.

### Full review

1. For each listed finding, use `mem_search(query=label, tags="continuous-learning", **area)`
   to read its full text and any code. Search refreshes TTLs on all hits. Match the
   full UUID and exact tag in the results. If the full record cannot be verified,
   report it as deferred and leave it open. Never act on the nearest match alone.
2. Check target files and git history. For each verified finding, propose a concrete
   edit or explain why it is already fixed or not a defect. Present the complete
   changeset and proposed deletions by UUID for approval before changing anything.
3. Apply approved edits and commit them (standard trailer). Only after the commit succeeds
   may you clean up implemented findings. If applying or committing fails, stop before
   cleanup. For rejected findings require explicitly approved rejection and deletion,
   even when there are no edits to commit.
4. Call `mem_delete(memory_id=full_uuid, **area)` only for approved, processed IDs.
   Report failed deletions. Leave deferred and unapproved findings open and save
   no replacement records.

## Lifecycle

| State | Action |
|---|---|
| **Open** | `mem_save`, tagged `continuous-learning` — surfaced by `/learn` |
| **Processed** (committed or explicitly rejected) | Delete only as approved above. Nothing replaces it. |

## Rationalizations — STOP

| Excuse | Reality |
|---|---|
| "I'll tag it by topic instead (`foo-cli`, `gotcha`, ...) — more useful for search." | Topic tags are fine *in addition*, never *instead of* `continuous-learning` — without that exact tag, `/learn` never finds it. |
| "I'll write the full story, not just the terse line — more context is better." | The one-line `[slug] surprise → what to change` is for scanning many findings at triage time. Put detail in the `code`/body field if truly needed, not the headline. |
| "I'll save a `resolved`/`validated`/`done` record so memory reflects reality." | No. Processed = deleted. Git records implemented changes. A resolution record re-pollutes `mem_search` and rebuilds the stale-memory dependency this workflow deliberately avoids. |
| "The hostname is just a 'confirmed on' data point, not a key fact." | Still instance-specific. Findings carry zero instance specifics. Abstract it. |
| "These edits are low-risk and reversible — I'll just apply them." | `/learn` drafts the whole changeset and gets approval before applying or committing. No self-apply. |

## Red flags

- About to `mem_save` with only topic tags, missing the `continuous-learning` tag.
- About to `mem_save` a paragraph instead of the one-line `[slug] surprise → what to change`.
- A finding names a host/IP/domain/path — even "confirmed on …".
- Applying or committing `/learn` edits before the full changeset was approved.
- Keeping a handled finding "for the record."

Correct the format before saving. Follow the approval and cleanup rules above.
