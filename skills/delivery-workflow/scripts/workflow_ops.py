"""Opt-in task-graph, fixed recovery and conditional service operations.

Called by delivery_step, not a daemon, authority source or global tool interceptor.
"""
from __future__ import annotations
import hashlib
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import uuid
from datetime import datetime
from delivery_guard import Context, Refused, FIELDS, pointer, nonempty, utc, identity, same_scope


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def workflow(c, expected):
    if c.check_assignment(expected)['decision'] != 'CURRENT_ASSIGNMENT':
        raise Refused('SUPERSEDED')
    c.pm_authority()
    ref = c.assignment.get('workflow_ref')
    c.refs([ref], required=True)
    p, _ = c.read_json(c.path(ref['path']))
    if any(p.get('binding', {}).get(k) != c.assignment[k] for k in FIELDS):
        raise Refused('SUPERSEDED', 'WORKFLOW_BINDING_CHANGED')
    c.refs([p.get('goal_ref')], required=True)
    return p


def followthrough(c, expected, now=None):
    """Inspect the existing task's successor evidence; never send, claim or accept a product.

    This is an opt-in projection, not a second state machine. Native callers use
    their actual owner/operation records instead. Source authenticity and semantic
    sufficiency remain outside this local consistency check.
    """
    p = workflow(c, expected)
    now = utc() if now is None else now
    f = p.get('followthrough')
    if not isinstance(f, dict):
        raise Refused('RECONCILE_AFFECTED', 'FOLLOWTHROUGH_NOT_ADOPTED')
    def need(ok, reason):
        if not ok: raise Refused('RECONCILE_AFFECTED', reason)
    def timestamp(value):
        t = datetime.fromisoformat(value.replace('Z', '+00:00'))
        need(t.tzinfo is not None, 'OFFSET_REQUIRED')
        return t
    def fixed(ref):
        c.refs([ref], required=True)
        return c.read_json(c.path(ref['path']))[0]
    frame = f['frame']
    need(set(frame) == {'obligation', 'operation', 'transition', 'object_ref', 'recipient', 'endpoint'}, 'FOLLOWTHROUGH_FRAME')
    need(all(nonempty(frame[k]) for k in ('obligation', 'operation', 'transition')), 'STABLE_OBLIGATION_REQUIRED')
    identity(frame['recipient'])
    endpoint = frame['endpoint']
    need(set(endpoint) == {'entry', 'identity', 'target', 'version', 'scope'}, 'ENDPOINT_REQUIRED')
    need(all(nonempty(endpoint[k]) for k in ('entry', 'target', 'version')) and
         isinstance(endpoint['scope'], list) and endpoint['scope'] and
         all(nonempty(s) for s in endpoint['scope']), 'ENDPOINT_REQUIRED')
    identity(endpoint['identity'])
    c.refs([frame['object_ref'], f['responsibility_ref']], required=True)
    nxt = f['next']
    identity(nxt['owner'])
    need(nonempty(nxt['action']) and nonempty(nxt['trigger']), 'USEFUL_SUCCESSOR_OR_TRIGGER_REQUIRED')
    c.refs([nxt['source_ref']], required=True)
    due = timestamp(nxt['due_utc'])
    key = digest(frame)
    def evidence(ref, kind=None):
        record = fixed(ref)
        need(record.get('schema') == 'delivery.followthrough-evidence.v1' and
             same_scope(record.get('binding'), {k: c.assignment[k] for k in FIELDS}) and
             same_scope(record.get('frame'), frame), 'ORIGINAL_OBLIGATION_OR_OBJECT_MISMATCH')
        need(nonempty(record.get('observation_id')) and timestamp(record['observed_utc']) <= now,
             'OBSERVATION_ID_OR_TIME')
        c.refs([record.get('source_ref')], required=True)
        if kind is not None: need(record.get('kind') == kind, 'EVIDENCE_KIND_MISMATCH')
        return record
    stages = {'sent', 'admitted', 'started', 'fixed_result', 'received', 'disposition', 'consumer'}
    actual = []
    for ref in f.get('evidence_refs', []):
        e = evidence(ref)
        need(e['kind'] in stages, 'STAGE_UNKNOWN')
        if e['kind'] in {'started', 'fixed_result', 'received', 'disposition'}:
            need(identity(e['actor']) == identity(frame['recipient']), 'RECEIVING_OWNER_MISMATCH')
        if e['kind'] == 'consumer':
            need(identity(e['actor']) == identity(endpoint['identity']) and
                 same_scope(e.get('actual_endpoint'), endpoint), 'CONSUMER_ENDPOINT_MISMATCH')
        actual.append((e, ref))
    observed = {s: [r for e, r in actual if e['kind'] == s] for s in sorted(stages)}
    # An actual recipient action may establish receipt without a ritual ACK.
    receiving = [r for e, r in actual if e['kind'] in {'received', 'disposition', 'started'}]
    handoff = {'observed_stages': observed, 'receipt_evidenced': bool(receiving),
               'receipt_basis': receiving, 'transport_is_receipt': False}
    current = evidence(f['status_ref'], 'owner_status')
    need(identity(current['actor']) == identity(frame['recipient']), 'STATUS_OWNER_MISMATCH')
    need(current.get('state') in {'idle', 'busy', 'unknown', 'refused'}, 'OWNER_STATUS_UNKNOWN')
    age = (now - timestamp(current['observed_utc'])).total_seconds()
    need(0 <= age <= 300, 'CURRENT_OWNER_OBSERVATION_STALE')
    # Count independently due opportunities, never repeated polling of a snapshot.
    seen_slots, seen_reads, seen_due, qualifying = set(), set(), set(), []
    for ref in f.get('due_refs', []):
        e = evidence(ref, 'due_observation')
        at, at_due = timestamp(e['observed_utc']), timestamp(e['due_utc'])
        need(nonempty(e.get('opportunity_id')), 'DUE_OPPORTUNITY_REQUIRED')
        if at_due < due or at < at_due: continue
        slot, read_id = e['opportunity_id'], e['observation_id']
        if slot in seen_slots or read_id in seen_reads or at_due in seen_due: continue
        seen_slots.add(slot); seen_reads.add(read_id); seen_due.add(at_due)
        qualifying.append((at, ref))
    qualifying.sort(key=lambda item: item[0])
    escalation_key = 'successor.' + key
    escalation = None
    if f.get('escalation_ref') is not None:
        escalation = evidence(f['escalation_ref'], 'escalation')
        need(escalation.get('key') == escalation_key and escalation.get('state') in
             {'intent', 'unknown', 'sent', 'received', 'disposed'}, 'ESCALATION_ORIGINAL_KEY_REQUIRED')
    grant = pointer(c.state, c.args.grant_pointer)
    closed = grant.get('cancelled') is True or now >= timestamp(grant['deadline_utc'])
    state = current['state']
    # Busy/Unknown is an ownership boundary, not a breach permitting a new writer.
    if closed:
        decision = 'CLOSEOUT_ONLY'
    elif state == 'refused':
        decision = 'SCOPED_REFUSAL'
    elif state in {'busy', 'unknown'}:
        decision = 'RECONCILE_ORIGINAL'
    elif observed['consumer']:
        decision = 'BOUNDARY_EVIDENCE_AVAILABLE'
    elif observed['disposition'] or observed['received']:
        decision = 'RECOMPUTE_NEXT_BOUNDARY'
    elif observed['fixed_result']:
        decision = 'CONSUME_FIXED_RESULT'
    elif observed['started']:
        decision = 'FOLLOW_ORIGINAL_RESULT'
    elif now < due:
        decision = 'BEFORE_DUE'
    elif escalation is not None:
        decision = 'RECONCILE_ESCALATION' if escalation['state'] in {'intent', 'unknown'} else 'ESCALATION_ALREADY_RECORDED'
    elif len(qualifying) >= 2:
        decision = 'ESCALATE_ONCE_PROPOSED'
    else:
        decision = 'OWNER_ACTION_DUE'
    supervision = {'decision': decision, 'due_observations': [ref for _, ref in qualifying],
                   'distinct_due_count': len(qualifying), 'escalation_key': escalation_key,
                   'owner': nxt['owner'], 'next': nxt, 'status_ref': f['status_ref'],
                   'status_source_ref': current['source_ref'], 'status': state,
                   'escalation_ref': f.get('escalation_ref')}
    coverage = []
    slot_ids = set()
    for slot in f.get('coverage_slots', []):
        need(nonempty(slot.get('id')) and slot['id'] not in slot_ids, 'UNIQUE_SLOT_KEY_REQUIRED')
        slot_ids.add(slot['id'])
        reconcile_at = timestamp(slot['reconcile_utc'])
        slot_due = timestamp(slot['due_utc'])
        need(slot_due <= reconcile_at, 'SLOT_RECONCILIATION_TIME')
        c.refs([slot['source_ref']], required=True)
        required_route = slot['required_route']
        need(required_route in {'native', 'relay', 'native_or_relay'}, 'SLOT_REQUIRED_ROUTE')
        allowed_routes = {'native', 'relay'} if required_route == 'native_or_relay' else {required_route}
        layers = {}
        for stage in ('event', 'start', 'writeback', 'consumption'):
            ref = slot.get(stage + '_ref')
            layers[stage] = False
            if ref is not None:
                e = evidence(ref, 'slot_' + stage)
                need(e.get('slot_id') == slot['id'], 'SLOT_ID_MISMATCH')
                need(e.get('route') in {'foreground', 'native', 'relay', 'manual'}, 'OBSERVED_SLOT_ROUTE_REQUIRED')
                layers[stage] = {'ref': ref, 'route': e['route'], 'source_ref': e['source_ref'],
                                 'observed_utc': e['observed_utc'],
                                 'due_eligible': stage == 'event' or timestamp(e['observed_utc']) >= slot_due}
        # Later-stage proof is retained even if earlier telemetry is unavailable.
        # It cannot backfill the missing layer or prove autonomous wake coverage.
        # Runtime periods outlive the business edge/candidate/revision. Do not
        # regenerate a pending alert when delivery advances to another stage.
        period = {k: c.assignment[k] for k in ('project', 'round', 'task')}
        period['slot'] = slot['id']
        alert_key = 'coverage.' + digest(period)
        alert = slot.get('alert_ref')
        alert_record = None
        if alert is not None:
            e = fixed(alert)
            need(e.get('schema') == 'delivery.followthrough-evidence.v1' and
                 e.get('kind') == 'coverage_alert' and isinstance(e.get('binding'), dict) and
                 all(e['binding'].get(k) == period[k] for k in ('project', 'round', 'task')),
                 'COVERAGE_ALERT_TASK_MISMATCH')
            need(nonempty(e.get('observation_id')) and timestamp(e['observed_utc']) <= now,
                 'OBSERVATION_ID_OR_TIME')
            c.refs([e.get('source_ref'), e.get('frame', {}).get('object_ref')], required=True)
            # Verify legacy intent in its untouched original frame. This only
            # permits settlement/suppression, never rekeying or a new send.
            original_key = 'coverage.' + digest({'frame': e['frame'], 'slot': slot['id']})
            need(e.get('key') in {alert_key, original_key} and
                 e.get('period', period) == period and
                 e.get('state') in {'intent', 'unknown', 'sent', 'received', 'disposed'},
                 'COVERAGE_ALERT_ORIGINAL_KEY_REQUIRED')
            alert_record = e
        responsible = identity(slot['owner']) if slot.get('owner') is not None else None
        route = slot.get('route')
        need(route is None or nonempty(route), 'COVERAGE_ROUTE_INVALID')
        next_check = slot.get('next_check_utc')
        if next_check is not None: timestamp(next_check)
        unobserved = [s for s in layers if not layers[s]]
        missing = [s for s in layers if not layers[s] or layers[s]['route'] not in allowed_routes
                   or not layers[s]['due_eligible']]
        coverage.append({'slot_id': slot['id'], 'layers': layers, 'missing': missing,
                         'unobserved_layers': unobserved, 'required_route': required_route,
                         'scheduled_coverage': 'declared_source_evidence_available' if not missing else 'unverified',
                         'independent_wake_proven': False,
                         'decision': 'REQUIRED_SLOT_EVIDENCE_AVAILABLE' if not missing else
                         'RECONCILE_COVERAGE_ALERT' if alert_record is not None and alert_record['state'] in {'intent', 'unknown'} else
                         'ALERT_ALREADY_RECORDED' if alert is not None
                         else 'COVERAGE_ALERT_PROPOSED' if now >= reconcile_at else 'NOT_YET_DUE',
                         'period': period, 'alert_key': alert_key, 'alert_ref': alert,
                         'original_alert_key': None if alert_record is None else alert_record['key'],
                         'original_alert_state': None if alert_record is None else alert_record['state'],
                         'responsible_owner': responsible, 'route': route, 'next_check_utc': next_check,
                         'responsibility_source_ref': slot['source_ref'],
                         'next_action': 'Read/settle the original alert key on its existing authorized route; do not send again' if alert_record is not None and alert_record['state'] in {'intent', 'unknown'} else
                         'Retain observed coverage and reconcile the recorded alert separately' if alert_record is not None else
                         'Use the existing authorized supervisor/notification route for this period; unresolved owner/route is Unknown, not new sending authority' if missing and now >= reconcile_at else
                         'Observe the agreed next condition without creating an executor or schedule',
                         'meaning': 'Manual/foreground and early facts remain observed. An early supported event may be relevant, but start/writeback/consumption observed before due cannot prove this planned slot. Observation order does not establish server occurrence order. Even a matching native slot does not prove repeatable cold wake or authenticate its source.'})
    return {'decision': 'FOLLOWTHROUGH_INSPECTED', 'obligation_key': key, 'frame': frame,
            'handoff': handoff, 'supervision': supervision, 'coverage': coverage,
            'endpoint': {'required': endpoint, 'consumer_evidence_refs': observed['consumer'],
                         'first_unproved_transition': frame['transition'],
                         'accepted_scopes_are_separate': True},
            'read_only': True, 'writes': 0, 'sends': 0, 'child_started': False,
            'product_acceptance': False, 'global_stop': False,
            'meaning': 'Pinned declared evidence consistency only, not source authentication, semantic acceptance, wakeup, automatic escalation or a native ownership transfer. Use existing original-key action/claim and independently verify the first missing boundary.'}


