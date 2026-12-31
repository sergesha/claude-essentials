"""Deterministic native protocol fixture (not a model-quality assessment)."""
import asyncio
import copy
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from knowledge_atlas.core.openwiki_stage import OpenWikiStage, digest
from knowledge_atlas.core.source_intake import SourceAsset, SourceSet
from knowledge_atlas.core.source_render import render_source
from knowledge_atlas.core.source_pipeline import _direct

WHEN = '2026-12-10T12:00:00Z'

def source_set(values, commit='a'*40):
    assets = [SourceAsset(key, key+'.md', 'text/markdown', value.encode(), {}) for key,value in values.items()]
    canonical = tuple(render_source(asset) for asset in assets)
    ss = SourceSet('fixture',commit,{a.sha256:a.raw for a in assets},canonical,tuple(_direct(a) for a in assets),(),{})
    records = [{'id':s.source_id, 'source_id':s.source_id, 'name':s.source_id+'.md',
                'filename':s.source_id+'.txt','content':s.text,'sha256':hashlib.sha256(s.text.encode()).hexdigest(),
                'recorded_at':WHEN} for s in canonical]
    return ss,records

def test_mirror_reserved_path_rejected(tmp_path):
    ss, records = source_set({'a':'Inventory: 120 units.\n'})
    invalid = replace(ss, canonical=(replace(ss.canonical[0],producer_path='openwiki/quickstart.md'),))
    with pytest.raises(ValueError, match='producer path|reserved'):
        asyncio.run(OpenWikiStage(tmp_path/'work').run_agent(invalid,records,None,recorded_at=WHEN))

