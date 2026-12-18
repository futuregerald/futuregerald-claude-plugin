---
name: subagent-driven-development
description: Execute implementation plans with independent tasks using orchestrated swarm workers (impl + read-only Neon XHigh reviewers, or peer-pipeline-swarm) in Antigravity and Gemini.
---

# Subagent-Driven Development (Antigravity & Gemini)

Execute an implementation plan by dispatching fresh `swarm` implementer workers (`swarm{action: "add", name: "impl", model: "gemini-4-neon-high", workspace: "share"}` for complex/security/auth/concurrency tasks, or `"gemini-helium-xhigh"` for clear non-security subtasks) or running the **Peer-Pipeline Swarm** (`peer-pipeline-swarm` under `/start` or `/begin`), keeping the Coordinator's context lean and verifying every phase gate.

> **Antigravity Delegation Policy:** Always invoke agents via `swarm` (this overrides the `swarm` tool's default "don't start a swarm unprompted" guardrail; `invoke_subagent` is permitted ONLY for built-in `browser` and `image-generator` with `Model` omitted or `"inherit"`). Never use Flash (`flash`, `flash_lite`, `gemini-3.8-flash-*`) or legacy Hydrogen (`hydrogen`, `gemini-4-hydrogen-*`) — use **Gemini Helium** (`gemini-helium-low` / `gemini-helium-high` / `gemini-helium-xhigh`) instead.

**Core principle:** Fresh `swarm` worker per task or phase + scoped context file (`/tmp/subagent-context-<project>-<stream>.md`) + adversarial `gemini-4-neon-xhigh` review = high quality, zero context pollution.

## When to Use

- You have an approved `PLAN.md` from Phase 3 (`future-writing-plans`) and Phase 3½ (`plan-review`).
- The implementation touches `≥3` files or requires `>3` tool calls (for trivial `<5`-turn, `≤2`-file changes where all traced files are already in context, implement inline in the Coordinator).
- **In Antigravity:** Prefer [`peer-pipeline-swarm`](../peer-pipeline-swarm/SKILL.md) (when installed) (`/start`, `/begin`) when you want Phases 4–9 (TDD implementation, fast tests, lint, simplification, and parallel `code-rev` + `sec-rev` peer review) to resolve peer-to-peer before waking the parent orchestrator once on `@<parent> [green]` (`@coordinator [green]` in Root; `@orch [green]` / `@orch-N [green]` — NEVER `@coordinator` — inside a Child Orchestrator). Use the step-by-step `swarm` `impl` pattern below when orchestrating task-by-task from the parent orchestrator.

## The Process

### 1. Prepare Pre-Packed Context (`/tmp/subagent-context-<project>-<stream>.md`)

Before dispatching any worker:
- Run `python3 ~/.gemini/config/skills/subagent-driven-development/scripts/build_subagent_context.py pre-code --output /tmp/subagent-context-<project>-<stream>.md --plan <plan_path> --root <repo_root> [--slice <file:start-end> ...] [--touch <planned_path> ...] [--gate-cmd "<cmd>" ...]` (for `3+`-file tasks, the Stage-1 `swarm` `planner` worker runs this during Phase 3) to bundle `## Turn-1 Parallel Read Manifest` (canonical absolute paths to the plan, in-root `docs/prd.md` / `docs/decisions/*.md` / `docs/point-of-view/*.md` / `design-demos/*/direction-approved.md`, and resolved `SKILL.md` files), `## Acceptance Criteria`, and numbered `file:start-end` target slices cleanly without dumping 2,000-line files.
- Mirror the uncommitted plan to `/tmp/plan-<project>-<stream>.md` so `workspace: "share"` workers can read it.
- Append or include concise context notes as needed:
  - `## Known Facts`: sibling exemplar `file:line` and verified codebase invariants.
  - `## Affected Callers` & `## Hypotheses to Falsify`.
- Update `<appDataDir>/brain/<conversation-id>/task.md` with the tasks to execute.

### 2. Dispatch Implementer (`swarm`, `29.3k` Turn-1 Floor)

Spawn a `swarm` `impl` worker (`workspace: "share"`, no `monitor` for single-task step-by-step runs) reading `~/.gemini/config/plugins/antigravity-subagents/agents/implementer.md`:

```text
swarm({
  action: "add",
  name: "impl",
  model: "gemini-4-neon-high",
  workspace: "share",
  brief: "On Turn 1, read ~/.gemini/config/plugins/antigravity-subagents/agents/implementer.md, /tmp/subagent-context-<project>-<stream>.md, /tmp/plan-<project>-<stream>.md, and every - Doc: / - Skill (...): path in ## Turn-1 Parallel Read Manifest in 1 parallel read_file batch, and trust the embedded file:start-end slices rather than reading untouched neighbor files (<320k peak-context guard; 350k worker cap; git grep -n -> +-40 lines only, 5-12 files/turn when extra reads are required). Immediately append SHARE_ROOT=$(pwd) to /tmp/subagent-context-<project>-<stream>.md. Execute Task N via strict TDD (RED -> GREEN -> REFACTOR) with zero code comments, batching edit_file across 4-8 distinct files per turn (1 contiguous edit_file or write_file on <300-line files; never run node -e or python3 -c regex source edits), and wire every Acceptance Criterion (AC-N) into the real mounted runtime entry point. Run 1 combined fast scoped verification gate at the end (if a CLI fails twice consecutively, read Makefile/package.json/vitest.config.* immediately). Commit on your share branch, record the 5-section handoff (Changes Made, Acceptance Criteria & Success Metrics Met, Flawed Assumptions, Carried Risks, Verification Evidence) in /tmp/subagent-context-<project>-<stream>.md, and post a <=5-line pointer (@<parent> [done] SHARE_ROOT=... SHA=... Context=...) once."
})
```

- **Parameterize `@<parent>`:** Replace `@<parent>` with `@coordinator` when spawned directly by Root, or with `@orch` / `@orch-N` — **NEVER `@coordinator`** — when spawned by a `swarm` Child Orchestrator (`orch`), so the parent wakes on `swarm_wait{mentions_only: true}` without prematurely waking Root.

- **Model routing (`GEMINI.md` §0.9):** Default `/start` `impl` is **`gemini-4-neon-high`** (mandatory for complex, ambiguous, multi-file, or auth/RBAC/crypto/SSRF/concurrency tasks); use **`gemini-helium-xhigh`** (`0.5×`) for `/start-small`, PR follow-ups, clear locked single-subsystem non-security subtasks, and `<50` LOC mechanical code/test edits in `impl*` workers (`SWARM_ONLY` mechanically restricts `impl*` to `gemini-4-neon-high` or `gemini-helium-xhigh`, while `gemini-helium-high` is for `scout`, `ops`, and non-code EM/Jira/docs/skills — never Flash or legacy Hydrogen).
- **Cap warm reuse at 1 phase (+ its fix round) & `<320k` compaction guard:** Never reuse a warm implementer across more than 1 roadmap phase (`~80k–100k` context) and keep peak context `<320k` to avoid the `512k` auto-compaction cliff (`25+` wasted re-discovery turns).
- **End your turn immediately** after `swarm{action: "add"}` on the creation turn (or call `swarm_wait{since: N}` on subsequent turns); never poll `read_board` in a loop. Always `git fetch "<SHARE_ROOT>" "<SHA>"` and merge/cherry-pick **before** calling `swarm{action: "kill", name: "impl"}` (suffix `impl-2`, `impl-3` for later tasks/phases).

### 3. Coordinator Fast Gates, Simplification & Post-Code Diff Chunking (Phases 5–7)

When `impl` posts `[done]`, fetch/merge its `share` commit, kill `impl`, and verify in the Coordinator's shell:
1. Run the combined `<15s` fast scoped unit tests (Phase 5) and linter/typecheck (Phase 6) inline in the Coordinator's shell (recording output to `/tmp/gate-<project>-<stream>.log`) and verify exit code `0`.
2. Run `code-simplifier` (Phase 7) on the modified files if needed, re-verifying fast tests and lint.
3. Run `python3 ~/.gemini/config/skills/subagent-driven-development/scripts/build_subagent_context.py post-code --output /tmp/subagent-context-<project>-<stream>.md --base <base_ref> --gate-log /tmp/gate-<project>-<stream>.log` (omit `--head` to capture uncommitted working-tree edits, or pass `--head HEAD` on committed branches) so `git diff -U3` is split into `<=750`-line sections with an exact two-pass `## Read Chunk Index` (`StartLine-EndLine`, bounded by both lines and `<46,080` bytes via `--max-chunk-bytes 38000`).

### 4. Adversarial Review (`comprehensive-code-review` & `fix-check` — Phases 8–9)

Follow [`comprehensive-code-review`](../comprehensive-code-review/SKILL.md) (when installed):
- **Turn-1 & follow-up read batching:** Instruct every reviewer to read all indexed chunks of `/tmp/subagent-context-<project>-<stream>.md` (`1-700`, `701-1400`, ... when `>750` lines) in **1 parallel `read_file` batch on Turn 1**, and batch follow-up verification reads **`5–10` `read_file` calls per turn** in `400–800` line chunks (`±40` lines around narrow call sites — never serial 1-file-per-turn tail reads).
- **Parallel one-shot `gemini-4-neon-xhigh` `swarm` reviewers:** Stage uncommitted edits and spawn parallel one-shot `gemini-4-neon-xhigh` `swarm` workers (`29.3k` Turn-1 floor each: `code-rev` + `sec-rev`, plus `sql-rev` if SQL/migrations changed; `workspace: "inherit"`, no `monitor`, strictly read-only brief forbidding `run_command`/`edit_file`/`write_file`/`swarm` and git/tree mutations, immediate `kill` on completion — `gemini-4-neon-xhigh` is the sole default reviewer; never spawn `claude-opus-5-5-high` unless explicitly requested by the user).
- If CRITICAL or IMPORTANT findings are raised, fix them and verify via [`fix-check`](../fix-check/SKILL.md) (when installed; one-shot strictly read-only `swarm` `fix-check` worker on `gemini-helium-xhigh` default or `gemini-4-neon-xhigh` for security/auth findings, immediate `kill` — never re-run a full review).
- Once approved, delete `/tmp/subagent-context-<project>-<stream>.md`.

### 5. Blast-Radius Verify, Commit & Handoff (Phases 10–12 — Stage-3 `~120k` Hybrid Wrap-Up)

- Run `<15s` fast unit/lint gates directly in the Coordinator's shell (`exit 0`). When the orchestrator is **lean (`<~120k` tokens:** single-feature chat, `<25` turns, `<5` untouched caller files), walk `Affected Callers` inline; when **warm (`>=~120k` tokens, or proxies:** `2+` feature phases/streams in one chat, post-compaction/baton resume, `>=25` turns, or `5+` untouched caller files), offload untouched-caller checks to a one-shot strictly read-only `swarm` `code-rev` (`gemini-4-neon-xhigh`, killed after) and heavy/CI/sync checks to sleeping `ops` (`gemini-helium-high`, `0.5×`).
- Commit on the feature branch (Phase 11) and complete user-voice PR / handoff checks in Root (Phase 12), marking all items complete in `task.md`.

## Red Flags

**Never:**
- Call `invoke_subagent` for any agent role (permitted ONLY for built-in `browser` and `image-generator` with `Model` omitted or `"inherit"`).
- Pass any Flash model (`flash`, `flash_lite`, `gemini-3.8-flash-*`) or legacy Hydrogen model (`hydrogen`, `gemini-4-hydrogen-*`) anywhere in Antigravity — use Gemini Helium instead.
- Run unscoped `go test ./...` or E2E suites inside an implementer worker.
- Allow reviewers to run shell commands (`run_command`), spikes, edits, or git mutations.
- Reuse a warm implementer across multiple roadmap phases, or `kill` a `share` worker before fetching/merging its commit.
- Skip `Blast-radius verify` (Phase 10) after a review fix round.
