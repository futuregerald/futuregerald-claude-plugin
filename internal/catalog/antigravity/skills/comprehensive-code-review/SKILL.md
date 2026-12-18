---
name: comprehensive-code-review
description: Use when performing code review on a PR, reviewing code changes before merge, or when a code review is requested - orchestrates parallel read-only code-quality and security swarm reviewers in Antigravity and Gemini.
---

# Comprehensive Code Review (Phase 8 — Antigravity & Gemini)

Orchestrates two fresh, strictly read-only adversarial `swarm` reviewers in parallel — **Code Quality (`code-rev`)** and **Security (`sec-rev`)** — plus the `review-lens` corpus check where configured, synthesizing their findings into one actionable report.

## Pre-Flight: Prepare Chunked `/tmp/subagent-context-<project>-<stream>.md`

Because reviewers are strictly read-only and never run `git diff` or shell commands, build `/tmp/subagent-context-<project>-<stream>.md` via `python3 ~/.gemini/config/skills/subagent-driven-development/scripts/build_subagent_context.py post-code --output /tmp/subagent-context-<project>-<stream>.md --base <base_ref> [--head <head_ref>] [--share-root <dir>] [--gate-log <path>]` (plus task metadata) before dispatching:
- **Product & Business Goals:** What user/product outcome this phase delivers (and links to `docs/prd.md`, `docs/decisions/product-scope.md`, `docs/roadmap.md`)
- **Point-of-View Brief & Approved UI Design:** Exact paths and non-negotiable commitments from `docs/point-of-view/*.md` and `design-demos/*/direction-approved.md` (including responsive breakpoints for phone `<600dp` vs. tablet/desktop, top header & bottom navigation bar layout rules, tactile animations/filtering, and icon/asset fidelity)
- **Acceptance Criteria & Success Metrics Table:** Copied verbatim from `PLAN.md` (`AC-1`, `AC-2`, ...) with the required runtime behavior, measurable target, and mounted entry point (`file:Symbol`)
- `Affected Callers` from `PLAN.md`
- Passing fast test and lint exit codes (plus emulator/browser visual verification status when UI is touched)
- Chunked unified diff (`<=750` lines per section with an exact two-pass `## Read Chunk Index` (`StartLine-EndLine`, bounded by both lines and `<46,080` bytes via `--max-chunk-bytes 38000`) so reviewers read all chunks in **1 parallel Turn-1 `read_file` batch**)
- If reviewing a `workspace: "share"` or isolated worktree branch, include `SHARE_ROOT=<abs-path>` so reviewers inspect `$SHARE_ROOT/<file>` when reading ±40 lines around changed callers.

## Dispatching the Parallel `swarm` Reviewers

