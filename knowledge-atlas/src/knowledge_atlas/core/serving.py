"""Published knowledge and visibility evidence prepared from accepted content."""
import json
from pathlib import Path
import re
import tempfile

from ..atomic import write_private
from .decision_receipts import matching_decision_receipt
from .git_store import git, package_identity
from .graph_stage import graph_edges, records_for


FILENAME = 'serving.json'
FORMAT = 1
OVERRIDES = 'rebuilt-projections-v1'
# Archive/index qualification artifacts stay in publication.json.
RECEIPT_FIELDS = ('content_commit', 'previous_publication', 'accepted_at', 'published_at',
                  'acceptance_kind', 'acceptance_channel', 'profile_id', 'database',
                  'graph_commit', 'search_checkpoint', 'ready', 'projection_scope')
SOURCE_METADATA = {
    'id', 'source_id', 'filename', 'name', 'path', 'sha256', 'source_time', 'recorded_at',
    'valid_from', 'valid_to', 'edition', 'version', 'package_id', 'package_commit',
    'local_record_id', 'mounts', 'package_accepted_at', 'atlas_accepted_at', 'inclusions',
}


def source_metadata(record):
    payload = json.loads(record['payload'])
    metadata = {name: payload[name] for name in SOURCE_METADATA & payload.keys()}
    original = payload.get('original_provenance')
    if isinstance(original, dict):
        fields = {'source_id', 'producer_path', 'text_sha256', 'original_digests', 'renderer_id', 'temporal'}
        metadata['original_provenance'] = {name: original[name] for name in fields & original.keys()}
    return {**record, 'text': '', 'payload': json.dumps(metadata, ensure_ascii=False, sort_keys=True)}


def install_projection_overrides(store, projections):
    """Activate a fully prepared generation of exact local projection bindings."""
    root = store.base / OVERRIDES
    root.mkdir(exist_ok=True, mode=0o700)
    generation = Path(tempfile.mkdtemp(dir=root))
    identity = package_identity(store.root, 'HEAD')
    for publication, receipt in projections.items():
        if not re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', publication):
            raise ValueError('invalid rebuilt publication identity')
        row = {'publication': publication, 'package_id': identity, 'projection': compact_receipt(receipt)}
        write_private(generation / (publication + '.json'), json.dumps(row))
    write_private(root / 'current', generation.name + '\n')


def projection_override(store, publication):
    root = store.base / OVERRIDES
    try:
        generation = (root / 'current').read_text().strip()
    except FileNotFoundError:
        # Older restores keep a single inventory until an explicit preparation.
        legacy = store.base / 'rebuilt-projections.json'
        if not legacy.exists():
            return None
        mapping = json.loads(legacy.read_text())
        if not isinstance(mapping, dict):
            raise ValueError('invalid rebuilt projection inventory')
        if publication not in mapping:
            return None
        if not isinstance(mapping[publication], dict):
            raise ValueError('invalid rebuilt projection binding')
        return mapping[publication]
    if not re.fullmatch(r'[a-zA-Z0-9_-]+', generation):
        raise ValueError('invalid rebuilt projection generation')
    path = root / generation / (publication + '.json')
    try:
        row = json.loads(path.read_text())
    except FileNotFoundError:
        return None  # This publication can postdate the rebuild.
    if (not isinstance(row, dict) or not isinstance(row.get('projection'), dict)
            or row.get('publication') != publication
            or row.get('package_id') != package_identity(store.root, 'HEAD')):
        raise ValueError('rebuilt projection belongs to a different project or publication')
    return row['projection']


def index_legacy_overrides(store):
    legacy = store.base / 'rebuilt-projections.json'
    if not legacy.exists() or (store.base / OVERRIDES / 'current').exists():
        return
    projections = json.loads(legacy.read_text())
    if not isinstance(projections, dict):
        raise ValueError('invalid rebuilt projection inventory')
    install_projection_overrides(store, projections)


def compact_receipt(receipt):
    return {key: receipt[key] for key in RECEIPT_FIELDS if key in receipt}


def chunk_manifest(chunks):
    return [['Chunk/' + row['key'], row['record'], row['start'], row['end']] for row in chunks]


def receipt_blob(store, publication):
    return git(store.root, 'rev-parse', '--verify', publication + ':publication.json')


def require_receipt_blob(store, publication, expected):
    if receipt_blob(store, publication) != expected or git(store.root, 'cat-file', '-t', expected) != 'blob':
        raise ValueError('published knowledge disagrees with its publication receipt object')


