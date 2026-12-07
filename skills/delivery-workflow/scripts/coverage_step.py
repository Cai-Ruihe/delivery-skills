#!/usr/bin/env python3
"""Resolve one sustained-window coverage obligation at an adopted local entry."""
import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import runpy

shared = runpy.run_path(str(Path(__file__).with_name('continuation_step.py')))
VERSION, Invalid = shared['VERSION'], shared['Invalid']
require, stamp, read, reference, safe_path = (
    shared[k] for k in ('require', 'stamp', 'read', 'reference', 'path'))

def first(path, value):
    data = (json.dumps(value, ensure_ascii=False, indent=2) + '\n').encode()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    with os.fdopen(fd, 'wb') as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    return {'path': str(path), 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}

def blocks(raw):
    return [json.loads(item['text']) for item in raw.get('content', [])
            if item.get('type') == 'text' and item.get('text', '').startswith('{')]

def context(root, c, expected, now):
    require(c['schema'] == 'delivery.coverage.v1' and c['binding'] == expected['binding']
            and c['binding']['release'] == VERSION and c['source_ref'] == expected['source_ref']
            and c['owner'] == c['binding']['pm'], 'COVERAGE_BINDING_MISMATCH')
    for name in ('source_ref', 'outcome_ref', 'capability_ref'):
        reference(root, c[name])
    for name in ('sustained', 'required', 'authorized', 'stopped', 'outcome_complete'):
        require(type(c[name]) is bool, 'COVERAGE_FLAGS_REQUIRED')
    start, end = stamp(c['window']['start_utc']), stamp(c['window']['end_utc'])
    require(start < end and isinstance(c['obligation'], str) and c['obligation'],
            'COVERAGE_WINDOW_OR_OBLIGATION')
    needed = c['sustained'] and c['required'] and not c['stopped'] and not c['outcome_complete'] and now < end
    store = safe_path(root, c['storage'])
    require(store.is_dir(), 'EXISTING_COVERAGE_STORAGE_REQUIRED')
    key_data = {'project': c['binding']['project'], 'round': c['binding']['round'],
                'owner': c['owner'], 'obligation': c['obligation']}
    key = hashlib.sha256(json.dumps(key_data, sort_keys=True).encode()).hexdigest()
    prefix = store / ('coverage.' + key)
    return needed, start, end, prefix

def names(prefix):
    return {name: prefix.with_name(prefix.name + '.' + name + '.json')
            for name in ('intent', 'create', 'view', 'verified', 'cleanup_intent', 'cleanup_native', 'cleanup')}

