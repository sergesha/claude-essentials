"""Versioned source capture payloads in the existing source Git module."""
from __future__ import annotations

import hashlib
from pathlib import PurePosixPath
import re
from collections.abc import Mapping

from .source_intake import CanonicalSource, SourceSet, json_value
from .source_render import verify_retained_render
from ..contracts import AtlasError

VERSION = 1
_TEMPORAL = ('source_time', 'valid_from', 'valid_to')


def _rows_by_identity(rows):
    result = {}
    filenames = set()
    for row in rows:
        identity, filename = row['source_id'], row['filename']
        if (not isinstance(filename,str) or PurePosixPath(filename).name!=filename or filename in ('','.','..','package.json')
                or '\\' in filename or identity in result or filename.casefold() in filenames):
            raise ValueError('capture source identities and filenames must be distinct')
        result[identity] = row
        filenames.add(filename.casefold())
    return result


def capture_payload(source_set: SourceSet, rows) -> dict:
    """Bind canonical text to the existing Atlas source records before writing."""
    if not isinstance(source_set, SourceSet):
        raise ValueError('capture source set required')
    retained = _rows_by_identity(rows)
    if set(retained) != {source.source_id for source in source_set.canonical}:
        raise ValueError('capture canonical source identities differ from Wiki source records')
    canonical = []
    for source in sorted(source_set.canonical, key=lambda row: row.source_id):
        row = retained[source.source_id]
        if (row['content'] != source.text or row['sha256'] != source.semantic()['text_sha256']
                or any(row.get(k) != source.temporal.get(k) for k in _TEMPORAL)):
            raise ValueError('capture canonical text or temporal metadata differs from Wiki sources')
        if any(mapping.get('original_sha256') not in source.original_digests for mapping in source.origin_map):
            raise ValueError('capture origin map references an original outside the canonical source')
        canonical.append({**json_value(source.evidence()), 'filename': row['filename']})
    payload = {'version': VERSION, 'project_id': source_set.project_id,
               'base_content': source_set.content_commit,
               'semantic_identity': source_set.semantic_identity,
               'evidence_identity': source_set.evidence_identity,
               'assets': sorted(source_set.raw_assets), 'canonical': canonical,
               'routes': json_value(source_set.routes),
               'decisions': json_value(source_set.decisions),
               'checkpoints': json_value(source_set.checkpoints)}
    # No route may refer to a missing original/raw envelope.
    _validate_capture_closure(payload,source_set,retained)
    return payload


def _effective_temporal(row):
    if not isinstance(row,Mapping) or set(row)-set(_TEMPORAL):
        raise ValueError('invalid capture temporal metadata')
    if any(v is not None and not isinstance(v,str) for v in row.values()):
        raise ValueError('invalid capture temporal metadata')
    return tuple(row.get(k) for k in _TEMPORAL)


