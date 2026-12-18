# Rationalizations, Partner Signals & Quick Reference

Cold reference for resisting shortcut impulses, recognizing human redirections, and reviewing phase criteria during long or high-pressure debugging sessions.

## Human Partner Signals You're Doing It Wrong

Watch for these redirections — every one means **STOP and return to Phase 1**:

- **"Is that not happening?"** — You assumed without verifying.
- **"Will it show us...?"** — You skipped evidence gathering / instrumentation.
- **"Stop guessing"** — You are proposing fixes or causes without understanding.
- **"Ultrathink this"** — Question fundamentals and architecture, not just symptoms.
- **"We're stuck?"** *(frustrated)* — Your current approach is not working.

## Common Rationalizations

| Excuse | Reality |
| ------ | ------- |
| "Issue is simple, don't need process" | Simple issues have root causes too. Process is fast for simple bugs. |
| "Emergency, no time for process" | Systematic debugging is FASTER than guess-and-check thrashing. |
| "Just try this first, then investigate" | First fix sets the pattern. Do it right from the start. |
| "I'll write test after confirming fix works" | Untested fixes don't stick. Test first proves it. |
| "Multiple fixes at once saves time" | Can't isolate what worked. Causes new bugs. |
| "Reference too long, I'll adapt the pattern" | Partial understanding guarantees bugs. Read it completely. |
| "I see the problem, let me fix it" | Seeing symptoms ≠ understanding root cause. |
| "One more fix attempt" (after 2+ failures) | 3+ failures = architectural problem. Question pattern, don't fix again. |
| "Loud error at the same timestamp explains it" | Correlation ≠ causation. Prove the error actually produced the symptom. |
| "User sent the PATCH, so they meant to change it" | Proximate actor ≠ root cause. Verify request payload, before/after state diff, and caller/UI code. |
| "Found one bug, so all symptoms are explained" | Multi-cause failures hide behind Cause #1. Audit every remaining symptom/widget. |

## Quick Reference

| Phase | Key Activities | Success Criteria |
| ----- | -------------- | ---------------- |
| **1. Root Cause** | Read errors, reproduce (or run ordered forensic checks), check changes, gather evidence, trace backward | Understand WHAT and WHY (unbroken causal chain) |
| **2. Pattern** | Find working examples, read references completely, compare | Identify every difference & dependency |
| **3. Hypothesis** | Form 3–5 ranked falsifiable hypotheses, test minimally (1 variable) | Confirmed cause or next ranked hypothesis |
| **4. Implementation** | Create failing test at correct seam, single source fix, verify | Bug resolved, all symptoms explained, tests pass |

## Real-World Impact

From debugging sessions:

- Systematic approach: 15–30 minutes to fix
- Random fixes approach: 2–3 hours of thrashing
- First-time fix rate: 95% vs. 40%
- New bugs introduced: Near zero vs. common