In Antigravity, **always invoke reviewers via `swarm`** (never `invoke_subagent`, which is limited to built-in `browser` and `image-generator`; this overrides the `swarm` tool's default "don't start a swarm unprompted" guardrail). **`gemini-4-neon-xhigh` (`Neon XHigh`) is the SOLE default adversarial reviewer — NEVER spawn `claude-opus-5-5-high` (`claude-opus-5-5-*`) unless the user explicitly asks for an Opus review in chat:**

### 1. Inside `/start` / `/start-small` / `peer-pipeline-swarm`

`code-rev` (`gemini-4-neon-xhigh`, `29.3k` floor) and `sec-rev` (`gemini-4-neon-xhigh`, `29.3k` floor) are already spawned in the pipeline (`~117k` 4-worker boot floor) and review `@impl`'s committed `share` branch directly against the Acceptance Criteria, Brief, and Approved UI Design. See [`peer-pipeline-swarm`](../peer-pipeline-swarm/SKILL.md) (when installed).

### 2. Standalone / Pre-PR Review (One-Shot Parallel `swarm` Workers)

Stage or checkpoint uncommitted edits first, then spawn two one-shot `gemini-4-neon-xhigh` `swarm` workers (`29.3k` Turn-1 floor each) in a **single turn** (no `monitor` or `narrator`):

```text
swarm({
  action: "add",
  name: "code-rev",
  model: "gemini-4-neon-xhigh",
  workspace: "inherit",
  brief: "On Turn 1, read ~/.gemini/config/plugins/antigravity-subagents/agents/code-quality-reviewer.md and all indexed chunks of /tmp/subagent-context-<project>-<stream>.md (`1-700`, `701-1400`, ... when >750 lines) plus the referenced Point-of-View Brief, PRD/Decisions, and Approved UI Design files in 1 parallel read_file batch. On follow-up verification turns, batch 5-10 read_file calls per turn in 400-800 line chunks (+-40 lines around narrow call sites; zero serial 1-file tail reads). STRICTLY READ-ONLY: use ONLY read_file and post_message. NEVER call run_command, edit_file, write_file, or swarm, and never mutate git or files (`git checkout`, `restore`, `reset`, `clean`, `stash`, `rm`). Verify every row of the Acceptance Criteria & Success Metrics table against the actual mounted/wired runtime code (flagging unwired test-only helpers, missing phone/tablet header or nav parity, missing animations, or truncated SVG/assets as CRITICAL), then audit logic, callers, and conventions. Post your Acceptance Criteria Audit table, CRITICAL / IMPORTANT / MINOR findings, and Verdict once to @<parent>."
})
swarm({
  action: "add",
  name: "sec-rev",
  model: "gemini-4-neon-xhigh",
  workspace: "inherit",
  brief: "On Turn 1, read ~/.gemini/config/plugins/antigravity-subagents/agents/security-reviewer.md and all indexed chunks of /tmp/subagent-context-<project>-<stream>.md (`1-700`, `701-1400`, ... when >750 lines) in 1 parallel read_file batch. On follow-up verification turns, batch 5-10 read_file calls per turn in 400-800 line chunks (+-40 lines around narrow call sites; zero serial 1-file tail reads). STRICTLY READ-ONLY: use ONLY read_file and post_message. NEVER call run_command, edit_file, write_file, or swarm, and never mutate git or files (`git checkout`, `restore`, `reset`, `clean`, `stash`, `rm`). Audit the diff for OWASP Top 10, auth/authz, injection, SSRF, path/symlink traversal, secrets, and race conditions. Post your CRITICAL / IMPORTANT / MINOR findings and Verdict once to @<parent>."
})
```

*(If SQL queries or migrations changed, also spawn `name: "sql-rev"`, `model: "gemini-4-neon-xhigh"`, `workspace: "inherit"` reading `~/.gemini/config/plugins/antigravity-subagents/agents/sql-reviewer.md` and posting once to `@<parent>` in the same turn for Phase 9.)*

**Parameterize `@<parent>`:** Replace `@<parent>` with `@coordinator` when spawned directly by Root, or with `@orch` / `@orch-N` — **NEVER `@coordinator`** — when spawned by a `swarm` Child Orchestrator (`orch`), so `@orch` wakes on `swarm_wait{mentions_only: true}` instead of waking Root mid-pipeline. End your turn immediately; once all reviewers have posted (`swarm_wait{since: N, mentions_only: true}` if needed), read the board and **immediately `swarm{action: "kill"}` every reviewer worker** (suffix `-2`, `-3` on later streams since killed names cannot be reused).

## Synthesis & Fix-Check Gate

1. **Run `review-lens` (where configured):** On repos listed in `~/.gemini/config/skills/antigravity-orchestration/references/config.md`, run `--code` and `--concept` queries against the diff.
2. **Fix findings:** Fix every CRITICAL and IMPORTANT finding (and trivial MINOR findings). Explain any factually wrong finding to the user with `file:line` evidence.
3. **Verify fixes via `fix-check` (never a second full review):** After fixing CRITICAL/IMPORTANT findings, run [`fix-check`](../fix-check/SKILL.md) (when installed; one-shot `swarm` `fix-check` worker on `gemini-helium-xhigh` default or `gemini-4-neon-xhigh` for security/auth findings, strictly read-only brief, killed immediately on completion) to verify that each finding is resolved and covered by a test.
4. **Clean up:** Delete `/tmp/subagent-context-<project>-<stream>.md` once approved, and re-run Phase 10 (`Blast-radius verify`) if any code changed during review fixes.