def disposition_paths(c, binding=None, directory=None):
    stem = 'consume.' + c.binding_id(c.binding() if binding is None else binding) + '.pm'
    directory = c.storage() if directory is None else directory
    return directory/(stem+'.v1.json'), directory/(stem+'.current.v1.json')


def read_disposition(c, binding=None, directory=None):
    first, head = disposition_paths(c,binding,directory)
    def check_pm(choice):
        if binding is None:
            return c.pm_authority(choice)
        c.refs([choice.get('pm_authority_ref')],required=True)
        appointment,_ = c.read_json(c.path(choice['pm_authority_ref']['path']))
        c.refs([appointment.get('source_ref')],required=True)
        kind = binding.get('result_kind','product_qa')
        if kind == 'pm_report':
            if appointment.get('qa') is not None or binding.get('qa') is not None:
                raise Refused('RECONCILE_DISPOSITION','PM_REPORT_MUST_NOT_ASSIGN_QA')
            qa = None
        else:
            qa = identity(appointment.get('qa'))
        if (appointment.get('result_kind','product_qa') != kind or any(choice.get('binding',{}).get(k)!=binding[k] or appointment.get('binding',{}).get(k)!=binding[k] for k in FIELDS)
                or identity(choice.get('pm')) != identity(appointment.get('pm'))
                or identity(appointment.get('author')) != binding.get('author')
                or qa != binding.get('qa')):
            raise Refused('RECONCILE_DISPOSITION','HISTORICAL_PM_AUTHORITY_CHANGED')
    if not first.exists():
        if head.exists(): raise Refused('RECONCILE_DISPOSITION','HEAD_WITHOUT_ORIGINAL')
        return None, None
    initial, ir = c.read_json(first)
    if initial.get('schema') != 'delivery.pm-disposition.v1':
        raise Refused('RECONCILE_DISPOSITION','DISPOSITION_SCHEMA_UNKNOWN')
    if not head.exists():
        raise Refused('RECONCILE_DISPOSITION','DISPOSITION_CURRENT_HEAD_UNKNOWN')
    pointer_record, _ = c.read_json(head)
    if pointer_record.get('schema') != 'delivery.pm-disposition-head.v1':
        raise Refused('RECONCILE_DISPOSITION','DISPOSITION_CURRENT_HEAD_UNKNOWN')
    selected = pointer_record.get('disposition_ref')
    c.refs([selected],required=True)
    value, vr = c.read_json(c.path(selected['path']))
    seen = set()
    node, nr = value, vr
    while nr != ir:
        if nr['path'] in seen: raise Refused('RECONCILE_DISPOSITION','AMENDMENT_CYCLE')
        seen.add(nr['path'])
        check_pm(node)
        if (node.get('schema') != 'delivery.pm-disposition.v1' or node.get('binding') != initial.get('binding') or node.get('result_ref') != initial.get('result_ref')
                or node.get('outcome_ref') != initial.get('outcome_ref') or not nonempty(node.get('reason'))):
            raise Refused('RECONCILE_DISPOSITION','AMENDMENT_BASE_CHANGED')
        c.refs(node.get('amendment_evidence_refs'),required=True)
        prior = node.get('amends_ref');c.refs([prior],required=True)
        node, nr = c.read_json(c.path(prior['path']))
    check_pm(initial)
    return value, vr


