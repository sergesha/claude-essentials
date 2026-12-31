"""Native Code Brain producer over selected, isolated canonical sources.

Authoring belongs to the configured host and upstream OpenWiki. This module
owns workspace reconstruction, source/attempt bindings and mechanical proof
translation only. Native Claims are evidence, never typed knowledge.
"""
from __future__ import annotations
import copy
import hashlib
import json
import os
from datetime import datetime
from pathlib import Path, PurePosixPath
import posixpath
import re
import subprocess
import shutil
import sys
from urllib.parse import unquote, urlsplit
import uuid

from markdown_it import MarkdownIt

from .source_intake import SourceSet, json_value
from .source_retention import capture_payload
from .source_render import verify_retained_render
from .wiki_stage import validate_source_records
from ..openwiki_mcp import canonical_path, contained, page_path, source_path
from ..runtime import _assets

_PROTOCOL=1

def sha(raw): return hashlib.sha256(raw).hexdigest()
def dump(path,value): path.write_bytes((json.dumps(value,ensure_ascii=False,sort_keys=True,indent=2)+'\n').encode())
def digest(value):return sha(json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode())

def _native_dist(location):
    if not location: raise RuntimeError('Native OpenWiki runtime is not configured: KNOWLEDGE_ATLAS_OPENWIKI_ROOT')
    location=Path(location).expanduser().resolve()
    dist=location if location.name=='dist' else location/'dist'
    if not all((dist/p).is_file() for p in ('cli/cli.js','claims/evidence/repository/resolver.js')):
        raise RuntimeError('Configured native OpenWiki runtime lacks qualified Code Brain entry points')
    return dist

def _git(root,*args):
    env={**{k:v for k,v in os.environ.items() if not k.startswith('GIT_')},'GIT_CONFIG_NOSYSTEM':'1','GIT_CONFIG_GLOBAL':'/dev/null',
         'GIT_TERMINAL_PROMPT':'0','GIT_AUTHOR_NAME':'Atlas source mirror','GIT_AUTHOR_EMAIL':'atlas@example.invalid',
         'GIT_COMMITTER_NAME':'Atlas source mirror','GIT_COMMITTER_EMAIL':'atlas@example.invalid',
         'GIT_AUTHOR_DATE':'2000-01-01T00:00:00Z','GIT_COMMITTER_DATE':'2000-01-01T00:00:00Z'}
    r=subprocess.run(['git','-C',str(root),'-c','core.hooksPath=/dev/null',*args],env=env,capture_output=True,check=True)
    return r.stdout.decode('utf-8').strip()

def _stage_sources(root,current,prior):
    for name in prior.keys()-current.keys():
        p=contained(root,source_path(name));p.unlink()
        parent=p.parent
        while parent!=root:
            try:parent.rmdir()
            except OSError:break
            parent=parent.parent
    for name,text in current.items():
        p=contained(root,source_path(name));p.parent.mkdir(parents=True,exist_ok=True)
        p.write_bytes(text.encode())
    for name in sorted(prior.keys()-current.keys()):
        _git(root,'--literal-pathspecs','update-index','--force-remove','--',name)
    for name in sorted(current):
        blob=_git(root,'hash-object','-w','--no-filters','--',name)
        _git(root,'update-index','--add','--cacheinfo','100644,'+blob+','+name)
    _git(root,'commit','--allow-empty','-m','Selected Atlas source mirror')
    return _git(root,'rev-parse','HEAD')

def _files(root):
    result={}
    for p in sorted(root.rglob('*')):
        if p.is_symlink():raise ValueError('native Wiki contains filesystem alias')
        if p.is_file():
            rel=p.relative_to(root).as_posix()
            canonical_path(rel)
            result[rel]=p.read_bytes().decode('utf-8')
    return result

