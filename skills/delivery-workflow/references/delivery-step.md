# Compose a current-result decision

Use for an adopted guarded assignment at resume, waiting or result disposition. It reuses guard rules and the existing Python test entry; no scheduler, generic command executor, global hook or new authority is provided. Use the same release for all three scripts.

```sh
python3 -I -B STEP --root ROUND --state STATE --expected EXPECTED view
python3 -I -B STEP --root ROUND --state STATE --expected EXPECTED prepare --witness OBSERVATION
python3 -I -B STEP --root ROUND --state STATE --expected EXPECTED apply --witness OBSERVATION --disposition CHOICE
```

STEP is `../scripts/delivery_step.py`. EXPECTED is the fixed assignment already handed to the caller. Do not manufacture expected from live state to hide a mismatch. Paths/pointers follow [record rules](guard-records.md). Example: state `records/state.json` with adjacent assignment uses `--expected expected.json`, not `--expected records/expected.json`.

For first/changed callers use [caller contract](caller-contract.md); complete the generated disposition_draft instead of recopying fixed fields.

**View:** checks expected/current binding and projects current declared records. Consult the applicable source when needed.

**Prepare:** read-only WAIT, RECONCILE or READY_FOR_PM_DECISION. Ready includes the fixed result and view. An unchanged prior consumption needs no new witness. Read the exact result file if output is truncated.

**Decide:** Complete prepare's disposition draft using the actual PM appointment. Keep fixed binding, candidate, input and result refs. Fill reason, disposition, accepted_scope and remaining. For accept_scope, name a nonempty positive product scope and respect the result's declared accepted_scopes when supplied. PM-only reports use acknowledge_report instead. Negative or unperformed checks remain available for repair, defer or escalation. Optional next_action_ref pins one existing action. See [guard records](guard-records.md).

**Apply:** rechecks current inputs, validates the disposition, invokes existing consume (including negatives), then checks an optional next action against refreshed state. A requested formal slice additionally needs its matched actual consumer observation; a local PASS cannot substitute. Only the actual return supports consumed. A refusal or binding change after consumption preserves the first marker and the reported consumption. Inspect the scoped verdict before using the affected successor. An adopted task supplies its open outcome reference, and the PM names remaining scope. No successor runs by default.

Only when the assignment already selects a bounded Python test and next_action_ref matches its action, add `--run-selected`. This calls original bound_step in the same branch; STOP never starts that child. A first-attempt claim beside consumption markers binds the task and fixed action, independently of output names. Existing claims refuse replay, even if no final receipt exists; reconcile the original attempt. Claim creation precedes Popen; the claim alone does not establish whether a child started or finished. Output collisions also refuse reuse. Never delete claims/outputs to retry. New revisions retain actual authorization and repair limits; no exactly-once guarantee is supplied.

Other tools use their original authorized entry; ordinary independent actions/settlement retain [transition checks](transition-checks.md). Never chain an unconditional command after refusal. Native wait/read remains a supported active-call boundary; tool completion does not prove product acceptance or future wakeup.

## Fix completed local evidence

When a mutable progress alias would invalidate a handoff, finish intended appends first, then use `STEP --root ROUND --state STATE --expected EXPECTED freeze --source SOURCE [--source OTHER] --destination NEW_DIRECTORY` (with the usual read roots). It copies actual bytes to new numbered filenames and verifies returned refs after the set is written. Source edits afterward do not change the copies; edits to a referenced copy fail later hash verification. Existing destination/unsafe paths are refused. This is not a lock or historical-byte recovery. Retain partial failures and inspect them before any new attempt; never rewrite old hashes. Reuse already fixed artifacts when available.

After disposition, use existing remaining/next_action fields to select a useful next real boundary or precise wait condition. Neither first PASS nor a packaging check closes still-open supplier/host/consumer behavior; no new facts means no filler work.

**Advance an existing local assignment:** `STEP --root ROUND --state STATE --expected EXPECTED advance --slice ID` takes one already selected ready bounded step without requiring a preceding QA result. It shares `apply --run-selected`'s one-attempt claim; switching command names does not allow a duplicate. Read its actual output and receipt, then have the receiver consume the useful artifact. Busy/Unknown/shared writes retain their original owner, while an independently eligible selected slice can proceed. This is current-caller execution, not native role dispatch or idle/cold wake. For a native successor, use the original supported role entry and verify actual start rather than only queue acceptance.

For a task adopting source-pinned successor/due/slot evidence, `followthrough` is a read-only consistency projection; load [its fields](followthrough-records.md) only then. It grants no send or product acceptance. For dependent slices, [ready work](ready-work.md) adds opt-in `frontier` and recomputation inside `apply`, using the same task/consumption records. For interruption or an adopted conditional service operation, [fixed recovery](fixed-recovery.md) adds `checkpoint`, `restore` and `effect`; these are bounded caller operations, not a host scheduler or global hook.
