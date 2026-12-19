"""Assemble one selected canonical source set from direct and captured inputs."""
from dataclasses import dataclass, replace
import hashlib
import json
from pathlib import Path
import uuid

from ..contracts import AtlasError
from .capture_control import floors_for, migrate, record_disputes
from .source_intake import SourceAsset, SourceSet, decode_source, json_value
from .connector_capture import invalid_bindings, reconcile_capture
from .source_render import render_source

DIRECT = 'atlas:direct'
TEMPORAL = ('source_time','valid_from','valid_to')


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _version(value):
    return _sha(json.dumps(json_value(value),sort_keys=True,ensure_ascii=False,
                           separators=(',',':')).encode('utf-8'))


def _temporal(row):
    return {k:row.get(k) for k in TEMPORAL}


def _direct(asset):
    meta=json_value(asset.temporal)
    return {'route_id':DIRECT,'connector_kind':'direct','configured_route_ref':'atlas-direct',
            'item_id':asset.source_id,'logical_source_id':asset.source_id,
            'revision':_version([asset.sha256,asset.name,asset.media_type,meta]),
            'locator':{'kind':'atlas-direct','source_id':asset.source_id},
            'active':True,'raw_sha256':asset.sha256,'name':asset.name,
            'media_type':asset.media_type,'temporal':meta,
            'envelope_sha256':None,'batch_envelope_sha256':None}


def _asset(row,assets):
    return SourceAsset(row['logical_source_id'],row['name'],row['media_type'],
                       assets[row['raw_sha256']],row['temporal'])


@dataclass(frozen=True)
class PreparedSourceSet:
    source_set: SourceSet
    source_records: tuple[dict,...]
    removed_sources: tuple[str,...]


def reconcile_selected(previous, batches, *, project_id, selected, store):
    """Commit every learned floor together, even if later preparation fails."""
    retained = previous.get('source_capture', {})
    rows = [row for row in retained.get('routes', ()) if row['connector_kind'] != 'direct']
    requests = [batch.result.request for batch in batches]
    invalid = invalid_bindings(requests, routes=rows, checkpoints=retained.get('checkpoints', {}),
                               decisions=retained.get('decisions', ()))
    invalid.update(req.route_id for req in requests
                   if (req.project_id, req.content_commit) != (project_id, selected))
    bindings = [(req.route_id, req.configured_route_ref) for req in requests
                if req.connector_kind == 'custom-mcp' and req.route_id not in invalid]
    disputes = {}
    restricted = None
    if store and bindings:
        _, state = migrate(store.root, project_id, bindings)
        for key in bindings:
            try:
                disputes[key] = floors_for(state, *key)
            except AtlasError as error:
                invalid.add(key[0])
                restricted = error
    # The native path preflights all requests. If a caller supplies already
    # acquired batches, preserve evidence from independently valid routes.
    qualified = [batch for batch in batches if batch.result.request.route_id not in invalid]
    capture = reconcile_capture(qualified, routes=rows, checkpoints=retained.get('checkpoints'),
                                raw_assets=previous.get('originals'), disputes=disputes)
    updates = {}
    for row in capture.routes:
        key = row['route_id'], row['configured_route_ref']
        if key in disputes and 'disputed_revision' in row:
            item, revision = row['item_id'], int(row['disputed_revision'])
            if revision > disputes[key].get(item, -1):
                updates.setdefault(key, {})[item] = revision
    if updates:
        record_disputes(store.root, project_id, updates)
    if restricted:
        raise restricted
    if invalid:
        raise AtlasError('invalid_request', 'ambiguous or unbound capture route, content or checkpoint', 400)
    return capture