def _selected_prior(previous, project):
    meta=previous.get('openwiki')
    if not meta: return None
    if meta.get('protocol_version')!=_PROTOCOL or meta.get('project_id')!=project:
        raise ValueError('selected prior OpenWiki provenance differs')
    if meta.get('mode')=='empty-withdrawal':
        if (previous['sources'] or previous['pages'] or previous.get('native_claims') or meta['native_files']
                or meta['source_inventory'] or meta['resolved_claims'] or meta['native_files_identity']!=digest({})):
            raise ValueError('invalid selected empty withdrawal state')
        return None
    inventory=meta['source_inventory']; rows={s['source_id']:s for s in previous['sources']}
    if len(rows)!=len(previous['sources']) or {s['source_id'] for s in inventory}!=rows.keys():
        raise ValueError('prior source inventory mismatch')
    old={}
    for item in inventory:
        name=source_path(item['producer_path']).as_posix()
        row=rows[item['source_id']]
        if name in old or sha(row['content'].encode())!=item['sha256'] or row['sha256']!=item['sha256']:
            raise ValueError('prior source digest or identity mismatch')
        old[name]=row['content']
    files=meta['native_files']
    if not isinstance(files,dict) or '.last-update.json' not in files or '.page-manifest.json' not in files:
        raise ValueError('prior native Wiki state missing')
    if digest(files)!=meta['native_files_identity']:
        raise ValueError('prior native Wiki file identity mismatch')
    for page in previous['pages']:
        if files.get(page['native_path'])!=page['content']:
            raise ValueError('prior authoritative page content mismatch')
    if previous.get('native_claims')!={k:v for k,v in files.items() if k.startswith('.claims/')}:
        raise ValueError('prior native Claim sidecar mismatch')
    return meta,old,files

def _inventory(source_set, records):
    validate_source_records(records)
    capture_payload(source_set,records)
    rows={r['source_id']:r for r in records}
    result=[]
    paths=set()
    if (len({r.get('id') for r in records})!=len(records) or any(not isinstance(r.get('id'),str) or not r['id'] for r in records)):
        raise ValueError('invalid or duplicate Atlas source record ID')
    if any(PurePosixPath(r['filename']).name!=r['filename'] or r['filename'] in ('','.','..') for r in records):
        raise ValueError('Atlas source filename must be plain')
    for src in sorted(source_set.canonical,key=lambda s:s.producer_path.casefold()):
        name=source_path(src.producer_path).as_posix()
        if any(str(parent).casefold() in paths for parent in PurePosixPath(name).parents):
            raise ValueError('canonical file/directory path collision')
        paths.add(name.casefold())
        verify_retained_render(src,source_set.raw_assets)
        first=src.origin_map[0]
        result.append({'source_id':src.source_id,'producer_path':name,'filename':rows[src.source_id]['filename'],
                       'original_name':first['original_name'],'original_media_type':first['original_media_type'],
                       'sha256':src.semantic()['text_sha256'], **json_value(src.temporal)})
    return result

def _restore(root,files):
    wiki=root/'openwiki';wiki.mkdir(exist_ok=False)
    for rel,text in files.items():
        p=contained(wiki,canonical_path(rel));p.parent.mkdir(parents=True,exist_ok=True)
        p.write_bytes(text.encode('utf-8'))

def _resolve(root,dist,workspace):
    r=subprocess.run(['node',str(_assets()/'openwiki-verify.mjs'),str(dist),str(root)],
                     capture_output=True,text=True,cwd=workspace)
    (workspace/'native-resolver.stderr').write_text(r.stderr)
    if r.returncode:
        raise ValueError('native Claim resolution failed: '+r.stderr.strip()[-1200:])
    result=json.loads(r.stdout)
    dump(workspace/'native-resolution.json',result)
    return result

def _offsets(text,range_,quote):
    # RepositoryEvidenceResolver defines source lines by LF only. Preserve CR bytes.
    lines=re.findall(r'[^\n]*\n|[^\n]+$',text)
    if range_:
        lo,hi=range_['startLine'],range_['endLine']
        if not 1<=lo<=hi<=len(lines):raise ValueError('native evidence line range outside canonical text')
        start=sum(len(x) for x in lines[:lo-1]); end=sum(len(x) for x in lines[:hi])
    else:start,end=0,len(text)
    if text[start:end]!=quote:raise ValueError('native evidence quote differs from selected canonical text')
    return start,end

