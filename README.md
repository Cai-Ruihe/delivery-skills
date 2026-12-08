# Delivery Skills

**Public distribution: delivery-skills-2026-12-08-r1.** Eight callable entries support observable delivery, independent technical judgment and useful parallel work. The core also handles small tasks without PM, Architect, QA or workers.

## Choose the smallest useful entry

| Entry | Use |
|---|---|
| [delivery-start](skills/delivery-start/SKILL.md) | Select a complete release for new unbound work and choose supported model/effort before dispatch |
| [multi-agent-dev](skills/multi-agent-dev/SKILL.md) | Standalone implementation, debugging, research or artifacts |
| [delivery-workflow](skills/delivery-workflow/SKILL.md) | Choose a substantial delivery role when genuinely unclear |
| [delivery-pm](skills/delivery-pm/SKILL.md) | Sequence, supervise, integrate and obtain required acceptance |
| [delivery-architect](skills/delivery-architect/SKILL.md) | Independently challenge goals, assumptions, complexity and technical routes |
| [delivery-prepare](skills/delivery-prepare/SKILL.md) | Clarify an unresolved request without authorizing implementation |
| [delivery-work-chat](skills/delivery-work-chat/SKILL.md) | Complete a bounded assignment and return fixed evidence |
| [delivery-qa](skills/delivery-qa/SKILL.md) | Independently derive acceptance and evaluate the fixed result |

These are responsibilities, not eight resident agents. PM owns execution and integration, Architect authors consequential technical decisions, and QA preserves independent findings. An external user proxy is optional. Start with one role; add workers only when independent contracts and integration capacity make them useful.

Read only the entry and references whose triggers apply. Reuse verified unchanged context; links are not a recursive reading queue. See [loading paths](docs/context-loading.md).

## Use an intact checkout

```sh
git clone https://github.com/Cai-Ruihe/delivery-skills.git
cd delivery-skills
```

Open this checkout as the task workspace and point the agent to the relevant entry, for example:

```text
Read skills/multi-agent-dev/SKILL.md, fix the defect in this synthetic calculator, and verify the relevant local result. Zero workers is valid.
Read skills/delivery-pm/SKILL.md for this approved sample importer. Deliver its normal input-to-consumer path and distinguish local checks from acceptance.
Read skills/delivery-architect/SKILL.md to compare local repair, boundary consolidation and mechanism replacement for this sample configuration problem.
Read skills/delivery-qa/SKILL.md and derive checks from these approved synthetic requirements before inspecting the candidate.
```

Keep `MANIFEST.json` beside `skills/`. Its paths are relative to `skills/`; entry navigation, release bindings and optional helpers depend on the complete layout. Do not scatter selected folders while retaining `delivery-start`, or mix scripts from another release. For host-wide discovery, use the host's supported installation method with a preserved complete release directory and a selector that points to it. This repository does not install itself or rewrite existing host configuration. Direct file-based use of the intact checkout needs no private installer or owner-specific files.

For an update, first recover the current task's complete binding and pending effects. Keep active tasks on that tree. Select a reviewed complete new revision only for new unbound work or a specifically authorized safe transition. Back up actual previous files before any authorized replacement; a Git checkout alone is not a rollback of external effects.

## Runtime and optional helpers

The Markdown skills work without a scheduler, native Goal API or local controller. Requested native actions require the actual host's supported interface and current authority. A document is not a native Goal, a queued request is not execution, and a local PASS is not a product result.

The Python helpers in `skills/` are optional selected local controls, not a general deployment service. They use Python 3.11+ and the standard library; control files using `fcntl` require a compatible POSIX host. The seven CLI scripts expose local `--help` entries; `workflow_ops.py` is an internal module loaded by `delivery_step.py`, not a standalone CLI. A CLI help call does not launch a model or production action:

```sh
python3 -I -B skills/delivery-workflow/scripts/delivery_guard.py --help
```

Use documented input contracts before effects. The model-catalog adapter additionally needs a compatible Codex CLI; unsupported capture/profile/native routes remain explicit gaps, not permission to install tools, change accounts or bypass refusal. Model preferences are requests, not guarantees of availability or effective runtime identity. Existing task choices and actual user/host policy prevail.

The suite supports small real vertical slices, recomputation after qualified result consumption, original-owner recovery without duplicate effects, and independent evidence-based acceptance. Facts, hypotheses and inferences stay distinct. Preserve real permissions, budgets, deadlines, single writers, refused/unknown operations and cleanup. A user-requested review cadence is binding, but prompts install no wakeup or notification guarantee. Stopping development does not stop resource billing.

## Scope and evidence limits

Public instructions, schemas and source code expose local mechanisms; they do not prove autonomous PM performance, host admission, production success, global locks or measured efficiency. Local inputs and hashes do not authenticate user grants or native identities. Verify the real consumer at the requested scope.

Only generic instructions and clearly synthetic examples belong here. No private retrospective, charter, project evidence, review answers, fixtures/oracles/runs, backups or credentials are distributed. Missing private history is a maintenance disclosure, not a runtime dependency. See [public changes](docs/changes.md), [security](SECURITY.md) and [source notices](NOTICE.md).

## License

[MIT](LICENSE). Preserve the inherited [core MIT notice](skills/multi-agent-dev/LICENSE). External sources retain their own terms.
