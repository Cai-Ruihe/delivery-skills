# Recover fixed context and settle original operations

Load after interruption/compaction, a consequential handoff or before a pending effect. Use the existing task records and [delivery entry](delivery-step.md); do not scrape raw sessions, search secrets or create a new task to evade a denial.

## Publish and restore

For a task adopting `workflow_ref`, finish the intended outputs. Run the same-release `delivery_step.py` with the existing global arguments, then `checkpoint --destination NEW_DIRECTORY --locator TASK_LOCATOR`. It captures task/Goal/candidate/role refs, prior fixed receipts and declared operation refs into immutable local copies, verifies them and publishes the locator by local atomic replacement only after completion. A later process uses `restore --locator TASK_LOCATOR`, verifies both copies and current original refs, then reconciles the original owner/operation and recomputes [ready work](ready-work.md).

The locator is a convenience, not authority: current task/Goal generation and grants still govern. A corrupt locator, changed byte or different binding stops the affected recovery; retain the last known fixed checkpoint, diagnose the exact mismatch and explicitly select a verified checkpoint if allowed. Never silently fall back to a different generation, reset Unknown or assume last writer is newest. No global lock, cross-host durability, offline wakeup or scheduler is provided.

Checkpoint expansion follows only explicitly typed consumption, PM-disposition, report and adopted execution-ownership positions. For that ownership contract it also captures appointment/qualification sources and declared pause/checkpoint/pending/successor refs, and binds the current control projection; changed originals or control refuse restoration. A checkpoint predating adoption must be explicitly replaced after reconciliation, never silently upgraded. Candidate/input/evidence content is opaque: preserve its exact bytes, including JSON arrays and ordinary objects whose fields resemble protocol fields. Do not rewrite product data to satisfy the recovery tool.

Typed recovery preserves the existing `pm_report` kind with nullable QA and `product_acceptance: false`. A PM progress report must not acquire a fictional reviewer or become product acceptance merely to pass recovery.

For an already authorized adopted service mutation, load [the effect entry](effect-entry.md). Ordinary context restoration does not load that protocol.
