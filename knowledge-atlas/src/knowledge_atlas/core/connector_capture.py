"""Version-bound native raw capture and deterministic selected-state reconciliation.

Only locally configured routes may execute. Reconciliation is pure: it never
consults provider state, a live checkout or a mutable checkpoint cache.
"""
from dataclasses import dataclass
import base64
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import tempfile
from typing import Mapping

from ..contracts import AtlasError
from .source_intake import CaptureEvent, CaptureRequest, CaptureResult, SourceAsset, json_value


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _json(value):
    return json.dumps(json_value(value), sort_keys=True, separators=(',', ':'), ensure_ascii=False,
                      allow_nan=False).encode()


@dataclass(frozen=True)
class CaptureBatch:
    result: CaptureResult
    raw_envelope: bytes
    revision_order: str = 'integer'
    issues: tuple[str, ...] = ()
    order_conflict: bool = False

    def __post_init__(self):
        if (not isinstance(self.result, CaptureResult) or not isinstance(self.raw_envelope, bytes)
                or not self.raw_envelope or self.revision_order not in ('integer', 'git-ancestor')
                or type(self.order_conflict) is not bool or self.order_conflict and self.result.complete):
            raise ValueError('capture requires native raw envelope and declared revision ordering')
        if self.result.complete and not self.result.next_checkpoint:
            raise ValueError('complete capture requires explicit checkpoint')
        if self.result.request.connector_kind == 'custom-mcp' and self.revision_order != 'integer':
            raise ValueError('MCP capture requires integer ordering')
        if self.result.request.connector_kind == 'git-repo' and self.revision_order != 'git-ancestor':
            raise ValueError('Git capture requires validated ancestral ordering')


@dataclass(frozen=True)
class CaptureReconciliation:
    sources: tuple[SourceAsset, ...]
    routes: tuple[dict, ...]
    decisions: tuple[dict, ...]
    checkpoints: dict
    raw_assets: dict[str, bytes]
    withdrawn_source_ids: tuple[str, ...]
    unresolved_source_ids: tuple[str, ...]


def _row(batch, event):
    request = batch.result.request
    return {'route_id':request.route_id, 'connector_kind':request.connector_kind,
            'configured_route_ref':request.configured_route_ref,
            'item_id':event.item_id, 'logical_source_id':event.logical_source_id,
            'revision':event.revision,'locator':json_value(event.locator),
            'active':event.asset is not None, 'raw_sha256':event.asset.sha256 if event.asset else None,
            'name':event.asset.name if event.asset else None,
            'media_type':event.asset.media_type if event.asset else None,
            'temporal':json_value(event.asset.temporal) if event.asset else {},
            'envelope_sha256':_sha(event.raw_envelope),
            'batch_envelope_sha256':_sha(batch.raw_envelope)}


def _effective_temporal(row):
    return tuple(row.get(k) for k in ('source_time','valid_from','valid_to'))


def _same(a, b):
    if _effective_temporal(a['temporal'])!=_effective_temporal(b['temporal']):return False
    excluded = {'envelope_sha256', 'batch_envelope_sha256', 'blocked', 'blocked_only', 'blocked_order', 'disputed_revision', 'temporal'}
    return ({key: value for key, value in a.items() if key not in excluded}
            == {key: value for key, value in b.items() if key not in excluded})


def numeric_revision(value):
    if not isinstance(value, str) or not re.fullmatch(r'0|[1-9][0-9]{0,127}', value):
        raise ValueError('provider revision is not a declared canonical integer')
    return int(value)


def _revision_order(batch, current, previous):
    if batch.revision_order == 'integer':
        a, b = numeric_revision(current), numeric_revision(previous)
        return (a > b) - (a < b)
    # The native Git adapter proves commit ancestry against the selected
    # checkpoint before producing events. Individual items can lag that head.
    return 0 if current == previous else 1


def _retain(batch, assets):
    assets[_sha(batch.raw_envelope)] = batch.raw_envelope
    for event in batch.result.events:
        assets[_sha(event.raw_envelope)] = event.raw_envelope
        if event.asset:
            assets[event.asset.sha256] = event.asset.raw