def fix_disposition(c, expected, choice):
    """Append a justified correction within the existing consumption record."""
    if choice.get('schema','delivery.pm-disposition.v1') != 'delivery.pm-disposition.v1':
        raise Refused('RECONCILE_DISPOSITION','DISPOSITION_SCHEMA_UNKNOWN')
    choice = {**choice,'schema':'delivery.pm-disposition.v1'}
    first, head = disposition_paths(c)
    c.ensure_directory(first.parent)
    lock = first.with_suffix('.lock')
    fd = os.open(lock,os.O_RDWR|os.O_CREAT|getattr(os,'O_NOFOLLOW',0),0o600)
    with os.fdopen(fd,'r+') as stream:
        fcntl.flock(stream,fcntl.LOCK_EX)
        fresh = Context(c.args);workflow(fresh,expected);fresh.pm_authority(choice)
        old, oldref = read_disposition(fresh)
        if old is None:
            if choice.get('amends_ref') is not None: raise Refused('RECONCILE_DISPOSITION','NO_ORIGINAL_DISPOSITION')
            if not fresh.atomic_first(first,choice): raise Refused('RECONCILE_DISPOSITION','ORIGINAL_DISPOSITION_RACE')
            _, fixedref = fresh.read_json(first)
            if not fresh.atomic_first(head,{'schema':'delivery.pm-disposition-head.v1','disposition_ref':fixedref}):
                raise Refused('RECONCILE_DISPOSITION','INITIAL_HEAD_UNCERTAIN')
            return fixedref
        if old == choice: return oldref
        fresh.refs([choice.get('amends_ref')],required=True)
        if choice['amends_ref'] != oldref: raise Refused('RECONCILE_DISPOSITION','AMENDMENT_NOT_CURRENT')
        evidence = fresh.refs(choice.get('amendment_evidence_refs'),required=True)
        previous = fresh.refs(old.get('amendment_evidence_refs',[]))
        if not set(evidence.items())-set(previous.items()):
            raise Refused('RECONCILE_DISPOSITION','NEW_CORRECTION_EVIDENCE_REQUIRED')
        if (choice.get('binding') != old.get('binding') or choice.get('result_ref') != old.get('result_ref')
                or choice.get('outcome_ref') != old.get('outcome_ref')):
            raise Refused('RECONCILE_DISPOSITION','AMENDMENT_BASE_CHANGED')
        fixed = first.parent/(first.stem+'.amend.'+digest(choice)+'.json')
        if not fresh.atomic_first(fixed,choice):
            duplicate,_=fresh.read_json(fixed)
            if duplicate != choice: raise Refused('RECONCILE_DISPOSITION','AMENDMENT_CONFLICT')
        _, fixedref = fresh.read_json(fixed)
        temp = head.parent/('.pm-head-'+uuid.uuid4().hex)
        try:
            if not fresh.atomic_first(temp,{'schema':'delivery.pm-disposition-head.v1','disposition_ref':fixedref}): raise Refused('RECONCILE_DISPOSITION')
            os.replace(temp,head)
        finally:
            if temp.exists():temp.unlink()
        return fixedref


