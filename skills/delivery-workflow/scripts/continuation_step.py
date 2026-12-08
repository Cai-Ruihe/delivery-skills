#!/usr/bin/env python3
"""Bound one continuation proposal/attempt. No scheduler, native sender or sandbox."""
import argparse
import datetime as dt
from decimal import Decimal, InvalidOperation
import hashlib
import json
import os
import re
import stat
import tempfile
from pathlib import Path

VERSION = 'delivery-skills-2026-12-08-r1'
BINDING = ('project', 'round', 'release', 'generation', 'pm', 'architect')

class Invalid(Exception):
    pass

def require(ok, reason):
    if not ok:
        raise Invalid(reason)

def stamp(raw):
    v = dt.datetime.fromisoformat(raw.replace('Z', '+00:00'))
    require(v.tzinfo is not None, 'TIMEZONE_REQUIRED')
    return v.astimezone(dt.timezone.utc)

def digest(data):
    return hashlib.sha256(data).hexdigest()


def strict_record(data):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result, 'DUPLICATE_RECORD_KEY')
            result[key] = value
        return result

    def invalid_number(_):
        raise Invalid('NON_JSON_NUMBER')

    value = json.loads(data, object_pairs_hook=unique, parse_constant=invalid_number)
    require(isinstance(value, dict), 'RECORD_OBJECT_REQUIRED')
    return value


def path(root, raw):
    p = Path(raw)
    p = p if p.is_absolute() else root / p
    require(not any(x.is_symlink() for x in (p, *p.parents)), 'SYMLINK_NOT_ALLOWED')
    p = p.resolve()
    require(p.is_relative_to(root), 'OUTSIDE_SELECTED_ROOT')
    return p

def read(root, raw):
    p = path(root, raw)
    data = p.read_bytes()
    require(len(data) <= 1024 * 1024, 'INPUT_TOO_LARGE')
    return strict_record(data), {'path': str(p), 'sha256': digest(data), 'bytes': len(data)}

def reference(root, r):
    require(isinstance(r, dict) and set(('path','sha256','bytes')) <= r.keys(), 'REFERENCE_REQUIRED')
    require(type(r['bytes']) is int and r['bytes'] >= 0, 'REFERENCE_BYTE_COUNT_INVALID')
    b = path(root, r['path']).read_bytes()
    require(len(b) == r['bytes'] and digest(b) == r['sha256'], 'REFERENCE_CHANGED')
    return b

def identity(v):
    return isinstance(v, dict) and set(v) == {'thread_id','host_id'} and all(isinstance(x,str) and x for x in v.values())

HEARTBEAT = re.compile(
    r'\s*<heartbeat>\s*<automation_id>([^<]+)</automation_id>\s*'
    r'<current_time_iso>([^<]+)</current_time_iso>\s*'
    r'<instructions>\s*(.*?)\s*</instructions>\s*</heartbeat>\s*', re.DOTALL)


DELEGATION = re.compile(
    r'\s*<codex_delegation>\s*<source_thread_id>([^<]+)</source_thread_id>\s*'
    r'<input>(.*?)</input>\s*</codex_delegation>\s*', re.DOTALL)


def native_turn(doc, target, turn_id, active=True):
    thread = doc['thread']
    require(thread['id'] == target['thread_id'] and thread['hostId'] == target['host_id'],
            'NATIVE_INPUT_TARGET_MISMATCH')
    matches = [t for t in doc['turns'] if t.get('id') == turn_id]
    allowed = ('inProgress',) if active else ('inProgress', 'completed')
    require(len(matches) == 1 and matches[0]['status'] in allowed, 'NATIVE_INPUT_TURN_MISMATCH')
    require(not active or doc['turns'][0]['id'] == turn_id, 'NATIVE_INPUT_NOT_CURRENT')
    return matches[0]


def current_native_turn(doc, c, e, target):
    turn_id = e['native_turn_id']
    require(turn_id == c.get('caller_turn') == c['native'].get('turn_id'), 'NATIVE_INPUT_TURN_MISMATCH')
    return native_turn(doc, target, turn_id)


def native_input(root, c, e, target, evidence):
    doc = json.loads(reference(root, evidence))
    turn = current_native_turn(doc, c, e, target)
    inputs = [item for item in turn['items'] if item.get('type') in ('userMessage', 'functionCallOutput')]
    require(len(inputs) == 1, 'HEARTBEAT_MIXED_OR_MISSING_INPUTS')
    item = inputs[0]
    require(isinstance(e['event_id'], str) and e['event_id'] and item.get('id') == e['event_id'],
            'HEARTBEAT_NATIVE_INPUT_NOT_FOUND')
    if item['type'] == 'functionCallOutput':
        output = item.get('output')
        require(item.get('namespace') == 'codex_app' and item.get('name') == 'automation_update'
                and isinstance(output, dict) and output.get('truncated') is False
                and isinstance(output.get('text'), str), 'HEARTBEAT_TOOL_OUTPUT_UNSUPPORTED')
        return output['text']
    content = item.get('content')
    require(isinstance(content, list) and len(content) == 1 and content[0].get('type') == 'text'
            and isinstance(content[0].get('text'), str), 'NATIVE_INPUT_UNSUPPORTED')
    return content[0]['text']


def same_content(left, right):
    return (type(left['bytes']) is type(right['bytes']) is int
            and left['bytes'] == right['bytes'] and left['sha256'] == right['sha256'])


def wait_snapshot(root, record_ref, kind, c, outcome, now):
    record = json.loads(reference(root, record_ref))
    require(record['schema'] == 'delivery.wait-premises.v1' and record['kind'] == kind
            and record['binding'] == c['binding'] and record['obligation'] == c['obligation']
            and record['outcome_ref'] == outcome, 'WAIT_PREMISES_SCOPE_MISMATCH')
    observed = stamp(record['observed_utc'])
    require(observed <= now < stamp(record['expires_utc']), 'WAIT_PREMISES_OUTSIDE_VALIDITY')
    reference(root, record['source_ref'])
    slots = record['slots']
    require(isinstance(slots, dict) and 0 < len(slots) <= 32, 'WAIT_PREMISES_SLOTS_REQUIRED')
    for name, slot in slots.items():
        require(name.strip() == name and name and slot['state'] in ('accepted', 'absent', 'refused', 'unknown'),
                'WAIT_PREMISE_INVALID')
        reference(root, slot['source_ref'])
    return observed, slots


def compare_wait_basis(root, c, now):
    """Check exact tracked facts and scope. The PM still judges their implications."""
    prior_ref = c['basis_ref']
    task_ref = c['review']['current_task_ref']
    task = json.loads(reference(root, task_ref))
    require(task['schema'] == 'delivery.current-task.v1' and task['binding'] == c['binding']
            and task['obligation'] == c['obligation'] and task['status'] in ('active', 'waiting')
            and task['outcome_status'] == 'open', 'WAIT_CURRENT_OUTCOME_NOT_ESTABLISHED')
    require(task['wait_basis_ref'] == prior_ref, 'WAIT_NOT_ACTUAL_PRIOR_BASIS')
    task_observed = stamp(task['observed_utc'])
    require(task_observed <= now < stamp(task['expires_utc']), 'WAIT_TASK_OUTSIDE_VALIDITY')
    reference(root, task['source_ref'])
    outcome = task['outcome_ref']
    reference(root, outcome)
    current_ref = task['accepted_evidence_ref']
    before_time, before = wait_snapshot(root, prior_ref, 'prior_wait', c, outcome, now)
    after_time, after = wait_snapshot(root, current_ref, 'current_accepted', c, outcome, now)
    require(before_time <= after_time <= task_observed, 'WAIT_COMPARISON_ORDER_MISMATCH')
    require((now - after_time).total_seconds() <= c['native']['max_age_seconds'],
            'WAIT_CURRENT_OBSERVATION_STALE')
    require(before.keys() <= after.keys(), 'WAIT_PREMISE_COVERAGE_MISSING')
    changed = []
    for name, new in sorted(after.items()):
        old = before.get(name)
        if old is None or old['state'] != new['state'] or not same_content(old['source_ref'], new['source_ref']):
            changed.append(name)
    return {'status': 'changed' if changed else 'unchanged', 'task_ref': task_ref, 'outcome_ref': outcome,
            'prior_wait_ref': prior_ref, 'current_accepted_ref': current_ref,
            'checked_slots': sorted(after), 'changed_slots': changed}