def _validate_row(row, assets):
    mandatory = {'route_id','connector_kind','configured_route_ref','item_id','logical_source_id',
                 'revision','locator','active','raw_sha256','name','media_type','temporal',
                 'envelope_sha256','batch_envelope_sha256'}
    if not isinstance(row, Mapping) or not mandatory <= row.keys():
        raise ValueError('malformed retained route row')
    if (any(not isinstance(row[k], str) or not row[k] for k in
            ('route_id','configured_route_ref','item_id','logical_source_id','revision'))
            or row['connector_kind'] not in ('git-repo','custom-mcp')
            or type(row['active']) is not bool or not isinstance(row['locator'], Mapping)
            or type(row.get('blocked',False)) is not bool
            or type(row.get('blocked_only',False)) is not bool
            or type(row.get('blocked_order',False)) is not bool
            or row.get('blocked_only') and not row.get('blocked')):
        raise ValueError('invalid retained route identity')
    for field in ('envelope_sha256','batch_envelope_sha256'):
        if row[field] not in assets:
            raise ValueError('retained route envelope missing')
    if row['active']:
        if row['raw_sha256'] not in assets:
            raise ValueError('retained route original missing')
        SourceAsset(row['logical_source_id'],row['name'],row['media_type'],assets[row['raw_sha256']],row['temporal'])
    elif row['raw_sha256'] is not None:
        raise ValueError('withdrawn route cannot have a current raw asset')


def invalid_bindings(requests, *, routes, checkpoints, decisions=()):
    """Reject ambiguous selections before making any trusted provider call."""
    identities = {}
    owners = {}
    for row in (*routes, *(d for d in decisions if d.get('status') == 'complete')):
        kind, ref = row.get('connector_kind'), row.get('configured_route_ref')
        if kind is None and ref is None:  # Legacy checkpoint without identity.
            continue
        route = row['route_id']
        identities.setdefault(route, set()).add((kind, ref))
        if kind == 'custom-mcp':
            owners.setdefault(ref, set()).add(route)
    invalid = set()
    selected = set()
    claimed = {}
    for request in requests:
        route, kind, ref = request.route_id, request.connector_kind, request.configured_route_ref
        if (route in selected or route == 'atlas:direct'
                or request.previous_checkpoint != checkpoints.get(route)
                or route in identities and identities[route] != {(kind, ref)}
                or kind == 'custom-mcp' and ref in owners and owners[ref] != {route}):
            invalid.add(route)
        elif kind == 'custom-mcp':
            claimed.setdefault(ref, set()).add(route)
        selected.add(route)
    for aliases in claimed.values():
        if len(aliases) > 1:
            invalid.update(aliases)
    return invalid


