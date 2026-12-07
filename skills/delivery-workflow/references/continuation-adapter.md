# Selected local continuation step

For explicitly adopted continuation only. Map existing task records; do not retrofit active pins. No authorization service or scheduler.

Run the same release's script:
```sh
python3 -I -B STEP --root ROUND --control CONTROL --event EVENT check
python3 -I -B STEP --root ROUND --control CONTROL --event EVENT --storage EXISTING_TASK_STATE claim
```
STEP is [continuation_step.py](../scripts/continuation_step.py). No native tools are called. `check` is read-only; `claim` exclusively creates an attempt record only for a selected original-role dispatch. Inspect its full result before acting. The example shape is in the [host template](../templates/continuation-host.md).

Current binding includes project, round, selected release, generation, original PM and Architect `{thread_id,host_id}`. Event binding and target must match. Generation names the current authorized continuation enrollment; a new tick does not create one. Control cites fixed authority, native observation and decision-basis references `{path,bytes,sha256}` inside the selected root. Hashes fix bytes. Use [runtime records](runtime-records.md) for live enrollment, refusal, work-unit bounds and result consumption.

Supply current time bounds, original cancellation, finite enrollment expiry, pending effects/sends and target status. Source each observation from supported native tooling, with a justified maximum age up to 300 seconds; zero/unknown observations require reconciliation. `cost_status=within` means the complete proposed follow-through including roles, verification and settlement fits the applicable cumulative grant; unknown spend is not a fresh allowance. Safe reconciliation is not a new paid-task grant.

Review state is `needed`, `pending`, `ready`, `sufficient` or `unavailable`. `ready` pins the fixed result. For a PM runtime wait, `sufficient/applicable` requires semantic coverage plus the selected [wait comparison](wait-basis.md) when waiting on the whole project. Record the challenge already used and the material gap that justifies another. PM judges coverage and relevance. Script labels carry no product verdict.

Run the pinned [composed sender](../scripts/continuation_dispatch.js) from the [host template](../templates/continuation-host.md). It checks, reads the exact terminal target, claims, rechecks and sends only on that branch. Failed targets need reconciled failure, stop and effect evidence. If current control binds model_request_sha256, supply the [model options](../../multi-agent-dev/references/model-records.md).

An interrupted claim or unknown send means reconcile, never replay. Event IDs are excluded from the attempt key; changing obligation names to evade it is forbidden. New substantive work or a dispositioned change justifies a new obligation.

The exclusive file reserves only this selected local caller path. Read/claim/send is not atomic native admission; concurrent direct sends, other hosts and delivery reliability remain uncovered. A busy/unknown target must be observed, not blindly enqueued. Adopted heartbeats bind the actual native message and turn; see runtime records. Busy or unknown targets stay observe-only. No claimed native identity field or atomic admission.

Prove host scheduling separately through the supported automation tool; never edit scheduler storage.

Use [scoped records](runtime-records.md) to separate an explicitly selected authorized local lane from the original held effect. Scope records never select dispatch. If the current authority requires atomic busy-safe admission, set `authority.native_busy_safe_required: true`; this adapter returns `CAPABILITY_UNSATISFIED` for native dispatch. A caller can also require that boundary with `requireAtomicBusyAdmission`. It must use the same original attempt if delivery is unknown.
