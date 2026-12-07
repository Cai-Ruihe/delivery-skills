#!/usr/bin/env python3
"""Compose existing guard operations for one active caller; no scheduler or sandbox."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from delivery_guard import Context, Refused, FIELDS, identity, nonempty, pointer, utc
from bound_step import run_selected, inspect_selected
from workflow_ops import workflow, frontier, checkpoint, effect, fix_disposition, formal_scope, followthrough


def current(context, expected):
    checked = context.check_assignment(expected)
    if checked['decision'] != 'CURRENT_ASSIGNMENT':
        raise Refused('SUPERSEDED', 'EXPECTED_ASSIGNMENT_NOT_CURRENT')
    grant = pointer(context.state, context.args.grant_pointer)
    context.refs([grant.get('source_ref')], required=True)
    return {
        'binding': checked['active_assignment'], 'state_ref': context.state_ref,
        'task_context': context.task_context(),
        'authority': {k: grant.get(k) for k in
                      ('source_ref', 'deadline_utc', 'cancelled', 'scope',
                       'operations', 'capabilities', 'budget')},
        'result_path': str(context.path(context.assignment['result_path'])),
        'report_kind': context.result_kind(),
        'meaning': 'Current declared records, not a permission grant, live handle or product acceptance.'}


def prepare(context, expected, witness):
    view = current(context, expected)
    # Construct the existing transition in memory. A separate temporary request
    # file would add a write just to perform a read-only check.
    request = {'kind': 'wait_for_qa',
               'binding': {k: context.assignment[k] for k in FIELDS},
               'candidate_refs': context.assignment['candidate_refs'],
               'input_refs': context.assignment['input_refs'],
               'result_path': context.assignment['result_path']}
    if witness:
        request['witness_path'] = witness
    elif not context.marker(view['binding']).exists():
        return {'decision': 'RECONCILE_CURRENT_QA', 'reason': 'NATIVE_OBSERVATION_REQUIRED',
                'view': view, 'consumed': False, 'read_only': True, 'global_stop': False}
    transition = context.check_transition_data(request)
    answer = {**transition, 'view': view, 'consumed': False,
              'read_only': True, 'global_stop': False}
    if transition['decision'] in ('CONSUME_RESULT_REQUIRED', 'TRANSITION_READY'):
        _, report, reference = context.validate_result(context.assignment['result_path'])
        answer.update(decision='READY_FOR_PM_DECISION', result_ref=reference,
                      report=report, already_consumed=transition['decision'] == 'TRANSITION_READY',
                      meaning='Read the complete report and limitations; preparation performs no consumption.')
        # Draft structural fields once. Deliberately incomplete: PM supplies judgment.
        if 'pm_authority_ref' in context.assignment:
            answer['disposition_draft'] = {
                'binding': {k: context.assignment[k] for k in FIELDS},
                'pm': context.pm_authority(),
                'pm_authority_ref': context.assignment['pm_authority_ref'],
                'candidate_refs': context.assignment['candidate_refs'],
                'input_refs': context.assignment['input_refs'], 'result_ref': reference,
                'disposition': None, 'reason': None, 'accepted_scope': [], 'remaining': []}
            if view['task_context'] is not None:
                answer['disposition_draft']['outcome_ref'] = view['task_context']['goal_ref']

    return answer


def apply(context, expected, witness, disposition_path, execute):
    prepared = prepare(context, expected, witness)
    if prepared['decision'] != 'READY_FOR_PM_DECISION':
        return prepared, 2
    choice, choice_ref = context.read_json(context.path(disposition_path))
    active = prepared['view']['binding']
    context.pm_authority(choice)
    if (any(choice.get('binding', {}).get(k) != active[k] for k in FIELDS)
            or context.refs(choice.get('candidate_refs'), required=True) != active['candidate_refs']
            or context.refs(choice.get('input_refs')) != active['input_refs']
            or context.refs([choice.get('result_ref')], required=True)
               != {prepared['result_ref']['path']: prepared['result_ref']['sha256']}):
        raise Refused('RECONCILE_DISPOSITION', 'PM_DISPOSITION_BINDING_MISMATCH')
    if (choice.get('disposition') not in (('acknowledge_report', 'repair', 'escalate', 'defer') if context.result_kind() == 'pm_report' else ('accept_scope', 'repair', 'escalate', 'defer'))
            or not nonempty(choice.get('reason'))
            or not isinstance(choice.get('accepted_scope'), list)
            or not isinstance(choice.get('remaining'), list)
            or not all(nonempty(x) for x in choice['accepted_scope'] + choice['remaining'])):
        raise Refused('RECONCILE_DISPOSITION', 'PM_DISPOSITION_INCOMPLETE')
    if (choice['disposition'] == 'accept_scope'
            and prepared['report'].get('verification', {}).get('status') == 'not_run'):
        raise Refused('RECONCILE_DISPOSITION', 'CANNOT_ACCEPT_UNPERFORMED_CHECK')
    if choice['disposition'] == 'accept_scope':
        report = prepared['report']
        scoped = report.get('accepted_scopes')
        accepted = choice['accepted_scope']
        if (not accepted or set(accepted) & set(choice['remaining'])
                or (scoped is not None and (not isinstance(scoped, list)
                    or not all(nonempty(x) for x in scoped) or not set(accepted).issubset(scoped)))
                or report['verdict'].upper() not in ('PASS', 'PASS_BOUNDED', 'PASS_BOUNDED_WITH_LIMITS',
                                                    'ACCEPTED', 'SUCCESS', 'LIMITED')):
            raise Refused('RECONCILE_DISPOSITION', 'QA_VERDICT_OR_SCOPE_NOT_ACCEPTING')
        context.check_combination(report)
    task = prepared['view']['task_context']
    outcome = task.get('goal_ref') if task is not None else None
    if 'workflow_ref' in context.assignment:
        graph_goal = workflow(context, expected)['goal_ref']
        if outcome is not None and context.refs([outcome]) != context.refs([graph_goal]):
            raise Refused('RECONCILE_DISPOSITION', 'TASK_AND_WORKFLOW_OUTCOME_MISMATCH')
        outcome = graph_goal
    if 'outcome_ref' in choice and (
            outcome is None or context.refs([choice['outcome_ref']], required=True)
            != context.refs([outcome], required=True)):
        raise Refused('RECONCILE_DISPOSITION', 'PM_OUTCOME_BINDING_MISMATCH')
    action_ref = choice.get('next_action_ref')
    if action_ref is not None:
        context.refs([action_ref], required=True)
    if execute:
        selected = context.assignment.get('bounded_step', {})
        if (action_ref is None or context.refs([action_ref], required=True)
                != context.refs([selected.get('action_ref')], required=True)):
            raise Refused('STEP_REFUSED', 'SELECTED_ACTION_MISMATCH')
    if choice.get('completed_slice') is not None and choice['disposition'] == 'accept_scope' and 'workflow_ref' in context.assignment:
        plan = workflow(context, expected)
        row = next((r for r in plan['slices'] if r['id'] == choice['completed_slice']), None)
        if row is None:
            raise Refused('RECONCILE_DISPOSITION', 'COMPLETED_SLICE_UNKNOWN')
        formal_scope(context, expected, row, prepared['report'], refresh=not prepared['already_consumed'])
    if prepared['already_consumed']:
        consumption = {'decision': 'DUPLICATE', 'marker': str(context.marker(active)),
                       'qa_verdict': prepared['report']['verdict']}
    else:
        consumption = context.consume_result(context.assignment['result_path'], witness)
    context.step_consumption = consumption
    answer = {'decision': 'DISPOSITION_RECORDED', 'consumed': True,
              'consumption': consumption, 'disposition_ref': choice_ref,
              'qa_verdict': prepared['report']['verdict'],
              'outcome_ref': outcome, 'remaining': choice['remaining'],
              'child_started': False, 'global_stop': False,
              'meaning': 'Fixed report consumed with supplied PM disposition; not product acceptance.'}
    if 'workflow_ref' in context.assignment:
        fresh_graph = Context(context.args)
        current(fresh_graph, expected)
        extra = None
        if choice.get('completed_slice') is not None and choice['disposition'] == 'accept_scope':
            _, marker_ref = context.read_bytes(context.marker(active))
            extra = {'slice': choice['completed_slice'], 'disposition_ref': choice_ref, 'consumption_ref': marker_ref}
        answer['frontier'] = frontier(fresh_graph, expected, extra, use_saved=False)
        if action_ref is not None:
            next_slice = choice.get('next_slice')
            rows = workflow(fresh_graph, expected)['slices']
            selected_row = next((r for r in rows if r['id'] == next_slice), None)
            if (next_slice not in answer['frontier']['ready'] or selected_row is None
                    or fresh_graph.refs([selected_row['action_ref']]) != fresh_graph.refs([action_ref])):
                raise Refused('STEP_REFUSED', 'SUCCESSOR_NOT_ON_CURRENT_FRONTIER')
        saved_ref = fix_disposition(context, expected, choice)
        answer['fixed_disposition_ref'] = saved_ref
        if extra is not None:
            extra['disposition_ref'] = saved_ref
        answer['receipt_for_existing_plan'] = extra
    if action_ref is None:
        return answer, 0
    # Refresh mutable grant/state immediately before checking the next action.
    # This is not an atomic lock against later external changes.
    try:
        fresh = Context(context.args)
        current(fresh, expected)
        fresh.pm_authority(choice)
        if fresh.binding() != active:
            raise Refused('SUPERSEDED', 'ASSIGNMENT_CHANGED')
        fresh.refs([action_ref], required=True)
        action = fresh.next_action(action_ref['path'])
    except (Refused, OSError, ValueError, TypeError, KeyError) as exc:
        reason = exc.reason if isinstance(exc, Refused) else type(exc).__name__
        return {**answer, 'decision': 'RECONCILE_AFFECTED', 'reason': reason}, 2
    answer['next_action'] = action
    if action['decision'] not in ('CONTINUE', 'INSPECT_ONLY'):
        return {**answer, 'decision': 'ACTION_STOPPED'}, 2
    if not execute:
        return {**answer, 'decision': 'NEXT_ACTION_CHECKED',
                'meaning': 'No successor executed; use its authorized original entry.'}, 0
    return execute_selected(fresh, expected, action_ref, choice_ref, answer)


def execute_selected(fresh, expected, action_ref, disposition_ref, answer):
    """Shared one-attempt selected entry for apply and caller-owned advance."""
    # The only executable branch is the existing fixed Python local_test entry.
    fresh.bound_child_started = False
    fresh.bound_child_observation = None
    fresh.bound_primary_failure = None
    # Identity excludes mutable output names. This is a first-attempt claim,
    # not a claim that Popen happened, finished, or can safely be retried.
    active = fresh.binding()
    action_identity = fresh.refs([action_ref], required=True)
    action_key = hashlib.sha256(json.dumps(action_identity, sort_keys=True).encode()).hexdigest()
    claim_path = fresh.storage() / ('step.' + fresh.binding_id(active) + '.' + action_key + '.v1.json')
    def claim_attempt():
        claim = {'schema': 'delivery.selected-step.attempt.v1',
                 'recorded_utc': utc().isoformat(), 'binding': active,
                 'action_ref': action_ref, 'disposition_ref': disposition_ref,
                 'selected_step': fresh.assignment['bounded_step'],
                 'meaning': 'Attempt reserved before Popen; reconcile original outputs if interrupted. No replay.'}
        if not fresh.atomic_first(claim_path, claim):
            raise Refused('STEP_RECONCILE', 'PRIOR_STEP_ATTEMPT_NO_REPLAY')
    answer['attempt_path'] = str(claim_path)
    try:
        if claim_path.exists():
            raise Refused('STEP_RECONCILE', 'PRIOR_STEP_ATTEMPT_NO_REPLAY')
        result, code = run_selected(fresh, expected, before_start=claim_attempt)
    except (Refused, OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        result = {'decision': exc.decision if isinstance(exc, Refused) else 'LOCAL_INPUT_ERROR',
                  'reason': exc.reason if isinstance(exc, Refused) else type(exc).__name__,
                  'child_started': fresh.bound_child_started,
                  'known_child': fresh.bound_child_observation,
                  'primary': fresh.bound_primary_failure, 'global_stop': False}
        code = exc.code if isinstance(exc, Refused) else 3
    return {**answer, 'decision': result['decision'], 'execution': result,
            'child_started': result.get('child_started', False)}, code



def advance(context, expected, selected_slice=None):
    """Actually run one already selected local successor; no native dispatcher."""
    view = current(context, expected)
    ready = frontier(context, expected)
    if not ready['ready']:
        return {**ready, 'child_started': False, 'product_acceptance': False}, 0 if ready['decision'] in ('QUALIFIED_WAIT', 'SCOPED_PLAN_ACCEPTED') else 2
    selected = context.assignment.get('bounded_step', {})
    action_ref = selected.get('action_ref')
    context.refs([action_ref], required=True)
    rows = workflow(context, expected)['slices']
    matching = [r for r in rows if r['id'] in ready['ready'] and
                context.refs([r['action_ref']]) == context.refs([action_ref])]
    if selected_slice is None and len(matching) == 1:
        selected_slice = matching[0]['id']
    if not any(r['id'] == selected_slice for r in matching):
        return {'decision': 'SELECT_CURRENT_READY_SLICE', 'frontier': ready,
                'child_started': False, 'product_acceptance': False, 'global_stop': False}, 2
    # Refresh current records and owner claims before the existing local reservation.
    fresh = Context(context.args)
    current(fresh, expected)
    new_ready = frontier(fresh, expected)
    if fresh.binding() != view['binding'] or selected_slice not in new_ready['ready']:
        raise Refused('RECONCILE_AFFECTED', 'READY_OWNER_OR_ASSIGNMENT_CHANGED')
    action = fresh.next_action(action_ref['path'])
    if action['decision'] != 'CONTINUE':
        return {**action, 'child_started': False, 'global_stop': False}, 2
    return execute_selected(fresh, expected, action_ref, None,
        {'entry': 'advance', 'slice': selected_slice, 'frontier': new_ready,
         'product_acceptance': False, 'formal_scope_accepted': False,
         'meaning': 'Current caller ran one adopted local step. Receiver must consume its actual output; no native wake, reassignment or product completion.'})


def freeze(context, expected, sources, destination):
    current(context, expected)
    target = context.path(destination, write=True)
    context.task_surface(target, write=True)
    if target.exists():
        raise Refused('FREEZE_REFUSED', 'DESTINATION_EXISTS')
    # Capture completed input bytes before making an exclusive owned directory.
    captured = []
    for raw in sources:
        source = context.path(raw)
        context.task_surface(source)
        data, ref = context.read_bytes(source)
        captured.append((source.name, data, ref))
    context.ensure_directory(target.parent)
    target.mkdir(exist_ok=False)
    refs = []
    for i, (name, data, ref) in enumerate(captured):
        dest = context.path(str(target / (str(i) + '-' + name)), write=True)
        context.task_surface(dest, write=True)
        fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        with os.fdopen(fd, 'wb') as out:
            out.write(data); out.flush(); os.fsync(out.fileno())
        refs.append({'path': str(dest), 'bytes': len(data), 'sha256': ref['sha256']})
    context.refs(refs, required=True)
    return {'decision': 'FIXED_COPIES_VERIFIED', 'refs': refs,
            'meaning': 'These captured bytes only. Finish intended source output before freezing; later source edits are not included.',
            'global_stop': False, 'child_started': False}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', required=True)
    p.add_argument('--state', required=True)
    p.add_argument('--expected', required=True)
    p.add_argument('--read-root', action='append', default=[])
    p.add_argument('--assignment-pointer', default='/current_assignment')
    p.add_argument('--grant-pointer', default='/user_grant')
    p.add_argument('--review-pointer', default='/end_review')
    cmds = p.add_subparsers(dest='command', required=True)
    cmds.add_parser('view')
    cmds.add_parser('frontier')
    cmds.add_parser('followthrough')
    a = cmds.add_parser('advance'); a.add_argument('--slice')
    a = cmds.add_parser('checkpoint'); a.add_argument('--destination', required=True); a.add_argument('--locator', required=True)
    a = cmds.add_parser('restore'); a.add_argument('--locator', required=True)
    a = cmds.add_parser('effect'); a.add_argument('--settle-only', action='store_true')
    a = cmds.add_parser('freeze'); a.add_argument('--source', action='append', required=True); a.add_argument('--destination', required=True)
    a = cmds.add_parser('contract'); a.add_argument('--selected', action='store_true')
    a = cmds.add_parser('prepare'); a.add_argument('--witness')
    a = cmds.add_parser('apply'); a.add_argument('--witness')
    a.add_argument('--disposition', required=True)
    a.add_argument('--run-selected', action='store_true')
    args = p.parse_args()
    context = None
    try:
        context = Context(args)
        if args.command == 'frontier':
            result, code = frontier(context, args.expected), 0
        elif args.command == 'followthrough':
            result, code = followthrough(context, args.expected), 0
        elif args.command == 'advance':
            result, code = advance(context, args.expected, args.slice)
        elif args.command in ('checkpoint', 'restore'):
            result, code = checkpoint(context, args.expected, getattr(args,'destination',None), args.locator, args.command=='restore'), 0
        elif args.command == 'effect':
            result = effect(context, args.expected, args.settle_only)
            code = 0 if result['decision']=='EFFECT_READBACK_VERIFIED' else 2
        elif args.command == 'freeze':
            result, code = freeze(context, args.expected, args.source, args.destination), 0
        elif args.command == 'contract':
            view = current(context, args.expected)
            review = pointer(context.state, args.review_pointer, optional=True)
            result, code = {'decision': 'CALLER_CONTRACT_CHECKED', 'view': view,
                            'paths': {'state': str(context.state_path),
                                      'expected': str(context.path(args.expected)),
                                      'reference_base': str(context.base)},
                            'shape': {'scope': view['authority']['scope'],
                                      'review_recipient': review.get('owner') if isinstance(review, dict) else None},
                            'read_only': True, 'child_started': False, 'global_stop': False,
                            'meaning': 'Typed fields only, not an action, permission or execution.'}, 0
            if view['task_context'] is not None:
                result['result_draft'] = {
                    'binding': {k: context.assignment[k] for k in FIELDS},
                    ('pm' if context.result_kind() == 'pm_report' else 'qa'): context.reporter(), context.turn_field(): None,
                    **({'result_kind': 'pm_report', 'pm_authority_ref': context.assignment['pm_authority_ref'], 'product_acceptance': False} if context.result_kind() == 'pm_report' else {}),
                    'candidate_refs': context.assignment['candidate_refs'],
                    'input_refs': context.assignment['input_refs'],
                    'task_context_ref': context.assignment['task_context_ref'],
                    'deadline_utc': view['task_context']['deadline_utc'],
                    'verdict': None, 'verification': {'status': None, 'evidence_refs': []}}
            if args.selected:
                result['selected'], code = inspect_selected(context, args.expected)
                if code:
                    result['decision'] = result['selected']['decision']
        elif args.command == 'view':
            result, code = {'decision': 'CURRENT_VIEW', 'view': current(context, args.expected),
                            'read_only': True, 'global_stop': False}, 0
        elif args.command == 'prepare':
            result = prepare(context, args.expected, args.witness)
            code = 0 if result['decision'] in ('READY_FOR_PM_DECISION', 'WAIT_FOR_CURRENT_QA') else 2
        else:
            result, code = apply(context, args.expected, args.witness, args.disposition, args.run_selected)
    except Refused as exc:
        result, code = {'decision': exc.decision, 'reason': exc.reason,
                        'child_started': False, 'global_stop': False}, exc.code
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        result, code = {'decision': 'LOCAL_INPUT_ERROR', 'reason': type(exc).__name__,
                        'child_started': False, 'global_stop': False}, 3
    if context is not None and hasattr(context, 'step_consumption'):
        result.setdefault('consumed', True)
        result.setdefault('consumption', context.step_consumption)
    if context is not None:
        result = context.output(result)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return code


if __name__ == '__main__':
    raise SystemExit(main())