def reconcile_capture(batches, *, routes=(), checkpoints=None, raw_assets=None, disputes=None):
    """Resolve complete, explicitly ordered route deltas relative to a selected snapshot.

    A rejected/partial delta retains raw evidence without changing its checkpoint.
    Revision conflict marks the affected logical identity unresolved until a
    later validated delivery. Divergent current routes never select a winner.
    """
    assets = dict(raw_assets or {})
    for digest, raw in assets.items():
        if not isinstance(raw, bytes) or _sha(raw) != digest:
            raise ValueError('retained original/envelope digest mismatch')
    checkpoints = dict(checkpoints or {})
    rows = {}
    for row in routes:
        _validate_row(row, assets)
        key = (row['route_id'],row['item_id'])
        if key in rows:
            raise ValueError('duplicate retained route item')
        rows[key] = json_value(row)
    prior_active = {row['logical_source_id'] for row in rows.values() if row['active'] and not row.get('blocked_only')}
    decisions = []
    batches = sorted(batches, key=lambda x:x.result.request.route_id)
    if invalid_bindings((batch.result.request for batch in batches), routes=rows.values(), checkpoints=checkpoints):
        raise ValueError('ambiguous configured route or checkpoint differs from selected identity')
    base = None
    for batch in batches:
        result = batch.result; request = result.request
        route = request.route_id
        selected = (request.project_id, request.content_commit)
        if base is not None and base != selected:
            raise ValueError('capture batches must share one selected project and content')
        base = selected
        detail = {'route_id':route,'connector_kind':request.connector_kind,
                  'configured_route_ref':request.configured_route_ref,
                  'batch_id':result.batch_id,'previous_checkpoint':request.previous_checkpoint,
                  'next_checkpoint':result.next_checkpoint,'envelope_sha256':_sha(batch.raw_envelope)}
        if batch.order_conflict:
            _retain(batch, assets)
            for key,row in list(rows.items()):
                if key[0] == route and row['active']:
                    rows[key] = {**row,'blocked_order':True}
            decisions.append({**detail,'status':'revision_conflict','issues':list(batch.issues)})
            continue
        if not result.complete or batch.issues:
            _retain(batch, assets)
            decisions.append({**detail,'status':'partial','issues':list(batch.issues)})
            continue
        # A genuine ancestral retry reestablishes ordering, even when there
        # are no changed items at the selected exact Git commit.
        staged = {key: ({k:v for k,v in row.items() if k != 'blocked_order'}
                        if key[0] == route else row) for key,row in rows.items()}
        validated_prior = dict(staged)
        conflicts = set()
        floors = dict((disputes or {}).get((route, request.configured_route_ref), {}))
        for key, prior in rows.items():
            if key[0] == route and 'disputed_revision' in prior:
                floors[key[1]] = max(floors.get(key[1], -1), int(prior['disputed_revision']))
        # Compare observations independently of whether they can be applied to
        # the selected identity. A discarded event is still qualified evidence.
        # Only a previously recorded floor permits replaying disputed history.
        if batch.revision_order == 'integer':
            observed = {(item, row['revision']): row for (rid, item), row in rows.items()
                        if rid == route and not row.get('blocked_only')}
            last = {}
            for event in result.events:
                item = event.item_id
                try:
                    revision = numeric_revision(event.revision)
                except ValueError:
                    conflicts.add((route, item))
                    continue
                if revision < last.get(item, -1):
                    conflicts.add((route, item))
                last[item] = revision
                row = _row(batch, event)
                prior = observed.setdefault((item, event.revision), row)
                if revision > floors.get(item, -1) and not _same(prior, row):
                    floors[item] = revision
                    conflicts.add((route, item))
        affected = {}
        for event in result.events:
            row = _row(batch,event)
            key = (route,event.item_id)
            old = staged.get(key)
            if old is not None and old.get('blocked_only'):
                old = None
            affected[key] = row
            try:
                if batch.revision_order == 'integer' and numeric_revision(event.revision) <= floors.get(event.item_id, -1):
                    # A complete delta may replay disputed history before
                    # delivering the correction. Reject reversed order.
                    if old is not None and int(old['revision']) > floors[event.item_id]:
                        raise ValueError('out of order revision')
                    continue
                if old is not None:
                    order = _revision_order(batch,event.revision,old['revision'])
                    if order == 0:
                        if not _same(old,row):
                            raise ValueError('same revision, different evidence')
                        # A replay of one disputed variant cannot settle a
                        # same-revision conflict; require a new revision.
                        continue
                    if old['logical_source_id'] != row['logical_source_id'] or order < 0:
                        raise ValueError('identity or revision')
                    if event.operation == 'rename' and not old['active']:
                        raise ValueError('rename requires live item')
                elif event.operation in ('rename','tombstone'):
                    raise ValueError('withdrawal/rename requires known item')
            except ValueError:
                conflicts.add(key)
                continue
            staged[key] = row
        for item, floor in floors.items():
            key = (route, item)
            candidate = staged.get(key)
            if (not candidate or candidate.get('blocked_only') or
                    not candidate['revision'].isdigit() or int(candidate['revision']) <= floor):
                conflicts.add(key)
        if (not result.next_checkpoint or result.next_checkpoint == request.previous_checkpoint) and staged != validated_prior:
            conflicts.update(affected)
        if conflicts:
            _retain(batch,assets)
            for key in conflicts:
                old = rows.get(key)
                # A conflicting delivery cannot advance the current raw version.
                if old is not None:
                    rows[key] = {**old,'blocked':True}
                elif key in affected:
                    rows[key] = {**affected[key], 'blocked':True, 'blocked_only':True}
                else:
                    continue
                if key[1] in floors:
                    rows[key]['disputed_revision'] = str(floors[key[1]])
            decisions.append({**detail,'status':'revision_conflict',
                              'item_ids':sorted(key[1] for key in conflicts)})
            continue
        if staged != rows or result.next_checkpoint != checkpoints.get(route):
            _retain(batch,assets)
            rows = staged
            checkpoints[route] = result.next_checkpoint
            decisions.append({**detail,'status':'complete'})
    by_source = {}
    blocked = set()
    for row in rows.values():
        if row.get('blocked') or row.get('blocked_order'):
            blocked.add(row['logical_source_id'])
        if row['active'] and not row.get('blocked_only'):
            by_source.setdefault(row['logical_source_id'],[]).append(row)
    sources = []
    unresolved = set(blocked)
    for source_id, group in sorted(by_source.items()):
        group.sort(key=lambda row:(row['route_id'],row['item_id']))
        signatures = {(row['raw_sha256'],row['media_type'],_effective_temporal(row['temporal'])) for row in group}
        if len(signatures) != 1:
            unresolved.add(source_id)
            decisions.append({'logical_source_id':source_id,'status':'divergent',
                              'routes':sorted({row['route_id'] for row in group})})
        if source_id not in unresolved:
            first = group[0]
            sources.append(SourceAsset(source_id,first['name'],first['media_type'],
                                       assets[first['raw_sha256']],first['temporal']))
    withdrawn = prior_active - by_source.keys() - unresolved
    return CaptureReconciliation(tuple(sources),tuple(rows[key] for key in sorted(rows)),
                                 tuple(decisions),checkpoints,assets,tuple(sorted(withdrawn)),
                                 tuple(sorted(unresolved)))


