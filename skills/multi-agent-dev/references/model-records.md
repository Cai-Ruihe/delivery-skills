# Fixed inputs for model dispatch

Use only when preparing a model-bearing dispatch. Map current records, including the existing pending-attempt state. Obtain CURRENT_PIN from the current owner record, independently of any old event. Use one trusted release. When a later owner decision upgrades a pin, retain the prior policy/source and effort, bind the new request to that decision, and keep the original operation/attempt state. A profile change cannot relabel in-flight or unknown work as ready. Pin the resolver from its manifest. The helper checks declared records and reads each referenced artifact by hash. Host tools and the caller establish authenticity, authorization and whether a request may run. A returned argument object creates no native action.

All refs are `{"path":"relative-file","bytes":123,"sha256":"full hex hash"}` under TASK_ROOT. The main request uses schema `delivery.model-request.v1` with:

- binding: project, round, release, generation.
- target: host_id, role (worker, orchestrator or appointed), and task_name for spawn or thread_id for resume.
- operation: spawn or resume. state: ready only after actual reconciliation. Other recognized states are in_flight, unknown_submit, refused and completed. Supply cancelled and deadline_utc with offset.
- policy_ref, catalog_ref, route_ref, override_ref and body_ref. body_ref pins the exact UTF-8 message.

Policy JSON repeats the binding and target and pins intent_ref to the original decision or governing skill rule. Use authority skill_default for the default family and effort. For an owner-authorized profile use authority owner. Example rolling profile `{"kind":"family","family":"luna","effort":"max","minimum_model":"gpt-6-luna"}`. Example exact owner pin `{"kind":"pin","family":"luna","effort":"max","model":"gpt-6-luna"}`.

Catalog is the actual v2 capture output, including release labels. Recapture older projections that omit them. Route JSON has host_id, operation, explicit_profile, supported_profiles mapping exact IDs to effort lists, and source_ref to the current tool contract. Explicit_profile requires actual route support for explicit selection, including resume precedence. Override JSON repeats target and operation, with source_ref for the scoped evidence. Supply custom_agent as none, unknown, or its enforced model/effort pair. An unresolved custom agent or a conflicting enforced pair stops the selected path. Record global_default, project_default and saved_profile as absent, unknown or a model/effort pair. Lower defaults can be superseded only by a supported explicit override. Preserve unknown saved identity even when overriding the request.

For [composed continuation](../../delivery-workflow/references/continuation-adapter.md), set model_request_sha256 in current control and pass settings.profile with request, requestSHA256 and scriptSHA256. The selected sender pins the same-release resolver, checks the appointed resume target and body, and rechecks before the existing send. Keep that call's original attempt and result. Without an adopted request, the existing continuation preserves the appointed profile. A stale request, mismatched byte or post-claim change stops the send.

For a standalone child spawn, use the returned message and fork_turns none with its explicit model and reasoning_effort. Save the actual tool receipt against the existing obligation and do not recalculate arguments from a changed file.