def effect_spec(c, plan):
    """Resolve the explicitly selected protocol reference; legacy local inline stays valid."""
    reference = plan.get('effect_ref')
    if reference is not None:
        c.refs([reference], required=True)
        spec, _ = c.read_json(c.path(reference['path']))
        return spec
    return plan.get('effect')


def formal_scope(c, expected, row, report, refresh=False, receipt_binding=None):
    """Distinguish local QA from a matched actual consumer observation.

    This adopted adapter verifies local declarations and runs its trusted reader;
    it cannot authenticate a native role or turn a local receiver into production.
    """
    level = row.get('acceptance_level', 'local')
    if level == 'local':
        return None
    if level != 'formal':
        raise Refused('RECONCILE_AFFECTED', 'ACCEPTANCE_LEVEL_UNKNOWN')
    plan = workflow(c, expected)
    reference = row.get('effect_ref')
    c.refs([reference], required=True)
    spec, _ = c.read_json(c.path(reference['path']))
    if spec.get('slice') != row['id'] or not nonempty(spec.get('writer_epoch')):
        raise Refused('RECONCILE_AFFECTED', 'FORMAL_CONSUMER_CONTRACT_REQUIRED')
    consumer_ref = report.get('verification', {}).get('consumer_receipt_ref')
    c.refs([consumer_ref], required=True)
    observation, _ = c.read_json(c.path(consumer_ref['path']))
    if c.refs([observation.get('effect_ref')], required=True) != c.refs([reference]):
        raise Refused('RECONCILE_AFFECTED', 'FORMAL_ORIGINAL_CONTRACT_CHANGED')
    c.refs([observation.get('intent_ref')], required=True)
    original_intent, _ = c.read_json(c.path(observation['intent_ref']['path']))
    if c.refs([observation.get('entry_ref')], required=True) != c.refs([spec.get('entry_ref')], required=True):
        raise Refused('RECONCILE_AFFECTED', 'FORMAL_CONSUMER_ENTRY_CHANGED')
    request, result = observation.get('request', {}), observation.get('result', {})
    if original_intent.get('request') != request or original_intent.get('entry_ref') != spec.get('entry_ref'):
        raise Refused('RECONCILE_AFFECTED', 'FORMAL_ORIGINAL_INTENT_CHANGED')
    binding = c.binding() if receipt_binding is None else receipt_binding
    required = ('target', 'version', 'permission', 'owner', 'operation_key', 'writer_epoch', 'result_sha256')
    if (any(request.get(k) != spec.get(k) or not nonempty(spec.get(k)) for k in required)
            or request.get('binding') != binding
            or any(result.get(k) != spec[k] for k in ('target', 'permission', 'owner', 'operation_key', 'writer_epoch'))
            or result.get('applied_version') != spec['version']
            or result.get('result_sha256') != spec['result_sha256']
            or result.get('operation_state') != 'applied' or not nonempty(result.get('result_version'))
            or result.get('consumer') != row['consumer']
            or not isinstance(result.get('accepted_scope'), list)
            or set(result['accepted_scope']) != set(row['acceptance_scope'])):
        raise Refused('RECONCILE_AFFECTED', 'FORMAL_CONSUMER_SCOPE_IDENTITY_OR_VERSION_MISMATCH')
    if refresh:
        if effect_spec(c, plan) != spec:
            raise Refused('RECONCILE_AFFECTED', 'FORMAL_SELECTED_CONTRACT_CHANGED')
        # Only original-key readback: never submit to manufacture acceptance.
        observed = effect(c, expected, settle=True)
        if (observed.get('decision') != 'EFFECT_READBACK_VERIFIED'
                or c.refs([observed.get('observation_ref')], required=True) != c.refs([consumer_ref])):
            raise Refused('RECONCILE_AFFECTED', 'FORMAL_CONSUMER_NOT_READ_BACK')
    return consumer_ref