def _validate_capture_closure(payload, source_set, records):
    assets=source_set.raw_assets
    seen=set();grouped={};suppressed=set()
    for decision in payload['decisions']:
        if not isinstance(decision,Mapping):raise ValueError('invalid capture decision')
        if decision.get('status') in ('partial','revision_conflict','divergent'):
            raise ValueError('unresolved capture decision cannot be admitted')
        if decision.get('status')=='explicit_withdrawal':
            suppressed.add(decision['source_id'])
        elif decision.get('status')=='source_reinstatement':
            suppressed.discard(decision['source_id'])
        for field in ('raw_sha256','envelope_sha256','batch_envelope_sha256'):
            if decision.get(field) is not None and decision[field] not in assets:
                raise ValueError('capture decision references missing original envelope')
    checkpoints={}
    for decision in payload['decisions']:
        if decision.get('status')=='complete':
            route=decision['route_id']
            if decision['previous_checkpoint']!=checkpoints.get(route) or not isinstance(decision['next_checkpoint'],str) or not decision['next_checkpoint']:
                raise ValueError('capture checkpoint history diverges')
            checkpoints[route]=decision['next_checkpoint']
    if checkpoints!=payload['checkpoints']:
        raise ValueError('capture selected checkpoint differs from history')
    mandatory={'route_id','connector_kind','configured_route_ref','item_id','logical_source_id','revision',
        'locator','active','raw_sha256','name','media_type','temporal','envelope_sha256','batch_envelope_sha256'}
    for route in payload['routes']:
        if not isinstance(route,Mapping) or not mandatory<=route.keys():
            raise ValueError('invalid capture route fields')
        key=(route['route_id'],route['item_id'])
        if not all(isinstance(x,str) and x for x in (*key,route['configured_route_ref'],
                    route['logical_source_id'],route['revision'])) or key in seen:
            raise ValueError('invalid or duplicate capture route/item identity')
        kind=route['connector_kind'];active=route['active']
        if kind not in ('direct','git-repo','custom-mcp') or type(active) is not bool or not isinstance(route['locator'],Mapping) or not route['locator']:
            raise ValueError('invalid capture route state')
        if any(route.get(flag) for flag in ('blocked','blocked_only','blocked_order')):
            raise ValueError('unresolved capture route cannot be admitted')
        if kind=='direct':
            if key!=('atlas:direct',route['logical_source_id']) or route['locator']!={'kind':'atlas-direct','source_id':route['logical_source_id']}:
                raise ValueError('invalid direct source route identity')
        elif key[0]=='atlas:direct' or any(route.get(f) not in assets for f in ('envelope_sha256','batch_envelope_sha256')):
            raise ValueError('capture provider envelope missing')
        if kind=='git-repo':
            loc=route['locator']
            if (not all(isinstance(loc.get(k),str) and loc[k] for k in ('repository_id','commit','path'))
                    or not re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}',loc['commit'])
                    or loc['commit']!=route['revision']
                    or (active and not re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}',loc.get('blob','')))):
                raise ValueError('invalid retained Git route locator')
        if active:
            if route['raw_sha256'] not in assets or not all(isinstance(route[k],str) and route[k] for k in ('name','media_type')):
                raise ValueError('capture route references missing original')
            _effective_temporal(route['temporal'])
            if route['logical_source_id'] not in suppressed:
                grouped.setdefault(route['logical_source_id'],[]).append(route)
        elif route['raw_sha256'] is not None:
            raise ValueError('withdrawn route cannot refer to current original')
        seen.add(key)
    if grouped.keys()!=records.keys():
        raise ValueError('capture canonical sources do not match active route closure')
    for source in source_set.canonical:
        group=grouped[source.source_id]
        signatures={(row['raw_sha256'],row['media_type'],_effective_temporal(row['temporal'])) for row in group}
        if len(signatures)!=1:raise ValueError('divergent capture routes in admitted source')
        digest,media,temporal=next(iter(signatures))
        if source.original_digests!=(digest,) or _effective_temporal(source.temporal)!=temporal:
            raise ValueError('capture canonical original or temporal metadata differs from route')
        if not any(row['name']==records[source.source_id].get('name') for row in group):
            raise ValueError('capture original name differs from retained source')
        if any(m.get('original_media_type')!=media or m.get('original_name')!=records[source.source_id].get('name')
               for m in source.origin_map):
            raise ValueError('capture origin map metadata differs from route')
        try:
            verify_retained_render(source,assets)
            from .source_render import render_source
            from .source_intake import SourceAsset
            git_row=next((row for row in group if row['connector_kind']=='git-repo'),None)
            if git_row:
                loc=git_row['locator']
                expected='repos/'+hashlib.sha256(loc['repository_id'].encode()).hexdigest()+'/'+loc['path']
            else:
                expected=render_source(SourceAsset(source.source_id,records[source.source_id]['name'],media,
                    assets[digest],source.temporal)).producer_path
            if expected!=source.producer_path:raise ValueError('capture producer path does not match selected route')
        except AtlasError as error:
            raise ValueError('capture original coordinate mapping is invalid') from error


def restore_source_set(payload: dict, originals: Mapping[str, bytes],
                       source_records, raw_text: Mapping[str, bytes]) -> SourceSet:
    """Strictly verify the selected captured source payload against Git blobs."""
    if not isinstance(payload, dict) or type(payload.get('version')) is not int or payload['version'] != VERSION:
        raise ValueError('unsupported source capture version')
    if set(payload) != {'version','project_id','base_content','semantic_identity','evidence_identity','assets',
                       'canonical','routes','decisions','checkpoints'}:
        raise ValueError('invalid source capture manifest fields')
    if not isinstance(payload['assets'], list) or sorted(originals) != payload['assets']:
        raise ValueError('capture original asset inventory differs')
    provenance = _rows_by_identity(source_records)
    if set(raw_text) != {row['filename'] for row in source_records}:
        raise ValueError('capture canonical raw file inventory differs from provenance')
    canonical = []
    try:
        for row in payload['canonical']:
            record = provenance[row['source_id']]
            if record['filename'] != row['filename']:
                raise ValueError('capture filename differs from provenance')
            raw = raw_text[row['filename']]
            if 'content' in record and record['content'].encode('utf-8')!=raw:
                raise ValueError('capture Wiki source content differs from original canonical bytes')
            if hashlib.sha256(raw).hexdigest() != row['text_sha256'] or record['sha256'] != row['text_sha256']:
                raise ValueError('capture canonical text digest mismatch')
            if any(record.get(k) != row['temporal'].get(k) for k in _TEMPORAL):
                raise ValueError('capture temporal metadata mismatch')
            canonical.append(CanonicalSource(row['source_id'],row['producer_path'],raw.decode('utf-8'),
                             row['temporal'],tuple(row['original_digests']),row['renderer_id'],
                             tuple(row['origin_map'])))
        source_set = SourceSet(payload['project_id'],payload['base_content'],originals,tuple(canonical),
                               tuple(payload['routes']),tuple(payload['decisions']),payload['checkpoints'],
                               payload['version'])
    except (KeyError, TypeError, AttributeError, UnicodeError) as error:
        raise ValueError('invalid source capture payload') from error
    records = [{**row,'content':raw_text[row['filename']].decode('utf-8')} for row in source_records]
    # The reconstructed canonical representation must match every persisted field.
    if capture_payload(source_set,records) != payload:
        raise ValueError('source capture manifest identity mismatch')
    return source_set