def _git(repo, *args, check=True, data=None):
    env = {k:v for k,v in os.environ.items() if not k.startswith('GIT_')}
    env.update(GIT_CONFIG_NOSYSTEM='1',GIT_CONFIG_GLOBAL=os.devnull,GIT_OPTIONAL_LOCKS='0',
               GIT_NO_REPLACE_OBJECTS='1',GIT_TERMINAL_PROMPT='0')
    result = subprocess.run(['git','-C',str(repo),*args],input=data,capture_output=True,env=env,
                            timeout=120,check=check)
    return result.stdout if check else result


def _commit(value):
    if not isinstance(value,str) or not re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}',value):
        raise ValueError('Git capture requires exact commit OID')
    return value


def _path(value):
    p = PurePosixPath(value)
    if not value or p.is_absolute() or '\\' in value or p.as_posix() != value or any(x in ('.','..') for x in p.parts):
        raise ValueError('invalid Git source path')
    return value


def _git_media(path, raw):
    # Git does not declare content types. Use a deterministic supported format
    # map, then exact UTF-8 validation for extensionless/code/config originals.
    # OS MIME tables can misclassify TypeScript as MPEG transport streams.
    explicit = {
        '.pdf':'application/pdf',
        '.docx':'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
        '.xlsx':'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        '.json':'application/json', '.csv':'text/csv',
        '.html':'text/html', '.htm':'text/html',
        '.md':'text/markdown', '.markdown':'text/markdown',
        '.xml':'application/xml',
    }
    media = explicit.get(PurePosixPath(path).suffix.lower())
    if media:
        return media
    try:
        text = raw.decode('utf-8')
        if any(ord(c) < 32 and c not in '\t\r\n\f' for c in text):
            return 'application/octet-stream'
        return 'text/plain'
    except UnicodeDecodeError:
        return 'application/octet-stream'


def _git_tree(repo, commit):
    tree = {}
    for entry in _git(repo,'ls-tree','-r','-z',commit).split(b'\0'):
        if not entry:
            continue
        meta, raw_path = entry.split(b'\t',1)
        mode, kind, blob = meta.decode('ascii').split()
        path = _path(raw_path.decode('utf-8'))
        if kind != 'blob' or mode not in ('100644','100755'):
            raise ValueError('Git source tree contains unsupported non-regular entry: '+path)
        tree[path] = blob
    return tree


def _git_blobs(repo,oids):
    """Read pinned blob OIDs in bounded Git batches without checkout filters."""
    ids=sorted(set(oids)); values={}
    for start in range(0,len(ids),128):
        chunk=ids[start:start+128]
        raw=_git(repo,'cat-file','--batch',data=('\n'.join(chunk)+'\n').encode('ascii'))
        offset=0
        for oid in chunk:
            newline=raw.index(b'\n',offset);header=raw[offset:newline].split(b' ')
            if len(header)!=3 or header[:2]!=[oid.encode('ascii'),b'blob']:
                raise ValueError('Git capture blob identity differs')
            end=newline+1+int(header[2])
            if raw[end:end+1]!=b'\n':raise ValueError('Git capture blob truncated')
            values[oid]=raw[newline+1:end];offset=end+1
        if offset!=len(raw):raise ValueError('unexpected Git capture blob output')
    return values