@pytest.mark.skipif(not os.environ.get('KNOWLEDGE_ATLAS_OPENWIKI_ROOT'), reason='native OpenWiki runtime not configured')
def test_native_initial_update_withdraw_noop(tmp_path):
    events = []
    interrupt = False
    async def author(req):
        async with stdio_client(StdioServerParameters(**req['mcp'])) as (read,write):
            async with ClientSession(read,write) as session:
                await session.initialize()
                async def call(name, **args):
                    result = await session.call_tool(name,args)
                    assert not result.is_error, result.content
                    return result.structured_content or json.loads(result.content[0].text)
                async def bad(name, **args):
                    assert (await session.call_tool(name,args)).is_error
                await bad('openwiki_begin',root='/tmp',mode=req['mode'])
                await bad('atlas_read_source',path='.git/config')
                begin = await call('openwiki_begin',root=req['root'],mode=req['mode'],force=req['force'])
                events.append(begin)
                if begin['status']=='noop':
                    return {'status':'completed'}
                run = begin['runId']
                rows=[]
                selected_paths=[source['producer_path'] for source in req['sources']]
                await bad('atlas_read_sources',paths=selected_paths+['.git/config'])
                if selected_paths:
                    batched=(await call('atlas_read_sources',paths=selected_paths))['sources']
                    assert [r['path'] for r in batched]==selected_paths
                    numbered={r['path']:r['content'] for r in
                              (await call('atlas_read_sources',paths=selected_paths,numbered=True))['sources']}
                    first_batch=await call('atlas_read_sources',offset=0,limit=1,numbered=True)
                    assert first_batch['sources'][0]['content']==numbered[selected_paths[0]]
                    assert first_batch['total']==len(selected_paths)
                    assert first_batch['sources'][0]['path']==selected_paths[0]
                    assert first_batch['next_offset']==(1 if len(selected_paths)>1 else None)
                    await bad('atlas_read_sources',offset=len(selected_paths),limit=1)
                for source in req['sources']:
                    p=source['producer_path']
                    content=(await call('atlas_read_source',path=p))['content']
                    assert content==values[source['source_id']]
                    multi=content.startswith('Heading')
                    display='L1: Heading\nL2: \nL3: Limit: 20 units.' if multi else 'L1: '+content
                    assert (await call('atlas_read_source',path=p,numbered=True))['content']==display
                    assert numbered[p]==display
                    rows.append({'statement':content.strip().split('\n')[-1],
                                 'evidence':[{'resource':'repo://'+p+('#L3' if multi else '#L1')}]})
                if begin['phase']=='planning':
                    await bad('openwiki_submit_plan',runId=run,pages=[{'path':'/openwiki/../evil.md','title':'Evil','purpose':'invalid'}])
                    await call('openwiki_submit_plan',runId=run,pages=[{'path':'/openwiki/quickstart.md','title':'Inventory',
                        'purpose':'Summarize selected fixture inventory','seedPaths':[s['producer_path'] for s in req['sources']]}])
                if interrupt:
                    # Native persisted plan, but no completed job or terminal finish.
                    return {'status':'blocked'}
                while True:
                    result=await call('openwiki_next_page',runId=run)
                    if result['status']=='complete': break
                    job=result['job']; jid=job['id']
                    events.append(job)
                    await bad('atlas_write_page',runId=run,jobId='wrong',content='bad')
                    old=(await call('openwiki_inspect_page_claims',runId=run,jobId=jid))['claims']
                    prior={r['statement']:r['id'] for r in old}
                    new={r['statement'] for r in rows}
                    await call('atlas_write_page',runId=run,jobId=jid,content='---\ntype: Concept\ntitle: Inventory\ndescription: Selected fixture inventory\ntags: [inventory]\n---\n\n# Inventory\n\n'+'\n'.join('- '+r['statement'] for r in rows)+'\n')
                    await bad('openwiki_submit_page',runId=run,jobId=jid,claims=[{'statement':'not selected',
                              'evidence':[{'resource':'repo://.openwikiignore#L1'}]}])
                    await call('openwiki_submit_page',runId=run,jobId=jid,
                               claims=[r for r in rows if r['statement'] not in prior],
                               retractedClaimIds=[v for k,v in prior.items() if k not in new],
                               confirmedClaimIds=[r['id'] for r in old if r['statement'] in new and r.get('issue')])
                assert (await call('openwiki_finish',runId=run))['status']=='complete'
        return {'status':'completed'}
    previous=None
    for i,values in enumerate([{'a':'Inventory: 120 units.\n','b':'Heading\n\nLimit: 20 units.'},
                                {'a':'Inventory: 130 units.\n','b':'Heading\n\nLimit: 20 units.'},
                                {'a':'Inventory: 130 units.\n'},
                                {'a':'Inventory: 130 units.\n'}]):
        ss,records=source_set(values,str(i+1)*40)
        frozen=copy.deepcopy(previous)
        bundle=asyncio.run(OpenWikiStage(tmp_path/f'work{i}').run_agent(ss,records,author,recorded_at=WHEN,previous=previous))
        assert previous==frozen  # previous selected output never mutated
        assert len(bundle['pages'])==1
        if previous: assert bundle['pages'][0]['id']==previous['pages'][0]['id']
        assert len(bundle['openwiki']['resolved_claims'])==len(values)
        if 'b' in values:
            assert any(c['resolved_provenance'][0]['quote']=='Limit: 20 units.'
                       for c in bundle['openwiki']['resolved_claims'])
        assert bundle['openwiki']['uncited_source_ids']==[]
        previous=bundle
    assert sum(1 for x in events if 'runId' in x)==3
    assert any(j.get('claimsRequiringAttention') for j in events)
    assert previous['openwiki']['mode']=='noop'

    # Changed raw route evidence with identical canonical semantic content.
    original=SourceAsset('a','renamed.md','text/markdown',b'Inventory: 130 units.\n',{})
    revised=replace(ss,canonical=(render_source(original),),routes=(_direct(original),),content_commit='f'*40)
    assert revised.semantic_identity==ss.semantic_identity
    assert revised.evidence_identity!=ss.evidence_identity
    rebound=asyncio.run(OpenWikiStage(tmp_path/'rebound').run_agent(revised,
        [{**records[0],'name':'renamed.md'}],author,recorded_at=WHEN,previous=previous))
    assert rebound['openwiki']['evidence_identity']==revised.evidence_identity
    assert rebound['openwiki']['native_files']==previous['openwiki']['native_files']
    assert rebound['openwiki']['mode']=='rebind'
    assert len(events)>0 and sum(1 for x in events if 'runId' in x)==3

    # Tamper exact retained native version while updating our outer digest:
    # the upstream resolver itself, not the outer digest, must reject.
    tampered=copy.deepcopy(previous)
    files=tampered['openwiki']['native_files']
    key=next(k for k in files if k.startswith('.claims/'))
    side=json.loads(files[key])
    side['claims'][0]['evidence'][0]['version']='not-current-native-version'
    files[key]=tampered['native_claims'][key]=json.dumps(side)
    tampered['openwiki']['native_files_identity']=digest(files)
    with pytest.raises(ValueError,match='stale or unresolved Claim'):
        asyncio.run(OpenWikiStage(tmp_path/'stale').run_agent(ss,records,author,recorded_at=WHEN,previous=tampered))
    assert (tmp_path/'stale'/'stage-failure.json').exists()

    # Host status alone is not proof of native completion.
    async def bogus(request):return {'status':'completed'}
    values={'c':'Parts: 30 units.\n'}
    fresh,rows=source_set(values)
    with pytest.raises(ValueError,match='native finish not proven'):
        asyncio.run(OpenWikiStage(tmp_path/'bogus').run_agent(fresh,rows,bogus,recorded_at=WHEN))

    # Real interrupted native plan, same attempt resume only, no cross-base reuse.
    stage=OpenWikiStage(tmp_path/'interrupted')
    interrupt=True
    with pytest.raises(ValueError,match='agent did not complete'):
        asyncio.run(stage.run_agent(fresh,rows,author,recorded_at=WHEN))
    original=json.loads((stage.workspace/'repo'/'openwiki'/'.run.json').read_text())['runId']
    changed,changed_rows=source_set({'c':'Parts: 31 units.\n'})
    with pytest.raises(ValueError,match='resume selected input binding differs'):
        asyncio.run(stage.run_agent(changed,changed_rows,author,recorded_at=WHEN,resume=True))
    interrupt=False
    resumed=asyncio.run(stage.run_agent(fresh,rows,author,recorded_at=WHEN,resume=True))
    assert resumed['native_responses']['native_completion']['runId']==original
    assert resumed['openwiki']['resolved_claims'][0]['status']=='resolved_locator'