def frontier(c, expected, extra=None, use_saved=True):
    """Recompute from fixed consumed acceptance; never infer done from activity."""
    p = workflow(c, expected)
    rows = p.get('slices')
    if not isinstance(rows, list) or not rows:
        raise Refused('REPLAN_AFFECTED', 'SLICES_REQUIRED')
    ids = [r.get('id') for r in rows if isinstance(r, dict)]
    if len(ids) != len(rows) or not all(nonempty(x) for x in ids) or len(set(ids)) != len(ids):
        raise Refused('REPLAN_AFFECTED', 'SLICE_ID_INVALID')
    byid = {r['id']: r for r in rows}
    for r in rows:
        if r.get('acceptance_level', 'local') not in ('local', 'formal'):
            raise Refused('REPLAN_AFFECTED', 'ACCEPTANCE_LEVEL_UNKNOWN')
        for k in ('outcome', 'consumer'):
            if not nonempty(r.get(k)):
                raise Refused('REPLAN_AFFECTED', 'VERTICAL_OUTCOME_AND_CONSUMER_REQUIRED')
        for k in ('acceptance_scope', 'blocked_by', 'resources'):
            if not isinstance(r.get(k), list) or not all(nonempty(x) for x in r[k]):
                raise Refused('REPLAN_AFFECTED', 'SLICE_BOUNDARIES_REQUIRED')
        if not r['acceptance_scope'] or not set(r['blocked_by']).issubset(byid):
            raise Refused('REPLAN_AFFECTED', 'SLICE_DEPENDENCY_INVALID')
        c.refs([r.get('action_ref')], required=True)
    visited, visiting = set(), set()
    def visit(key):
        if key in visiting:
            raise Refused('REPLAN_AFFECTED', 'DEPENDENCY_CYCLE')
        if key not in visited:
            visiting.add(key)
            for dep in byid[key]['blocked_by']: visit(dep)
            visiting.remove(key); visited.add(key)
    for key in ids: visit(key)
    receipts = p.get('receipts', [])
    if not isinstance(receipts, list): raise Refused('REPLAN_AFFECTED', 'RECEIPTS_INVALID')
    # A later explicit PM correction replaces only the meaning of this consumed
    # report, never its original bytes/QA result or an executed effect attempt.
    receipts = [r for r in receipts if c.path(r['consumption_ref']['path']) != c.marker(c.binding())]
    receipt_holds = {}
    if extra is None and use_saved:
        try:
            saved, sr = read_disposition(c)
        except Refused as exc:
            if exc.reason not in ('DISPOSITION_CURRENT_HEAD_UNKNOWN','HEAD_WITHOUT_ORIGINAL','DISPOSITION_SCHEMA_UNKNOWN'): raise
            saved, sr = None, None
        if saved and saved.get('completed_slice') is not None and saved.get('disposition') == 'accept_scope':
            _, mr = c.read_bytes(c.marker(c.binding()))
            extra = {'slice': saved['completed_slice'], 'disposition_ref': sr, 'consumption_ref': mr}
        elif saved is None and c.marker(c.binding()).exists():
            _, report, _ = c.validate_result(c.assignment['result_path'])
            scopes = set(report.get('accepted_scopes',[]))
            for row in rows:
                if not scopes or set(row['acceptance_scope']) & scopes:
                    receipt_holds[row['id']] = 'RECEIPT_CURRENT_PM_DISPOSITION_UNKNOWN'
    done = set()
    for record in receipts + ([] if extra is None else [extra]):
        if not isinstance(record, dict) or record.get('slice') not in byid:
            raise Refused('RECONCILE_AFFECTED', 'RECEIPT_SLICE_UNKNOWN')
        c.refs([record.get('disposition_ref'), record.get('consumption_ref')], required=True)
        choice, _ = c.read_json(c.path(record['disposition_ref']['path']))
        consumed, _ = c.read_json(c.path(record['consumption_ref']['path']))
        c.refs([choice.get('result_ref')], required=True)
        report, rr = c.read_json(c.path(choice['result_ref']['path']))
        key = record['slice']
        # Every historical receipt belongs to its own original consumption family.
        # A new assignment must not resurrect that family's superseded acceptance.
        if not (record is extra and not use_saved):
            cb = consumed.get('binding')
            if not isinstance(cb,dict) or consumed.get('binding_id') != c.binding_id(cb):
                raise Refused('RECONCILE_AFFECTED','RECEIPT_CONSUMPTION_BINDING_INVALID')
            try:
                current_choice, current_ref = read_disposition(c,cb,c.path(record['consumption_ref']['path']).parent)
            except Refused as exc:
                if exc.reason not in ('DISPOSITION_CURRENT_HEAD_UNKNOWN','HEAD_WITHOUT_ORIGINAL','DISPOSITION_SCHEMA_UNKNOWN'): raise
                current_choice, current_ref = None, None
            if current_ref is None:
                receipt_holds[key] = 'RECEIPT_CURRENT_PM_DISPOSITION_UNKNOWN'
                continue
            if c.refs([current_ref]) != c.refs([record['disposition_ref']]):
                receipt_holds[key] = 'RECEIPT_PM_CORRECTION_SUPERSEDED'
                continue
            if current_choice.get('disposition') != 'accept_scope':
                receipt_holds[key] = 'PM_SCOPE_REOPENED'
                continue
        # Historical assignments may differ in task/revision; stay on this outcome.
        for obj, bindingkey in ((choice, 'binding'), (consumed, 'binding'), (report, 'binding')):
            if any(obj.get(bindingkey, {}).get(k) != c.assignment[k] for k in ('project', 'round')):
                raise Refused('RECONCILE_AFFECTED', 'CROSS_OUTCOME_RECEIPT')
        c.refs([choice.get('outcome_ref')], required=True)
        if c.refs([choice['outcome_ref']]) != c.refs([p['goal_ref']]):
            raise Refused('RECONCILE_AFFECTED', 'RECEIPT_OUTCOME_CHANGED')
        expected_candidate = byid[key].get('candidate_refs', c.assignment['candidate_refs'])
        expected_inputs = byid[key].get('input_refs', c.assignment.get('input_refs', []))
        if (c.refs(report.get('candidate_refs'), required=True) != c.refs(expected_candidate, required=True)
                or c.refs(report.get('input_refs')) != c.refs(expected_inputs)):
            raise Refused('RECONCILE_AFFECTED', 'SLICE_CANDIDATE_OR_INPUT_CHANGED')
        rb = consumed.get('binding', {})
        if rb.get('result_kind','product_qa') != 'product_qa' or report.get('result_kind','product_qa') != 'product_qa':
            raise Refused('RECONCILE_AFFECTED','PM_REPORT_NOT_PRODUCT_ACCEPTANCE')
        qa = identity(report.get('qa'))
        if qa == rb.get('author') or qa != rb.get('qa') or any(rb.get(k) != report.get('binding', {}).get(k) for k in FIELDS):
            raise Refused('RECONCILE_AFFECTED', 'RECEIPT_ROLE_OR_GENERATION_CHANGED')
        c.refs([consumed.get('native_observation_ref')], required=True)
        witness, _ = c.read_json(c.path(consumed['native_observation_ref']['path']))
        if identity(witness) != qa or not c.report_observed(witness, report, rr, reporter=qa, turn_field='qa_turn_id'):
            raise Refused('RECONCILE_AFFECTED', 'RECEIPT_TERMINAL_EVIDENCE_MISSING')
        if (choice.get('disposition') != 'accept_scope' or choice.get('completed_slice') != key
                or consumed.get('decision') != 'CONSUMED' or consumed.get('result_ref') != rr
                or choice.get('binding') != report.get('binding')
                or consumed.get('binding', {}).get('task') != report.get('binding', {}).get('task')
                or report.get('verdict', '').upper() not in ('PASS','PASS_BOUNDED','PASS_BOUNDED_WITH_LIMITS','ACCEPTED','SUCCESS','LIMITED')
                or report.get('verification', {}).get('status') != 'executed'
                or not set(byid[key]['acceptance_scope']).issubset(choice.get('accepted_scope', []))
                or not set(choice.get('accepted_scope', [])).issubset(report.get('accepted_scopes', []))):
            raise Refused('RECONCILE_AFFECTED', 'SLICE_NOT_ACCEPTED')
        # The report and marker remain evidence declarations, not host authentication.
        c.refs(report.get('verification', {}).get('evidence_refs'), required=True)
        try:
            formal_scope(c, expected, byid[key], report, receipt_binding=rb)
        except Refused as exc:
            receipt_holds[key] = exc.reason
            continue
        done.add(key)
    claims = p.get('active_claims', [])
    if not isinstance(claims, list): raise Refused('RECONCILE_AFFECTED', 'CLAIMS_INVALID')
    occupied = set()
    for claim in claims:
        if (not isinstance(claim, dict) or claim.get('slice') not in byid
                or claim.get('state') not in ('busy', 'unknown')):
            raise Refused('RECONCILE_AFFECTED', 'CLAIM_STATE_UNKNOWN')
        c.refs([claim.get('evidence_ref')], required=True)
        occupied.update(byid[claim['slice']]['resources'])
    ready, blocked = [], {}
    for key in ids:
        r = byid[key]
        if key in done: continue
        reasons = []
        if key in receipt_holds: reasons.append(receipt_holds[key])
        if any(cl['slice'] == key for cl in claims): reasons.append('ORIGINAL_OWNER_BUSY_OR_UNKNOWN')
        if set(r['blocked_by']) - done: reasons.append('UNACCEPTED_DEPENDENCY')
        if set(r['resources']) & occupied: reasons.append('SHARED_EFFECT_OR_WRITER')
        action = c.next_action(r['action_ref']['path'])
        if action['decision'] != 'CONTINUE': reasons.append(action['reason'])
        if reasons: blocked[key] = reasons
        else: ready.append(key)
    waiting = None
    decision = 'READY_WORK' if ready else 'SCOPED_PLAN_ACCEPTED'
    if not ready and len(done) != len(rows):
        waiting = p.get('wait_basis')
        decision = 'WAIT_BASIS_REQUIRED'
        if (isinstance(waiting, dict) and nonempty(waiting.get('owner'))
                and nonempty(waiting.get('reason')) and nonempty(waiting.get('trigger'))
                and isinstance(waiting.get('blocked_slices'),list)
                and all(nonempty(x) for x in waiting['blocked_slices'])
                and set(waiting['blocked_slices']) == set(blocked)
                and waiting.get('deadline_utc') == pointer(c.state,c.args.grant_pointer).get('deadline_utc')
                and isinstance(waiting.get('coverage_gap'), str)):
            c.refs(waiting.get('evidence_refs'), required=True)
            try:
                next_check = datetime.fromisoformat(waiting['next_check_utc'].replace('Z','+00:00'))
                deadline = datetime.fromisoformat(waiting['deadline_utc'].replace('Z','+00:00'))
                if next_check.tzinfo is None or deadline.tzinfo is None: raise ValueError()
                decision = ('CLOSEOUT_ONLY' if utc() >= deadline else
                            'CHECK_DUE' if utc() >= next_check else
                            'QUALIFIED_WAIT' if next_check <= deadline else 'WAIT_BASIS_REQUIRED')
            except (KeyError,ValueError,TypeError):
                pass
    return {'decision': decision, 'wait_basis': waiting,
            'ready': ready, 'accepted': [k for k in ids if k in done], 'blocked': blocked,
            'accepted_local': [k for k in ids if k in done and byid[k].get('acceptance_level', 'local') == 'local'],
            'accepted_formal': [k for k in ids if k in done and byid[k].get('acceptance_level') == 'formal'],
            'product_acceptance': False,
            'goal_ref': p['goal_ref'], 'workflow_ref': c.assignment['workflow_ref'],
            'meaning': 'Declared graph/current local policy only; PM must validate actual owners and act or qualify wait. Not product/Goal completion.',
            'global_stop': False}