def _git_changes(repo, previous, current, tree):
    if previous is None:
        return [('A',path,None) for path in sorted(tree)]
    records = iter(_git(repo,'diff','--name-status','-z','-M',previous,current).split(b'\0'))
    result=[]
    for raw_kind in records:
        if not raw_kind:
            break
        kind = raw_kind.decode('ascii')
        old = _path(next(records).decode('utf-8'))
        if kind.startswith('R'):
            result.append(('R',_path(next(records).decode('utf-8')),old))
        elif kind in ('A','M','D','T'):
            result.append((kind,old,None))
        else:
            raise ValueError('unsupported Git delta status')
    return result


def _make_batch(request, envelope, checkpoint, events, *, complete=True, order='integer', issues=(), order_conflict=False):
    # Batch identity describes selected acquisition, not upstream wall-clock timestamps.
    identity = _sha(_json({'route_id':request.route_id,'base':request.content_commit,
                          'previous':request.previous_checkpoint,'next':checkpoint,'complete':complete,
                          'project':request.project_id,'requested_revision':request.requested_revision,'cursor':request.cursor,
                          'raw_envelope_sha256':_sha(envelope),
                          'events':[(e.item_id,e.revision,e.operation,e.logical_source_id,
                                     (e.asset.sha256,e.asset.name,e.asset.media_type,e.asset.temporal) if e.asset else None,e.locator,
                                     _sha(e.raw_envelope)) for e in events],
                          'issues':issues}))
    return CaptureBatch(CaptureResult(request,identity,complete,checkpoint,tuple(events)),envelope,order,tuple(issues),order_conflict)


def _native(dist, driver, attempt, kind, config):
    source = attempt/'capture-input.json'
    source.write_bytes(_json(config)); source.chmod(0o600)
    env = dict(os.environ,OPENWIKI_CONFIG_DIR=str(attempt),GIT_CONFIG_NOSYSTEM='1',
               GIT_CONFIG_GLOBAL=os.devnull,GIT_OPTIONAL_LOCKS='0',GIT_NO_REPLACE_OBJECTS='1',
               GIT_TERMINAL_PROMPT='0')
    for key in tuple(env):
        if key.startswith('GIT_') and key not in ('GIT_CONFIG_NOSYSTEM','GIT_CONFIG_GLOBAL',
                'GIT_OPTIONAL_LOCKS','GIT_NO_REPLACE_OBJECTS','GIT_TERMINAL_PROMPT'):
            del env[key]
    try:
        subprocess.run(['node',str(driver),str(dist),kind],env=env,cwd=attempt,
                       capture_output=True,check=True,timeout=180)
        return (attempt/'capture-result.json').read_bytes()
    finally:
        source.unlink(missing_ok=True)


