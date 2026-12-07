# Check the actual caller and current task

Use when an assignment adopts task_context_ref or its real caller fields/paths are uncertain. Keep the original expected assignment. Do not reconstruct it from mutable live state.

For creation/dispatch output selection use [output preflight](../../multi-agent-dev/references/output-preflight.md), not the caller's cwd or an older role's successful write as permission evidence.

```sh
python3 -I -B STEP --root ROUND --state STATE --expected EXPECTED contract
python3 -I -B BOUND --root ROUND --state STATE --expected EXPECTED --check-only
```

STEP and BOUND are the same release's delivery_step.py and bound_step.py. The second command runs the execution validator without output writes or child launch. A refusal applies to the affected action. Do not bypass it with a different command. See [guard records](guard-records.md) for role, reference and verdict details.

## One task reference

Assignment and expected pin the same task_context_ref. Its binding is project/round/task/revision, with original goal_ref, author/pm/qa, pm_authority_ref and result_kind as applicable. Include deadline_utc matching the grant, surfaces.read/write and release.version. Pin release.scripts for delivery_guard.py, delivery_step.py and bound_step.py; add the selected release as an explicit read root. Use host_id for role bindings.

Paths in state are relative to root, and expected/nested refs to the state directory. The projection preserves the source-defined JSON scope. Review recipient is an owner object. Inspect the exact selected entry before executing. This local runner validates declared paths and scope, not arbitrary child I/O or native calls.

For an adopted action_policy, grant_ref pins the current grant source. allowed_actions lists exact kind/operation/effect/scope tuples. Actions add the expected binding. Include lawful reads and settlement where needed. Missing declared actions are input errors. Preserve the original effects and their declared dependencies. Legacy assignments without this policy retain their original path. See the [maintenance shapes](../schemas/management-obligation.v1.schema.json) when editing shared records.

## One fixed handback

Use the result draft with the original reporter turn, verdict and fixed context/deadline. Executed verification requires evidence_refs. not_run uses no evidence and cannot supply a positive or configured accepting verdict. It remains consumable for repair or defer. The actual normal-entry execution must be checked separately from the result text.

Prepare supplies structural disposition fields once. PM supplies judgment and remaining scope. Use native witnesses only when supported tools actually observe the exact role and turn. An ephemeral reviewer stays ephemeral. If native evidence is unavailable, report the result with its honest provenance and leave native consumption unverified.


For a new sustained task using this contract, declare `coverage` with fixed `control_ref` and `expected_ref` from [coverage startup](coverage-start.md). The selected guard checks it before engineering, while authorized inspection, result consumption and settlement keep their own paths. A missing or unattempted coverage obligation stops only that selected engineering action. Other native tools remain outside the guard.