def _bundle(root,source_set,records,previous,recorded_at,inventory,identity,native_evidence,resolved,mode):
    files=_files(root/'openwiki')
    rows={r['source_id']:r for r in records}
    sources={s.producer_path:s for s in source_set.canonical}
    prior_ids={}
    for p in previous.get('pages',[]):
        if p.get('native_path'):
            prior_ids[p['native_path']]=p['id']
        elif p.get('path','').startswith('/wiki/') and p['path'].endswith('/'):
            rel=p['path'].removeprefix('/wiki/')+p['filename']
            try:prior_ids[page_path('/openwiki/'+rel).as_posix()]=p['id']
            except ValueError:pass
    pages=[];refs=set();claims=[];ids=set()
    for p in resolved['pages']:
        rel=page_path('/openwiki/'+p['page']).as_posix()
        contents=files[rel]; path=PurePosixPath(rel)
        if '<!-- openwiki: broken internal link' in contents:
            raise ValueError('native Wiki reports broken internal link: '+rel)
        page_id=prior_ids.get(rel,str(uuid.uuid5(uuid.NAMESPACE_URL,'atlas:openwiki:'+source_set.project_id+':'+rel)))
        # Mechanical title from the native frontmatter. Keep native Markdown verbatim.
        if not p['claims']:
            raise ValueError('native factual page has no resolved Claims: '+rel)
        title=next((l.removeprefix('title:').strip().strip('"\'') for l in contents.splitlines() if l.startswith('title:')),path.stem)
        page={'id':page_id,'filename':path.name,'title':title,'path':'/wiki/'+('' if len(path.parts)==1 else path.parent.as_posix()+'/'),
              'content':contents,'file_type':'md','tags':[],'metadata':{},'highlights':[],'page_count':None,'native_path':rel}
        pages.append(page)
        for c in p['claims']:
            claim=c['claim']
            if claim['id'] in ids:raise ValueError('duplicate native Claim identity')
            ids.add(claim['id']);proof=[]
            for item in c['evidence']:
                parsed=item['parsed'];src=sources.get(parsed['path'])
                if not src:raise ValueError('native Claim cites non-selected source')
                row=rows[src.source_id];val=item['resolved']
                start,end=_offsets(src.text,parsed.get('range'),val['content'])
                origins=[json_value(o) for o in src.origin_map if o['canonical_char_start']<end and o['canonical_char_end']>start]
                if not origins or min(o['canonical_char_start'] for o in origins)>start or max(o['canonical_char_end'] for o in origins)<end:
                    raise ValueError('native Claim has unresolved original source coordinates')
                proof.append({'source_id':src.source_id,'filename':row['filename'],'resource':val['evidence']['resource'],
                              'version':val['evidence']['version'],'start':start,'end':end,'quote':val['content'],
                              'sha256':row['sha256'],'origin_map':origins})
                refs.add((page_id,row['id'],'cites'))
            claims.append({'id':claim['id'],'text':claim['statement'],'page':rel,'native_claim':claim,
                           'resolved_provenance':proof,'status':'resolved_locator'})
    if not pages and source_set.canonical:raise ValueError('completed native Wiki has no factual pages')
    by_path={p['native_path']:p for p in pages}
    for rel,p in by_path.items():
        for t in MarkdownIt().parse(p['content']):
            for ch in t.children or []:
                if ch.type!='link_open':continue
                href=ch.attrGet('href')
                if not href:continue
                v=urlsplit(href)
                if v.scheme or v.netloc:continue
                dest=unquote(v.path)
                dest=dest.removeprefix('/openwiki/') if dest.startswith('/openwiki/') else posixpath.normpath(posixpath.join(posixpath.dirname(rel),dest))
                if dest in by_path:refs.add((p['id'],by_path[dest]['id'],'links_to'))
    cited_ids={proof['source_id'] for claim in claims for proof in claim['resolved_provenance']}
    uncited=sorted(set(rows)-cited_ids)
    return {'stage':'wiki','status':'candidate','recorded_at':recorded_at,'accepted_at':None,'compiler':'openwiki-code-brain',
            'wiki_revision':identity['producer_identity'],'sources':copy.deepcopy(records),'pages':pages,
            'references':[{'source_id':a,'target_id':b,'reference_type':c,'page':None} for a,b,c in sorted(refs)],
            'native_responses':native_evidence,'native_claims':{k:v for k,v in files.items() if k.startswith('.claims/')},
            'removed_sources':sorted({s['filename'] for s in previous.get('sources',[])}-{s['filename'] for s in records}),
            'openwiki':{'protocol_version':_PROTOCOL,'project_id':source_set.project_id,'base_content':source_set.content_commit,
                **identity,'source_inventory':inventory,'native_files':files,'native_files_identity':digest(files),
                'resolved_claims':claims,'uncited_source_ids':uncited,'mode':mode}}

