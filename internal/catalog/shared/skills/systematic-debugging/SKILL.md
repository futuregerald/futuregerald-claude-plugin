---
name: systematic-debugging
description: 'Use when encountering any bug, test failure, performance regression, unexpected behavior, blank dashboard, or production/log forensic investigation ("why did X happen?", "who or what changed X?"), before proposing fixes or causal conclusions. Not for planned feature work, copy edits, PR writeups, or routine refactors.'
tags: [workflow, debugging]
---

# Systematic Debugging

Random fixes waste time and create new bugs. Quick patches and premature causal claims mask underlying issues.

**Core principle:** ALWAYS prove root cause before proposing fixes or causal conclusions. Symptom fixes and nearest-error guesses are failure. **Violating the letter of this process is violating the spirit of debugging.**

**What good output looks like:** An unbroken, evidence-backed causal chain from original trigger to every observed symptom (with exact `file:line`, log/request IDs, or a minimal red→green repro), followed by a single targeted fix at the source.
**Generic default to prevent:** Patching at the crash site, blaming the nearest correlating error/timestamp, or stopping at Cause #1 while other symptoms remain unexplained.

## The Iron Law

```
NO FIXES OR CAUSAL CLAIMS WITHOUT ROOT CAUSE INVESTIGATION FIRST
```

If you have not completed Phase 1, you cannot propose fixes or declare a root cause.

## When to Use

| Technical issue | Use ESPECIALLY when | Do NOT skip when |
| --------------- | ------------------- | ---------------- |
| Test failures, build failures, integration issues | Under time pressure (emergencies tempt guessing) | Issue seems simple (simple bugs have root causes too) |
| Production bugs, unexpected behavior, performance problems | "Just one quick fix" seems obvious; or you don't fully understand the issue | You're in a hurry (rushing guarantees rework) |
| Forensic / production-log investigations ("why did X happen?", "why is this dashboard blank?", "who/what changed this record?") | Previous fix didn't work, or you've already tried multiple fixes | Manager wants it fixed NOW (systematic beats thrashing) |

## Track Selection

- **Code, test, build, or runtime bug** → Phases 1–4 with a **red-capable reproduction loop** (`references/feedback-loops.md`).
- **Production-log, blank-dashboard, or "who/what changed X?" forensics** → Phases 1–3 with **ordered forensic checks** (`references/forensic-investigations.md`); proceed to Phase 4 if a code/config fix is needed.
- **3+ fixes already failed** → STOP fixing; go straight to **Phase 4.5 (Question Architecture)**.

## The Four Phases

You MUST complete each phase before proceeding to the next.

### Phase 1: Root Cause Investigation

**BEFORE proposing ANY fix or causal claim:**

1. **Read Error Messages & Triage Entry Point**
   - Read errors, warnings, and full stack traces completely — note exact line numbers, file paths, and error codes; they often hold the exact solution.
   - Locate the entry-point `file:line` first via `git grep -n` before delegating to any subagent. Never delegate an untriaged bug or put unverified guesses under `## Known Facts` in a brief (unproven ideas go under `## Hypotheses to Falsify`).