def assemble_sources(previous, inputs, removals, batches, *, project_id, selected,
                     recorded_at, evidence, store=None) -> PreparedSourceSet:
    """Validate all selected originals and routes before starting Wiki authoring.

    The old publication is not mutated; caller persists the new result only as
    part of a completed, reviewable Atlas candidate.
    """
    old_rows={row['source_id']:row for row in previous.get('wiki',{}).get('sources',[])}
    old_capture=previous.get('source_capture')
    assets=dict(previous.get('originals',{}))
    direct={}
    connector_rows=[]
    decisions=[]
    prior_canonical={}
    if old_capture is not None:
        decisions=list(old_capture['decisions'])
        prior_canonical={r['source_id']:r for r in old_capture['canonical']}
        for row in old_capture['routes']:
            if row['connector_kind']=='direct' and row['route_id']==DIRECT:
                direct[row['logical_source_id']]=dict(row)
            else:
                connector_rows.append(dict(row))
    else:
        # Current-format historical text has its original bytes; do not invent
        # connector revisions or rewrite the historical snapshot.
        for identity,row in old_rows.items():
            raw=row['content'].encode('utf-8')
            asset=SourceAsset(identity,row.get('name') or row['filename'],'text/plain',raw,_temporal(row))
            if asset.sha256!=row['sha256']:
                raise AtlasError('invalid_source','retained direct source hash mismatch',422)
            assets[asset.sha256]=raw;direct[identity]=_direct(asset)
    suppressed=set()
    for row in decisions:
        if row.get('status')=='explicit_withdrawal':
            suppressed.add(row['source_id'])
        elif row.get('status')=='source_reinstatement':
            suppressed.discard(row['source_id'])
    prior_connector={(row['route_id'],row['item_id']):row for row in connector_rows}
    capture = reconcile_selected(previous, batches, project_id=project_id, selected=selected, store=store)
    assets.update(capture.raw_assets)
    connector_rows=[dict(row) for row in capture.routes]
    decisions.extend(capture.decisions)
    for row in connector_rows:
        identity=row['logical_source_id']
        old=prior_connector.get((row['route_id'],row['item_id']))
        if identity in suppressed and row.get('active') and not row.get('blocked') and (
                old is None or row['revision']!=old['revision']):
            suppressed.remove(identity)
            decisions.append({'source_id':identity,'status':'source_reinstatement','reason':'new provider revision'})
    failures=[row for row in capture.decisions if row.get('status') in ('partial','revision_conflict','divergent')]
    attempt=Path(evidence)/'source-intake'
    attempt.mkdir(parents=True,exist_ok=False,mode=0o700)
    # Retain attempted raw evidence, including rejected provider envelopes,
    # outside the canonical snapshot until validation succeeds.
    def save_attempt(status):
        originals=attempt/'originals';originals.mkdir(exist_ok=True)
        for digest,raw in assets.items():
            path=originals/digest
            if not path.exists():
                path.write_bytes(raw);path.chmod(0o600)
        path=attempt/'capture-status.json'
        path.write_text(json.dumps(json_value(status),ensure_ascii=False,indent=2)+'\n')
        path.chmod(0o600)
    if failures or capture.unresolved_source_ids:
        save_attempt({'status':'unresolved','decisions':capture.decisions,'source_ids':capture.unresolved_source_ids})
        raise AtlasError('capture_unresolved','connector capture is partial or unresolved; inspect attempt evidence',422)

    if not isinstance(inputs,list) or not isinstance(removals,list):
        raise AtlasError('invalid_request','sources and remove_source_ids must be arrays',400)
    if any(not isinstance(x,str) for x in removals) or len(removals)!=len(set(removals)):
        raise AtlasError('invalid_request','source removals require distinct IDs',400)
    if any(x not in old_rows for x in removals):
        raise AtlasError('unknown_source','explicit removal must name an existing source',422)
    seen=set()
    for item in inputs:
        asset=decode_source(item)
        identity=asset.source_id
        if identity in suppressed:
            suppressed.remove(identity)
            decisions.append({'source_id':identity,'status':'source_reinstatement','reason':'explicit direct submission'})
        if identity in seen or identity in removals:
            raise AtlasError('invalid_request','each source ID requires one update or removal',400)
        seen.add(identity)
        prior=direct.get(identity) or old_rows.get(identity,{})
        effective={**(_temporal(prior) if 'temporal' not in prior else prior['temporal']),**json_value(asset.temporal)}
        asset=replace(asset,temporal=effective)
        assets[asset.sha256]=asset.raw
        row=_direct(asset)
        if direct.get(identity)!=row:
            direct[identity]=row
            decisions.append({'source_id':identity,'status':'direct_update','revision':row['revision']})
    # An explicit Atlas removal keeps the old contract: withdraw the entire
    # logical source, not a guessed provider tombstone. Route checkpoints stay
    # selected; later explicit newer provider revisions can reintroduce it.
    for identity in removals:
        if identity in direct:
            row=direct[identity]
            if row['active']:
                direct[identity]={**row,'active':False,'raw_sha256':None,'name':None,'media_type':None,'temporal':{}}
        suppressed.add(identity)
        decisions.append({'source_id':identity,'status':'explicit_withdrawal'})
    # Re-assemble active rows, including cross-transport duplicates. Exact
    # content and effective metadata must agree; no content-hash-only merge.
    rows=sorted([*direct.values(),*connector_rows],key=lambda row:(row['route_id'],row['item_id']))
    if store:
        from .capture_admission import check_admission
        from .publication import Publications
        visible = [{'source_id': row['logical_source_id']} for row in rows
                   if row['active'] and row['logical_source_id'] not in suppressed]
        check_admission(store, {'routes': rows, 'canonical': visible, 'checkpoints': capture.checkpoints,
                                'decisions': decisions}, Publications(store).ready())
    grouped={}
    for row in rows:
        if row.get('active') and not row.get('blocked') and row['logical_source_id'] not in suppressed:
            grouped.setdefault(row['logical_source_id'],[]).append(row)
    canonical=[];source_records=[]
    path_owners=set();filenames=set()
    for identity,group in sorted(grouped.items()):
        signatures={(row['raw_sha256'],row['media_type'],_version(_temporal(row['temporal']))) for row in group}
        if len(signatures)!=1:
            save_attempt({'status':'unresolved','source_id':identity,'routes':group})
            raise AtlasError('capture_unresolved','divergent original bytes, format or temporal metadata',422)
        first=group[0]
        # Prefer stable configured Git location to preserve code context.
        repo_row=next((row for row in group if row['connector_kind']=='git-repo'),None)
        asset=_asset(first,assets)
        try:
            rendered=render_source(asset)
        except AtlasError:
            save_attempt({'status':'unadmitted','source_id':identity,'original_sha256':asset.sha256})
            raise
        if repo_row is not None:
            locator=repo_row['locator']
            repo=locator['repository_id']
            path=locator['path']
            rendered=replace(rendered,producer_path='repos/'+_sha(repo.encode('utf-8'))+'/'+path)
        if rendered.producer_path.casefold() in path_owners:
            raise AtlasError('source_name_conflict','canonical producer path collision',409)
        path_owners.add(rendered.producer_path.casefold())
        canonical.append(rendered)
        before=old_rows.get(identity,{})
        filename=before.get('filename') or _sha(identity.encode('utf-8'))+'.txt'
        if Path(filename).name!=filename or filename in ('','.','..','package.json') or filename.casefold() in filenames:
            raise AtlasError('source_name_conflict','unsafe or duplicate retained source filename',409)
        filenames.add(filename.casefold())
        digest=rendered.semantic()['text_sha256']
        same=(before.get('sha256')==digest and _temporal(before)==_temporal(asset.temporal))
        row={'source_id':identity,'name':asset.name,'filename':filename,'id':before.get('id') or
             str(uuid.uuid5(uuid.NAMESPACE_URL,'atlas:'+project_id+':source:'+identity)),
             'content':rendered.text,'sha256':digest,
             'recorded_at':before['recorded_at'] if same else recorded_at,**_temporal(asset.temporal)}
        source_records.append(row)
    source_set=SourceSet(project_id,selected,assets,tuple(canonical),tuple(rows),
                         tuple(decisions),capture.checkpoints)
    removed=tuple(row['filename'] for identity,row in sorted(old_rows.items()) if identity not in grouped)
    save_attempt({'status':'complete','semantic_identity':source_set.semantic_identity,
                  'evidence_identity':source_set.evidence_identity,'routes':source_set.routes,
                  'decisions':source_set.decisions,'checkpoints':source_set.checkpoints})
    return PreparedSourceSet(source_set,tuple(source_records),removed)