def check_project_wait(root, c, now, action, target, reason):
    if c['review'].get('wait_scope') == 'branch':
        branch = c['review'].get('branch')
        require(isinstance(branch, str) and bool(branch.strip()), 'WAIT_BRANCH_REQUIRED')
        if action == 'BOUNDED_WAIT':
            return 'BRANCH_WAIT', target, 'Wait only on the named branch; assess the remaining outcome separately', {'branch': branch}
        return action, target, reason, {'branch': branch}
    try:
        require(c['review'].get('wait_scope', 'project') == 'project', 'WAIT_SCOPE_INVALID')
        basis = compare_wait_basis(root, c, now)
    except (Invalid, KeyError, TypeError, ValueError, OSError, AttributeError) as ex:
        return 'WAIT_BASIS_UNVERIFIED', None, 'Read the unfinished outcome and reconcile exact wait premises before project-wide waiting', {
            'status': 'unverified', 'reason': str(ex) if isinstance(ex, Invalid) else type(ex).__name__}
    if basis['changed_slots']:
        return 'REASSESS_REVIEW', None, 'Tracked evidence changed; PM judges relevance and the smallest authorized next step', basis
    if action == 'SCOPE_UNRESOLVED':
        try:
            disposition_ref = c['review']['wait_disposition_ref']
            disposition = strict_record(reference(root, disposition_ref))
            require(disposition['schema'] == 'delivery.wait-disposition.v1'
                    and disposition['binding'] == c['binding']
                    and disposition['obligation'] == c['obligation']
                    and disposition['owner'] == c['binding']['pm']
                    and all(disposition[k] == basis[k] for k in ('outcome_ref', 'prior_wait_ref', 'current_accepted_ref'))
                    and now < stamp(disposition['valid_until_utc']), 'WAIT_DISPOSITION_SCOPE_MISMATCH')
            choice = disposition['choice']
            require(choice in ('qualified_wait', 'scope_unresolved', 'capability_unsatisfied')
                    and all(isinstance(disposition[k], str) and disposition[k].strip()
                            for k in ('reason', 'resume_condition')), 'WAIT_DISPOSITION_INCOMPLETE')
            reference(root, disposition['comparison_ref'])
            if choice == 'qualified_wait':
                require(c['review']['state'] == 'sufficient' and c['review']['applicable'] is True
                        and c['review']['material_gap'] is False, 'WAIT_COVERAGE_UNRESOLVED')
        except (Invalid, KeyError, TypeError, ValueError, OSError, AttributeError) as ex:
            return 'SCOPE_UNRESOLVED', None, 'No current, scoped owner disposition establishes a wait', {
                **basis, 'disposition_issue': str(ex) if isinstance(ex, Invalid) else type(ex).__name__}
        return choice.upper(), None, 'Supplied PM disposition; review comparison and unresolved scope separately', {
            **basis, 'disposition_ref': disposition_ref}
    return action, target, reason, basis


def scoped_action(root, c, e, now):
    """Validate a local lane without clearing or reviving the original effect."""
    scope_ref = c['runtime'].get('scope_ref')
    if scope_ref is None:
        require('scope_action' not in e, 'LOCAL_SCOPE_REFERENCE_REQUIRED')
        return None
    scope = strict_record(reference(root, scope_ref))
    require(scope['schema'] == 'delivery.continuation-scope.v1'
            and scope['binding'] == c['binding'] and scope['obligation'] == c['obligation']
            and c['caller'] == c['target_role'] == 'pm' and scope['owner'] == c['binding']['pm']
            and scope['authority_ref'] == c['authority']['source_ref']
            and scope['action'] == e.get('scope_action')
            and now < stamp(scope['valid_until_utc']), 'LOCAL_SCOPE_BINDING_MISMATCH')
    require(scope['action'] in ('observe', 'settle_original', 'consume_result', 'assess_scope'),
            'LOCAL_SCOPE_ACTION_UNSUPPORTED')
    for key in ('authority_ref', 'outcome_ref', 'basis_ref'):
        reference(root, scope[key])
    effects = scope['effects']
    original = c['runtime']['effect']
    require(isinstance(effects, dict) and original['key'] in effects, 'ORIGINAL_EFFECT_NOT_PRESERVED')
    for key, effect in effects.items():
        require(key and effect['key'] == key and effect['state'] in ('clear', 'refused', 'unknown'),
                'LOCAL_SCOPE_EFFECT_INVALID')
        reference(root, effect['evidence_ref'])
    require(json.dumps(effects[original['key']], sort_keys=True, allow_nan=False)
            == json.dumps(original, sort_keys=True, allow_nan=False), 'ORIGINAL_EFFECT_NOT_PRESERVED')
    dependencies = scope['dependencies']
    require(isinstance(dependencies, list) and all(isinstance(key, str) and key in effects for key in dependencies),
            'LOCAL_SCOPE_DEPENDENCIES_UNRESOLVED')
    if scope['action'] == 'settle_original':
        require(dependencies == [original['key']], 'ORIGINAL_SETTLEMENT_KEY_REQUIRED')
    if scope['action'] == 'consume_result':
        require(c['review']['state'] == 'ready' and scope['result_ref'] == c['review']['result_ref'],
                'LOCAL_SCOPE_RESULT_MISMATCH')
        reference(root, scope['result_ref'])
    if scope['action'] == 'assess_scope':
        require(scope['outcome_ref'] == strict_record(reference(
            root, c['review']['current_task_ref']))['outcome_ref'], 'LOCAL_SCOPE_OUTCOME_MISMATCH')
    held = {key: effects[key]['state'] for key in dependencies if effects[key]['state'] != 'clear'}
    return {'action': scope['action'], 'scope_ref': scope_ref, 'outcome_ref': scope['outcome_ref'],
            'dependencies': dependencies, 'held_dependencies': held}


def handoff_identity(c, body, result):
    binding = c['binding']
    value = {'schema': 'delivery.handoff.v1', 'binding': binding, 'obligation': c['obligation'],
             'source': binding['architect'], 'target': binding['pm'],
             'body_sha256': body['sha256'], 'result_sha256': result['sha256']}
    return {**value, 'key': digest(json.dumps(value, sort_keys=True).encode())}


def callback_identity(root, c, e):
    rt = c['runtime']
    attempt_ref = rt['callback_attempt_ref']
    attempt = json.loads(reference(root, attempt_ref))
    body = rt['callback_prompt_ref']
    result = c['review']['result_ref']
    require(c['review']['state'] == 'ready' and attempt['action'] == 'RESUME_PM',
            'CALLBACK_ATTEMPT_REQUIRED')
    expected = reference(root, body).decode('utf-8')
    reference(root, result)
    delivery = handoff_identity(c, body, result)
    require(attempt['delivery'] == delivery and attempt['target'] == delivery['target']
            and isinstance(attempt['sender_turn_id'], str) and bool(attempt['sender_turn_id'])
            and same_content(attempt['dispatch_ref'], body), 'CALLBACK_ATTEMPT_MISMATCH')
    sender = json.loads(reference(root, attempt['sender_ref']))
    native_turn(sender['source'], delivery['source'], attempt['sender_turn_id'])
    require(0 <= (stamp(attempt['checked_utc'])-stamp(sender['observed_utc'])).total_seconds() <= 300,
            'CALLBACK_SENDER_NOT_CURRENT')
    doc = json.loads(reference(root, e['native_callback_ref']))
    turn = current_native_turn(doc, c, e, delivery['target'])
    inputs = [i for i in turn['items'] if i.get('type') in ('userMessage', 'functionCallOutput')]
    require(len(inputs) == 1, 'CALLBACK_MIXED_OR_MISSING_INPUT')
    item = inputs[0]
    require(isinstance(e['event_id'], str) and e['event_id'] and item.get('id') == e['event_id'],
            'CALLBACK_INPUT_ID_MISMATCH')
    if item['type'] == 'functionCallOutput':
        out = item.get('output', {})
        require(item.get('name') == 'send_message_to_thread' and item.get('namespace') == 'codex_app'
                and out.get('truncated') is False, 'CALLBACK_TOOL_OUTPUT_UNSUPPORTED')
        message = out.get('text')
    else:
        parts = item.get('content')
        require(isinstance(parts, list) and len(parts) == 1 and parts[0].get('type') == 'text',
                'CALLBACK_USER_INPUT_UNSUPPORTED')
        message = parts[0].get('text')
    matched = DELEGATION.fullmatch(message) if isinstance(message, str) else None
    require(matched is not None and matched[1] == delivery['source']['thread_id'],
            'CALLBACK_SOURCE_NOT_VERIFIED')
    require(matched[2] == expected, 'CALLBACK_BODY_MISMATCH')
    return {'delivery_key': delivery['key'], 'input_id': item['id'], 'input_type': item['type'],
            'turn_id': turn['id'], 'source': delivery['source'], 'target': delivery['target'],
            'result_sha256': delivery['result_sha256'], 'attempt_ref': attempt_ref,
            'native_ref': e['native_callback_ref']}


def returning_delivery(root, c, now):
    rt = c['runtime']
    source = c['binding']['architect']
    recorded = json.loads(reference(root, rt['callback_sender_ref']))
    require(c['caller'] == 'architect' and c['review']['state'] == 'ready'
            and recorded['source']['thread']['status']['type'] == 'active'
            and 0 <= (now-stamp(recorded['observed_utc'])).total_seconds() <= 300,
            'CALLBACK_SENDER_NOT_CURRENT')
    turn_id = c['caller_turn']
    native_turn(recorded['source'], source, turn_id)
    body, result = c['dispatch_ref'], c['review']['result_ref']
    prompt = reference(root, body).decode('utf-8')
    reference(root, result)
    require(c['binding']['generation'] in prompt, 'CALLBACK_GENERATION_NOT_PINNED')
    return handoff_identity(c, body, result), turn_id


