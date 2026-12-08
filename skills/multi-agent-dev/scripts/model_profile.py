#!/usr/bin/env python3
"""Capture a local Codex catalog or prepare exact model arguments from fixed evidence."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess

VERSION = 'delivery-skills-2026-12-08-r1'
FAMILIES = {'astra': (6, 2), 'sol': (6, 2), 'luna': (6, 0)}
DEFAULTS = {'worker': ('luna', 'max'), 'orchestrator': ('sol', 'medium')}
EFFORTS = {'none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max', 'ultra'}
STABLE = re.compile(r'gpt-([1-9][0-9]{0,3})(?:\.([1-9][0-9]{0,3}))?-(astra|sol|luna)')
NON_STABLE = r'preview|beta|alpha|experimental|snapshot|deprecated|retired|release[-_ ]+candidate|pre[-_ ]*release|rc[-_ ]*[0-9]*'
CHANNEL = re.compile(rf'-(?:{NON_STABLE})(?:-[a-z0-9.-]+)?$')
DISPLAY_STAGE = re.compile(rf'\b(?:{NON_STABLE})\b', re.IGNORECASE)
MAX_RECORD = 2_000_000
FRESH_SECONDS = 1800


class Refusal(Exception):
    """A bounded preparation refusal."""


def require(condition, reason):
    if not condition:
        raise Refusal(reason)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def no_duplicate_keys(items):
    result = {}
    for key, value in items:
        require(key not in result, 'DUPLICATE_JSON_KEY')
        result[key] = value
    return result


def parse(data):
    return json.loads(data, object_pairs_hook=no_duplicate_keys)


def read_under(root, path, limit=MAX_RECORD):
    p = root / path
    require(not any(part.is_symlink() for part in (p, *p.parents)), 'SYMLINK_NOT_ALLOWED')
    require(p.resolve().is_relative_to(root) and p.is_file(), 'OUTSIDE_ROOT_OR_MISSING')
    with p.open('rb') as f:
        data = f.read(limit + 1)
    require(len(data) <= limit, 'RECORD_TOO_LARGE')
    return data


def fixed(root, ref, limit=MAX_RECORD):
    require(isinstance(ref, dict) and set(ref) == {'path', 'bytes', 'sha256'}
            and type(ref['bytes']) is int and ref['bytes'] >= 0, 'FIXED_REFERENCE_REQUIRED')
    data = read_under(root, ref['path'], limit)
    require(len(data) == ref['bytes'] and digest(data) == ref['sha256'], 'REFERENCE_CHANGED')
    return data


def timestamp(value):
    t = datetime.fromisoformat(value.replace('Z', '+00:00'))
    require(t.tzinfo is not None, 'TIMEZONE_REQUIRED')
    return t.astimezone(timezone.utc)


def text_id(value):
    return isinstance(value, str) and bool(value.strip())


def model_version(slug):
    m = STABLE.fullmatch(slug)
    return ((int(m[1]), int(m[2] or 0)), m[3]) if m else None


def catalog_rows(raw):
    require(isinstance(raw, dict) and isinstance(raw.get('models'), list)
            and raw['models'], 'CATALOG_SCHEMA')
    output = []
    seen = set()
    for row in raw['models']:
        slug = row['slug']
        require(isinstance(slug, str) and bool(re.fullmatch(r'[a-z0-9.-]+', slug)),
                'CATALOG_SLUG')
        require(slug not in seen, 'DUPLICATE_MODEL')
        seen.add(slug)
        require(row['visibility'] in ('list', 'hide') and type(row['supported_in_api']) is bool,
                'CATALOG_AVAILABILITY_SCHEMA')
        levels = row['supported_reasoning_levels']
        require(isinstance(levels, list), 'CATALOG_EFFORT_SCHEMA')
        efforts = [v['effort'] for v in levels]
        require(all(v in EFFORTS for v in efforts) and len(efforts) == len(set(efforts)),
                'CATALOG_EFFORT_SCHEMA')
        require(text_id(row.get('display_name')), 'CATALOG_DISPLAY_NAME_REQUIRED')
        compact = {k: row[k] for k in ('slug', 'display_name', 'visibility', 'supported_in_api')}
        compact['supported_reasoning_levels'] = [{'effort': x} for x in efforts]
        if 'release_stage' in row:
            require(row['release_stage'] in ('stable', 'preview', 'beta', 'alpha', 'retired',
                                              'release_candidate', 'deprecated', 'experimental'),
                    'CATALOG_STAGE_SCHEMA')
            compact['release_stage'] = row['release_stage']
        output.append(compact)
    return output


def capture():
    result = subprocess.run(['codex', 'debug', 'models'], capture_output=True, timeout=45)
    now = datetime.now(timezone.utc)
    require(result.returncode == 0, 'OFFICIAL_CATALOG_UNAVAILABLE')
    require(len(result.stdout) <= MAX_RECORD, 'CATALOG_TOO_LARGE')
    return {'status': 'CATALOG_CAPTURED', 'schema': 'delivery.model-catalog.v2',
            'source': 'codex debug models', 'host_id': 'local',
            'observed_utc': now.isoformat(), 'raw_sha256': digest(result.stdout),
            'models': catalog_rows(parse(result.stdout))}


def choose(rows, profile, role, authority):
    family, effort, kind = (profile[k] for k in ('family', 'effort', 'kind'))
    require(family in FAMILIES and effort in EFFORTS and kind in ('family', 'pin'),
            'PROFILE_SCHEMA')
    if authority == 'skill_default':
        require(DEFAULTS.get(role) == (family, effort) and kind == 'family', 'DEFAULT_ROLE_PROFILE_MISMATCH')
    else:
        require(authority == 'owner', 'OWNER_POLICY_REQUIRED')

    versions = {}
    for row in rows:
        slug = row['slug']
        if row['visibility'] != 'list' or row['supported_in_api'] is not True:
            continue
        if (row.get('release_stage', 'stable') != 'stable' or CHANNEL.search(slug)
                or DISPLAY_STAGE.search(row['display_name'])):
            continue
        version = model_version(slug)
        if version and version[1] == family:
            if kind == 'family' or slug == profile.get('model'):
                label = re.sub(r'[-\s\u2010-\u2015]+', '-', row['display_name'].strip().casefold())
                require(row.get('release_stage') == 'stable' or label == slug,
                        'UNCONFIRMED_STABLE_LABEL')
                versions[version[0]] = row
        elif kind == 'family' and slug.startswith('gpt-') and re.search(rf'-{family}(?:-|$)', slug):
            raise Refusal('UNKNOWN_FAMILY_VERSION_FORMAT')

    if kind == 'pin':
        pin = profile['model']
        version = model_version(pin)
        require(version is not None and version[1] == family, 'PIN_FAMILY_MISMATCH')
        selected = versions.get(version[0])
        require(selected is not None and selected['slug'] == pin, 'PIN_NOT_AVAILABLE')
    else:
        require(versions, 'NO_STABLE_AVAILABLE_MODEL')
        minimum = FAMILIES[family]
        if 'minimum_model' in profile:
            bound = model_version(profile['minimum_model'])
            require(bound is not None and bound[1] == family, 'MINIMUM_FAMILY_MISMATCH')
            minimum = max(minimum, bound[0])
        newest = max(versions)
        require(newest >= minimum, 'MODEL_DOWNGRADE_REQUIRES_NEW_POLICY')
        selected = versions[newest]
    require({'effort': effort} in selected['supported_reasoning_levels'], 'SELECTED_MODEL_LACKS_EFFORT')
    return selected['slug'], effort


def check_route(root, req, model, effort):
    target, operation = req['target'], req['operation']
    route = parse(fixed(root, req['route_ref']))
    require(route['host_id'] == target['host_id'] and route['operation'] == operation,
            'ROUTE_BINDING_MISMATCH')
    fixed(root, route['source_ref'])
    require(route['explicit_profile'] is True, 'EXPLICIT_PROFILE_PRECEDENCE_UNPROVED')
    levels = route['supported_profiles'].get(model, [])
    require(isinstance(levels, list) and all(x in EFFORTS for x in levels), 'ROUTE_PROFILE_SCHEMA')
    require(effort in levels, 'EXACT_PROFILE_UNSUPPORTED_BY_ROUTE')
    cfg = parse(fixed(root, req['override_ref']))
    require(cfg['target'] == target and cfg['operation'] == operation, 'OVERRIDE_TARGET_MISMATCH')
    fixed(root, cfg['source_ref'])
    custom = cfg['custom_agent']
    require(custom != 'unknown', 'CUSTOM_AGENT_PRECEDENCE_UNKNOWN')
    if custom != 'none':
        require(custom == {'model': model, 'effort': effort}, 'CUSTOM_AGENT_PROFILE_CONFLICT')
    inherited = {key: cfg[key] for key in ('global_default', 'project_default', 'saved_profile')}
    for value in inherited.values():
        require(value in ('absent', 'unknown') or (isinstance(value, dict)
                and set(value) == {'model', 'effort'} and all(map(text_id, value.values()))),
                'INHERITED_PROFILE_SCHEMA')
    return {'custom_agent': custom, 'observed_inheritance': inherited,
            'selection': 'explicit_model_and_effort', 'effective_model': 'unknown'}


def resolve(root, req, now):
    require(req['schema'] == 'delivery.model-request.v1', 'REQUEST_SCHEMA')
    binding = req['binding']
    require(set(binding) == {'project', 'round', 'release', 'generation'}
            and all(map(text_id, binding.values())) and binding['release'] == VERSION,
            'STALE_OR_UNSUPPORTED_BINDING')
    require(now < timestamp(req['deadline_utc']) and req['cancelled'] is False, 'CLOSEOUT_ONLY')
    if req['state'] != 'ready':
        reasons = {'in_flight': 'IN_FLIGHT_NO_MIGRATION', 'unknown_submit': 'RECONCILE_ORIGINAL_NO_REPLAY',
                   'refused': 'KEEP_ORIGINAL_REFUSAL', 'completed': 'PRIOR_EXECUTION_NO_REPLAY'}
        raise Refusal(reasons.get(req['state'], 'REQUEST_STATE_UNSUPPORTED'))

    target, operation = req['target'], req['operation']
    require(operation in ('spawn', 'resume'), 'OPERATION_UNSUPPORTED')
    key = 'task_name' if operation == 'spawn' else 'thread_id'
    require(set(target) == {'host_id', 'role', key} and all(map(text_id, target.values())),
            'TARGET_SCHEMA')
    require(target['role'] in ('worker', 'orchestrator', 'appointed'), 'TARGET_ROLE')
    require(operation != 'spawn' or re.fullmatch(r'[a-z0-9_]+', target[key]), 'TASK_NAME')
    policy = parse(fixed(root, req['policy_ref']))
    require(policy['binding'] == binding and policy['target'] == target, 'POLICY_BINDING_MISMATCH')
    fixed(root, policy['intent_ref'])

    snapshot = parse(fixed(root, req['catalog_ref']))
    require(snapshot['status'] == 'CATALOG_CAPTURED' and snapshot['schema'] == 'delivery.model-catalog.v2'
            and snapshot['source'] == 'codex debug models' and snapshot['host_id'] == target['host_id'] == 'local',
            'CATALOG_SOURCE_OR_HOST_UNSUPPORTED')
    require(re.fullmatch(r'[a-f0-9]{64}', snapshot['raw_sha256']), 'CATALOG_SOURCE_HASH')
    age = (now - timestamp(snapshot['observed_utc'])).total_seconds()
    require(0 <= age <= FRESH_SECONDS, 'CATALOG_STALE_OR_FUTURE')
    model, effort = choose(catalog_rows(snapshot), policy['profile'], target['role'], policy['authority'])
    coverage = check_route(root, req, model, effort)
    body = fixed(root, req['body_ref'], limit=16384).decode('utf-8')
    require(body.strip() and '\x00' not in body, 'BODY_INVALID')
    if operation == 'spawn':
        args = {'task_name': target[key], 'model': model, 'reasoning_effort': effort,
                'fork_turns': 'none', 'message': body}
    else:
        args = {'threadId': target[key], 'hostId': target['host_id'], 'model': model,
                'thinking': effort, 'prompt': body}
    return {'status': 'PROFILE_PREPARED', 'binding': binding, 'target': target,
            'operation': operation, 'intent_ref': policy['intent_ref'], 'profile': policy['profile'],
            'catalog_observed_utc': snapshot['observed_utc'],
            **{k: req[k] for k in ('catalog_ref', 'policy_ref', 'route_ref', 'override_ref', 'body_ref')},
            'coverage': coverage, 'tool_arguments': args}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('capture')
    select = sub.add_parser('resolve')
    select.add_argument('--root', required=True)
    select.add_argument('--request', required=True)
    select.add_argument('--request-sha256', required=True)
    args = parser.parse_args()
    try:
        if args.command == 'capture':
            result = capture()
        else:
            root = Path(args.root).resolve()
            data = read_under(root, args.request)
            require(digest(data) == args.request_sha256, 'REQUEST_CHANGED')
            result = resolve(root, parse(data), datetime.now(timezone.utc))
            result['request_sha256'] = args.request_sha256
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (Refusal, KeyError, TypeError, ValueError, OSError, AttributeError, subprocess.TimeoutExpired) as ex:
        print(json.dumps({'status': 'PROFILE_REFUSED', 'reason': str(ex) if isinstance(ex, Refusal)
                          else type(ex).__name__, 'tool_arguments': None}))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
