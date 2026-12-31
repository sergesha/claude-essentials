"""Public source descriptors adapt to the retained native Wiki file boundary."""
import hashlib
import json
from pathlib import Path
from ..contracts import AtlasError
from ..core.wiki_stage import validate_source_records


def prepare_sources(items, remove_source_ids, previous_wiki, destination):
    if not isinstance(items, list) or not isinstance(remove_source_ids, list):
        raise AtlasError('invalid_request', 'sources and remove_source_ids must be arrays')
    retained = previous_wiki.get('sources', [])
    try:
        validate_source_records(retained)
    except ValueError as error:
        raise AtlasError('invalid_source', str(error), 422) from error
    previous = {row['source_id']: row for row in retained}
    removals = []
    for identity in remove_source_ids:
        if not isinstance(identity, str) or identity not in previous:
            raise AtlasError('unknown_source', 'explicit removal must name an existing source', 422)
        if identity in removals:
            raise AtlasError('invalid_request', 'duplicate source removal')
        removals.append(identity)
    filenames = {row['filename'].casefold(): identity for identity,row in previous.items()}
    descriptors = []
    seen = set()
    for item in items:
        if not isinstance(item, dict) or any(not isinstance(item.get(k), str) for k in ('source_id','name','content')):
            raise AtlasError('invalid_request', 'source_id, name and UTF-8 content are required')
        identity = item['source_id']
        if not identity or identity in seen or identity in removals:
            raise AtlasError('invalid_request', 'each source ID must have one update or removal')
        if not item['name'] or Path(item['name']).name != item['name']:
            raise AtlasError('invalid_request', 'source name must be a plain filename')
        try:
            raw = item['content'].encode('utf-8')
        except UnicodeError as error:
            raise AtlasError('invalid_request', 'UTF-8 source text required') from error
        seen.add(identity)
        filename = previous[identity]['filename'] if identity in previous else hashlib.sha256(identity.encode()).hexdigest()+'.txt'
        if Path(filename).name != filename or filename in ('', '.', '..'):
            raise AtlasError('invalid_source', 'retained source filename is unsafe', 422)
        owner = filenames.get(filename.casefold())
        if owner is not None and owner != identity:
            raise AtlasError('source_name_conflict', 'internal filename belongs to another source', 409)
        filenames[filename.casefold()] = identity
        descriptors.append(({'path':str(Path(destination)/filename), 'source_id':identity, 'name':item['name'],
            **{key:item[key] for key in ('source_time','valid_from','valid_to') if key in item}}, raw))
    Path(destination).mkdir(parents=True, exist_ok=False)
    for descriptor, raw in descriptors:
        Path(descriptor['path']).write_bytes(raw)
    return {'sources':[row for row,_ in descriptors],
            'remove_sources':[previous[identity]['filename'] for identity in removals]}


def _base(path):
    from ..core.git_store import GitStore, git
    from ..core.publication import Publications
    store = GitStore(path)
    return {'head':git(store.root, 'rev-parse', 'HEAD'), 'ready':Publications(store).ready()}


def wiki_workspace(native):
    correction = native/'corrected-workspace'
    return correction if correction.exists() else native/'workspace'


def source_recovery(request, path, prior):
    """Only direct imports with a known failure boundary can be resumed."""
    from ..core.provider_recovery import Recovery, read_attempt
    refused = AtlasError('unsafe_resume', 'inspect the import evidence and submit a new reviewed request', 409)
    if request.payload.get('captures') or not (prior/'error.json').is_file():
        raise refused
    try:
        base = json.loads((prior/'import-base.json').read_text())
        if base != _base(path) or base['ready'] != request.expected_publication:
            raise refused
        ledger = prior.parent/'provider-attempts'
        if not (prior/'native-request.json').exists():
            if not ledger.exists() and not (prior/'native').exists():
                return 'restart'
            raise refused
        # A partial child result or unknown dispatch is never a checkpoint.
        result = json.loads((prior/'native-result.json').read_text())
        native = prior/'native'
        execution = json.loads((native/'execution.json').read_text())
        if (not result.get('code') or execution['status'] != 'failed'
                or 'relations_seconds' in execution['stages']
                or (native/'relations.json').exists() or (native/'candidate.json').exists()):
            raise refused
        wiki = json.loads((native/'wiki.json').read_text())
        workspace = wiki_workspace(native)
        receipt = json.loads((workspace/'native-completion.json').read_text())
        if (wiki != json.loads((workspace/'stage-result.json').read_text())
                or receipt != wiki['native_responses']['native_completion']
                or receipt['tool'] != 'openwiki_finish' or receipt['result']['status'] != 'complete'):
            raise refused
        # Cache hits have no dispatch. Match each actual dispatch to its exact page request.
        pages = {}
        hashes = {}
        for file in native.glob('extraction-page-*.json'):
            raw = file.read_bytes()
            hashes[file.name] = hashlib.sha256(raw).hexdigest()
            trace = json.loads(raw)
            pages[Recovery.page_identity(trace['filename'], trace['page_request'])] = trace['reused']
        if hashes != execution.get('page_hashes', {}):
            raise refused
        authors = 0
        for unit in ledger.iterdir():
            state = read_attempt(unit/'state.json')
            if (state['outcome'] != 'response' or state['delivery'] != 'received'
                    or any((h['outcome'], h['delivery']) not in {('response','received'), ('retry','unsent')}
                           for h in state['history'])):
                raise refused
            if state['stage'] == 'wiki':
                authors += 1
            elif state['stage'] == 'open':
                pages.pop(state['page'])
            else:
                raise refused
        if authors != 1 or not all(pages.values()):
            raise refused
        return 'continue'
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise refused from error


def recover_sources(context):
    # Repeat admission under the worker's Atlas lock.
    source_recovery(context.request, context.atlas_path, context.previous_evidence)


def submit_sources(context):
    from ..atomic import write_private
    from ..native_pipeline import run_native
    if context.operation_id is not None:
        write_private(context.evidence/'import-base.json', json.dumps(_base(context.atlas_path)))
    result = run_native(context)
    if context.previous_evidence:
        result.data['recovery'] = 'continue' if (context.previous_evidence/'native/wiki.json').is_file() else 'restart'
    return result


def decide_type(context):
    from ..native_pipeline import run_native
    return run_native(context)
