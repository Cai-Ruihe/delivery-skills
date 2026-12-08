# Select a model at the actual dispatch boundary

Use for a useful new worker or an authorized profile change at the next safe start/resume. Never change an executing turn or repeat pending/unknown work to upgrade it. No worker is required when work cannot usefully be delegated. Choose the role and work first. Use luna/max for ordinary workers and sol/medium for orchestration. Use astra when appointed for work that calls for it. Preserve the current owner family, effort and appointed role. A later authorized same-family upgrade may supersede an older concrete pin: retain its source/old value and update only the eligible next-start policy in existing records. Otherwise concrete pins stay exact. Do not relabel routine worker work to avoid its profile. An existing worker's old inherited model does not override current applicable policy.

## Capture and resolve

From the selected release, use [model_profile.py](../scripts/model_profile.py) and the [fixed records](model-records.md). Run capture on the actual local target host, from the applicable workspace, using the supported Codex CLI:

```sh
python3 -I -B PROFILE_SCRIPT capture > FRESH_SNAPSHOT
python3 -I -B PROFILE_SCRIPT resolve --root TASK_ROOT --request FIXED_REQUEST --request-sha256 CURRENT_PIN
```

The official catalog capture opens no model turn. Use an observed local snapshot at most 30 minutes old. If it is expired or unavailable, capture again once if supported and the same operation is still eligible. Unsupported host, schema or time is a gap for that dispatch. This adapter cannot capture another host's catalog.

Family names are local policy. The resolver recognizes gpt-MAJOR-family or gpt-MAJOR.MINOR-family stable names in the astra/sol/luna families, compares numeric components and excludes hidden, API-unsupported and identifiable preview/retired entries, including markers in the catalog display label. Display labels never decide numeric order. With no explicit stable stage, require a display label matching the stable ID after case, space and hyphen normalization. Unknown visible labels or version formats in that family require review. Use the last adopted same-family version as a minimum when available. A concrete owner pin must match exactly. This release's rolling Sol/Astra policy has a 6.2 minimum; Luna keeps its available stable family. Do not invent an unavailable version or cross families. Preserve the original effort; unsupported effort is a scoped gap, not permission to change it. Check the selected model's effort and actual tool route after selecting it. Missing support refuses the request without selecting an older model. Catalog visibility and route arguments do not establish admission.

## Use and verify

Consume the complete verified `tool_arguments` on the supported path immediately before dispatch. For new child workers, use the exact spawn model and reasoning effort plus the returned message. For a composed continuation, keep the existing original-role checks and pass the model options there. Where the only supported resume route cannot supply the required profile, report that scoped capability gap. Do not retry an access or cold-resume refusal through a different target or route.

Check current binding, authority, costs, target availability and the existing attempt ledger before dispatch. Do not migrate active turns or repeat Unknown submissions. Distinguish requested model, tool reply, actual turn and first action, effective model from a native field, and fixed result/consumption. Keep unavailable model identity Unknown. Preserve the original refusal or pending operation and continue independent authorized work.

An authorized new or safely resumed development Architect assignment explicitly requests GPT-6.2 Sol Extra High at the actual supported dispatch boundary (gpt-6.2-sol / xhigh). An unusually complex architecture assignment may use GPT-6.2 Sol Max (max), with one sentence explaining why. Do not alter active turns or retry pending effects. No supported profile parameter means record the scoped gap, not silently run with inherited effort or another model. Verify effective model separately from requested configuration. This also applies on the next safe authorized handoff to an existing Architect, not as a global model setting. Use the appointed profile route with the applicable direct model decision; keep ordinary workers, QA and PM on their existing policies.