def validate_native_capture(capture,wiki):
    """Independently read back retained native bytes and locator proofs without a model."""
    import json
    from urllib.parse import unquote
    native=wiki['openwiki']
    files=native['native_files']
    def sha(text):return hashlib.sha256(text.encode('utf-8')).hexdigest()
    if sha(json.dumps(files,sort_keys=True,ensure_ascii=False,separators=(',',':'))) != native['native_files_identity']:
        raise ValueError('retained native Wiki file digest mismatch')
    if not capture['canonical']:
        evidence=wiki.get('native_responses',{})
        if (native.get('mode')!='empty-withdrawal' or files or wiki['pages'] or wiki['native_claims']
                or native['resolved_claims'] or evidence.get('selected_empty') is not True
                or evidence.get('native_completion') is not None):
            raise ValueError('retained empty-source withdrawal is inconsistent')
        return
    sidecars={key:value for key,value in files.items() if key.startswith('.claims/')}
    if sidecars!=wiki['native_claims']:
        raise ValueError('retained native Claim sidecar inventory mismatch')
    pages={p['native_path']:p['content'] for p in wiki['pages']}
    manifest=json.loads(files['.page-manifest.json'])['pages']
    expected={key.removeprefix('/openwiki/'):row for key,row in manifest.items()}
    if set(pages)!=set(expected) or any(files.get(k)!=v for k,v in pages.items()):
        raise ValueError('retained native page inventory mismatch')
    if set(sidecars)!={'.claims/'+p.removesuffix('.md')+'.json' for p in expected}:
        raise ValueError('retained native page and sidecar inventories differ')
    claims={}
    for page,rec in expected.items():
        side=json.loads(sidecars['.claims/'+page.removesuffix('.md')+'.json'])
        version='sha256:'+sha(files[page])
        if side.get('pageVersion')!=version or rec.get('pageVersion')!=version:
            raise ValueError('retained native page/sidecar version mismatch')
        if capture['canonical'] and not side['claims']:
            raise ValueError('retained factual page missing Claims')
        for claim in side['claims']:
            if claim['id'] in claims:raise ValueError('duplicate retained native Claim')
            claims[claim['id']]=(page,claim)
    canonical={r['source_id']:r for r in capture['canonical']}
    sources={r['source_id']:r for r in wiki['sources']}
    seen=set();cited=set()
    for row in native['resolved_claims']:
        cid=row['id']
        if cid in seen or claims.get(cid)!=(row['page'],row['native_claim']) or row['status']!='resolved_locator' or row['text']!=row['native_claim']['statement']:
            raise ValueError('retained native Claim identity differs')
        seen.add(cid)
        proofs=row['resolved_provenance'];evidence=row['native_claim']['evidence']
        if not proofs or len(proofs)!=len(evidence):raise ValueError('retained native Claim proof count differs')
        for proof,ev in zip(proofs,evidence):
            src=canonical[proof['source_id']]; source=sources[proof['source_id']];cited.add(proof['source_id'])
            text=source['content'];resource=proof['resource'];start,end=proof['start'],proof['end']
            if (resource!=ev['resource'] or proof['version']!=ev['version'] or not resource.startswith('repo://')
                or unquote(resource[7:].split('#',1)[0])!=src['producer_path']
                or proof['filename']!=src['filename'] or proof['sha256']!=src['text_sha256']
                or not (type(start) is int and type(end) is int and 0<=start<end<=len(text))
                or text[start:end]!=proof['quote']):
                raise ValueError('retained native Claim locator differs from selected source')
            fragment=resource.partition('#')[2]
            lines=re.findall(r'[^\n]*\n|[^\n]+$',text)
            if fragment:
                match=re.fullmatch(r'L([1-9][0-9]*)(?:-L([1-9][0-9]*))?',fragment)
                if not match:raise ValueError('invalid retained native line locator')
                lo=int(match[1]);hi=int(match[2] or match[1])
                if not 1<=lo<=hi<=len(lines) or (start,end)!=(sum(map(len,lines[:lo-1])),sum(map(len,lines[:hi]))):
                    raise ValueError('retained native Claim line locator differs')
            elif (start,end)!=(0,len(text)):
                raise ValueError('retained native Claim whole source locator differs')
            origin=[r for r in src['origin_map'] if r['canonical_char_start']<end and r['canonical_char_end']>start]
            if proof['origin_map']!=origin or not origin or min(r['canonical_char_start'] for r in origin)>start or max(r['canonical_char_end'] for r in origin)<end:
                raise ValueError('retained native Claim original-coordinate map differs')
    if seen!=claims.keys():
        raise ValueError('retained native Claim proof inventory incomplete')
    if 'uncited_source_ids' in native and native['uncited_source_ids']!=sorted(set(sources)-cited):
        raise ValueError('retained uncited-source diagnostic differs')