def child_pins(store, snapshot):
    children = {(row['package_id'], row['commit']): row['snapshot']
                for row in snapshot.get('included_packages', [])}
    for module in snapshot['manifest']['modules'].values():
        if module.get('kind') != 'atlas':
            continue
        child = store._module_store(store.root, module)
        publication = module['publication']
        receipt = json.loads(git(child.root, 'show', publication + ':publication.json'))
        yield {'module': module, 'receipt': compact_receipt(receipt),
               'publication_blob': receipt_blob(child, publication),
               'children': list(child_pins(child, children[module['package_id'], module['commit']]))}


def verify_child_decisions(store, children):
    visited = set()

    def verify(owner, pins):
        for pin in pins:
            module, receipt = pin['module'], pin['receipt']
            publication = module['publication']
            child = owner._module_store(owner.root, module)
            token = (child.root, publication)
            if token in visited:
                continue
            visited.add(token)
            if (package_identity(child.root, publication) != module['package_id']
                    or receipt['content_commit'] != module['commit']):
                raise ValueError('included publication identity does not match the pinned content')
            require_receipt_blob(child, publication, pin['publication_blob'])
            if not matching_decision_receipt(child, receipt):
                raise ValueError('included publication lacks its matching acceptance decision')
            verify(child, pin['children'])

    verify(store, children)


def ground_sets(store, content, records, publications, previous):
    """Keep only the visibility graph of the exact grounds cited by this state."""
    current_ids = {row['@id'] for row in records}
    seen = set()
    snapshots = {}
    grounds = {}
    pending = []

    def enqueue(row):
        if row['@id'].startswith('Record/knowledge-'):
            pending.extend((citation.get('source_package_id'), citation['source_commit'],
                            citation['record_id'])
                           for citation in json.loads(row['payload'])['provenance'])

    for row in records:
        enqueue(row)
    while pending:
        package, commit, record_id = pending.pop()
        token = (package, commit, record_id)
        if token in seen:
            continue
        seen.add(token)
        key = (package, commit)
        if key not in snapshots:
            try:
                snapshot = (store.read_package(package, commit, atlas_commit=content)
                            if package else store.read(commit))
                snapshots[key] = {row['@id']: row for row in records_for(snapshot, commit, namespace=package)}
            except (KeyError, ValueError, OSError):
                snapshots[key] = {}
        row = snapshots[key].get(record_id)
        if row is None:
            continue
        # Visibility uses links and the provenance of structured records. Keep
        # those dependencies without embedding historical document bodies.
        proof = {'@id': record_id, 'links': row['links']}
        if record_id.startswith('Record/knowledge-'):
            proof['payload'] = json.dumps({'provenance': json.loads(row['payload'])['provenance']})
        grounds.setdefault(key, {})[record_id] = proof
        pending.extend((package, commit, ref.split('/data/')[-1]) for ref in row['links'])
        enqueue(row)

    unresolved = {rid for rows in grounds.values() for rid in rows} - current_ids
    known = set()
    while unresolved and previous:
        receipt = publications.read(previous)
        old_content = receipt['content_commit']
        for row in records_for(store.read(old_content), old_content):
            known.add(row['@id'])
            known.update(row['links'])
        unresolved -= known
        previous = receipt['previous_publication']
    return ([{'package': package, 'commit': commit, 'records': docs}
             for (package, commit), docs in grounds.items()], sorted(known.intersection(
                 rid for docs in grounds.values() for rid in docs)))


def prepare(publications, snapshot, receipt, publication_blob, chunks=None):
    content = receipt['content_commit']
    records = records_for(snapshot, content)
    grounds, historical_ids = ground_sets(publications.store, content, records, publications,
                                          receipt['previous_publication'])
    by_id = {row['@id']: source_metadata(row) if row['kind'] == 'source' else row for row in records}
    return {
        'format': FORMAT,
        'package_id': snapshot['manifest']['package_id'],
        'recorded_at': snapshot['manifest']['recorded_at'],
        'publication_blob': publication_blob,
        'receipt': compact_receipt(receipt),
        'records': by_id,
        'graph': graph_edges(by_id),
        'grounds': grounds,
        'historical_ids': historical_ids,
        'children': list(child_pins(publications.store, snapshot)),
        'chunks': chunks,
    }


def read(store, publication):
    state = json.loads(git(store.root, 'show', publication + ':' + FILENAME))
    if not isinstance(state, dict) or type(state.get('format')) is not int or state['format'] != FORMAT:
        raise ValueError('unsupported publication serving format')
    return state