def validate_withdrawn_prose(previous,current):
    """Reject exact unbacked prior material prose after native retraction."""
    prior=previous.get('openwiki',{}).get('resolved_claims',[])
    now=current.get('openwiki',{}).get('resolved_claims',[])
    active_text={row['text'] for row in now}
    for old in prior:
        text=old['text']
        if text in active_text:continue
        if any(text in page['content'] for page in current['pages']):
            raise ValueError('withdrawn native Claim retained verbatim in current Wiki: '+old['id'])


def planning_only(workspace, source_set):
    # Positive proof of an untouched initial run. Missing records are not proof.
    root = workspace/'repo'
    wiki = root/'openwiki'
    try:
        if (workspace/'native-completion.json').exists() or {p.name for p in wiki.iterdir()} != {'.run.json', '.last-update.json'}:
            return False
        run = json.loads((wiki/'.run.json').read_text())
        begin = json.loads((workspace/'native-calls.jsonl').read_text())
        result = begin['result']['structuredContent']
        return (begin['tool'] == 'openwiki_begin' and begin['result']['isError'] is False
                and result['status'] == 'active' and result['root'] == str(root)
                and run['mode'] == result['mode'] == 'init' and run['initialPages'] == []
                and run['phase'] == result['phase'] == 'planning'
                and run['runId'] and run['runId'] == result['runId']
                and run['targetGitHead'] == _git(root, 'rev-parse', 'HEAD')
                and not _git(root, 'diff', '--name-only', 'HEAD')
                and all(contained(root, source_path(src.producer_path)).read_bytes() == src.text.encode()
                        for src in source_set.canonical))
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError):
        return False


