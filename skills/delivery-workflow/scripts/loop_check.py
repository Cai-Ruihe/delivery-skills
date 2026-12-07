#!/usr/bin/env python3
"""Inspect selected fixed review and decision handoffs without dispatch or state writes."""
import argparse
import datetime as dt
import json
from pathlib import Path
import runpy
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from delivery_guard import same_scope

shared = runpy.run_path(str(Path(__file__).with_name('continuation_step.py')))
VERSION = shared['VERSION']
Invalid, require, stamp = (shared[k] for k in ('Invalid', 'require', 'stamp'))
read, reference, identity, strict_record = (shared[k] for k in ('read', 'reference', 'identity', 'strict_record'))


def review(root, control, request, binding, active):
    owner, author, evaluator = (control[k] for k in ('owner', 'author', 'evaluator'))
    require(identity(author) and identity(evaluator)
            and evaluator['thread_id'] not in (author['thread_id'], owner['thread_id']),
            'INDEPENDENT_EVALUATOR_REQUIRED')
    candidates = control['candidate_refs']
    require(isinstance(candidates, list) and candidates, 'CANDIDATE_REFS_REQUIRED')
    report_ref = control['report_ref']
    report_text = reference(root, report_ref).decode('utf-8')
    report = strict_record(report_text)
    require(report['binding'] == binding and report['author'] == author
            and report['evaluator'] == evaluator and report['candidate_refs'] == candidates,
            'REPORT_BINDING_MISMATCH')
    for item in candidates:
        reference(root, item)
    reference(root, report['evidence_ref'])
    require(report['verdict'] in ('accept', 'limited', 'fail', 'unverified'), 'VERDICT')
    if request['use'] == 'read':
        return {'status': 'REVIEW_READY' if active else 'REVIEW_SETTLEMENT_READ',
                'report_text': report_text}
    require(request['use'] == 'adoption_basis', 'REVIEW_USE')
    disposition_ref = control['disposition_ref']
    disposition = strict_record(reference(root, disposition_ref))
    require(disposition['binding'] == binding and disposition['owner'] == owner
            and disposition['report_ref'] == report_ref, 'DISPOSITION_BINDING_MISMATCH')
    require(disposition['choice'] == 'accept_scope' and report['verdict'] in ('accept', 'limited')
            and isinstance(report['accepted_scopes'], list) and isinstance(request['scope'], str)
            and bool(request['scope']) and request['scope'] == disposition['scope']
            and request['scope'] in report['accepted_scopes'], 'SCOPE_NOT_ACCEPTED')
    reference(root, disposition['reason_ref'])
    return {'status': 'REVIEW_BASIS_MATCHES', 'report_text': report_text,
            'disposition_ref': disposition_ref}


def decision(root, control, request, binding, now, active):
    decision_ref = control['decision_ref']
    text = reference(root, decision_ref).decode('utf-8')
    record = strict_record(text)
    require(record['binding'] == binding and record['recipient'] == control['owner'],
            'DECISION_BINDING_MISMATCH')
    source_text = reference(root, record['source_ref']).decode('utf-8')
    kind = record['kind']
    require(kind in ('selection', 'preference', 'one_action', 'standing_rule'), 'DECISION_KIND')
    valid = now < stamp(record['valid_until_utc'])
    use = request['use']
    if use == 'read':
        return {'status': 'DECISION_READY' if active and valid else 'DECISION_SETTLEMENT_READ',
                'kind': kind, 'source_text': source_text}
    require(use == 'check_action', 'DECISION_USE')
    require(valid, 'DECISION_EXPIRED')
    require(kind == 'one_action', 'ONE_ACTION_GRANT_REQUIRED')
    action = request['action']
    require(isinstance(action, dict) and set(action) == {'operation', 'target', 'scope'}
            and all(isinstance(action[k], str) and action[k].strip() for k in ('operation', 'target'))
            and (not isinstance(action['scope'], str) or bool(action['scope'].strip()))
            and same_scope(action, record['action']) and same_scope(action, control['prepared_action']),
            'ACTION_SCOPE_MISMATCH')
    require(now < stamp(control['start_by_utc']), 'INTERNAL_START_CUTOFF')
    require(stamp(control['prepared_utc']) <= now, 'PREPARATION_NOT_OBSERVED')
    require(control['attempt_state'] == 'none', 'RECONCILE_ORIGINAL_NO_REPLAY')
    reference(root, control['preparation_ref'])
    return {'status': 'DECISION_SCOPE_MATCHES', 'kind': kind, 'source_text': source_text,
            'decision_ref': decision_ref}


def inspect(root, control, request, now):
    binding = control['binding']
    require(control['schema'] == 'delivery.loop-check.v1'
            and set(binding) == {'project', 'round', 'release', 'generation'}
            and all(isinstance(v, str) and v for v in binding.values()), 'CONTROL_BINDING')
    require(request['binding'] == binding and binding['release'] == VERSION, 'STALE_BINDING')
    require(identity(control['owner']) and request['owner'] == control['owner'], 'OWNER_MISMATCH')
    require(type(control['cancelled']) is bool, 'CANCEL_STATE_REQUIRED')
    active = not control['cancelled'] and now < stamp(control['deadline_utc'])
    require(active or request['use'] == 'read', 'CLOSEOUT_ONLY')
    if request['kind'] == 'evaluation':
        return review(root, control, request, binding, active)
    require(request['kind'] == 'decision', 'HANDOFF_KIND')
    return decision(root, control, request, binding, now, active)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('root', 'control', 'request'):
        parser.add_argument('--' + name, required=True)
    args = parser.parse_args()
    try:
        root = Path(args.root).resolve()
        control, control_ref = read(root, args.control)
        request, request_ref = read(root, args.request)
        result = inspect(root, control, request, dt.datetime.now(dt.timezone.utc))
        print(json.dumps({**result, 'control_ref': control_ref, 'request_ref': request_ref,
                          'writes': 0, 'sends': 0, 'grants_authority': False}))
        return 0
    except (Invalid, KeyError, TypeError, ValueError, OSError, AttributeError) as exc:
        print(json.dumps({'status': 'REFUSED', 'reason': str(exc) if isinstance(exc, Invalid)
                          else type(exc).__name__, 'writes': 0, 'sends': 0,
                          'grants_authority': False}))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