def inspect(root, c, expected, now):
    needed, start, end, prefix = context(root, c, expected, now)
    paths = names(prefix)
    result = {'binding': c['binding'], 'obligation': c['obligation'], 'needed': needed,
              'gap_is_coverage': False, 'checked_utc': now.isoformat(), 'writes': 0, 'native_called': False}
    if paths['intent'].exists():
        intent, intent_ref = read(root, str(paths['intent']))
        require(intent['binding'] == c['binding'] and intent['source_ref'] == c['source_ref'],
                'PRIOR_COVERAGE_ATTEMPT_RECONCILE')
        require(intent['window'] == c['window'], 'COVERAGE_WINDOW_CHANGED')
        result['attempt_ref'] = intent_ref
        if not paths['create'].exists():
            return {**result, 'status': 'UNKNOWN', 'next': 'Reconcile the original registration attempt'}
        created, _ = read(root, str(paths['create']))
        actual = created['native_result']
        messages = blocks(actual)
        ack = [m for m in messages if m.get('mode') == 'create' and m.get('status') == 'ACTIVE'
               and isinstance(m.get('automationId'), str)]
        if actual.get('isError') is not False or len(ack) != 1:
            classification_ref = c.get('classification_ref')
            if classification_ref is not None:
                classified = shared['strict_record'](reference(root, classification_ref))
                _, raw_ref = read(root, str(paths['create']))
                require(classified['attempt_ref'] == intent_ref and classified['result_ref'] == raw_ref
                        and classified['status'] in ('denied', 'unsupported')
                        and classified['known_not_executed'] is True
                        and isinstance(classified['reason'], str) and classified['reason'].strip(),
                        'REGISTRATION_CLASSIFICATION_UNVERIFIED')
                reference(root, classified['source_ref'])
                return {**result, 'status': classified['status'].upper(), 'classification_ref': classification_ref,
                        'next': 'Report this exact failed capability; no replay or coverage claim'}
            return {**result, 'status': 'UNKNOWN', 'next': 'Read the original tool outcome; do not register again'}
        result['job_id'] = ack[0]['automationId']
        require(result['job_id'] and all(x.isascii() and (x.isalnum() or x in '-_') for x in result['job_id']),
                'UNSAFE_JOB_ID')
        if paths['cleanup'].exists():
            cleaned, _ = read(root, str(paths['cleanup']))
            require(cleaned['job_id'] == result['job_id'], 'CLEANUP_TARGET_MISMATCH')
            result.update(status='CLOSED_AS_OBSERVED', cleanup_ref=cleaned)
            if needed:
                result.update(status='COVERAGE_GAP', next='Resolve the still-open coverage obligation; no automatic replay')
            return result
        if not needed:
            return {**result, 'status': 'CLEANUP_REQUIRED', 'next': 'Close only this owned job and read it back'}
        if paths['verified'].exists():
            checked, checked_ref = read(root, str(paths['verified']))
            require(checked['binding'] == c['binding'] and checked['configuration']['id'] == result['job_id'],
                    'COVERAGE_READBACK_MISMATCH')
            config = Path.home()/'.codex/automations'/result['job_id']/'automation.toml'
            require(config.is_file() and not config.is_symlink()
                    and not any(p.is_symlink() for p in config.parents), 'COVERAGE_CONFIG_NO_LONGER_PRESENT')
            old_config = reference(root, checked['configuration']['config_ref'])
            import tomllib
            observed, pinned = tomllib.loads(config.read_text()), tomllib.loads(old_config.decode())
            keys = ('id', 'kind', 'name', 'target_thread_id', 'prompt', 'rrule', 'status', 'notification_policy', 'created_at')
            require(all(observed.get(key) == pinned.get(key) for key in keys), 'COVERAGE_CURRENT_CONFIG_CHANGED')
            return {**result, 'status': 'ENROLLED_CONFIG_VERIFIED', 'verified_ref': checked_ref,
                    'coverage_layers': {'configuration': True, 'natural_event': 'not assessed here',
                                        'busy_admission': c['busy_admission']},
                    'next': 'Observe actual native events, actions and consumption; retain the open outcome'}
        return {**result, 'status': 'NOT_ENROLLED', 'next': 'Complete exact registration readback'}
    if not needed:
        return {**result, 'status': 'NOT_REQUIRED', 'next': 'Keep actual effects and cleanup separate'}
    if now < start:
        return {**result, 'status': 'WINDOW_NOT_OPEN', 'next': 'Use the original authority start condition'}
    if not c['authorized']:
        return {**result, 'status': 'COVERAGE_AUTHORITY_UNRESOLVED', 'next': 'Read the applicable original grant'}
    capability = c['registration_capability']
    require(capability in ('available', 'unavailable', 'unknown'), 'COVERAGE_CAPABILITY_INVALID')
    if capability != 'available':
        return {**result, 'status': 'CAPABILITY_' + capability.upper(),
                'next': 'Name the exact unsupported or unavailable operation with evidence and report the unresolved coverage'}
    require(c['busy_admission'] in ('unknown', 'observed_idle_only', 'atomic_required'), 'BUSY_CAPABILITY_INVALID')
    if c['busy_admission'] == 'atomic_required':
        return {**result, 'status': 'CAPABILITY_ATOMIC_ADMISSION_UNSATISFIED',
                'next': 'Report the specific atomic-admission gap; it does not establish all host capabilities'}
    budget = c['budget']
    reference(root, budget['forecast_ref'])
    decimal = shared['Decimal']
    forecast = decimal(str(budget['complete_forecast_usd']))
    limit = decimal(str(budget['strict_limit_usd']))
    require(isinstance(budget['unit'], str) and budget['unit'] and forecast.is_finite()
            and limit.is_finite() and 0 <= forecast < limit, 'COVERAGE_UNIT_COST_UNRESOLVED')
    return {**result, 'status': 'ELIGIBLE_NOT_ATTEMPTED',
            'next': 'Use the authorized original-target registration path before leaving the sustained window'}

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True)
    parser.add_argument('--control', required=True)
    parser.add_argument('--expected', required=True)
    parser.add_argument('--native-json')
    parser.add_argument('mode', choices=('check', 'claim', 'authorize-create', 'record-create', 'record-view', 'snapshot-config',
                                        'verify', 'claim-cleanup', 'record-cleanup'))
    args = parser.parse_args()
    try:
        root = Path(args.root).resolve()
        c, cr = read(root, args.control)
        expected, er = read(root, args.expected)
        now = dt.datetime.now(dt.timezone.utc)
        result = inspect(root, c, expected, now)
        _, _, end, prefix = context(root, c, expected, now)
        paths = names(prefix)
        if args.mode == 'check':
            print(json.dumps({**result, 'control_ref': cr, 'expected_ref': er}))
            return 0 if result['status'] in ('NOT_REQUIRED', 'ENROLLED_CONFIG_VERIFIED', 'CLOSED_AS_OBSERVED') else 2
        if args.mode == 'claim':
            require(result['status'] == 'ELIGIBLE_NOT_ATTEMPTED', 'COVERAGE_NOT_ELIGIBLE_NO_REPLAY')
            enrollment = shared['strict_record'](reference(root, c['enrollment_ref']))
            require(enrollment['binding'] == c['binding'] and enrollment['authority']['source_ref'] == c['source_ref']
                    and stamp(enrollment['authority']['deadline_utc']) == stamp(enrollment['expires_utc']) == end,
                    'ENROLLMENT_COVERAGE_MISMATCH')
            arguments, slots, offset = shared['enrollment_arguments'](root, enrollment, now)
            require(stamp(slots[-1]) < end <= stamp(slots[-1]) + dt.timedelta(minutes=30),
                    'ENROLLMENT_DOES_NOT_COVER_WINDOW')
            require(read(root, args.control)[1] == cr and read(root, args.expected)[1] == er, 'COVERAGE_INPUT_CHANGED')
            intent = {'binding': c['binding'], 'source_ref': c['source_ref'], 'enrollment_ref': c['enrollment_ref'],
                      'window': c['window'],
                      'control_ref': cr, 'expected_ref': er,
                      'intent_utc': now.isoformat(), 'arguments': arguments,
                      'meaning': 'Reserved before create. Reconcile if interrupted; never infer not submitted.'}
            marker = first(paths['intent'], intent)
            print(json.dumps({**result, 'status': 'REGISTRATION_INTENT_RESERVED', 'arguments': arguments,
                              'expected_utc': slots, 'local_offset': offset, 'attempt_ref': marker}))
            return 0
        require(paths['intent'].exists(), 'REGISTRATION_ATTEMPT_REQUIRED')
        intent, intent_ref = read(root, str(paths['intent']))
        if args.mode == 'authorize-create':
            require(result['needed'] and c['authorized'] and not paths['create'].exists(),
                    'REGISTRATION_AUTHORITY_NO_LONGER_CURRENT')
            enrollment = shared['strict_record'](reference(root, intent['enrollment_ref']))
            arguments, _, _ = shared['enrollment_arguments'](root, enrollment, now)
            require(intent['enrollment_ref'] == c['enrollment_ref'] and intent['arguments'] == arguments
                    and intent['control_ref'] == cr and intent['expected_ref'] == er
                    and read(root, args.control)[1] == cr and read(root, args.expected)[1] == er,
                    'REGISTRATION_INTENT_CHANGED')
            print(json.dumps({'status': 'INTENT_STILL_WITHIN_AUTHORITY', 'attempt_ref': intent_ref}))
            return 0
        if args.mode in ('record-create', 'record-view'):
            require(args.native_json is not None, 'ORIGINAL_NATIVE_RESULT_REQUIRED')
            raw = shared['strict_record'](args.native_json)
            which = 'create' if args.mode == 'record-create' else 'view'
            marker = first(paths[which], {'attempt_ref': intent_ref, 'native_result': raw, 'recorded_utc': now.isoformat()})
            print(json.dumps({'status': 'NATIVE_RESULT_RECORDED', 'receipt_ref': marker, 'native_called': False}))
            return 0
        require('job_id' in result, 'EXACT_CREATED_JOB_REQUIRED')
        job = result['job_id']
        require(job and all(x.isalnum() or x in '-_' for x in job), 'UNSAFE_JOB_ID')
        original = Path.home()/'.codex/automations'/job/'automation.toml'
        if args.mode == 'snapshot-config':
            require(original.is_file() and not original.is_symlink()
                    and not any(p.is_symlink() for p in original.parents), 'OWNED_CONFIG_UNAVAILABLE')
            copied = prefix.with_name(prefix.name + '.config.toml')
            data = original.read_bytes()
            with copied.open('xb') as output:
                output.write(data)
            print(json.dumps({'status': 'CONFIG_SNAPSHOTTED', 'config_ref': {
                'path': str(copied), 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}}))
            return 0
        if args.mode == 'verify':
            create, _ = read(root, str(paths['create']))
            view, _ = read(root, str(paths['view']))
            copied = prefix.with_name(prefix.name + '.config.toml')
            data = copied.read_bytes()
            enrollment = shared['strict_record'](reference(root, c['enrollment_ref']))
            evidence = {'create': create['native_result'], 'view': view['native_result'], 'view_id': job,
                        'config_ref': {'path': str(copied), 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()},
                        'intent_utc': intent['intent_utc'], 'actual_create_arguments': intent['arguments']}
            config = shared['enrollment_readback'](root, enrollment, evidence, now)
            record = first(paths['verified'], {'action': 'ENROLLMENT_CONFIG_VERIFIED',
                                              'binding': c['binding'], 'configuration': config,
                                              'verified_utc': now.isoformat()})
            print(json.dumps({'status': 'ENROLLED_CONFIG_VERIFIED', 'verified_ref': record, 'configuration': config}))
            return 0
        if args.mode == 'claim-cleanup':
            require(result['status'] == 'CLEANUP_REQUIRED', 'OWNED_CLEANUP_NOT_DUE')
            marker = first(paths['cleanup_intent'], {'job_id': job, 'attempt_ref': intent_ref,
                                                     'intent_utc': now.isoformat()})
            print(json.dumps({'status': 'CLEANUP_INTENT_RESERVED', 'job_id': job, 'attempt_ref': marker}))
            return 0
        require(paths['cleanup_intent'].exists() and args.native_json is not None, 'CLEANUP_ATTEMPT_REQUIRED')
        raw = shared['strict_record'](args.native_json)
        first(paths['cleanup_native'], {'job_id': job, 'native_result': raw, 'recorded_utc': now.isoformat()})
        deleted, viewed = raw['delete_result'], raw['view_result']
        require(deleted.get('isError') is False and viewed.get('isError') is False
                and any(m.get('automationId') == job and m.get('deleteStatus') == 'deleted'
                        for m in blocks(deleted)) and not original.exists(), 'CLEANUP_UNVERIFIED_NO_REPLAY')
        record = first(paths['cleanup'], {'job_id': job, 'delete_result': deleted, 'view_result': viewed, 'config_absent': True,
                                         'observed_utc': now.isoformat(), 'queue_state': 'Unknown'})
        print(json.dumps({'status': 'CLOSED_AS_OBSERVED', 'cleanup_ref': record}))
        return 0
    except (Invalid, shared['InvalidOperation'], KeyError, TypeError, ValueError, OSError, AttributeError) as exc:
        print(json.dumps({'status': 'COVERAGE_RECONCILE', 'reason': str(exc) if isinstance(exc, Invalid)
                          else type(exc).__name__, 'native_called': False}))
        return 2

if __name__ == '__main__':
    raise SystemExit(main())