def _capture_git(request, route, dist, driver, attempt, previous_routes):
    if request.cursor is not None:
        raise ValueError('Git routes do not accept cursors')
    repo = Path(route['repo_path']).resolve(strict=True)
    repository_id = route['repository_id']
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,79}',repository_id):
        raise ValueError('invalid configured repository identity')
    current = _commit(request.requested_revision or _git(repo,'rev-parse','HEAD').decode().strip())
    if _git(repo,'rev-parse','--verify',current+'^{commit}').decode().strip() != current:
        raise ValueError('requested Git commit is not an exact commit')
    previous = _commit(request.previous_checkpoint) if request.previous_checkpoint else None
    ancestor = previous is None or _git(repo,'merge-base','--is-ancestor',previous,current,check=False).returncode == 0
    # Native manifest always observes the isolated exact selected revision, never
    # uncommitted working-tree bytes or the live repository's current HEAD.
    clone = attempt/'repository'
    _git(attempt,'clone','--local','--shared','--no-checkout','--',str(repo),str(clone))
    _git(clone,'-c','core.hooksPath='+os.devnull,'checkout','--detach',current)
    envelope = _native(dist,driver,attempt,'git-repo',{'repo':{'id':repository_id,'path':str(clone)},
                                                       'previousCheckpoint':previous if ancestor else None})
    manifests = json.loads(envelope)['repos']
    if len(manifests)!=1 or manifests[0]['id']!=repository_id or manifests[0]['head']!=current:
        raise ValueError('native manifest does not identify pinned repository revision')
    if not ancestor:
        return _make_batch(request,envelope,previous,(),complete=False,order='git-ancestor',
                           issues=('Git previous checkpoint is not an ancestor of selected commit',),order_conflict=True)
    try:
        tree = _git_tree(clone,current)
        changes = _git_changes(clone,previous,current,tree)
        route_rows = [row for row in previous_routes if row['route_id']==request.route_id]
        previous_paths = {row['locator']['path']:row for row in route_rows
                          if row['active'] and not row.get('blocked_only')}
        if any(row['locator'].get('repository_id')!=repository_id for row in route_rows):
            raise ValueError('retained Git repository identity differs from configured route')
        if previous is not None:
            previous_tree=_git_tree(clone,previous)
            if previous_tree.keys()!=previous_paths.keys():
                raise ValueError('retained Git route inventory differs from selected checkpoint')
            previous_blobs=_git_blobs(clone,previous_tree.values())
            for path,row in previous_paths.items():
                blob=previous_tree[path]
                if (row['locator'].get('blob')!=blob
                        or row['raw_sha256']!=_sha(previous_blobs[blob])):
                    raise ValueError('retained Git path/blob differs from selected checkpoint')
        known_logical = {row['logical_source_id'] for row in route_rows}
        declared = route.get('logical_source_ids',{})
        if not isinstance(declared,Mapping):
            raise ValueError('configured Git identity mapping must be a mapping')
        events=[]
        current_blobs=_git_blobs(clone,[tree[path] for kind,path,_ in changes if kind!='D'])
        for kind,path,old_path in changes:
            old = previous_paths.get(old_path or path)
            if kind in ('M','D','R','T') and old is None:
                raise ValueError('Git delta has no retained item identity: '+path)
            item_id = old['item_id'] if old else _sha(_json([repository_id,current,path]))
            default_logical = request.route_id+':'+path
            if default_logical in known_logical:
                default_logical += '@'+current
            logical = old['logical_source_id'] if old else declared.get(path,default_logical)
            known_logical.add(logical)
            if path in declared and declared[path] != logical:
                raise ValueError('Git rename/change conflicts with declared logical source identity')
            locator = {'repository_id':repository_id,'commit':current,'path':path}
            if kind=='D':
                operation='tombstone'; asset=None
                locator['previous_blob']=old['locator']['blob']
            else:
                locator['blob']=tree[path]
                raw = current_blobs[tree[path]]
                asset=SourceAsset(logical,PurePosixPath(path).name,
                                  _git_media(path,raw),raw,{})
                operation='rename' if kind=='R' else 'upsert'
                if kind=='R':
                    locator['previous_path']=old_path
            events.append(CaptureEvent(item_id,current,logical,operation,locator,asset,envelope))
        return _make_batch(request,envelope,current,events,order='git-ancestor')
    except (ValueError,KeyError,TypeError,UnicodeError,subprocess.SubprocessError) as error:
        return _make_batch(request,envelope,previous,(),complete=False,order='git-ancestor',
                           issues=('Unresolved Git source delta: '+str(error),))


def _mcp_config(request, route):
    config = json_value(route['connector_config'])
    if route.get('revision_order') != 'integer':
        raise ValueError('MCP route requires declared integer revision ordering')
    if config.get('enabled') is not True or config.get('transport',{}).get('type') != 'stdio':
        raise ValueError('qualified custom MCP capture requires configured stdio transport')
    operations = config.get('readOnlyOperations')
    if not isinstance(operations,list) or len(operations)!=1 or operations[0].get('type')!='tool':
        raise ValueError('qualified custom MCP capture requires exactly one configured read-only tool')
    transport=config['transport']
    if not isinstance(transport.get('env',{}),dict) or any(
            not isinstance(v,str) or not re.fullmatch(r'\$\{[A-Z_][A-Z0-9_]*\}',v) for v in transport.get('env',{}).values()):
        raise ValueError('MCP credentials must be environment references, not literal values')
    # Caller values may become data arguments only where a trusted route declares them.
    args=operations[0].setdefault('args',{})
    for field,value in (('checkpoint',request.previous_checkpoint),('cursor',request.cursor),
                        ('revision',request.requested_revision)):
        arg=route.get(field+'_argument')
        if arg is not None:
            if not isinstance(arg,str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,100}',arg):
                raise ValueError('invalid configured MCP argument')
            args[arg]=value
        elif value is not None:
            raise ValueError('configured MCP operation does not accept '+field)
    return config


