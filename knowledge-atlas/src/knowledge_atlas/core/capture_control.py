"""One monotonic admission snapshot per Atlas. Call writers under AtlasLock."""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re

from ..contracts import AtlasError, require_canonical_uuid
from .git_store import git, package_identity

CONTROL = 'refs/knowledge-atlas/control'
VERSION = 1
_DURABLE = ('-c', 'core.fsync=loose-object,reference', '-c', 'core.fsyncMethod=fsync')


def _empty(identity, *, known):
    return {'version': VERSION, 'project_id': identity, 'known': known,
            'routes': {}, 'legacy': {}, 'rebaseline': None}


def _encode(state):
    return json.dumps(state, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('duplicate admission control key')
    return result


def _name(value):
    return isinstance(value, str) and bool(value.strip())


def _validate_floors(floors):
    if not isinstance(floors, dict) or any(
            not isinstance(item, str) or not item or type(n) is not int or not 0 <= n < 10**128
            for item, n in floors.items()):
        raise ValueError('invalid admission control floor')


def validate(state, identity):
    require_canonical_uuid(identity)
    if (not isinstance(state, dict) or state.keys() != _empty(identity, known=False).keys()
            or type(state['version']) is not int or state['version'] != VERSION
            or state['project_id'] != identity or type(state['known']) is not bool
            or not isinstance(state['routes'], dict) or not isinstance(state['legacy'], dict)):
        raise ValueError('invalid admission control schema or project')
    refs = set()
    for route, scope in state['routes'].items():
        if (not _name(route) or route == 'atlas:direct' or not isinstance(scope, dict)
                or scope.keys() != {'configured_route_ref', 'floors'}
                or not _name(scope['configured_route_ref']) or scope['configured_route_ref'] in refs):
            raise ValueError('invalid or ambiguous admission control route')
        refs.add(scope['configured_route_ref'])
        _validate_floors(scope['floors'])
    for fingerprint, floors in state['legacy'].items():
        if not re.fullmatch('[0-9a-f]{64}', fingerprint):
            raise ValueError('invalid legacy admission control key')
        _validate_floors(floors)
    attribution = state['rebaseline']
    if attribution is not None and (
            not isinstance(attribution, dict) or attribution.keys() != {'actor', 'reason', 'at'}
            or not all(map(_name, attribution.values()))
            or datetime.fromisoformat(attribution['at']).tzinfo is None):
        raise ValueError('invalid admission control attribution')


def _oid(repo):
    refs = git(repo, 'for-each-ref', '--format=%(refname) %(objectname) %(symref)', CONTROL)
    if not refs:
        return None
    fields = refs.split()
    if len(fields) != 2 or fields[0] != CONTROL:
        raise ValueError('invalid admission control ref')
    return fields[1]


def read_control(repo, identity):
    oid = _oid(repo)
    if not oid:
        return None, _empty(identity, known=False)
    if git(repo, '--no-replace-objects', 'cat-file', '-t', oid) != 'blob':
        raise ValueError('admission control must be a blob')
    raw = git(repo, '--no-replace-objects', 'cat-file', 'blob', oid, binary=True)
    state = json.loads(raw, object_pairs_hook=_unique)
    validate(state, identity)
    if _encode(state) != raw or git(repo, 'hash-object', '--stdin', data=raw) != oid:
        raise ValueError('noncanonical or corrupt admission control')
    return oid, state


def _sync_dirs(repo, *entries):
    # Git fsyncs file contents. Also persist newly created directories and
    # their entries on local filesystems supporting directory fsync.
    root = Path(git(repo, 'rev-parse', '--absolute-git-dir'))
    paths = {root}
    for entry in entries:
        path = root / entry
        while path != root:
            if path.is_dir():
                paths.add(path)
            path = path.parent
    for path in sorted(paths, key=lambda p: len(p.parts), reverse=True):
        fd = os.open(path, os.O_DIRECTORY | os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _write(repo, identity, previous, state):
    validate(state, identity)
    oid = git(repo, *_DURABLE, 'hash-object', '-w', '--stdin', data=_encode(state))
    _sync_dirs(repo, 'objects/' + oid[:2])
    git(repo, *_DURABLE, 'update-ref', '--no-deref', CONTROL, oid, previous or '0' * len(oid))
    _sync_dirs(repo, 'refs/knowledge-atlas')
    return oid


def initialize_control(repo, identity):
    """Only called while creating a new project, never to repair an existing one."""
    return _write(repo, identity, None, _empty(identity, known=True))


def _update(repo, identity, change):
    for _ in range(5):
        oid, state = read_control(repo, identity)
        updated = deepcopy(state)
        change(updated)
        if oid and updated == state:
            return oid, state
        try:
            written = _write(repo, identity, oid, updated)
        except ValueError:
            if _oid(repo) == oid:
                raise
            continue
        current = read_control(repo, identity)
        if current == (written, updated):
            return current
    raise ValueError('concurrent admission control update; retry from retained evidence')


def _merge(target, floors):
    _validate_floors(floors)
    for item, revision in floors.items():
        target[item] = max(target.get(item, -1), revision)


def _scope(state, route, ref):
    scope = state['routes'].get(route)
    if (scope and scope['configured_route_ref'] != ref or any(
            other != route and value['configured_route_ref'] == ref
            for other, value in state['routes'].items())):
        raise ValueError('ambiguous admission control route rename or reconfiguration')
    return scope and scope['floors']


def _add(state, route, ref, floors):
    _scope(state, route, ref)
    scope = state['routes'].setdefault(route, {'configured_route_ref': ref, 'floors': {}})
    _merge(scope['floors'], floors)


def merge_controls(target, other):
    """Join only identical namespaces. Unknown history dominates known history."""
    validate(other, target['project_id'])
    target['known'] &= other['known']
    for route, scope in other['routes'].items():
        _add(target, route, scope['configured_route_ref'], scope['floors'])
    for key, floors in other['legacy'].items():
        _merge(target['legacy'].setdefault(key, {}), floors)
    if other['rebaseline'] and (not target['rebaseline'] or
            other['rebaseline']['at'] > target['rebaseline']['at']):
        target['rebaseline'] = other['rebaseline']


def _legacy(directory):
    if directory.is_symlink():
        raise ValueError('invalid legacy admission control directory')
    if not directory.exists():
        return {}
    result = {}
    for path in directory.iterdir():
        if (path.is_symlink() or not path.is_file() or not re.fullmatch('[0-9a-f]{64}[.]json', path.name)):
            raise ValueError('unrecognized legacy admission control file')
        floors = json.loads(path.read_bytes(), object_pairs_hook=_unique)
        _validate_floors(floors)
        result[path.stem] = floors
    return result


def _resolve(state, bindings):
    for route, ref in bindings:
        raw = json.dumps([state['project_id'], route, ref]).encode()
        key = hashlib.sha256(raw).hexdigest()
        if key in state['legacy']:
            _add(state, route, ref, state['legacy'].pop(key))


def migrate(repo, identity, bindings=()):
    """Import sidecars by exact fingerprint. Keep originals for crash-safe replay."""
    directory = repo.parent / 'capture-disputes'
    legacy = _legacy(directory) if repo.name == 'atlas' else {}

    def change(state):
        for key, floors in legacy.items():
            _merge(state['legacy'].setdefault(key, {}), floors)
        existing = [(r, s['configured_route_ref']) for r, s in state['routes'].items()]
        _resolve(state, [*existing, *bindings])

    return _update(repo, identity, change)


def record_disputes(repo, identity, updates):
    def change(state):
        for (route, ref), floors in updates.items():
            _add(state, route, ref, floors)
    return _update(repo, identity, change)


def floors_for(state, route, ref):
    if not state['known'] or state['legacy']:
        raise AtlasError('capture_restricted', 'recover or rebaseline numeric admission controls', 409)
    try:
        return _scope(state, route, ref) or {}
    except ValueError as error:
        raise AtlasError('capture_restricted', str(error), 409) from error


def recover_control(base, *, actor, reason, bindings=(), newer=None):
    """Offline operator attestation after checking continuity and backup age."""
    from contextlib import ExitStack
    from ..locks import AtlasLock

    if not _name(actor) or not _name(reason):
        raise ValueError('operator and recovery reason required')
    base = Path(base).resolve()
    with ExitStack() as locks:
        locks.enter_context(AtlasLock(base))
        repo = base / 'atlas'
        identity = package_identity(repo, 'HEAD')
        migrate(repo, identity, bindings)
        incoming = None
        if newer is not None:
            source = Path(newer).resolve()
            locks.enter_context(AtlasLock(source))
            if package_identity(source / 'atlas', 'HEAD') != identity:
                raise ValueError('different Atlas project')
            _, incoming = migrate(source / 'atlas', identity, bindings)

        def change(state):
            if incoming:
                merge_controls(state, incoming)
            _resolve(state, bindings)
            if state['legacy']:
                raise ValueError('unmapped legacy floors require trusted route bindings')
            state['known'] = True
            state['rebaseline'] = {'actor': actor, 'reason': reason,
                                   'at': datetime.now(timezone.utc).isoformat()}
        return _update(repo, identity, change)[0]


def inventory(repo, identity):
    oid, state = read_control(repo, identity)
    if not oid:
        raise ValueError('missing required admission control')
    return {'version': VERSION, 'project_id': identity, 'ref': CONTROL, 'oid': oid,
            'sha256': hashlib.sha256(_encode(state)).hexdigest(),
            'restricted': not state['known'] or bool(state['legacy'])}


def merge_copies(mirror, identity, copies):
    """Write the join into the staging mirror only, never into a selected child."""
    def change(state):
        for source in copies:
            _, other = read_control(source, identity)
            merge_controls(state, other)
    _update(mirror, identity, change)


def mark_restricted(repo, identity):
    def change(state):
        state['known'] = False
    _update(repo, identity, change)
