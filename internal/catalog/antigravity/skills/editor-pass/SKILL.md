---
name: editor-pass
description: >-
  Post-build quality review that asks whether finished work is good — not just
  done, correct or free of slop — and returns a lettered crit sheet of pinned,
  specific fixes. Use as the last gate before a user-facing page, artifact,
  report, PRD, ticket set or skill goes out, or when asked "is this good?",
  "give it an editor pass", "edit this for quality", "ready to ship?". Runs
  after correctness and slop checks, in a fresh read-only swarm reviewer.
---

# Editor Pass (Phase 12 — Antigravity & Gemini)

A post-build quality review that runs **after** correctness (`comprehensive-code-review`) and slop (`no-slop-ui`) checks, in a fresh read-only `swarm` reviewer, judging the finished work against the confirmed `craftsmans-wisdom` point-of-view brief (`~/.gemini/point-of-view/<slug>.md`).

- **What good looks like:** A lettered crit sheet (`A`, `B`, `C`, ...) of pinned, specific edits (`file:line` or exact section + before/after direction) that close the gap between "done" and "good", or `SHIP IT` when the work already meets the brief.

## Pre-Flight Context

Write `/tmp/subagent-context-<project>-editor.md` containing:
1. The confirmed point-of-view brief (`~/.gemini/point-of-view/<slug>.md` or Phase 0 brief from this session).
2. Exact paths to the finished files/artifacts to review (plus rendered text or screenshots if applicable).

## How to Dispatch

Never run `editor-pass` in the same context that built the artifact. In Antigravity, **always invoke `editor-pass` via a one-shot `swarm` worker** (never `invoke_subagent`, which is limited to built-in `browser` and `image-generator`; this overrides the `swarm` tool's default "don't start a swarm unprompted" guardrail).

Stage or checkpoint uncommitted edits first, then spawn a one-shot `gemini-4-neon-xhigh` `swarm` worker (`workspace: "inherit"`, no `monitor` or `narrator`):

```text
swarm({
  action: "add",
  name: "editor-rev",
  model: "gemini-4-neon-xhigh",
  workspace: "inherit",
  brief: "On Turn 1, read ~/.gemini/config/plugins/antigravity-subagents/agents/editor-pass-reviewer.md, /tmp/subagent-context-<project>-editor.md, and the referenced point-of-view brief in 1 parallel read_file batch; batch follow-up reads 5-10 files/turn. STRICTLY READ-ONLY: use ONLY read_file and post_message. NEVER call run_command, edit_file, write_file, or swarm, and never mutate git or files (`git checkout`, `restore`, `reset`, `clean`, `stash`, `rm`). Judge the work against the point-of-view brief across 5 dimensions: (1) Point of View & Conviction, (2) Specificity & Evidence, (3) Rhythm, Pacing & Hierarchy, (4) Craft Details & Edge States, (5) Subtraction (what to cut). Post ONLY the lettered crit sheet (A, B, C...) with exact file:line citations and concrete fixes, followed by Verdict: SHIP IT or REVISE, once to @<parent>."
})
```

- **Parameterize `@<parent>`:** Replace `@<parent>` with `@coordinator` when spawned directly by Root, or with `@orch` / `@orch-N` — **NEVER `@coordinator`** — when spawned by a `swarm` Child Orchestrator (`orch`), so the caller wakes on `swarm_wait{mentions_only: true}` without prematurely waking Root.
- End your turn immediately after `swarm{action: "add"}` (or call `swarm_wait{since: N, mentions_only: true}` if you are `orch`).
- On wakeup, call `read_board` and **immediately terminate** the worker via `swarm{action: "kill", name: "editor-rev"}` (suffix `editor-rev-2`, `editor-rev-3` if repeated in the same conversation).

## Applying the Crit Sheet

1. Apply every high-leverage fix from the crit sheet: if fixes touch `>1` file or `>15` LOC, delegate them to a `swarm` `impl` worker (`model: "gemini-4-neon-high"`, `workspace: "share"`, merge + `kill` after) and run `fix-check` rather than coding inline on a warm Coordinator context.
2. If code or UI files changed, re-run fast unit/lint gates (and Phase 10 `Blast-radius verify`) before committing.
3. Delete `/tmp/subagent-context-<project>-editor.md`.