def checkpoint(c, expected, destination=None, locator=None, read=False):
    """Immutable copies + atomic local locator; recovery never replays an effect."""
    p = workflow(c, expected)
    appointment, _ = c.read_json(c.path(c.assignment['pm_authority_ref']['path']))
    policy = appointment.get('execution_policy')
    execution_context = None
    if policy is not None:
        control = c.state.get('execution_control', {})
        if not isinstance(policy, dict) or not isinstance(control, dict):
            raise Refused('RECOVERY_REFUSED', 'EXECUTION_CONTEXT_STRUCTURE')
        execution_context = {'appointment_ref': c.assignment['pm_authority_ref'],
                             'policy': policy, 'control': control}
    if not locator: raise Refused('RECOVERY_REFUSED', 'LOCATOR_REQUIRED')
    location = c.path(locator, write=not read)
    c.task_surface(location, write=not read)
    if read:
        index, _ = c.read_json(location)
        c.refs([index.get('checkpoint_ref')], required=True)
        record, rr = c.read_json(c.path(index['checkpoint_ref']['path']))
        if record.get('binding') != c.binding() or record.get('workflow_ref') != c.assignment['workflow_ref']:
            raise Refused('RECOVERY_REFUSED', 'CURRENT_TASK_OR_GENERATION_CHANGED')
        if record.get('execution_context') != execution_context:
            raise Refused('RECOVERY_REFUSED', 'CURRENT_EXECUTION_CONTEXT_CHANGED')
        c.refs(record.get('refs'), required=True)
        c.refs([record.get('goal_ref')], required=True)
        # Original refs must still match, not only their frozen copies.
        c.refs(record.get('original_refs'), required=True)
        return {'decision': 'RESTORED_FIXED_CONTEXT', 'checkpoint_ref': rr, 'checkpoint': record,
                'next': 'Reconcile original owner and same operation keys; recompute frontier before acting.',
                'global_stop': False, 'replayed': False}
    target = c.path(destination, write=True)
    c.task_surface(target, write=True)
    if target.exists(): raise Refused('RECOVERY_REFUSED', 'CHECKPOINT_ALREADY_EXISTS')
    refs = [c.assignment['workflow_ref'], p['goal_ref'], c.assignment['pm_authority_ref']]
    refs += c.assignment['candidate_refs'] + c.assignment.get('input_refs', [])
    refs += [ref for rec in p.get('receipts', []) for ref in (rec['disposition_ref'],rec['consumption_ref'])]
    refs += p.get('operation_refs', [])
    first, head = disposition_paths(c)
    for path in (c.marker(c.binding()), first, head):
        if path.exists():
            _, ref = c.read_bytes(path); refs.append(ref)
    grant = pointer(c.state, c.args.grant_pointer)
    refs.append(grant['source_ref'])
    refs += [r['effect_ref'] for r in p.get('slices', []) if r.get('effect_ref') is not None]
    if p.get('effect_ref') is not None: refs.append(p['effect_ref'])
    spec = effect_spec(c, p)
    if isinstance(spec, dict):
        key = digest({'project':c.assignment['project'],'target':spec['target'],'operation_key':spec['operation_key']})
        for suffix in ('intent','observed'):
            path = c.storage()/('effect.'+key+'.'+suffix+'.json')
            if path.exists():
                _, ref = c.read_bytes(path); refs.append(ref)
    latest, latest_ref = read_disposition(c)
    if latest_ref is not None: refs.append(latest_ref)
    # Only protocol positions get a type. Candidate/input/evidence bytes remain
    # opaque, including JSON arrays or business objects with similar field names.
    queue = [(ref,'opaque') for ref in refs]
    if execution_context is not None:
        queue.append((c.assignment['pm_authority_ref'], 'execution_appointment'))
        control = execution_context['control']
        if control.get('pause_request_ref') is not None:
            queue.append((control['pause_request_ref'], 'opaque'))
        if control.get('pause_receipt_ref') is not None:
            queue.append((control['pause_receipt_ref'], 'execution_pause'))
    queue += [(rec['disposition_ref'],'disposition') for rec in p.get('receipts',[])]
    queue += [(rec['consumption_ref'],'consumption') for rec in p.get('receipts',[])]
    if latest_ref is not None: queue.append((latest_ref,'disposition'))
    if c.marker(c.binding()).exists():
        _, marker_ref = c.read_bytes(c.marker(c.binding()))
        queue.append((marker_ref,'consumption'))
    expanded, captured_keys, traversed = [], set(), set()
    while queue:
        ref, kind = queue.pop(0)
        c.refs([ref],required=True)
        key = (str(c.path(ref['path'])),ref['sha256'])
        if key not in captured_keys:
            captured_keys.add(key);expanded.append(ref)
        if kind == 'opaque' or (key,kind) in traversed: continue
        traversed.add((key,kind))
        obj,_ = c.read_json(c.path(ref['path']))
        if kind == 'execution_appointment':
            policy = obj['execution_policy']
            queue += [(obj.get('source_ref'), 'opaque'),
                      (policy.get('assignment_ref'), 'opaque'),
                      (policy.get('qualification_ref'), 'execution_qualification')]
        elif kind == 'execution_qualification':
            queue.append((obj.get('source_ref'), 'opaque'))
        elif kind == 'execution_pause':
            queue += [(obj.get('source_ref'), 'opaque'), (obj.get('request_ref'), 'opaque')]
            if obj.get('status') in ('paused', 'stopped'):
                pending = obj.get('pending_refs')
                successor = obj.get('independent_next')
                if not isinstance(pending, list) or (successor is not None and not isinstance(successor, dict)):
                    raise Refused('RECOVERY_REFUSED', 'EXECUTION_PAUSE_STRUCTURE')
                queue.append((obj.get('checkpoint_ref'), 'opaque'))
                queue += [(ref, 'opaque') for ref in pending]
                if successor is not None:
                    queue.append((successor.get('scope_ref'), 'opaque'))
        elif kind == 'consumption':
            if obj.get('schema') != 'delivery.guard.consumption.v1' or obj.get('decision') != 'CONSUMED':
                raise Refused('RECOVERY_REFUSED','CONSUMPTION_SCHEMA_REQUIRED')
            queue += [(obj['result_ref'],'report'),(obj['native_observation_ref'],'opaque')]
            family_binding = obj.get('binding')
            if not isinstance(family_binding,dict): raise Refused('RECOVERY_REFUSED','CONSUMPTION_BINDING_REQUIRED')
            family_dir = c.path(ref['path']).parent
            _, family_head = disposition_paths(c,family_binding,family_dir)
            family_choice, family_ref = read_disposition(c,family_binding,family_dir)
            if family_ref is None: raise Refused('RECOVERY_REFUSED','DISPOSITION_HEAD_REQUIRED')
            _, head_ref = c.read_bytes(family_head)
            queue += [(head_ref,'opaque'),(family_ref,'disposition')]
        elif kind == 'disposition':
            if obj.get('schema') != 'delivery.pm-disposition.v1':
                raise Refused('RECOVERY_REFUSED','DISPOSITION_SCHEMA_REQUIRED')
            queue.append((obj['result_ref'],'report'))
            if obj.get('amends_ref') is not None: queue.append((obj['amends_ref'],'disposition'))
            queue += [(ref,'opaque') for ref in obj.get('amendment_evidence_refs',[])]
        elif kind == 'report':
            # This file was selected only by an actual fixed consumption/decision.
            queue += [(ref,'opaque') for ref in obj.get('candidate_refs',[])+obj.get('input_refs',[])+obj.get('verification',{}).get('evidence_refs',[])]
            consumer_ref = obj.get('verification',{}).get('consumer_receipt_ref')
            if consumer_ref is not None: queue.append((consumer_ref,'effect_observation'))
        elif kind == 'effect_observation':
            queue += [(obj[name], 'opaque') for name in ('entry_ref','effect_ref','intent_ref') if obj.get(name) is not None]
    refs = expanded
    captured = []
    for ref in refs:
        c.refs([ref], required=True)
        data, actual = c.read_bytes(c.path(ref['path'])); c.task_surface(c.path(ref['path']))
        captured.append((data, actual))
    c.ensure_directory(target.parent); target.mkdir(mode=0o700)
    copied=[]
    for i,(data,ref) in enumerate(captured):
        dest = c.path(str(target / (str(i)+'.fixed')), write=True)
        fd=os.open(dest,os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_NOFOLLOW',0),0o600)
        with os.fdopen(fd,'wb') as stream: stream.write(data);stream.flush();os.fsync(stream.fileno())
        copied.append({'path':str(dest),'bytes':len(data),'sha256':ref['sha256']})
    record={'schema':'delivery.checkpoint.v1','binding':c.binding(),'workflow_ref':c.assignment['workflow_ref'],
            'goal_ref':p['goal_ref'],'original_refs':[r for _,r in captured],'refs':copied,
            'operation_keys':p.get('operation_keys',[]),'created_utc':utc().isoformat(),
            'meaning':'Fixed task context; no authority renewal, role replacement, replay or cold-wakeup guarantee.'}
    if execution_context is not None: record['execution_context'] = execution_context
    manifest=target/'checkpoint.json'
    if not c.atomic_first(manifest,record): raise Refused('RECOVERY_REFUSED','MANIFEST_EXISTS')
    c.refs(copied,required=True);_,mr=c.read_bytes(manifest)
    c.ensure_directory(location.parent)
    temp=location.parent/('.locator-'+uuid.uuid4().hex)
    try:
        if not c.atomic_first(temp,{'checkpoint_ref':mr}): raise Refused('RECOVERY_REFUSED')
        os.replace(temp,location)
    finally:
        if temp.exists():temp.unlink()
    return {'decision':'FIXED_CHECKPOINT_PUBLISHED','checkpoint_ref':mr,'locator':str(location),
            'meaning':'Atomic local last-completed locator; no global ordering or lock against other writers.', 'global_stop':False}


def effect(c, expected, settle=False):
    """One fixed service adapter, inspect/conditional submit/independent readback.

    The adapter is trusted task code, not a sandbox. Its real service must enforce
    the precondition at mutation time; the wrapper cannot make a remote CAS.
    """
    p=workflow(c,expected)
    spec=effect_spec(c,p)
    if not isinstance(spec,dict):raise Refused('EFFECT_REFUSED','NO_ADOPTED_ADAPTER')
    required=('target','version','permission','owner','operation_key')
    row = next((r for r in p.get('slices', []) if r.get('id') == spec.get('slice')), {})
    if 'writer_epoch' in spec or row.get('acceptance_level') == 'formal':
        required += ('writer_epoch',)
    if row.get('acceptance_level') == 'formal':
        c.refs([row.get('effect_ref')], required=True)
        original_spec, _ = c.read_json(c.path(row['effect_ref']['path']))
        if original_spec != spec:
            raise Refused('EFFECT_REFUSED','SELECTED_SLICE_CONTRACT_CHANGED')
    if not isinstance(spec.get('result_sha256'),str) or len(spec['result_sha256']) != 64:
        raise Refused('EFFECT_REFUSED','EXPECTED_CONTENT_DIGEST_REQUIRED')
    if not all(nonempty(spec.get(k)) for k in required):raise Refused('EFFECT_REFUSED','EXPECTED_EFFECT_IDENTITY_REQUIRED')
    c.refs([spec.get('entry_ref'),spec.get('action_ref')],required=True)
    entry=c.path(spec['entry_ref']['path']);c.task_surface(entry)
    if entry.suffix!='.py' or spec.get('conditional_write') is not True:
        raise Refused('EFFECT_REFUSED','CONDITIONAL_SERVICE_ADAPTER_REQUIRED')
    key=digest({'project':c.assignment['project'],'target':spec['target'],'operation_key':spec['operation_key']})
    intent=c.storage()/('effect.'+key+'.intent.json')
    observed=c.storage()/('effect.'+key+'.observed.json')
    request={k:spec[k] for k in required}
    request['binding']=c.binding()
    request['result_sha256']=spec['result_sha256']
    def invoke(mode):
        c.refs([spec['entry_ref']],required=True)
        r=subprocess.run([sys.executable,'-I','-B',str(entry),mode],input=json.dumps(request),
                         cwd=c.root,capture_output=True,text=True,timeout=5)
        if r.returncode or len(r.stdout)>65536:raise Refused('RECONCILE_AFFECTED','ADAPTER_RESULT_UNAVAILABLE')
        o=json.loads(r.stdout)
        if not isinstance(o,dict):raise Refused('RECONCILE_AFFECTED','ADAPTER_RESULT_INVALID')
        return o
    if intent.exists():
        prior,_=c.read_json(intent)
        if prior.get('request')!=request or prior.get('entry_ref')!=spec['entry_ref']:
            raise Refused('RECONCILE_AFFECTED','SAME_KEY_CHANGED_REQUEST')
        if not settle:
            return {'decision':'RECONCILE_AFFECTED','reason':'PRIOR_ATTEMPT_NO_REPLAY','operation_key':spec['operation_key'],'global_stop':False}
    elif settle:
        raise Refused('EFFECT_REFUSED','NO_ORIGINAL_ATTEMPT')
    else:
        row = next((r for r in p.get('slices',[]) if r.get('id') == spec.get('slice')), None)
        if row is None or c.refs([row.get('action_ref')],required=True) != c.refs([spec['action_ref']],required=True):
            raise Refused('EFFECT_REFUSED','EFFECT_SLICE_ACTION_MISMATCH')
        ready = frontier(c,expected)
        if spec['slice'] not in ready['ready']:
            return {'decision':'STOP_AFFECTED','reason':'EFFECT_SLICE_NOT_READY','frontier':ready,'global_stop':False}
        checked=c.next_action(spec['action_ref']['path'])
        if checked['decision']!='CONTINUE':return checked
        inspection=invoke('inspect')
        if inspection.get('operation_state') not in ('absent',):
            return {'decision':'RECONCILE_AFFECTED','reason':'SAME_KEY_NOT_ABSENT','observation':inspection,'global_stop':False}
        if any(inspection.get(k)!=spec[k] for k in required) or inspection.get('writer_state')!='eligible':
            return {'decision':'STOP_AFFECTED','reason':'LIVE_PRECONDITION_CHANGED','observation':inspection,'global_stop':False}
        # Reread mutable task/grant and exact adapter immediately before reserve/submit.
        fresh=Context(c.args);freshp=workflow(fresh,expected)
        if (freshp!=p or fresh.next_action(spec['action_ref']['path'])['decision']!='CONTINUE'
                or spec['slice'] not in frontier(fresh,expected)['ready']):
            raise Refused('EFFECT_REFUSED','CURRENT_POLICY_CHANGED')
        if not c.atomic_first(intent,{'request':request,'entry_ref':spec['entry_ref'],'observed_before':inspection,
                                     'utc':utc().isoformat(),'meaning':'Reserved before submit. Crash means Unknown; never replay.'}):
            raise Refused('RECONCILE_AFFECTED','PRIOR_ATTEMPT_NO_REPLAY')
        try: ack=invoke('submit')
        except (Refused,OSError,ValueError,subprocess.TimeoutExpired):
            return {'decision':'RECONCILE_AFFECTED','reason':'SUBMISSION_OUTCOME_UNKNOWN','operation_key':spec['operation_key'],'global_stop':False}
        # ACK alone never closes the operation, even when it says finished.
    try: result=invoke('readback')
    except (Refused,OSError,ValueError,subprocess.TimeoutExpired):
        return {'decision':'RECONCILE_AFFECTED','reason':'READBACK_UNKNOWN','operation_key':spec['operation_key'],'global_stop':False}
    if (any(result.get(k)!=spec[k] for k in required if k!='version')
            or result.get('applied_version')!=spec['version'] or result.get('operation_state')!='applied'
            or not nonempty(result.get('result_version')) or result.get('result_sha256') != spec['result_sha256']):
        return {'decision':'RECONCILE_AFFECTED','reason':'EFFECT_NOT_VERIFIED','observation':result,'global_stop':False}
    record={'request':request,'result':result,'entry_ref':spec['entry_ref'],'utc':utc().isoformat(),'meaning':'Adapter readback only; independent product acceptance remains required.'}
    if row.get('acceptance_level') == 'formal':
        _, intent_ref = c.read_bytes(intent)
        record.update(effect_ref=row['effect_ref'], intent_ref=intent_ref)
    if observed.exists():
        prior,_=c.read_json(observed)
        if prior.get('request')!=request or prior.get('result')!=result:raise Refused('RECONCILE_AFFECTED','READBACK_CHANGED')
    elif not c.atomic_first(observed,record):raise Refused('RECONCILE_AFFECTED','READBACK_RACE')
    _,rr=c.read_bytes(observed)
    return {'decision':'EFFECT_READBACK_VERIFIED','operation_key':spec['operation_key'],'observation_ref':rr,
            'submitted_this_call':not settle,'global_stop':False,'product_acceptance':False}