def enrolled_since(raw, binding, schedule, first, second, count):
    """Use verified configuration for early delivery; preserve the legacy floor otherwise."""
    try:
        witness = json.loads(raw)
    except (ValueError, UnicodeError):
        return first
    if not isinstance(witness, dict) or witness.get('action') != 'ENROLLMENT_CONFIG_VERIFIED':
        return first
    configured = witness['configuration']
    expected = configured['expected_utc']
    require(witness['binding'] == binding and configured['id'] == schedule['id']
            and configured['target'] == schedule['target']
            and configured['prompt_sha256'] == schedule['prompt_ref']['sha256']
            and configured['recurrence_count'] == count and len(expected) == count
            and all(stamp(slot) == first + index * (second-first) for index, slot in enumerate(expected)),
            'HEARTBEAT_ENROLLMENT_MISMATCH')
    created = stamp(configured['created_at_utc'])
    require(created < first, 'HEARTBEAT_ENROLLMENT_TIME_INVALID')
    return created


def finite_slot_count(first, end):
    require(first < end, 'HEARTBEAT_WINDOW')
    return 1 + (end - first - dt.timedelta(microseconds=1)) // dt.timedelta(minutes=30)


def heartbeat(root, c, e, now):
    """Map actual supported thread/turn/input evidence, not presumed host fields."""
    require(e['origin'] == 'heartbeat' and c['caller'] == c['target_role'] == 'pm',
            'HEARTBEAT_OWNER_REQUIRED')
    schedule = c['runtime']['schedule']
    target = schedule['target']
    require(target == c['binding']['pm'] and target['host_id'] == 'local',
            'HEARTBEAT_TARGET_UNSUPPORTED')
    witness = reference(root, schedule['evidence_ref'])
    first, second = (stamp(schedule[k]) for k in ('first_utc', 'second_utc'))
    end = stamp(c['expires_utc'])
    interval = dt.timedelta(minutes=30)
    if 'count' in schedule:
        count = schedule['count']
    else:
        try:
            configured = json.loads(witness)
        except (ValueError, UnicodeError):
            configured = None
        count = (configured['configuration']['recurrence_count']
                 if isinstance(configured, dict) and configured.get('action') == 'ENROLLMENT_CONFIG_VERIFIED'
                 else 2)
    require(second-first == interval and end <= stamp(c['authority']['deadline_utc']),
            'HEARTBEAT_WINDOW')
    require(type(count) is int and 2 <= count <= finite_slot_count(first, end), 'HEARTBEAT_COUNT')
    last = first + (count-1)*interval
    prompt = reference(root, schedule['prompt_ref']).decode('utf-8').strip()
    require(prompt and c['binding']['generation'] in prompt, 'HEARTBEAT_GENERATION_NOT_PINNED')
    parsed = HEARTBEAT.fullmatch(native_input(root,c,e,target,e['native_heartbeat_ref']))
    require(parsed is not None, 'HEARTBEAT_NATIVE_INPUT_UNSUPPORTED')
    automation, source_time, instructions = parsed.groups()
    require(automation.strip() == schedule['id'] and instructions.strip() == prompt,
            'HEARTBEAT_ID_OR_PROMPT_MISMATCH')
    observed = stamp(source_time.strip())
    enrolled = enrolled_since(witness, c['binding'], schedule, first, second, count)
    require(enrolled <= observed <= now < end, 'HEARTBEAT_OUTSIDE_WINDOW')
    return {'automation_id': schedule['id'], 'input_message_id': e['event_id'],
            'turn_id': e['native_turn_id'], 'observed_utc': observed.isoformat(),
            'expected_first_utc': first.isoformat(), 'source_before_expected_first': observed < first,
            'source_time_bucket': max(1,min(count,1+(observed-first)//interval)),
            'limitation': 'Native input binding does not prove separate product work is absent.'}


def product_idle(root, c, now):
    """The fixed scoped observation must agree with the caller's normalized flag."""
    native = c['native']
    if native.get('product_work_inflight') is not False:
        return False
    try:
        proof = json.loads(reference(root,native['product_state_ref']))
        age = (now-stamp(proof['observed_utc'])).total_seconds()
        if (proof['schema'] != 'delivery.product-state.v1' or proof['binding'] != c['binding']
                or not (0 <= age <= 300) or proof['product_work_inflight'] is not False
                or proof['stopped'] is not False or proof['pending_effect'] is not False):
            return False
        reference(root,proof['source_ref'])
    except (Invalid,KeyError,TypeError,ValueError,OSError,AttributeError):
        return False
    return True


def project_activity(root, c, e, now):
    targets = c['runtime'].get('activity_targets')
    if targets is None or e['kind'] != 'tick':
        return None
    require(isinstance(targets, list) and targets and all(identity(x) for x in targets)
            and len({(x['thread_id'], x['host_id']) for x in targets}) == len(targets),
            'ACTIVITY_TARGETS_REQUIRED')
    policy = strict_record(reference(root, c['runtime']['activity_policy_ref']))
    require(policy['binding'] == c['binding'] and policy['targets'] == targets,
            'ACTIVITY_GROUP_NOT_CURRENT')
    reference(root, policy['source_ref'])
    record = strict_record(reference(root, e['activity_review_ref']))
    require(record['binding'] == c['binding']
            and 0 <= (now - stamp(record['observed_utc'])).total_seconds() <= 300,
            'ACTIVITY_REVIEW_NOT_CURRENT')
    observations = record['observations']
    require(isinstance(observations, list) and len(observations) == len(targets), 'ACTIVITY_COVERAGE_MISSING')
    checked = []
    for target in targets:
        rows = [row for row in observations if row.get('target') == target]
        require(len(rows) == 1, 'ACTIVITY_TARGET_MISMATCH')
        row = rows[0]
        native = strict_record(reference(root, row['native_ref']))
        require(native['thread']['id'] == target['thread_id']
                and native['thread']['hostId'] == target['host_id'] and native['turns'],
                'ACTIVITY_NATIVE_TARGET_MISMATCH')
        turn = native['turns'][0]
        actions = [item for item in turn['items'] if item.get('type') in ('commandExecution', 'mcpToolCall')]
        latest = actions[-1]['id'] if actions else None
        require(row['latest_action_id'] == latest and row['judgment'] in ('working', 'stopped', 'uncertain')
                and isinstance(row['reason'], str) and bool(row['reason'].strip()), 'ACTIVITY_ACTION_NOT_REVIEWED')
        require(row['judgment'] != 'working' or (actions and row['artifact_refs']),
                'ACTIVITY_LABEL_ALONE_INSUFFICIENT')
        require(isinstance(row['artifact_refs'], list), 'ACTIVITY_ARTIFACTS_REQUIRED')
        for artifact in row['artifact_refs']:
            reference(root, artifact)
        checked.append({'target': target, 'turn_id': turn['id'], 'latest_action_id': latest,
                        'judgment': row['judgment'], 'reason': row['reason'],
                        'native_ref': row['native_ref'], 'artifact_refs': row['artifact_refs']})
    return checked


def runtime_evidence(root, c, e, now):
    runtime = c.get('runtime')
    if runtime is None:
        require(e.get('origin') != 'heartbeat', 'HEARTBEAT_ENROLLMENT_REQUIRED')
        require('scope_action' not in e, 'LOCAL_SCOPE_REFERENCE_REQUIRED')
        return None
    require(runtime['schema'] == 'delivery.runtime.v1', 'RUNTIME_SCHEMA')
    effect = runtime['effect']
    require(effect['state'] in ('clear', 'refused', 'unknown')
            and isinstance(effect['key'], str) and effect['key'], 'EFFECT_DISPOSITION_REQUIRED')
    reference(root, effect['evidence_ref'])
    budget = runtime['budget']
    require(isinstance(budget['unit'], str) and budget['unit'], 'COST_UNIT_REQUIRED')
    reference(root, budget['estimate_ref'])
    limit = Decimal(str(budget['strict_limit_usd']))
    require(limit.is_finite() and limit > 0, 'COST_LIMIT_INVALID')
    projected = budget['complete_forecast_usd']
    forecast = Decimal(str(projected)) if projected is not None else None
    require(forecast is None or (forecast.is_finite() and forecast >= 0), 'COST_FORECAST_INVALID')
    cost = 'unknown' if forecast is None else 'within' if forecast < limit else 'exhausted'
    observed = None
    admission = None
    callback = None
    recovery = None
    if e.get('origin')=='context_recovery':
        require(e['kind']=='resume' and c['caller']==c['target_role']=='pm',
                'RECOVERY_OWNER_REQUIRED')
        anchor = json.loads(reference(root,runtime['current_recovery_ref']))
        require(anchor['schema']=='delivery.context-recovery.v1'
                and anchor['binding']==c['binding'] and anchor['obligation']==c['obligation'],
                'RECOVERY_BINDING_MISMATCH')
        task = json.loads(reference(root,anchor['current_task_ref']))
        require(task['schema']=='delivery.current-task.v1' and task['binding']==c['binding']
                and task['obligation']==c['obligation'] and task['status'] in ('active','waiting'),
                'RECOVERY_TASK_IS_NOT_CURRENT')
        reference(root,task['source_ref'])
        require(isinstance(anchor['pending_refs'],list),'RECOVERY_PENDING_RECORD_REQUIRED')
        for pending in anchor['pending_refs']:
            reference(root,pending)
        recovery = {'current_task_ref':anchor['current_task_ref'],'pending_refs':anchor['pending_refs']}
    if e['kind'] == 'tick':
        require(e.get('origin') == 'heartbeat', 'HEARTBEAT_ORIGIN_REQUIRED')
        observed = heartbeat(root,c,e,now)
        admission = observed['input_message_id']
    elif e['kind']=='resume' and not recovery and c['caller']==c['target_role']=='pm' and c['native']['state']=='running':
        require(e.get('origin')=='architect_callback','CALLBACK_SOURCE_REQUIRED')
        callback = callback_identity(root, c, e)
        admission = callback['input_id']
    idle = product_idle(root,c,now) if admission else False
    return {'effect_state':effect['state'], 'effect_key':effect['key'],
            'cost_status':cost,'cost_unit':budget['unit'],'heartbeat':observed,
            'admission':admission,'callback':callback,'independent_product_idle_supported':idle,'recovery':recovery,
            'scoped_local': scoped_action(root, c, e, now), 'project_activity': project_activity(root, c, e, now)}


def decide(c, e, now, runtime=None):
    """Classify supplied current evidence; does not authenticate it or grant effects."""
    require(c['schema'] == 'delivery.continuation.v1', 'CONTROL_SCHEMA')
    b = c['binding']
    require(set(b) == set(BINDING), 'BINDING_FIELDS')
    require(all(isinstance(b[k],str) and b[k] for k in ('project','round','release','generation')), 'BINDING_VALUE')
    require(identity(b['pm']) and identity(b['architect']), 'ORIGINAL_ROLES_REQUIRED')
    require(c['caller'] in ('pm','architect','host'), 'CALLER_UNKNOWN')
    require(e['kind'] in ('before_pause','architect_result','tick','resume'), 'EVENT_KIND')
    # Compare BEFORE interpreting historical state or opening event-supplied artifacts.
    if e['binding'] != b or b['release'] != VERSION:
        return 'STALE_EVENT', None, 'No role load, dispatch or current-round mutation'
    require(c['target_role'] in ('pm','architect'), 'TARGET_ROLE')
    target = b[c['target_role']]
    require(e['target'] == target, 'TARGET_MISMATCH')
    require(isinstance(c['obligation'],str) and c['obligation'], 'OBLIGATION_REQUIRED')
    a = c['authority']
    end = stamp(a['deadline_utc'])
    require(stamp(a['stop_external_utc']) <= stamp(a['report_due_utc']) <= end, 'CUTOFF_ORDER')
    if a['cancelled'] is not False or now >= end or now >= stamp(c['expires_utc']):
        return 'CLOSEOUT_ONLY', None, 'No product revival; reconcile and settle only with existing authority'
    if runtime and runtime.get('recovery'):
        if runtime['effect_state'] == 'refused':
            return 'EFFECT_REFUSED', None, 'Current recovery keeps the original refused effect stopped'
        if runtime['effect_state'] == 'unknown':
            return 'RECONCILE_ORIGINAL', None, 'Current recovery preserves the original unknown effect'
        return 'CURRENT_BINDING_REVALIDATED', None, 'Read the current task and reconcile pending evidence before any action or report'
    n = c['native']
    age = (now - stamp(n['observed_utc'])).total_seconds()
    require(isinstance(n['max_age_seconds'],int) and 0 < n['max_age_seconds'] <= 300, 'FRESHNESS_BOUND')
    if age < 0 or age > n['max_age_seconds'] or n['state'] == 'unknown':
        return 'OBSERVE_ONLY', target, 'Current target state is unproved'
    require(n['state'] in ('running','completed','failed'), 'NATIVE_STATE')
    scoped = runtime.get('scoped_local') if runtime else None
    if runtime and runtime['effect_state'] != 'clear' and not scoped:
        if runtime['effect_state'] == 'refused':
            return 'EFFECT_REFUSED', target, 'Keep the original refused effect stopped across later administrative turns'
        return 'RECONCILE_ORIGINAL', target, 'Reconcile the original unknown effect'
    if n['state']=='failed' and n.get('failure_reconciled') is not True:
        return 'RECONCILE_ORIGINAL', target, 'Failure cause/user interruption and pending effects must be reconciled first'
    admitted = runtime['admission'] if runtime else n.get('admitted_event_id')
    self_turn = (c['caller']=='pm' and c['target_role']=='pm' and e['kind'] in ('resume','tick')
                 and isinstance(c.get('caller_turn'),str) and bool(c['caller_turn'])
                 and n.get('turn_id')==c['caller_turn']
                 and isinstance(e.get('event_id'),str) and bool(e['event_id'])
                 and admitted==e['event_id']
                 and (runtime['independent_product_idle_supported'] if runtime else n.get('product_work_inflight') is False))
    if n['state'] == 'running' and not self_turn:
        return 'OBSERVE_ONLY', target, 'Do not steer, interrupt or enqueue a second obligation'
    if scoped:
        local = scoped['action']
        if local == 'settle_original':
            return 'RECONCILE_ORIGINAL', None, 'Read the original operation only; no replay or new effects'
        if scoped['held_dependencies']:
            held = scoped['held_dependencies'].values()
            blocked = 'EFFECT_REFUSED' if 'refused' in held else 'RECONCILE_ORIGINAL'
            return blocked, None, 'This selected local action depends on a held effect'
        if local == 'observe':
            return 'OBSERVE_ONLY', None, 'Inspect the authorized scope without changing any effect'
        if c['finished'] is True or now >= stamp(a['report_due_utc']):
            return 'REPORT_DUE', None, 'Settle the scoped obligation without resuming product work'
        if a.get('not_before_utc') is not None and now < stamp(a['not_before_utc']):
            return 'WAIT_FOR_AUTHORITY', None, 'The actual scope authority has not opened'
        if local == 'consume_result':
            return 'CONSUME_REVIEW', None, 'Disposition the fixed result only; the original held effect remains held'
        return 'SCOPE_UNRESOLVED', None, 'Check the current scope basis and owner disposition without dispatch'
    if c['send_state'] != 'none' or c['pending_effect'] is not False:
        return 'RECONCILE_ORIGINAL', target, 'Pending/unknown send or effect; no retry or conflicting successor'
    if c['finished'] is True:
        return 'CLOSEOUT_ONLY', None, 'Stop exact owned supervision; verify queued and in-flight state'
    if now >= stamp(a['report_due_utc']):
        return 'REPORT_DUE', None, 'Handle due report and settlement first; existing action bounds remain'
    if a.get('not_before_utc') is not None and now < stamp(a['not_before_utc']):
        return 'WAIT_FOR_AUTHORITY', None, 'Observe the native input; the actual authority has not opened for action'
    review = c['review']
    if runtime and review['state']=='ready' and c['caller']=='pm' and c['target_role']=='pm':
        return 'CONSUME_REVIEW', None, 'Read and disposition the fixed result; this authorizes no new effects'
    if now >= stamp(a['stop_external_utc']):
        return 'ASSESS_LOCAL_ONLY', None, 'No new external effect; prepare bounded closeout'
    if n['send_supported'] is not True and not (runtime and self_turn):
        return 'CAPABILITY_GAP', target, 'Supported original-target continuation is unproved'
    cost = runtime['cost_status'] if runtime else c['cost_status']
    require(cost in ('within','exhausted','unknown'), 'COST_STATUS')
    if cost != 'within':
        return 'COST_RECONCILIATION', None, 'Check the complete applicable cost of this work unit'
    require(all(isinstance(review[k],bool) for k in ('applicable','challenge_used','material_gap')), 'REVIEW_JUDGMENT_REQUIRED')
    require(review['state'] in ('needed','pending','ready','sufficient','unavailable'), 'REVIEW_STATE')
    if review['state'] == 'pending':
        return 'OBSERVE_ONLY', b['architect'], 'Reconcile appointed review; no duplicate'
    if review['state'] == 'ready':
        return ('CONSUME_REVIEW', None, 'PM must read and disposition fixed findings') if c['caller']=='pm' else ('RESUME_PM', b['pm'], 'Deliver fixed result for actual PM disposition')
    if review['state']=='sufficient' and review['material_gap'] is True:
        return 'REASSESS_REVIEW', None, 'New coverage gap contradicts cached sufficiency; PM must disposition it'
    if review['state'] == 'sufficient' and review['applicable'] is True:
        return 'BOUNDED_WAIT', None, 'Preserve factual wait and due obligations; no invented work'
    if review['state'] == 'unavailable':
        return 'CAPABILITY_GAP', b['architect'], 'Disclose independent review gap; no substitute identity'
    if c['caller']=='pm' and c['target_role']=='pm':
        return 'ASSESS_NEXT', None, 'PM judges next work; obtain current Architect observation before any handoff'
    if c['caller'] == 'architect':
        return 'NO_RESULT_YET', None, 'Finish bounded analysis; no answerless ping-pong'
    if c['caller'] == 'host':
        return 'RESUME_PM', b['pm'], 'PM reconciles current obligation before selecting work'
    if review['challenge_used'] is True and review['material_gap'] is not True:
        return 'BOUNDED_WAIT', None, 'No repeated unchanged challenge; retain unresolved coverage and due obligations'
    return 'REQUEST_ARCHITECT', b['architect'], 'Bounded comparison: actionable next step or justified wait'

def enrollment_arguments(root, c, anchor):
    """Produce a finite local request and expected slots, with no native action."""
    binding = c['binding']
    target = binding['pm']
    authority = c['authority']
    require(c['schema'] == 'delivery.enrollment.v1' and binding['release'] == VERSION,
            'ENROLLMENT_RELEASE_OR_SCHEMA')
    require(identity(target) and target['host_id'] == 'local', 'ENROLLMENT_LOCAL_PM_REQUIRED')
    require(authority['cancelled'] is False, 'ENROLLMENT_CANCELLED')
    require(authority.get('not_before_utc') is None or anchor >= stamp(authority['not_before_utc']),
            'ENROLLMENT_BEFORE_AUTHORITY')
    reference(root, authority['source_ref'])
    interval = dt.timedelta(minutes=30)
    local = anchor.astimezone()
    first = (stamp(c['first_utc']) if 'first_utc' in c else
             (local.replace(minute=(local.minute // 30)*30, second=0, microsecond=0)
              + interval).astimezone(dt.timezone.utc))
    expiry = stamp(c['expires_utc'])
    require(expiry <= stamp(authority['deadline_utc']), 'ENROLLMENT_WINDOW')
    bound = finite_slot_count(first, expiry)
    count = c.get('count', bound)
    require(type(count) is int and 2 <= count <= bound, 'HEARTBEAT_COUNT')
    expected = [first + index * interval for index in range(count)]
    submit_by = stamp(c.get('submit_by_utc', first.isoformat()))
    require(anchor < submit_by <= first and anchor < stamp(authority['stop_external_utc'])
            and first.second == first.microsecond == 0
            and expected[-1] < expiry <= stamp(authority['deadline_utc']), 'ENROLLMENT_WINDOW')
    local = anchor.astimezone()
    local_first = first.astimezone()
    offset = local.utcoffset()
    require(all(slot.astimezone().utcoffset() == offset for slot in [*expected, expiry]),
            'ENROLLMENT_OFFSET_CHANGE')
    minute = local_first.minute % 30
    slot = local.replace(minute=minute, second=0, microsecond=0)
    while slot <= local:
        slot += interval
    require(slot.astimezone(dt.timezone.utc) == first, 'ENROLLMENT_NEXT_SLOT_MISMATCH')
    prompt = reference(root, c['prompt_ref']).decode('utf-8')
    generation = binding['generation']
    require(isinstance(generation, str) and generation and generation in prompt
            and 0 < len(prompt.encode()) <= 16384, 'HEARTBEAT_GENERATION_NOT_PINNED')
    name = c['name']
    require(isinstance(name, str) and 0 < len(name.strip()) <= 120, 'ENROLLMENT_NAME')
    arguments = {'kind': 'heartbeat', 'mode': 'create', 'destination': 'thread',
                 'targetThreadId': target['thread_id'], 'name': name, 'prompt': prompt,
                 'rrule': f'RRULE:FREQ=HOURLY;BYMINUTE={minute},{minute+30};BYSECOND=0;COUNT={count}',
                 'status': 'ACTIVE', 'notificationPolicy': 'failed_runs_only'}
    return arguments, [slot.isoformat() for slot in expected], local.strftime('%z')


def enrollment_readback(root, c, evidence, now):
    """Verify the supported tool receipt and persisted configuration after create."""
    create, view = evidence['create'], evidence['view']
    require(create['isError'] is False and view['isError'] is False, 'ENROLLMENT_TOOL_RESULT_UNVERIFIED')
    messages = [json.loads(item['text']) for item in create['content']
                if item['type'] == 'text' and item['text'].startswith('{')]
    require(len(messages) == 1 and messages[0].get('mode') == 'create'
            and messages[0].get('status') == 'ACTIVE', 'ENROLLMENT_CREATE_RECEIPT')
    job_id = messages[0]['automationId']
    require(isinstance(job_id, str) and job_id and evidence['view_id'] == job_id,
            'ENROLLMENT_ID_MISMATCH')
    try:
        import tomllib
    except ImportError as error:
        raise Invalid('ENROLLMENT_TOML_READER_UNAVAILABLE') from error
    config = tomllib.loads(reference(root, evidence['config_ref']).decode('utf-8'))
    require(type(config['created_at']) is int, 'ENROLLMENT_CREATED_AT')
    created = dt.datetime.fromtimestamp(config['created_at'] / 1000, dt.timezone.utc)
    arguments, expected, offset = enrollment_arguments(root, c, created)
    require(stamp(evidence['intent_utc']) <= created <= now < stamp(expected[0]),
            'ENROLLMENT_READBACK_WINDOW')
    require(evidence['actual_create_arguments'] == arguments, 'ENROLLMENT_ACTUAL_ARGUMENTS_MISMATCH')
    required = {'id': job_id, 'kind': arguments['kind'], 'name': arguments['name'],
                'target_thread_id': arguments['targetThreadId'], 'prompt': arguments['prompt'],
                'rrule': arguments['rrule'], 'status': arguments['status'],
                'notification_policy': arguments['notificationPolicy']}
    require(all(config.get(k) == v for k, v in required.items()), 'ENROLLMENT_PERSISTED_CONFIG_MISMATCH')
    return {'id': job_id, 'target': c['binding']['pm'], 'created_at_utc': created.isoformat(),
            'expected_utc': expected, 'local_timezone_offset': offset, 'recurrence_count': len(expected),
            'prompt_sha256': c['prompt_ref']['sha256'], 'config_ref': evidence['config_ref'],
            'observed_natural_events': []}


def transport_state(root, record, delivery):
    if 'transport_ref' not in record:
        return ('submission_unknown' if record.get('legacy') is True else 'submitting'), None
    saved = json.loads(reference(root, record['transport_ref']))
    if record.get('legacy') is True:
        # Historical reports are settlement evidence only; never grant a replay.
        raw = saved.get('response', saved.get('rawReceipt', saved))
        return 'submission_unknown', raw.get('operationId')
    sent = saved.get('result', saved)
    require(same_content(sent['attempt_ref'], record['attempt_ref'])
            and sent['delivery'] == delivery, 'HANDOFF_TRANSPORT_BINDING')
    if sent.get('native_send_called') is not True:
        return 'submission_unknown', None
    raw = sent.get('native_return') or {}
    content = raw.get('content', [])
    if sent.get('state') == 'ORIGINAL_ROLE_RESUME_REFUSED':
        return 'refused', raw.get('operationId')
    if raw.get('isError') is False:
        messages = [json.loads(item['text']) for item in content
                    if item.get('type') == 'text' and item.get('text', '').startswith('{')]
        if len(messages) == 1 and messages[0].get('threadId') == delivery['target']['thread_id']:
            return 'transport_returned', messages[0].get('operationId')
    return 'submission_unknown', raw.get('operationId')


def owner_announced_receipt(root, announcement, receipt, producer, owner, key):
    """Use a supported owner-originated publication of the exact fixed receipt path."""
    require(identity(announcement['observer']), 'HANDOFF_ANNOUNCEMENT_OBSERVER')
    doc = json.loads(reference(root, announcement['native_ref']))
    turn = native_turn(doc, announcement['observer'], announcement['turn_id'], active=False)
    matches = [item for item in turn['items'] if item.get('id') == announcement['item_id']]
    require(len(matches) == 1, 'HANDOFF_ANNOUNCEMENT_ITEM')
    item = matches[0]
    out = item.get('output', {})
    require(item.get('type') == 'functionCallOutput' and item.get('name') == 'send_message_to_thread'
            and item.get('namespace') == 'codex_app' and out.get('truncated') is False,
            'HANDOFF_ANNOUNCEMENT_INPUT')
    message = DELEGATION.fullmatch(out.get('text', ''))
    require(message is not None and message[1] == owner['thread_id'], 'HANDOFF_ANNOUNCEMENT_SOURCE')
    expected = re.escape(str(path(root, receipt['path'])))
    require(re.search(expected+r"(?=$|[\s\u3002\uff1b\uff0c\u3001\uff09)\]>])", message[2])
            and producer['currentOfficialTurnId'] in message[2], 'HANDOFF_ANNOUNCEMENT_SCOPE')
    lines = message[2].splitlines()
    declared_hashes = [line.removeprefix('receipt_sha256=') for line in lines if line.startswith('receipt_sha256=')]
    declared_sizes = [line.removeprefix('receipt_bytes=') for line in lines if line.startswith('receipt_bytes=')]
    require(declared_hashes in ([], [receipt['sha256']]) and declared_sizes in ([], [str(receipt['bytes'])]),
            'HANDOFF_ANNOUNCEMENT_RECEIPT_MISMATCH')
    return bool(declared_hashes) or f"Delivery receipt {key} {receipt['sha256']} external_audit_read" in lines


def external_result_read(root, record, delivery):
    rf = record['external_read_ref']
    receipt = json.loads(reference(root, rf))
    require(receipt['schema'] == 'delivery-management.actual-fixed-result-read.v1',
            'HANDOFF_EXTERNAL_SCHEMA')
    producer = receipt['producer']
    target, source = delivery['target'], delivery['source']
    require(producer['threadId'] == target['thread_id'] and producer['hostId'] == target['host_id']
            and producer['taskSource'] == 'external authorized continuation, not a native return',
            'HANDOFF_EXTERNAL_PRODUCER')
    matches = [entry for entry in receipt['reads'] if entry.get('deliveryKey') == delivery['key']]
    require(len(matches) == 1, 'HANDOFF_EXTERNAL_KEY')
    observed = matches[0]
    body = observed.get('bodySha256') or observed['body']['sha256']
    require(observed['sourceSenderThread'] == source['thread_id']
            and same_content(observed['intent'], record['attempt_ref'])
            and body == delivery['body_sha256']
            and same_content(observed['fixedResult'], record['result_ref'])
            and isinstance(observed.get('disposition'), str) and observed['disposition'].strip(),
            'HANDOFF_EXTERNAL_SCOPE_MISMATCH')
    disposition = observed.get('disposition_kind')
    require(disposition in (None, 'read', 'deferred', 'consumed'), 'HANDOFF_EXTERNAL_DISPOSITION')
    if 'external_native_ref' not in record:
        return 'external_read_recorded', 'external_audit_read_unverified_publication', disposition
    doc = json.loads(reference(root, record['external_native_ref']))
    turn = native_turn(doc, target, producer['currentOfficialTurnId'], active=False)
    line = f"Delivery receipt {delivery['key']} {rf['sha256']} external_audit_read"
    published_hash = any(item.get('type') == 'agentMessage' and line in item.get('text', '').splitlines()
                         for item in turn['items'])
    published = published_hash
    if not published and 'external_announcement' in record:
        published_hash = owner_announced_receipt(root, record['external_announcement'], rf,
                                                 producer, target, delivery['key'])
        published = True
    logical = 'consumed' if published_hash and disposition == 'consumed' else 'external_read_recorded'
    provenance = 'external_audit_read' if published else 'external_audit_read_unverified_publication'
    return logical, provenance, disposition


def read_handoff(root, record, now):
    """Read the original attempt and independent receiver evidence without changing either."""
    require(record['schema'] == 'delivery.handoff-observation.v1', 'HANDOFF_OBSERVATION_SCHEMA')
    attempt = json.loads(reference(root, record['attempt_ref']))
    result = record['result_ref']
    reference(root, result)
    if record.get('legacy') is True:
        delivery = record['delivery']
        require(attempt['key'] == delivery['key'], 'HANDOFF_LEGACY_KEY')
        args = attempt.get('arguments_except_body')
        target = attempt.get('recipient', {}).get('thread', {})
        original_target = ((args['threadId'], args['hostId']) if args else
                           (target.get('id'), target.get('hostId')))
        declared_target = delivery['target']
        body_sha = (attempt['prompt_ref']['sha256'] if 'prompt_ref' in attempt else
                    digest(attempt['prompt'].encode()))
        require(original_target == (declared_target['thread_id'], declared_target['host_id'])
                and body_sha == delivery['body_sha256']
                and ('end' not in attempt or attempt['end']['sha256'] == result['sha256']),
                'HANDOFF_LEGACY_SCOPE_MISMATCH')
    else:
        delivery = attempt['delivery']
        require(delivery['schema'] == 'delivery.handoff.v1' and attempt['action'] == 'RESUME_PM',
                'HANDOFF_INTENT_SCHEMA')
    require(identity(delivery['source']) and identity(delivery['target'])
            and delivery['result_sha256'] == result['sha256'], 'HANDOFF_RESULT_BINDING')
    transport, operation_id = transport_state(root, record, delivery)
    inbound, logical, provenance, external_disposition = 'unobserved', 'unobserved', None, None
    if 'admission_ref' in record:
        observed = json.loads(reference(root, record['admission_ref']))
        control = json.loads(reference(root, observed['control_ref']))
        event = json.loads(reference(root, observed['event_ref']))
        callback = callback_identity(root, control, event)
        require(callback == observed['runtime']['callback']
                and callback['delivery_key'] == delivery['key'] and callback['target'] == delivery['target']
                and callback['source'] == delivery['source'] and callback['result_sha256'] == result['sha256'],
                'HANDOFF_ADMISSION_SCOPE')
        inbound = 'admitted'
    if 'consumption_ref' in record:
        consumed = json.loads(reference(root, record['consumption_ref']))
        require(consumed['binding'] == delivery['binding'] and consumed['obligation'] == delivery['obligation']
                and same_content(consumed['result_ref'], result)
                and consumed['provenance'] in ('native_callback', 'natural_tick'), 'HANDOFF_CONSUMPTION_SCOPE')
        reference(root, consumed['disposition_ref'])
        provenance = consumed['provenance']
        if provenance == 'native_callback':
            require(consumed['native_admission']['delivery_key'] == delivery['key'], 'HANDOFF_CONSUMPTION_INPUT')
        logical = 'consumed'
    elif 'external_read_ref' in record:
        logical, provenance, external_disposition = external_result_read(root, record, delivery)
    expiry = attempt.get('expires_utc')
    action_window = ('not_recorded' if expiry is None else
                     'expired' if now >= stamp(expiry) else 'before_expiry')
    return {'action': 'HANDOFF_OBSERVED', 'delivery_key': delivery['key'], 'transport': transport,
            'operation_id': operation_id, 'native_inbound': inbound, 'logical': logical,
            'provenance': provenance, 'external_disposition': external_disposition,
            'action_window': action_window,
            'replay_authorized': False, 'native_sent': False}


def reconnect_update(root, control, event, now):
    """Local incident accounting only. Inputs are declared evidence, not authority."""
    c = json.loads(json.dumps(control))
    require(c['binding']['release'] == VERSION, 'RECONNECT_RELEASE_MISMATCH')
    target = c['binding'][c['target_role']]
    require(identity(target) and event['target'] == target, 'RECONNECT_TARGET_MISMATCH')
    key, eid, kind = (event[k] for k in ('incident_key', 'event_id', 'kind'))
    require(all(isinstance(v, str) and 0 < len(v) <= 256 for v in (key, eid)), 'RECONNECT_ID_REQUIRED')
    require(kind in ('unanswered', 'failed_read', 'response', 'hard_stop', 'check',
                     'reserve_alert', 'alert_result'), 'RECONNECT_EVENT_KIND')
    records = c.setdefault('reconnect_incidents', {})
    require(isinstance(records, dict), 'RECONNECT_RECORDS_REQUIRED')
    incident = records.get(key)
    if incident is None:
        require(kind in ('unanswered', 'failed_read', 'hard_stop'), 'REAL_INITIAL_FAILURE_REQUIRED')
        require(not any(r['target'] == target and r['obligation'] == c['obligation']
                        and r['phase'] in ('open', 'hard_stop') for r in records.values()),
                'OPEN_OR_HELD_INCIDENT_KEY_CHANGED')
        incident = {'target': target, 'obligation': c['obligation'], 'phase': 'open',
                    'first_unanswered_utc': None, 'failed_attempts': 0, 'failed_attempt_ids': {},
                    'last_checked_utc': None, 'next_check_utc': None, 'events': {}, 'alert': None}
        records[key] = incident
    require(incident['target'] == target and incident['obligation'] == c['obligation'],
            'RECONNECT_INCIDENT_BINDING_CHANGED')
    require(type(incident['failed_attempts']) is int
            and incident['failed_attempts'] == len(incident['failed_attempt_ids']), 'RECONNECT_COUNT_INVALID')
    fingerprint = digest(json.dumps(event, sort_keys=True).encode())
    prior = incident['events'].get(eid)
    require(prior is None or prior == fingerprint, 'RECONNECT_EVENT_CHANGED')
    duplicate = prior is not None
    duplicate_attempt = (kind == 'failed_read'
                         and event.get('attempt_id') in incident['failed_attempt_ids'])
    if not duplicate and duplicate_attempt:
        require(stamp(event['observed_utc']).isoformat()
                == incident['failed_attempt_ids'][event['attempt_id']], 'RECONNECT_ATTEMPT_CHANGED')
        reference(root, event['source_ref'])
    reserved_now = False
    if not duplicate and not duplicate_attempt and kind in ('unanswered', 'failed_read', 'response', 'hard_stop'):
        at = stamp(event['observed_utc'])
        require(at <= now, 'RECONNECT_FUTURE_OBSERVATION')
        reference(root, event['source_ref'])
        last = incident['last_checked_utc']
        require(last is None or at >= stamp(last), 'RECONNECT_STALE_OBSERVATION')
        require(incident['phase'] == 'open' or kind == 'response', 'RECONNECT_INCIDENT_ALREADY_DECIDED')
        incident['last_checked_utc'] = at.isoformat()
        incident['last_source_ref'] = event['source_ref']
        if kind == 'hard_stop':
            require(event['reason'] in ('denied', 'permission_required', 'material_risk'),
                    'RECONNECT_HARD_STOP_REASON')
            incident.update(phase='hard_stop', hard_stop_reason=event['reason'], next_check_utc=None)
        elif kind == 'response':
            require(event['response'] in ('busy', 'idle', 'receipt'), 'RECONNECT_RESPONSE_REQUIRED')
            if incident['phase'] != 'hard_stop':
                incident['phase'] = 'responsive'
                incident.setdefault('resolved_utc', at.isoformat())
            incident.update(response={'kind': event['response'],
                             'observed_utc': at.isoformat(), 'source_ref': event['source_ref'],
                             'turn_id': event.get('turn_id')}, next_check_utc=None)
        else:
            if incident['first_unanswered_utc'] is None:
                incident['first_unanswered_utc'] = at.isoformat()
            if kind == 'failed_read':
                attempt = event['attempt_id']
                require(isinstance(attempt, str) and 0 < len(attempt) <= 256,
                        'RECONNECT_ATTEMPT_ID_REQUIRED')
                require(event['reason'] in ('timeout', 'connection_unavailable', 'invalid_response'),
                        'RECONNECT_FAILED_READ_REASON')
                if attempt not in incident['failed_attempt_ids']:
                    incident['failed_attempt_ids'][attempt] = at.isoformat()
                    incident['failed_attempts'] += 1
                    if incident['failed_attempts'] == 11:
                        incident['eleventh_failure_utc'] = at.isoformat()
            delay = min(900, 30 * (2 ** min(5, max(0, incident['failed_attempts'] - 1))))
            due = min(at + dt.timedelta(seconds=delay),
                      stamp(incident['first_unanswered_utc']) + dt.timedelta(seconds=10800))
            if due <= at:
                due = at + dt.timedelta(seconds=delay)
            incident['next_check_utc'] = due.isoformat()
    until = (stamp(incident['resolved_utc'])
             if incident['phase'] == 'responsive' else now)
    triggers = []
    if incident.get('eleventh_failure_utc'):
        triggers.append(stamp(incident['eleventh_failure_utc']))
    if incident['first_unanswered_utc'] is not None:
        time_limit = stamp(incident['first_unanswered_utc']) + dt.timedelta(seconds=10800)
        if until >= time_limit:
            triggers.append(time_limit)
    due_at = min(triggers).isoformat() if triggers else None
    urgent = incident['phase'] == 'hard_stop'
    if not duplicate and kind == 'reserve_alert':
        require(due_at is not None or urgent, 'RECONNECT_ALERT_NOT_DUE')
        if incident['alert'] is None:
            incident['alert'] = {'attempt_key': digest(json.dumps(
                {'incident_key': key, 'target': target, 'obligation': c['obligation']},
                sort_keys=True).encode()), 'state': 'reserved', 'reserved_utc': now.isoformat()}
            reserved_now = True
    if not duplicate and kind == 'alert_result':
        alert = incident['alert']
        require(alert is not None and event['attempt_key'] == alert['attempt_key'],
                'RECONNECT_ALERT_ATTEMPT_MISMATCH')
        require(event['result'] in ('accepted', 'delivered', 'unknown', 'denied'),
                'RECONNECT_ALERT_RESULT_REQUIRED')
        reference(root, event['source_ref'])
        require(alert['state'] != 'delivered' or event['result'] == 'delivered',
                'RECONNECT_ALERT_RESULT_REGRESSION')
        alert.update(state=event['result'], result_ref=event['source_ref'], observed_utc=now.isoformat())
    incident['events'][eid] = fingerprint
    if kind == 'reserve_alert':
        action = 'ALERT_INTENT_RESERVED' if reserved_now else 'ALERT_ALREADY_RECORDED'
    elif kind == 'alert_result':
        action = 'ALERT_RESULT_RECORDED'
    elif urgent:
        action = 'IMMEDIATE_BOUNDARY'
    elif due_at is not None and incident['alert'] is None:
        action = 'ALERT_DUE'
    elif incident['phase'] == 'responsive':
        action = 'OWNER_RESPONSIVE'
    elif incident['next_check_utc'] and now < stamp(incident['next_check_utc']):
        action = 'WAIT_RECONNECT'
    else:
        action = 'READ_ORIGINAL_OWNER'
    return c, {'action': action, 'incident_key': key, 'incident': incident,
               'alert_due_since_utc': due_at, 'duplicate_event': duplicate,
               'duplicate_attempt': duplicate_attempt,
               'initial_alert_reserved_now': reserved_now, 'native_sent': False,
               'assignment_dispatch': False, 'limits': [
                   'Local accounting is not native evidence authentication or permission',
                   'No sender, Goal mutation, writer transfer, scheduler or automatic wakeup',
                   'Alert reservation is not notification delivery; reconcile unknown original attempts']}


def reconnect_record(root, raw_control, raw_event):
    """Serialize cooperating callers and atomically preserve the existing task state."""
    try:
        import fcntl
    except ImportError:
        raise Invalid('RECONNECT_LOCAL_LOCK_UNAVAILABLE') from None
    control_path = path(root, raw_control)
    lock_path = control_path.with_name(control_path.name + '.reconnect.lock')
    fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        c, cr = read(root, raw_control)
        e, er = read(root, raw_event)
        updated, result = reconnect_update(root, c, e, dt.datetime.now(dt.timezone.utc))
        require(read(root, raw_control)[1] == cr and read(root, raw_event)[1] == er,
                'RECONNECT_INPUT_CHANGED')
        data = (json.dumps(updated, indent=2) + '\n').encode()
        require(len(data) <= 1024 * 1024, 'RECONNECT_RECORD_TOO_LARGE')
        temp_fd, name = tempfile.mkstemp(prefix='.reconnect-', dir=control_path.parent)
        try:
            os.fchmod(temp_fd, stat.S_IMODE(control_path.stat().st_mode))
            with os.fdopen(temp_fd, 'wb') as out:
                out.write(data); out.flush(); os.fsync(out.fileno())
            os.replace(name, control_path)
        finally:
            if os.path.exists(name):
                os.unlink(name)
        result['task_state_ref'] = read(root, raw_control)[1]
        result['event_ref'] = er
        print(json.dumps(result))
    finally:
        os.close(fd)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root',required=True);p.add_argument('--control',required=True);p.add_argument('--event')
    p.add_argument('--storage',help='Existing task-owned directory; required only to reserve a selected dispatch')
    p.add_argument('mode',choices=('check','claim','consume','plan-enrollment','read-enrollment','read-handoff','reconnect'))
    args=p.parse_args()
    try:
        root=Path(args.root).resolve()
        if args.mode == 'reconnect':
            require(args.event is not None, 'EVENT_REQUIRED')
            reconnect_record(root, args.control, args.event)
            return 0
        c,cr=read(root,args.control)
        now=dt.datetime.now(dt.timezone.utc)
        if args.mode == 'read-handoff':
            print(json.dumps(read_handoff(root, c, now)))
            return 0
        if args.mode == 'plan-enrollment':
            arguments, expected, offset = enrollment_arguments(root, c, now)
            print(json.dumps({'action': 'ENROLLMENT_PREPARED', 'arguments': arguments,
                              'expected_utc': expected, 'local_timezone_offset': offset,
                              'control_ref': cr, 'native_sent': False}))
            return 0
        require(args.event is not None, 'EVENT_REQUIRED')
        e,er=read(root,args.event)
        if args.mode == 'read-enrollment':
            configured = enrollment_readback(root, c, e, now)
            print(json.dumps({'action': 'ENROLLMENT_CONFIG_VERIFIED', 'configuration': configured,
                              'binding': c['binding'], 'control_ref': cr, 'evidence_ref': er, 'native_sent': False}))
            return 0
        current = e.get('binding') == c.get('binding') and c['binding']['release'] == VERSION
        active = current and c['authority']['cancelled'] is False and now < min(
            stamp(c['expires_utc']), stamp(c['authority']['deadline_utc']))
        runtime = runtime_evidence(root,c,e,now) if active else None
        action,target,reason=decide(c,e,now,runtime)
        wait_basis = None
        if runtime and c['caller'] == 'pm' and action in ('BOUNDED_WAIT', 'REASSESS_REVIEW', 'SCOPE_UNRESOLVED'):
            action,target,reason,wait_basis=check_project_wait(root,c,now,action,target,reason)
        if action in ('REQUEST_ARCHITECT', 'RESUME_PM'):
            busy_required = c['authority'].get('native_busy_safe_required', False)
            require(type(busy_required) is bool, 'NATIVE_ADMISSION_REQUIREMENT_INVALID')
            if busy_required:
                action,target,reason='CAPABILITY_UNSATISFIED',None,'Selected host send has no verified atomic busy-safe admission'
        result_body = None
        # Stale triggers do not load their private artifacts or write task state.
        if action not in ('STALE_EVENT','CLOSEOUT_ONLY'):
            refs = [c['authority']['source_ref'], c['native']['source_ref']]
            if action != 'WAIT_BASIS_UNVERIFIED':
                refs.append(c['basis_ref'])
            for r in refs:
                reference(root,r)
            if c['review']['state']=='ready':
                body = reference(root,c['review']['result_ref'])
                if runtime and action=='CONSUME_REVIEW':
                    require(len(body)<=16384, 'BOUNDED_RESULT_REQUIRED')
                    result_body=body.decode('utf-8')
            if action in ('REQUEST_ARCHITECT','RESUME_PM'):
                reference(root,c['dispatch_ref'])
        delivery, sender_turn = (returning_delivery(root, c, now)
                                 if action == 'RESUME_PM' and runtime and c['caller'] == 'architect'
                                 else (None, None))
        model_request_sha = c.get('model_request_sha256')
        if action in ('REQUEST_ARCHITECT','RESUME_PM') and model_request_sha is not None:
            require(isinstance(model_request_sha, str) and len(model_request_sha) == 64
                    and all(x in '0123456789abcdef' for x in model_request_sha), 'MODEL_REQUEST_PIN_INVALID')
        result={'action':action,'target':target,'reason':reason,'checked_utc':now.isoformat(),
                'binding':{k:c['binding'][k] for k in ('project','round','release','generation')},
                'dispatch_ref':c.get('dispatch_ref') if action in ('REQUEST_ARCHITECT','RESUME_PM') else None,
                'model_request_sha256':model_request_sha,'delivery':delivery,'sender_turn_id':sender_turn,
                'sender_ref':c['runtime']['callback_sender_ref'] if delivery else None,
                'runtime':runtime,'result_text':result_body,
                'control_ref':cr,'event_ref':er,'observed_target_turn':c['native'].get('turn_id'),'failure_reconciled':c['native'].get('failure_reconciled') is True,'native_sent':False,'child_started':False,
                'limits':['supplied evidence is not native authentication','no scheduler or global interception','read/claim/send is not atomic native admission']}
        if wait_basis is not None:
            result['wait_basis'] = wait_basis
        if args.mode=='claim':
            require(action in ('REQUEST_ARCHITECT','RESUME_PM'), 'NO_DISPATCH_TO_CLAIM')
            require(target==c['binding'][c['target_role']], 'SELECTED_TARGET_CHANGED')
            require(isinstance(c['native'].get('turn_id'),str) and c['native']['turn_id'], 'NATIVE_TARGET_TURN_REQUIRED')
            message=reference(root,c['dispatch_ref']).decode('utf-8')
            require(0<len(message.encode())<=16384,'BOUNDED_MESSAGE_REQUIRED')
            require(args.storage is not None,'STORAGE_REQUIRED')
            directory=path(root,args.storage);require(directory.is_dir(),'EXISTING_STORAGE_REQUIRED')
            # Event ID is deliberately excluded: two ticks for one obligation share one attempt.
            key=digest(json.dumps({'binding':c['binding'],'target':target,'obligation':c['obligation']},sort_keys=True).encode())
            if delivery:
                # Reserve this original result obligation across administrative changes.
                logical = {k: delivery[k] for k in ('obligation', 'source', 'target')}
                logical.update({k: c['binding'][k] for k in ('project', 'round')})
                key = digest(json.dumps(logical, sort_keys=True).encode())
            marker=directory/('continuation.'+key+'.json')
            require(read(root,args.control)[1]==cr and read(root,args.event)[1]==er,'CURRENT_INPUT_CHANGED')
            later = dt.datetime.now(dt.timezone.utc)
            require(decide(c,e,later,runtime_evidence(root,c,e,later))[:2]==(action,target),
                    'BOUND_CHANGED_BEFORE_CLAIM')
            for r in [c['authority']['source_ref'],c['native']['source_ref'],c['basis_ref']]:
                reference(root,r)
            if c['review']['state']=='ready':
                reference(root,c['review']['result_ref'])
            if delivery:
                require(returning_delivery(root, c, later) == (delivery, sender_turn), 'CALLBACK_INTENT_CHANGED')
            data={**result,'obligation':c['obligation'],'attempt_key':key,'expires_utc':c['expires_utc'],
                  'meaning':'Local intent reserved before native send. Reconcile if interrupted; never infer unsent.'}
            fd=os.open(marker,os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_NOFOLLOW',0),0o600)
            with os.fdopen(fd,'w') as f:
                json.dump(data,f,indent=2);f.write('\n');f.flush();os.fsync(f.fileno())
            result.update(action='DISPATCH_INTENT_RESERVED',next_action=action,dispatch_message=message,attempt_ref={'path':str(marker),'sha256':digest(marker.read_bytes()),'bytes':marker.stat().st_size})
        if args.mode=='consume':
            require(runtime and action=='CONSUME_REVIEW' and result_body is not None
                    and args.storage is not None,'NO_REVIEW_TO_CONSUME')
            directory=path(root,args.storage);require(directory.is_dir(),'EXISTING_STORAGE_REQUIRED')
            disposition_ref=c['review']['disposition_ref']
            disposition=json.loads(reference(root,disposition_ref))
            require(disposition['binding']==c['binding'] and disposition['obligation']==c['obligation']
                    and disposition['result_sha256']==c['review']['result_ref']['sha256']
                    and disposition['choice'] in ('act','wait','hold')
                    and isinstance(disposition['reason'],str) and bool(disposition['reason'].strip()),
                    'DISPOSITION_SCOPE_MISMATCH')
            require(read(root,args.control)[1]==cr and read(root,args.event)[1]==er,'CURRENT_INPUT_CHANGED')
            later=dt.datetime.now(dt.timezone.utc)
            require(decide(c,e,later,runtime_evidence(root,c,e,later))[0]=='CONSUME_REVIEW',
                    'BOUND_CHANGED_BEFORE_CONSUME')
            for ref in (c['authority']['source_ref'], c['native']['source_ref'], disposition_ref):
                reference(root, ref)
            reference(root,c['review']['result_ref'])
            key=digest(json.dumps({'binding':c['binding'],'obligation':c['obligation']},sort_keys=True).encode())
            marker=directory/('consumed.'+key+'.json')
            consumed = {'binding':c['binding'],'obligation':c['obligation'],
                        'result_ref':c['review']['result_ref'],'disposition_ref':disposition_ref,
                'provenance':('native_callback' if runtime['callback'] else
                              'natural_tick' if runtime['heartbeat'] else 'local_read'),
                        'native_admission':runtime['callback'] or runtime['heartbeat'],
                        'consumed_utc':later.isoformat()}
            try:
                fd=os.open(marker,os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_NOFOLLOW',0),0o600)
            except FileExistsError:
                try:
                    prior, receipt = read(root, marker)
                    require(prior['binding']==c['binding'] and prior['obligation']==c['obligation']
                            and same_content(prior['result_ref'], c['review']['result_ref']),
                            'CONSUMPTION_SCOPE_MISMATCH')
                    reference(root, prior['disposition_ref'])
                except (Invalid, KeyError, OSError, TypeError, ValueError):
                    raise Invalid('PRIOR_CONSUMPTION_RECONCILE') from None
                result.update(action='REVIEW_ALREADY_CONSUMED', consumption_ref=receipt)
            else:
                with os.fdopen(fd,'w') as f:
                    json.dump(consumed,f,indent=2)
                    f.write('\n');f.flush();os.fsync(f.fileno())
                result.update(action='REVIEW_CONSUMED',consumption_ref={'path':str(marker),
                              'sha256':digest(marker.read_bytes()),'bytes':marker.stat().st_size})
        print(json.dumps(result));return 0
    except FileExistsError:
        print(json.dumps({'action':'RECONCILE_ORIGINAL','reason':'PRIOR_ATTEMPT_NO_REPLAY','native_sent':False}));return 2
    except (Invalid,KeyError,TypeError,ValueError,OSError,AttributeError,OverflowError,InvalidOperation) as ex:
        print(json.dumps({'action':'INPUT_OR_CAPABILITY_GAP','reason':str(ex) if isinstance(ex,Invalid) else type(ex).__name__,'native_sent':False}));return 2

if __name__=='__main__':
    raise SystemExit(main())