def _capture_mcp(request,route,dist,driver,attempt):
    config = _mcp_config(request,route)
    envelope = _native(dist,driver,attempt,'custom-mcp',{'connectorConfig':config})
    try:
        operations=json.loads(envelope)['operations']
        if len(operations)!=1 or operations[0]['name']!=config['readOnlyOperations'][0]['name']:
            raise ValueError('native MCP result does not match configured read')
        response=operations[0]['result']
        if response.get('isError'):
            raise ValueError('MCP provider reported failure')
        if 'structuredContent' in response:
            page=response['structuredContent']
        else:
            content=response['content']
            if len(content)!=1 or content[0]['type']!='text':
                raise ValueError('expected one explicit JSON delta envelope')
            page=json.loads(content[0]['text'])
        if (not isinstance(page,dict) or page['previous_checkpoint'] != request.previous_checkpoint
                or type(page['complete']) is not bool or not isinstance(page['events'],list)
                or not isinstance(page['next_checkpoint'],str) or not page['next_checkpoint']):
            raise ValueError('invalid provider checkpoint or completion contract')
        if (request.requested_revision is not None and page.get('requested_revision')!=request.requested_revision
                or request.cursor is not None and page.get('cursor')!=request.cursor):
            raise ValueError('provider result differs from requested revision/cursor')
        events=[]
        for item in page['events']:
            logical=item['logical_source_id']; operation=item['operation']
            asset=None
            if operation!='tombstone':
                asset=SourceAsset(logical,item['name'],item['media_type'],
                                  base64.b64decode(item['original_b64'],validate=True),item.get('temporal',{}))
            events.append(CaptureEvent(item['item_id'],item['revision'],logical,operation,item['locator'],asset,envelope))
        return _make_batch(request,envelope,page['next_checkpoint'],events,complete=page['complete'])
    except (ValueError,KeyError,TypeError,UnicodeError) as error:
        # Raw envelope is retained; no malformed item becomes current evidence.
        return _make_batch(request,envelope,request.previous_checkpoint,(),complete=False,
                           issues=('Malformed or unresolved MCP delta envelope',))


def capture_route(request: CaptureRequest, route: Mapping, *, openwiki_dist: Path, workspace: Path,
                  previous_routes=(), driver: Path | None=None) -> CaptureBatch:
    """Acquire via a trusted local route, using the qualified native registry.

    The caller passes the selected checkpoint/routes, not a provider cache. All
    native scratch and failed attempts stay beneath the supplied attempt root.
    """
    if (route.get('connector_kind')!=request.connector_kind
            or route.get('configured_route_ref')!=request.configured_route_ref):
        raise AtlasError('invalid_request','capture route does not match trusted configuration',400)
    dist=Path(openwiki_dist).resolve()
    driver=Path(driver or Path(__file__).resolve().parents[3]/'runtime'/'openwiki-capture.mjs').resolve()
    if not (dist/'connectors'/'registry.js').is_file() or not driver.is_file():
        raise AtlasError('capture_runtime_unavailable','qualified OpenWiki capture runtime is missing',503)
    workspace=Path(workspace).resolve()
    workspace.mkdir(parents=True,exist_ok=True)
    attempt=Path(tempfile.mkdtemp(prefix='capture-',dir=workspace))
    try:
        if request.connector_kind=='git-repo':
            return _capture_git(request,route,dist,driver,attempt,previous_routes)
        return _capture_mcp(request,route,dist,driver,attempt)
    except (ValueError,KeyError,TypeError,OSError,subprocess.SubprocessError) as error:
        # Native diagnostics may contain credentials or executable configuration.
        # Do not echo provider stdout/stderr into public operation receipts.
        raise AtlasError('capture_failed','capture could not acquire a validated raw batch; see isolated attempt '+attempt.name,422) from error
