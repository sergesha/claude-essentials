"""Validate only newly admitted MCP evidence relative to the actual publication."""
from .capture_control import CONTROL, floors_for, migrate, read_control
from .connector_capture import numeric_revision
from .git_store import git, package_identity
from ..contracts import AtlasError


def _routes(capture):
    routes = {}
    if not capture:
        return routes
    visible = {row['source_id'] for row in capture['canonical']}

    def route_for(row):
        route = row['route_id']
        state = routes.setdefault(route, {'identity': None, 'items': {}, 'visible': set(),
                                          'history': [], 'checkpoint': capture['checkpoints'].get(route)})
        if 'connector_kind' in row or 'configured_route_ref' in row:
            identity = (row.get('connector_kind'), row.get('configured_route_ref'))
            if (identity[0] not in ('custom-mcp', 'git-repo')
                    or not isinstance(identity[1], str) or not identity[1].strip()
                    or state['identity'] not in (None, identity)):
                raise AtlasError('capture_restricted', 'inconsistent retained route identity', 409)
            state['identity'] = identity
        return state

    for row in capture['routes']:
        if row['connector_kind'] == 'direct':
            continue
        state = route_for(row)
        state['items'][row['item_id']] = row
        if row['active'] and row['logical_source_id'] in visible:
            state['visible'].add(row['item_id'])
    for decision in capture['decisions']:
        if decision['status'] == 'complete':
            route_for(decision)['history'].append(decision)
    return routes


def _check_transition(control, before, after):
    for route, state in after.items():
        old = before.get(route)
        identity = state['identity']
        if old and old['identity'] and old['identity'] != identity:
            raise AtlasError('capture_restricted', 'selected route identity changed', 409)
        if old and all(old[k] == state[k] for k in ('items', 'history', 'checkpoint')) and (
                state['visible'] <= old['visible']):
            continue  # An explicit withdrawal does not admit new evidence.
        if identity is None:
            raise AtlasError('capture_restricted', 'unverifiable checkpoint identity', 409)
        kind, ref = identity
        if kind != 'custom-mcp':
            continue
        floors = floors_for(control, route, ref)
        for item, floor in floors.items():
            row = state['items'].get(item)
            if row is None or numeric_revision(row['revision']) <= floor:
                raise AtlasError('capture_unresolved', 'MCP route requires a newer complete correction', 422)


def check_admission(store, capture, base_publication):
    """Return the exact control OID for the guarded review/decision/READY CAS."""
    from .publication import Publications
    identity = package_identity(store.root, 'HEAD')
    after = _routes(capture)
    before = {}
    if after and base_publication:
        parent = Publications(store).read(base_publication)['content_commit']
        before = _routes(store.read(parent).get('source_capture'))
    bindings = [(route, row['identity'][1]) for route, row in after.items()
                if row['identity'] and row['identity'][0] == 'custom-mcp']
    oid, control = migrate(store.root, identity, bindings)
    _check_transition(control, before, after)
    return oid


def guarded_update(store, capture, ready, ref, target, oid):
    """An unrelated control writer may win. Re-evaluate before retrying."""
    from .publication import Publications
    zero = '0' * len(target)
    for attempt in range(2):
        transaction = f'verify {CONTROL} {oid}\n'
        if ref != Publications.ref:
            transaction += f'verify {Publications.ref} {ready or zero}\n'
        expected = (ready or zero) if ref == Publications.ref else zero
        transaction += f'update {ref} {target} {expected}\n'
        try:
            git(store.root, 'update-ref', '--stdin', data=transaction.encode())
            return
        except ValueError:
            if attempt or Publications(store).ready() != ready:
                raise
            new = check_admission(store, capture, ready)
            if new == oid:
                raise
            oid = new


def admission_status(store, identity, ready):
    """Read-only diagnostics. Never repair state during historical access."""
    try:
        oid, state = read_control(store.root, identity)
        affected = []
        if ready:
            capture = store.read(ready).get('source_capture')
            for route, row in _routes(capture).items():
                scope = state['routes'].get(route)
                if scope and row['identity'] == ('custom-mcp', scope['configured_route_ref']):
                    for item, floor in scope['floors'].items():
                        if item in row['items'] and numeric_revision(row['items'][item]['revision']) == floor:
                            affected.append({'route_id': route, 'item_id': item, 'revision': str(floor)})
        return {'control_oid': oid, 'restricted': not state['known'] or bool(state['legacy']),
                'disputed_current': affected}
    except (AtlasError, ValueError, OSError):
        return {'restricted': True, 'error': 'unverifiable admission controls'}
