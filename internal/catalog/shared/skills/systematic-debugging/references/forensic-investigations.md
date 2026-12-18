# Forensic & Production-Log Investigations

Use this playbook when investigating production incidents, log trails, blank dashboards, config drift, or "why did X happen?" / "who or what changed X?" questions where a local code repro is not the starting point.

**Core principle:** Separate **speed (query ordering & anchoring)** from **rigor (holding the causal proof bar)**. Move fast by running the cheapest high-signal query first — never by lowering what counts as proof.

## Decision Tree

```
What kind of forensic question is this?
├── "Who or what changed record/state X?"
│   1. Anchor on known write/mutation code paths + exact target ID + timestamp window
│   2. Find the exact mutation request/job (narrow 2–5 candidates directly)
│   3. Inspect BOTH the request payload/params AND before/after state diff
│   4. Trace the caller (UI form, background job, webhook, callback) in code
│      → Did the actor intentionally send that value, or did client/callback logic inject it?
│
├── "Why is dashboard / metric / alert X blank or wrong?"
│   1. Read the dashboard/query definition verbatim (every panel, filter, service, metric/log key)
│   2. Cross-check EVERY filter/key against current production code AND git history
│   3. For EACH panel/widget independently: prove data is emitted under the exact queried tags
│      → Do NOT stop after finding Cause #1 if any widget/panel/metric is still unexplained
│
└── "Why did error / outage / anomaly X happen in production?"
    1. Anchor on the exact failing request/trace ID or verified symptom timestamp
    2. Separate correlating noise (nearby timeouts, retries, unrelated 5xx) from causal steps
    3. Trace backward across service/component boundaries to where invalid state entered
    4. Confirm the causal mechanism in source code (`file:line`) before concluding
```

## 1. Anchor on High-Confidence Signals First

Before firing wide queries, lock onto facts you can verify cheaply:

- **Read the write paths in code first:** `git grep -n` the endpoints, jobs, callbacks, or migrations that can mutate the target field. Searching logs for known routes/event names beats full-text log sweeps.
- **Verify ambiguous identifiers before querying:** If an ID comes from a cropped screenshot, blurry image, or user paraphrase, zoom/verify it or anchor on a known reliable field (exact actor, timestamp window, HTTP method, resource type). A single typo'd ID can waste 5+ rounds chasing zero-hit queries.
- **Use tight windows and exact facets:** Filter by exact service name, HTTP method (`PATCH`/`PUT`/`POST`/`DELETE`), status code, or trace/request ID before widening.

## 2. Order Queries: Cheapest Discriminating Check First

1. **Test the narrowest, highest-probability hypothesis first** — pick the query that eliminates the largest chunk of the hypothesis space in one call.
2. **Resolve small candidate sets directly:** When a fast query narrows the field to 2–5 candidate requests, records, or commits, inspect those candidates directly instead of launching a broad multi-query sweep.
3. **Avoid redundant re-audits:** Once a boundary or hypothesis is decisively proven or falsified with concrete evidence (exact log record or `file:line`), record it and move on to the open links.

## 3. Hold the Unbroken Causal Proof Bar

Finding a suspicious log line or proximate event is the **start** of causal proof, not the finish line. Require an unbroken chain: **trigger → mechanism in code → state change → every observed symptom**.

### Do / Don't Pairs

**Trap 1: Nearest-Error / Correlating-Timestamp Attribution**

| Don't | Do |
| ----- | -- |
| "There was an upstream 504 timeout at 14:02:11 right before the ticket's status flipped at 14:02:14, so the timeout corrupted the status." | Check whether the timeout's request ID, code path, or transaction actually writes the status field. Inspect the exact request that executed the DB write; explicitly list the timeout as a ruled-out red herring with evidence. |

**Trap 2: Proximate Actor Without Payload + State-Diff + Caller Verification**

| Don't | Do |
| ----- | -- |
| "Audit logs show `user_42` sent `PATCH /records/99` at 14:02:14, so `user_42` manually changed `priority` to `low`." | Inspect the full request payload, the before/after state diff, *and* the client/form or server callback code. If `user_42` edited `title` while a stale frontend form re-submitted an old `priority: "low"` field (or a default serializer overwrote it), the root cause is the client/server bug — not intentional user action. |

