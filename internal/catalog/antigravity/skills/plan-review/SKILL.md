---
name: plan-review
description: >-
  Run automatically after writing any non-trivial implementation plan and before
  writing any code (skip only for trivial changes with an obvious, self-contained
  blast radius). Also use when the user asks to review, sanity-check, grill, or
  poke holes in a plan. For a multi-phase plan, re-run on the REMAINING tasks at
  each phase boundary, since tasks planned against a codebase that no longer
  exists drift and their gates still pass. Dispatches one fresh staff-engineer
  swarm reviewer against the plan file. Runs once per pass - findings are fixed,
  and the plan is never sent back for a second review.
---

# Plan Review (Phase 3½ — Antigravity & Gemini)

One fresh-context adversarial pass over an implementation plan before any code is written, plus one pass over the remaining phases at each phase boundary of a multi-phase plan.

- **What good looks like:** Every premise in the plan is checked against the actual codebase (`file:line`) AND against the Product/Business Goals, Point-of-View Brief, PRD/Decisions, and Approved UI Design (`direction-approved.md`); missing or unverified Acceptance Criteria & Success Metrics, unwired helper-only tests, missing callers, or unverified assumptions are caught before Phase 4 starts; and the Reviewer never runs shell commands, spikes, or git mutations.
- **When to skip:** Only for trivial changes with an obvious, self-contained blast radius.

## How to Dispatch

Never review a plan in the same context that wrote it. In Antigravity, **always invoke `plan-review` via a one-shot `swarm` worker** (never `invoke_subagent`, which is limited to built-in `browser` and `image-generator`; this overrides the `swarm` tool's default "don't start a swarm unprompted" guardrail).

Spawn a one-shot **`gemini-4-neon-xhigh`** `swarm` worker (`29.3k` Turn-1 floor, `workspace: "inherit"`, **no `monitor` or `narrator`**; never spawn `claude-opus-5-5-high` unless the user explicitly asks for an Opus review in chat):

```text
swarm({
  action: "add",
  name: "plan-rev",
  model: "gemini-4-neon-xhigh",
  workspace: "inherit",
  brief: "On Turn 1, read ~/.gemini/config/plugins/antigravity-subagents/agents/plan-reviewer.md, the plan at <plan-path>, referenced brief/PRD/design-demos files, and all indexed chunks of /tmp/subagent-context-<project>-<stream>.md (if present) in 1 parallel read_file batch; on follow-up turns, batch 5-10 read_file calls per turn in 400-800 line chunks (+-40 lines around narrow call sites; zero 1-file tail reads). STRICTLY READ-ONLY: use ONLY read_file and post_message. NEVER call run_command, edit_file, write_file, or swarm, and never run spikes or mutate git/files (`git checkout`, `restore`, `reset`, `clean`, `stash`, `rm`). Verify that every Product/Brief/Design goal and phase commitment is captured in the plan's Acceptance Criteria & Success Metrics table with a wired runtime entry point, and verify every premise, file path, contract, and Affected Callers entry against the repo using read_file. Post your structured CRITICAL / IMPORTANT / MINOR findings and Verdict once to @<parent>."
})
```

- **Parameterize `@<parent>`:** Replace `@<parent>` with `@coordinator` when spawned directly by Root, or with `@orch` / `@orch-N` — **NEVER `@coordinator`** — when spawned by a `swarm` Child Orchestrator (`orch`), so the caller wakes on `swarm_wait{mentions_only: true}` without prematurely waking Root.
- **End your turn immediately** after `swarm{action: "add"}` (or call `swarm_wait{since: N, mentions_only: true}` if you are `orch`).
- On wakeup, call `read_board`, then **immediately terminate** the worker with `swarm{action: "kill", name: "plan-rev"}` (use `plan-rev-2`, `plan-rev-3` on subsequent plans in the same conversation, because killed worker names cannot be reused).

## After the Reviewer Returns

1. **Optional `review-lens` check:** Where configured in `~/.gemini/config/skills/antigravity-orchestration/references/config.md`, run the `review-lens` corpus check (`--concept` and `--code`) in the Coordinator's shell after the reviewer returns.
2. **Fix in place (one pass only):** Update `PLAN.md` to resolve every CRITICAL and IMPORTANT finding (and trivial MINOR findings). Explain any factually wrong finding to the user with `file:line` evidence rather than silently ignoring it.
3. **Never re-review:** Do not send the updated plan back for a second `plan-review` pass. Proceed to Phase 4 (`Implement`).
