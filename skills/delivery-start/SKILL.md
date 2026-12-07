---
name: delivery-start
description: Guide release selection and explicit model/effort before creating ordinary new development chats, or route new unbound work; preserve ongoing task and role bindings.
---
# Start new Delivery Skills work

Use this local entry only for genuinely new work without an inherited release binding. An existing task, a continuation in a new chat, or a child assignment keeps its selected complete tree, references and pins. Do not migrate, relabel, restart or redirect it. If already-started work uses the legacy default tree, keep that tree. Unclear prior selection requires recovering that specific context, not choosing a new version.

## Before creating a development chat

Before composing a new assignment or a substantive clarification, use the shared [assignment guidance](../multi-agent-dev/references/delegation.md). It preserves required procedures and real boundaries while leaving unspecified methods to the executor.

Before choosing creation/dispatch output paths, apply the shared [output preflight](../multi-agent-dev/references/output-preflight.md) to existing task authority, project/host/cwd, supported scope and audience evidence. Preserve its distinction between a caller's plan and the future role's own scope. Entry selection does not change existing approval operations or grant future-role access.

An authorized caller creating an ordinary new, unbound Sol development chat must explicitly pass `model="gpt-6.2-sol"` and `thinking="xhigh"` to `create_thread`. Clearly simple work may use `thinking="high"`. Use `max` only when the user explicitly requests it; omission must not inherit global or saved Max. Another supported creation tool must receive its actual effort field, such as `reasoning_effort`. If that route cannot carry the explicit profile, report its scoped gap instead of creating with inherited defaults.

Preserve deliberate per-task effort choices, specialist-model appointments and existing task/role bindings under their actual authority; do not change executed turns. This scoped owner choice overrides the release's generic Sol/medium fallback for ordinary new Sol chat creation, without replacing other-model worker or existing-role resume policies.

The caller must read this rule **before** creation: placing it only in the new chat's prompt is too late to choose that turn's settings. This Markdown entry is not a launcher or interceptor for manual `+`, and does not change host defaults. Retain actual creation arguments/reply and thread/turn identity. Read effective model and effort from supported native fields or the exact chat's UI when available; otherwise keep them Unknown, separate from requested arguments. Do not open test chats or inspect private rollouts to fill that gap.

For new unbound work, select **delivery-skills-2026-12-04-r1**. Read just the applicable entry:

- [Standalone execution](../multi-agent-dev/SKILL.md) for clear small work; no delivery hierarchy is required.
- An already chosen role: [PM](../delivery-pm/SKILL.md), [Architect](../delivery-architect/SKILL.md), [QA](../delivery-qa/SKILL.md), [Work chat](../delivery-work-chat/SKILL.md) or [Preparation](../delivery-prepare/SKILL.md).
- [Role selection](../delivery-workflow/SKILL.md) only when the role is genuinely unclear.

Follow that release's relative references and scripts, only when triggered. Do not combine them with legacy defaults. When task context or script pins are needed, derive them from the [selected manifest](../../MANIFEST.json), taking its actual version and hashes. No extra task ledger or whole-tree startup reading is required. If the selected release is unavailable, report the specific loading gap instead of silently falling back.

This entry selects existing instructions; it adds no role, dispatcher, approval or tool enforcement and grants no effects or deadline extension. Installation alone does not establish adoption by other tasks.

An authorized new or safely resumed development Architect assignment explicitly requests GPT-6.2 Sol Extra High at the actual supported dispatch boundary (gpt-6.2-sol / xhigh). An unusually complex architecture assignment may use GPT-6.2 Sol Max (max), with one sentence explaining why. Do not alter active turns or retry pending effects. No supported profile parameter means record the scoped gap, not silently run with inherited effort or another model. Verify effective model separately from requested configuration. This also applies on the next safe authorized handoff to an existing Architect, not as a global model setting.
