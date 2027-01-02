# G54 — caller-to-context propagation matrix

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: static matrix derived from G12/G10; no implementation, tests, database or production changes.

## 1. Machine-readable artifact

Created:
- `docs/generation-g54-caller-context-propagation-matrix.json`
- 140 caller/API rows;
- 156 direct call occurrences;
- source G12 and G10 manifest checksums embedded in the JSON.

The matrix retains the original `source`, `module`, `api`, `caller`, and `count` fields and adds:
- function classification and table list from G10;
- required context contract;
- whether generation_id is required, forbidden or decision-dependent;
- entry capture status;
- immutable propagation status;
- delivery/side-effect fence review;
- explicit NOT_CLOSED state.

No row is marked implemented or verified. The matrix is an audit worklist, not proof that context capture/fencing exists.

## 2. Coverage totals

| Classification | Rows | Direct calls | Context rule |
|---|---:|---:|---|
| PRODUCT | 43 | 49 | UserDataContext required |
| PAYMENT | 65 | 74 | Separate PaymentContext; no generation_id |
| CONSENT_EVIDENCE | 18 | 19 | Policy-versioned evidence; generation binding pending D-03 |
| MIXED | 8 | 8 | Quarantined until AI accounting/ownership split |
| OPERATIONAL | 6 | 6 | Explicit operation scope; PRODUCT/PAYMENT domain rules |
| **Total** | **140** | **156** | All rows remain open |

## 3. Interpretation and limits

- G12 is a direct-call inventory across `bot.py`, `commercial.py` and `main.py`; it is not a full call graph.
- G10 labels are function-level static classifications; they are not owner-approved table classifications.
- The matrix deliberately marks all entry-context and delivery-fence fields UNVERIFIED/REVIEW_REQUIRED. No source evidence was found in the prior audits that generation context is propagated through the whole runtime.
- A caller can invoke a storage API several times; every row must be expanded to all relevant branches and nested helper calls during implementation.
- PRODUCT calls require immutable UserDataContext captured once at scenario entry; no per-query "current generation" lookup.
- PAYMENT calls remain outside product generation lifecycle and must retain exact payment identity.
- CONSENT_EVIDENCE calls require policy/version and event evidence; D-03 decides generation binding.
- MIXED calls remain blocked until D-02/D-05/D-08/D-09 close and G42 accounting split is implemented.
- OPERATIONAL calls need explicit operation identity/scope; PRODUCT-scoped operation must carry generation, PAYMENT must not.

## 4. Caller group review priorities

1. **User-facing product handlers** — diagnostic start/resume/finalize, last result, financial history, plans/tasks/calendar/history, expense/debt/savings workflows. Verify context captured before first data read and reused through every write and response.
2. **Account lifecycle handlers** — privacy revoke and account deletion. Must acquire lifecycle fence and follow G34 procedure; payment evidence is handled separately.
3. **Payment handlers/admin tools** — invoice, pre-checkout, successful payment, renewal/recovery, cancellation/refund, payment event reconciliation. Preserve PaymentContext and exact charge/payload identity.
4. **AI handlers/admin tools** — AI consent, request reserve/settle, pending reconciliation and response delivery. Keep quarantined until canonical G44 coordinator + G42 global accounting and final delivery fence exist.
5. **Reminder workers** — due queue, claim, Telegram send, reconciliation and schedule advancement. Queue item must carry generation context and stable occurrence identity; no blind resend after uncertain send.

## 5. Acceptance criteria for closing a row

A row can move from NOT_CLOSED only when all applicable evidence exists:
1. exact caller entry point captures the correct immutable context once;
2. context is passed through nested helpers without re-resolution;
3. all SQL WHERE/JOIN/UPSERT/DELETE predicates and conflict targets include the approved ownership key;
4. every side effect uses stable operation identity and the correct bounded context;
5. user-facing delivery is fenced immediately before send;
6. revoke/delete races and stale worker behavior are covered by tests;
7. SQLite and PostgreSQL contract parity passes;
8. reviewer records exact source lines and test IDs.

The test gate remains closed until the permitted window/permission. No tests were run for G54.

## 6. Next step — G55

Create an implementation sequencing map from the 43 PRODUCT rows and 49 calls: group by end-to-end user journey (diagnostic, plans/tasks, paid financial tools, history, reminders), identify the shared repository interfaces and state context, and order the migration so no journey is partially generation-aware. Keep payment, consent and AI quarantines separate.

## 7. Restrictions retained

No DB connection/read, DDL/DML, migration, tests, GitHub Actions, production/service changes, deployment, PR merge/retarget/close/Draft status change, billing changes or secrets access. No old Infrlo SQLite data migration. No agreed feature removal or deferral.