**Trap 3: Stopping at Cause #1 in Multi-Cause Failures**

| Don't | Do |
| ----- | -- |
| "Panel 1 is blank because the service was renamed from `billing-v1` to `billing-api` in commit `a1b2c3`. Updating the dashboard filter fixes it." | Audit **every** panel, query, and metric/log key in the dashboard against current code and git history. If Panel 3 queries `event:invoice_retry_failed` and that emitter was dropped or never ported during the migration, updating the service name leaves Panel 3 blank. Report *both* Cause #1 and Cause #2. |

## 4. Stream Verified Facts, Label What Remains Open

When an investigation has multiple steps (e.g., proximate actor found quickly, deeper client-code check still pending):

- **Deliver verified proximate facts immediately** — with exact timestamps, request IDs, and `file:line` citations — rather than going silent while auditing everything else.
- **Explicitly label open causal links** — e.g., *"Confirmed: `PATCH /orders/482` from `user_17` at `10:14:03Z` wrote `tier=standard` (req `r-901`). Open: checking whether the edit form re-submitted a stale `tier` value when the user only edited `notes`."*
- **Never collapse "proximate event" into "root cause"** until the full chain is closed.

## 5. Worked Examples

### Example A: Proximate `PATCH` + Correlating Timeout Red Herring
- **Symptom:** Record `ord_77` unexpectedly changed from `expedited` to `standard` around `10:14Z`.
- **Red herring:** A loud `PaymentGatewayTimeout` error logged at `10:14:01Z` for a different request (`r-899`).
- **Ordered checks:**
  1. Code check (`git grep` write paths to `shipping_tier`): only `OrdersController#update` (`PATCH /orders/:id`) and `OrderSyncJob` write `shipping_tier`.
  2. Log check on `PATCH /orders/ord_77` in `10:13Z–10:15Z`: 1 hit (`r-901`, `user_17`, status 200).
  3. Payload + state diff on `r-901`: payload sent `{ notes: "call on arrival", shipping_tier: "standard" }` while DB state prior to `r-901` was `shipping_tier: "expedited"` (set by `user_99` 10 minutes earlier).
  4. Caller trace in `OrderEditForm.tsx`: form initialized state on page load (`shipping_tier: "standard"`) and submitted the whole object on `PATCH` instead of dirty fields only.
- **Causal conclusion:** Root cause is stale full-object `PATCH` in `OrderEditForm.tsx` overwriting a concurrent `shipping_tier` update; `PaymentGatewayTimeout` (`r-899`) is unrelated (different request, never touches `shipping_tier`).

### Example B: Dual-Cause Blank Dashboard
- **Symptom:** Operations dashboard shows "No data" across all 3 widgets after a service migration.
- **Ordered checks:**
  1. Read dashboard JSON: all 3 widgets filter `service:checkout-legacy`; Widget 1 queries `event:order_created`, Widget 2 queries `event:payment_captured`, Widget 3 queries `event:refund_failed`.
  2. Check current code + git log: service was renamed `checkout-legacy` → `checkout-api` (Cause #1, affects Widgets 1–3).
  3. **Completeness check across all 3 widgets in `checkout-api`:** `order_created` and `payment_captured` are emitted in `checkout-api`, but `refund_failed` was removed during the refactor and never re-added (Cause #2, affects Widget 3).
- **Causal conclusion:** Both causes are required to restore the dashboard — fixing only the service filter would leave Widget 3 permanently blank.

## 6. Forensic Report Checklist

Before declaring a forensic investigation complete, verify your conclusion states:

1. **Exact trigger / entry point** (request ID, job, commit SHA, or `file:line`).
2. **Unbroken causal chain** from trigger → code mechanism → state change → symptom.
3. **Ruled-out red herrings** (nearby errors/events checked and why they did not cause the symptom).
4. **Completeness verification** confirming every reported symptom, widget, or affected field is accounted for (no hidden Cause #2).
5. **Open links (if any)** clearly separated from proven facts.