class OpenWikiStage:
    def __init__(self,workspace,*,openwiki_root=None):
        self.workspace=Path(workspace).resolve()
        self.openwiki_root=openwiki_root

    async def run_agent(self,source_set,source_records,agent,*,recorded_at,previous=None,resume=False,model_profile=None,correction_instructions=None):
        if not isinstance(source_set,SourceSet):raise ValueError('selected SourceSet required')
        if datetime.fromisoformat(recorded_at.replace('Z','+00:00')).tzinfo is None:raise ValueError('recorded_at requires timezone')
        previous=previous or {}
        source_records=list(source_records)
        inventory=_inventory(source_set,source_records)
        native=_native_dist(self.openwiki_root or os.environ.get('KNOWLEDGE_ATLAS_OPENWIKI_ROOT'))
        native_files=[(f.relative_to(native).as_posix(),sha(f.read_bytes())) for f in sorted(native.rglob('*.js')) if f.is_file()]
        node=shutil.which('node')
        if node is None:raise RuntimeError('Native OpenWiki requires pinned Node')
        node_identity={'version':subprocess.check_output([node,'--version'],text=True).strip(),
                       'binary':sha(Path(node).resolve().read_bytes()),
                       'production_closure':os.environ.get('KNOWLEDGE_ATLAS_OPENWIKI_RUNTIME_IDENTITY')}
        identity={'semantic_identity':source_set.semantic_identity,'evidence_identity':source_set.evidence_identity,
                  'producer_identity':digest({'node':node_identity,'package':sha((native.parent/'package.json').read_bytes()),
                    'dist':digest(native_files),'lock':sha((native.parent/'pnpm-lock.yaml').read_bytes()) if (native.parent/'pnpm-lock.yaml').is_file() else None,'verifier':sha((_assets()/'openwiki-verify.mjs').read_bytes()),
                    'adapter':sha(Path(__file__).read_bytes()),'mcp':sha(Path(__file__).resolve().parents[1].joinpath('openwiki_mcp.py').read_bytes())}),
                  'model_profile':json_value(model_profile)}
        prior=_selected_prior(previous,source_set.project_id)
        workspace=self.workspace;root=workspace/'repo'
        current={s.producer_path:s.text for s in source_set.canonical}
        if not current:
            # The pinned native protocol requires a material quickstart Claim and
            # disallows deleting that page. With no selected sources there is no
            # honest authoring job, and we must not synthesize a placeholder claim.
            if resume:raise ValueError('empty selected source set needs no native resume')
            workspace.mkdir(parents=True,exist_ok=False,mode=0o700)
            (root/'openwiki').mkdir(parents=True,exist_ok=False)
            evidence={'status':'completed','selected_empty':True,'native_completion':None,
                      'reason':'all selected sources absent; no semantic authoring, native quickstart requires a material Claim',
                      'prior_identity':digest(previous)}
            dump(workspace/'binding.json',{'project_id':source_set.project_id,
                 'base_content':source_set.content_commit,**identity,'prior_identity':digest(previous),'mode':'empty-withdrawal'})
            result=_bundle(root,source_set,source_records,previous,recorded_at,inventory,identity,evidence,{'pages':[]},'empty-withdrawal')
            dump(workspace/'stage-result.json',result)
            return result
        prev_meta,old,prior_files=prior if prior else ({},{},{})
        mode='update' if prior else 'init'
        before_inventory={r['producer_path']:r for r in prev_meta.get('source_inventory',[])}
        changed=sorted(r['producer_path'] for r in inventory if before_inventory.get(r['producer_path'])!=r)
        removed=sorted(old.keys()-current.keys())
        text_changed=sorted(p for p in current if old.get(p)!=current[p])
        force=bool(prior and (correction_instructions or prev_meta.get('producer_identity')!=identity['producer_identity'] or
                              prev_meta.get('model_profile')!=identity['model_profile'] or
                              (not text_changed and not removed and prev_meta.get('semantic_identity')!=identity['semantic_identity'])))
        no_author=bool(prior and not force and prev_meta.get('semantic_identity')==identity['semantic_identity'])
        host=(model_profile or {}).get('provider','codex')
        host='claude' if host in ('claude','claude_code','claude-code') else 'codex'
        binding={'project_id':source_set.project_id,'base_content':source_set.content_commit,'recorded_at':recorded_at,
                 **identity,'prior_identity':digest(previous),'mode':mode,'force':force,'source_inventory':inventory,'correction_instructions':correction_instructions}
        if resume:
            if json.loads((workspace/'binding.json').read_text())!=binding:raise ValueError('resume selected input binding differs')
            if (workspace/'native-completion.json').exists():raise ValueError('completed native run cannot be resumed')
            archive=workspace/('attempt-'+str(1+len(list(workspace.glob('attempt-*')))))
            archive.mkdir()
            for name in ('agent-request.json','agent-result.json','stage-failure.json','native-resolution.json','native-resolver.stderr'):
                p=workspace/name
                if p.is_file():p.rename(archive/name)
        else:
            workspace.mkdir(parents=True,exist_ok=False,mode=0o700);root.mkdir()
            for name in ('home','config'):(workspace/name).mkdir()
            dump(workspace/'binding.json',binding)
            _git(root,'init','--template=','-b','main')
            (root/'.openwikiignore').write_text('/AGENTS.md\n/.github/\n/CLAUDE.md\n')
            _git(root,'add','--','.openwikiignore')
            if prior:
                base=_stage_sources(root,old,{})
                _restore(root,prior_files)
                # The prior real native Git head belongs to a disposable mirror.
                # Rebind only its working metadata to this exact reconstructed base,
                # preserving the selected original metadata and all page/Claim bytes.
                if not no_author:
                    last=json.loads(prior_files['.last-update.json'])
                    dump(workspace/'selected-last-update.json',last)
                    dump(root/'openwiki'/'.last-update.json',{**last,'gitHead':base})
            _stage_sources(root,current,old)
        request={'workspace':str(workspace),'root':str(root),'mode':mode,'force':force,
                 'native_dist':str(native),'host':host,'recorded_at':recorded_at,'sources':inventory,
                 'changed_sources':changed,'removed_sources':removed,'previous_sources':list(before_inventory.values()),'previous':bool(prior),'resume':resume,
                 'model_profile':identity['model_profile'],'correction_instructions':correction_instructions,'mcp':{'command':sys.executable,
                    'args':[str(Path(__file__).resolve().parents[1]/'openwiki_mcp.py'),'--workspace',str(workspace)]}}
        dump(workspace/'agent-request.json',request)
        try:
            for name,text in current.items():
                if contained(root,source_path(name)).read_bytes()!=text.encode():raise ValueError('canonical source differs from selected input')
            if no_author:
                evidence={'status':'completed','reason':'compatible semantic input; native locators revalidated'}
            else:
                if agent is None:raise ValueError('native author required')
                evidence=await agent(request)
                dump(workspace/'agent-result.json',evidence)
                if (host == 'codex' and isinstance(evidence, dict) and evidence.get('status') == 'blocked'
                        and evidence.get('returncode') == 0 and isinstance(evidence.get('summary'), str)
                        and evidence['summary'].strip()):
                    from ..providers.base import ProviderError
                    reason = ('incomplete source review' if evidence['summary'].startswith('source_review_incomplete:')
                              else 'author reported a blocker')
                    raise ProviderError('wiki_blocked', reason, delivery='received')
                if not isinstance(evidence,dict) or evidence.get('status')!='completed':
                    raise ValueError('agent did not complete native Code Brain workflow')
                completion=json.loads((workspace/'native-completion.json').read_text()) if (workspace/'native-completion.json').exists() else {}
                if (completion.get('tool')!='openwiki_finish' or completion.get('result',{}).get('status')!='complete'
                    or not completion.get('runId') or (root/'openwiki'/'.run.json').exists()):
                    raise ValueError('native finish not proven')
                last=json.loads((root/'openwiki'/'.last-update.json').read_text())
                if (last.get('status')!='complete' or last.get('gitHead')!=_git(root,'rev-parse','HEAD')
                        or last.get('model')!='host-agent/'+host):
                    raise ValueError('native completion does not bind selected Git source')
                evidence={**evidence,'native_completion':completion,'native_calls_sha256':sha((workspace/'native-calls.jsonl').read_bytes())}
            for name,text in current.items():
                if contained(root,source_path(name)).read_bytes()!=text.encode():raise ValueError('agent changed canonical source')
            for name in current:
                if _git(root,'hash-object','--no-filters','--',name)!=_git(root,'rev-parse','HEAD:'+name):
                    raise ValueError('Git source blob differs from selected canonical bytes')
            resolved=_resolve(root,native,workspace)
            disposition=('noop' if prev_meta.get('evidence_identity')==identity['evidence_identity'] else 'rebind') if no_author else mode
            result=_bundle(root,source_set,source_records,previous,recorded_at,inventory,identity,evidence,resolved,disposition)
            try:validate_withdrawn_prose(previous,result)
            except ValueError:
                dump(workspace/'unadmitted-stage-result.json',result)
                raise
            dump(workspace/'stage-result.json',result)
            return result
        except Exception as error:
            dump(workspace/'stage-failure.json',{'status':'failed','reason':str(error)})
            raise
