"""Atlas identity and status reuse PoC9's canonical Git package and refs."""
from datetime import datetime, timezone
import json
from ..contracts import ActionResult, AtlasError
from ..core.git_store import GitStore, _repo, _json, _commit, git, package_ontology_language
from ..core.ontology_language import DEFAULT_ONTOLOGY_LANGUAGE, validate_ontology_language
from ..core.publication import Publications
from ..core.decision_receipts import decision_inventory, review_inventory
from ..operations import register_atlas, database
from ..project_registry import list_projects, project_store, resolve_project


def create_atlas(context):
    path = context.atlas_path
    try:
        ontology_language = validate_ontology_language(context.request.payload.get("ontology_language", DEFAULT_ONTOLOGY_LANGUAGE))
    except ValueError as error:
        raise AtlasError("invalid_request", str(error)) from error
    if path.exists():
        raise AtlasError('destination_exists', 'create requires an unused atlas path', 409)
    path.mkdir(parents=True, exist_ok=False)
    store = GitStore(path)
    identity = _repo(store.root, ontology_language=ontology_language)
    _json(store.root/'manifest.json', {'package_id':identity, 'status':'candidate', 'accepted_at':None, 'proposal_base_publication':None,
           'recorded_at':datetime.now(timezone.utc).isoformat(), 'modules':{}})
    commit = _commit(store.root, 'Initialize empty atlas package')
    from ..core.capture_control import initialize_control
    initialize_control(store.root, identity)
    register_atlas(context.service, identity, path)
    return ActionResult(data={'atlas_id':identity,'path':str(path),'content_commit':commit,'ontology_language':ontology_language},
                        canonical_effects={'created_atlas':identity})


def list_atlases(service, request):
    if request.atlas_id is not None or request.payload:
        raise AtlasError('invalid_request', 'atlas.list takes no project selector or payload')
    projects = []
    for entry in list_projects(service):
        try:
            binding = resolve_project(service, entry.atlas_id)
            ready = Publications(GitStore(binding.path)).ready()
            status = 'ready' if ready else 'unpublished'
        except (AtlasError, ValueError, OSError):
            ready = None
            status = 'unavailable'
        projects.append({'atlas_id': entry.atlas_id, 'name': entry.path.name, 'publication': ready, 'status': status})
    return ActionResult(data={'projects': projects})


def open_atlas(context):
    binding = context.project_binding
    return ActionResult(data={'atlas_id': binding.atlas_id, 'path': str(binding.path),
                              'ontology_language':package_ontology_language(GitStore(binding.path).root,'HEAD')},
                        publication=Publications(GitStore(binding.path)).ready())


def atlas_status(context):
    store = project_store(context.service, context.atlas_path)
    identity = json.loads(git(store.root, 'show', 'HEAD:package.json'))['package_id']
    def refs(prefix):
        return git(store.root, 'for-each-ref', '--format=%(objectname)', prefix).splitlines()
    with database(context.service) as db:
        active = [dict(row) for row in db.execute(
            "SELECT operation_id,state FROM operations WHERE json_extract(request, '$.atlas_id')=? "
            "AND state IN ('queued','running')", (identity,))]
    pubs = Publications(store)
    from ..core.capture_admission import admission_status
    ready = pubs.ready()
    candidates = refs('refs/poc9/proposals/')
    statuses = dict.fromkeys(candidates, 'pending_review')
    # A candidate may have multiple recorded decisions. An accepted effect is
    # durable even when a later decision comments on the same candidate.
    receipts = sorted((entry['receipt'] for entry in decision_inventory(store)),
                      key=lambda r: (datetime.fromisoformat(r['decided_at'].replace('Z', '+00:00')), r['decision_id']))
    published = set()
    current = ready
    while current:
        publication = pubs.read(current)
        published.add(publication['content_commit'])
        current = publication['previous_publication']
    accepted = {r['accepted_content'] for r in receipts if r['action'] == 'accept'}
    for receipt in receipts:
        candidate = receipt['candidate']
        if candidate in statuses and receipt['action'] != 'accept':
            statuses[candidate] = {'reject':'rejected', 'revise':'revised'}[receipt['action']]
    for content, review in review_inventory(store):
        candidate = review['candidate_commit']
        if candidate not in statuses or statuses[candidate] == 'accepted':
            continue
        if content in published:
            statuses[candidate] = 'accepted'
        elif content in accepted:
            statuses[candidate] = 'accepted_pending_publication'
        elif statuses[candidate] != 'accepted_pending_publication':
            statuses[candidate] = 'accepted_pending_decision'
    return ActionResult(data={'atlas_id':identity, 'path':str(context.atlas_path),
                             'ontology_language':package_ontology_language(store.root,'HEAD'),
                             'matching_decision_receipt':bool(ready),
                             'capture_admission':admission_status(store, identity, ready),
                             'candidate_statuses':statuses,
                             'active_operations':active, 'runtime_configured':context.service.runtime is not None,
                             'candidates':candidates, 'accepted_content':refs('refs/poc9/reviews/')},
                        publication=ready)