2. **Build a Red-Capable Feedback Loop — OR Run Ordered Forensic Checks** *(heart of Phase 1 — before theorizing)*
   - **Code, test, or runtime bugs:** Construct one fast, deterministic command driving the bug's path and asserting the user's **exact** symptom (goes **red** on the bug, **green** once fixed — not "runs without erroring"). For flaky bugs, raise repro rate (loop 100×, add stress, narrow timing) until debuggable. Once red, **minimise** by cutting inputs/callers/config one at a time until every remaining element is load-bearing. No red-capable loop yet? **Do not hypothesise.** Read `references/feedback-loops.md`.
   - **Forensic / production-log / "why did X happen?" investigations:** Separate **speed (query ordering)** from **rigor (causal proof bar)** — never trade rigor for speed. Read `references/forensic-investigations.md`:
     - **Anchor high-confidence first:** Start from known mutation paths in code, exact actor, HTTP method, or verified time window; verify/crop blurry or ambiguous IDs before querying.
     - **Cheapest discriminating test first:** Test the narrowest high-probability hypothesis first; resolve 2–5 candidate leads directly instead of broad sweeps.
     - **Hold the causal proof bar:** Reject nearest-error/timestamp attribution. Require trigger → code mechanism → state change → every symptom (check both payload *and* before/after state diff + caller/UI code; never stop at Cause #1 while any widget/symptom stays unexplained).
     - **Stream verified facts, label open links:** Share proven proximate facts immediately while explicitly marking remaining open causal links.

3. **Check Recent Changes**
   - Inspect `git diff`, recent commits, new dependencies, config changes, and environmental differences.

4. **Gather Evidence in Multi-Component Systems**
   - Across component boundaries (CI → build → signing, API → service → DB), add diagnostic instrumentation at **each boundary** before proposing fixes: log entering/exiting data, env/config propagation, and layer state. Run once to isolate WHICH layer fails, then investigate that component.
   - **Tag every diagnostic log** with a unique prefix (e.g. `[DEBUG-a4f2]`) for single-grep cleanup. See `references/root-cause-tracing.md` → *Multi-Component Boundary Instrumentation*.

5. **Trace Data Flow Backward**
   - Deep stack error? Find where the bad value originated, what called it, and trace upward to the source. Fix at source, never at the crash site.
   - **Interrogate every hop from code (not guesswork):** Can it fail silently (return normally having done nothing)? Does behavior change by environment/deployment shape? Would tests still pass if this were broken? See `references/root-cause-tracing.md`.

### Phase 2: Pattern Analysis

1. **Find Working Examples** — Locate similar working code in the same codebase.
2. **Compare Against References** — Read the reference implementation COMPLETELY (every line, no skimming) before applying it.
3. **Identify Differences** — List every difference between working and broken, however small; never assume "that can't matter."
4. **Understand Dependencies** — Check required components, settings, config, environment, and implicit assumptions.

### Phase 3: Hypothesis and Testing

1. **Form 3–5 Ranked, Falsifiable Hypotheses** — Generate several *before* testing any (one hypothesis anchors on the first plausible idea). Each must state a prediction ("If X causes it, changing Y removes it / changing Z worsens it"; no prediction = a vibe; sharpen or discard it). Rank by likelihood; test cheapest-to-falsify first. Share with your human partner before deep testing when available (don't block if AFK).
2. **Test Minimally** — Make the SMALLEST change to test one variable at a time; never bundle fixes.
3. **Verify Before Continuing** — Worked → Phase 4. Failed → test next ranked hypothesis (regenerate list only when exhausted); don't stack fixes.
4. **When You Don't Know** — Say `"I don't understand X"`, don't pretend to know, ask for help, and research more.

### Phase 4: Implementation

1. **Create Failing Test Case** — Convert your minimised Phase 1 repro into an automated test (or one-off script if no framework) **before** fixing. Use `test-driven-development` (`superpowers:test-driven-development`). Write it at a **correct seam** exercising the real call-site bug; if the only available seam is too shallow, flag that gap as an architectural finding (Step 5) instead of settling for false confidence.
2. **Implement Single Fix** — Fix the proven root cause with ONE change at a time. No "while I'm here" improvements or bundled refactoring.
3. **Verify Fix** — Confirm the repro passes, no other tests broke, and every observed symptom is resolved.
4. **If Fix Doesn't Work** — STOP and count attempts. `< 3`: return to Phase 1 with new evidence. `≥ 3`: STOP — do NOT attempt Fix #4 without architectural discussion (Step 5).
5. **If 3+ Fixes Failed: Question Architecture** — Architectural red flags (not failed hypotheses): each fix reveals shared state/coupling elsewhere, requires massive refactoring, or creates new symptoms elsewhere. STOP and discuss with your human partner: Is this pattern sound? Are we sticking with it through inertia? Should we refactor architecture instead of patching symptoms?

## Red Flags — STOP and Return to Phase 1

Catch yourself thinking any of these → **STOP** (if 3+ fixes failed, jump to Phase 4.5):

- "Quick fix for now, investigate later" · "Just try changing X and see" · "Add multiple changes, run tests"
- "Skip the test, I'll manually verify" · "It's probably X, let me fix that" · "I don't fully understand but this might work"
- "Pattern says X but I'll adapt it differently" · "Here are the main problems: [fixes without investigation]"
- Proposing solutions before tracing data flow · **"One more fix attempt" (after 2+)** · **Each fix creates a new problem elsewhere**
- **Nearest-error attribution:** Blaming a loud timeout/exception near the timestamp without proving it caused the exact state change
- **Stopping at proximate actor:** Concluding a user intentionally changed a field from a `PATCH` log without inspecting payload, state diff, and client/callback code
- **Premature single-cause stop:** Closing after Cause #1 while any widget, panel, or symptom remains unexplained
- **Unanchored sweeps:** Running broad queries on guessed/blurry IDs before checking known write paths or verifying the artifact

*When tempted to rationalize or when your human partner pushes back ("Stop guessing", "Is that not happening?", "Ultrathink this"), read `references/rationalizations-and-signals.md`.*

## When Process Reveals "No Root Cause"

If systematic investigation proves the issue is truly environmental, timing-dependent, or external: (1) confirm process is complete, (2) document what you investigated, (3) add appropriate handling (retry, timeout, error message), (4) add monitoring/logging. **But:** 95% of "no root cause" cases are incomplete investigation.

## References & Related Skills

Read only the file matching your active situation:

- **`references/forensic-investigations.md`** — *When* investigating production logs, blank dashboards, config drift, or "who/what changed X?" (decision tree, causal proof bar, do/don't pairs, worked examples).
- **`references/feedback-loops.md`** — *When* building or tightening a red-capable repro (construction menu, flaky bugs, perf regressions, minimisation, `scripts/hitl-loop.template.sh`).
- **`references/root-cause-tracing.md`** — *When* tracing bad values backward through deep call stacks, interrogating every hop, bisecting polluters (`scripts/find-polluter.sh`), or instrumenting multi-component boundaries.
- **`references/defense-in-depth.md`** — *After* fixing a root cause to add multi-layer validation (entry, business logic, env guards, debug logging).
- **`references/condition-based-waiting.md`** — *When* fixing flaky async tests or replacing arbitrary sleeps with condition polling.
- **`references/rationalizations-and-signals.md`** — *When* under time pressure, hitting partner pushback, or checking phase quick reference and impact benchmarks.
- **Related skills:** `test-driven-development` (`superpowers:test-driven-development`) for Phase 4.1; verify before completion (`superpowers:verification-before-completion`).

*Adapted from `obra/superpowers` (`systematic-debugging`), extended with forensic investigation & causal-rigor workflows.*
