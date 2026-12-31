"""Actual pinned Utopia diagnostics and native stale-prose boundaries.

Model replies are deterministic test fixtures, not a semantic quality score.
"""
import asyncio
import copy
import json
import os

import pytest

from knowledge_atlas.core.openwiki_extraction import (
    GUIDANCE, RETRY_GUIDANCE, extract_native, inspect_claim_coverage,
)
from knowledge_atlas.core.openwiki_stage import OpenWikiStage, validate_withdrawn_prose

A='/wiki/inventory.md'
B='/wiki/control.md'
OLD='Warehouse A stores 120 red boxes.'
CORRECTED='Warehouse A stores 130 red boxes.'
ROW2='Warehouse B stores 25 blue boxes.'
ROW3='Warehouse C stores 40 green boxes.'
OTHER='Depot Z stores spare bolts.'
PROFILE={'model':'actual-Utopia-deterministic-wire-fixture'}


def bundle(material, control=True):
    pages={A:'# Inventory\n\n'+'\n'.join('- '+row for row in material)+'\n'}
    if control:pages[B]='# Independent control\n\n- '+OTHER+'\n'
    wiki={'pages':[], 'openwiki':{'resolved_claims':[]}}
    for name, content in pages.items():
        rel=name.removeprefix('/wiki/')
        wiki['pages'].append({'filename':rel,'path':'/wiki/','native_path':rel,'content':content})
        claims=material if name==A else [OTHER]
        wiki['openwiki']['resolved_claims'].extend(
            {'id':name+str(i),'page':rel,'text':text,'status':'resolved_locator'} for i,text in enumerate(claims))
    return wiki,pages


def wire(quote):
    identity=quote.split(' stores ',1)[0]
    obj=quote.split(' stores ',1)[1].rstrip('.')
    return [quote,identity,'stores',obj,None,None,None,None]


def answer(*quotes):
    rows=[wire(q) for q in quotes]
    entities=sorted({name for row in rows for name in (row[1],row[3]) if name})
    return {'e':[[name,'entity',1] for name in entities],'n':[],'t':[],'s':rows}


def request_kind(request):
    user=request['messages'][-1]['content']
    system=request['messages'][0]['content']
    assert GUIDANCE in system
    # The retry must be fresh whole-current-page extraction, not partial
    # statement refs or a direct Claim->typed statement transformation.
    return ('control' if OTHER in user else 'inventory',
            RETRY_GUIDANCE in system, 'CURRENT DOCUMENT:' in user)


def baseline():
    wiki,pages=bundle([OLD])
    def model(req):
        page,retry,incremental=request_kind(req)
        assert not retry and not incremental
        return answer(OTHER if page=='control' else OLD)
    result=extract_native(wiki,pages,model,model_profile=PROFILE,max_workers=1)
    assert result['skipped']==0 and not result['truncated']
    assert {r['quote'] for r in result['statements']}=={OLD,OTHER}
    return result,pages


@pytest.mark.skipif(not os.environ.get('POC9_EXTRACT_BIN'),reason='explicit pinned native Utopia parser required')
def test_incomplete_changed_page_retries_all_material_rows_and_reuses_control():
    previous,old_pages=baseline()
    frozen=copy.deepcopy(previous)
    wiki,pages=bundle([CORRECTED,ROW2,ROW3])
    calls=[];retained={}
    def model(req):
        page,retry,incremental=request_kind(req);calls.append((page,retry,incremental))
        assert page=='inventory','unchanged control must not call provider'
        return answer(CORRECTED,ROW2,ROW3) if retry else answer(CORRECTED)
    result=extract_native(wiki,pages,model,previous=previous,previous_wiki=old_pages,
                          model_profile=PROFILE,max_workers=1,retain=lambda k,v:retained.update({k:copy.deepcopy(v)}))
    assert previous==frozen
    assert calls==[('inventory',False,True),('inventory',True,False)]
    first=retained['extraction-first-attempt']
    assert first['skipped']==0 and not first['truncated']  # actual parser accepted incomplete material
    assert {r['quote'] for r in first['statements']}=={CORRECTED,OTHER}
    gaps=retained['extraction-quality-first-attempt']
    assert gaps['affected_pages']==[A]
    assert {r['statement'] for r in gaps['unrepresented_verbatim_claims'][A]}=={ROW2,ROW3}
    assert {r['quote'] for r in result['statements']}=={CORRECTED,ROW2,ROW3,OTHER}
    assert result['skipped']==0 and not result['truncated']
    traces={t['filename']:t for t in result['model_calls']}
    assert traces[A]['mode']=='full' and not traces[A]['reused']
    assert traces[A]['cache_reason']=='previous_native_claim_coverage_unresolved'
    assert traces[B]['reused'] and traces[B]['cache_reason']=='exact_match'
    assert result['cache']['reused_pages']==1
    assert result['native_claim_coverage']['retried_pages']==[A]
    assert result['native_claim_coverage']['affected_pages']==[]
    assert not result['native_claim_coverage']['unrepresented_verbatim_claims']
    assert not result['native_claim_coverage']['invalid_current_quotes']
    assert not any(t.get('native_claim_coverage_unresolved') for t in result['model_calls'])


@pytest.mark.skipif(not os.environ.get('POC9_EXTRACT_BIN'),reason='explicit pinned native Utopia parser required')
@pytest.mark.parametrize('retry_repairs',[True,False])
def test_stale_native_statement_reference_retried_or_fails_closed(retry_repairs):
    previous,old_pages=baseline()
    wiki,pages=bundle([CORRECTED])
    calls=[];retained={}
    def model(req):
        page,retry,incremental=request_kind(req);calls.append((page,retry,incremental))
        assert page=='inventory'
        if not retry:
            # Actual native statement-reference expansion retains the obsolete
            # quote if the host references a stale material row.
            assert incremental
            return {**answer(CORRECTED),'s':[{'ref':0}]}
        assert not incremental
        return answer(CORRECTED if retry_repairs else OLD)
    kwargs={'previous':previous,'previous_wiki':old_pages,'model_profile':PROFILE,
            'max_workers':1,'retain':lambda k,v:retained.update({k:copy.deepcopy(v)})}
    if retry_repairs:
        result=extract_native(wiki,pages,model,**kwargs)
        assert {r['quote'] for r in result['statements']}=={CORRECTED,OTHER}
        assert result['native_claim_coverage']['invalid_current_quotes']=={}
    else:
        with pytest.raises(ValueError,match='quotes outside selected current Wiki passage'):
            extract_native(wiki,pages,model,**kwargs)
        rejected=retained['extraction-unadmitted']
        assert rejected['native_claim_coverage']['invalid_current_quotes']=={A:[OLD]}
        assert {r['quote'] for r in rejected['statements']}=={OLD,OTHER}
    assert calls==[('inventory',False,True),('inventory',True,False)]
    assert retained['extraction-quality-first-attempt']['invalid_current_quotes']=={A:[OLD]}
    assert retained['extraction-quality-first-attempt']['affected_pages']==[A]
    assert retained['extraction-first-attempt']['skipped']==0


@pytest.mark.skipif(not os.environ.get('POC9_EXTRACT_BIN'),reason='explicit pinned native Utopia parser required')
def test_remaining_omissions_are_visible_and_prevent_later_page_cache_reuse():
    wiki,pages=bundle([CORRECTED,ROW2])
    calls=[];retained={}
    def incomplete(req):
        page,retry,incremental=request_kind(req);calls.append((page,retry,incremental))
        return answer(OTHER if page=='control' else CORRECTED)
    first=extract_native(wiki,pages,incomplete,model_profile=PROFILE,max_workers=1,
                         retain=lambda k,v:retained.update({k:copy.deepcopy(v)}))
    assert calls==[('inventory',False,False),('control',False,False),('inventory',True,False)]
    assert {r['quote'] for r in first['statements']}=={CORRECTED,OTHER}
    assert first['native_claim_coverage']['unrepresented_verbatim_claims']=={
        A:[{'claim_id':A+'1','statement':ROW2}]}
    assert first['native_claim_coverage']['affected_pages']==[A]
    assert retained['extraction-quality']==first['native_claim_coverage']
    traces={t['filename']:t for t in first['model_calls']}
    assert traces[A]['native_claim_coverage_unresolved'] is True
    assert traces[B]['reused'] and not traces[B].get('native_claim_coverage_unresolved')
    frozen=copy.deepcopy(first)

    # Exact unchanged semantic input is not cache-qualified on the omitted
    # native Claim page. Only that page re-enters the actual Utopia path.
    calls.clear()
    def complete(req):
        page,retry,incremental=request_kind(req);calls.append((page,retry,incremental))
        assert page=='inventory' and not retry and not incremental
        return answer(CORRECTED,ROW2)
    next_result=extract_native(wiki,pages,complete,previous=first,previous_wiki=pages,
                               model_profile=PROFILE,max_workers=1)
    assert first==frozen
    assert calls==[('inventory',False,False)]
    assert {r['quote'] for r in next_result['statements']}=={CORRECTED,ROW2,OTHER}
    assert next_result['native_claim_coverage']['affected_pages']==[]
    assert next_result['native_claim_coverage']['retried_pages']==[]
    traces={t['filename']:t for t in next_result['model_calls']}
    assert traces[A]['cache_reason']=='previous_native_claim_coverage_unresolved'
    assert traces[B]['reused']


@pytest.mark.skipif(not os.environ.get('POC9_EXTRACT_BIN'),reason='explicit pinned native Utopia parser required')
def test_targeted_retry_does_not_reinvoke_unrelated_page_without_cache_profile():
    wiki,pages=bundle([CORRECTED,ROW2])
    calls=[]
    def model(req):
        page,retry,incremental=request_kind(req);calls.append((page,retry,incremental))
        if page=='control':
            return answer(OTHER)
        return answer(CORRECTED,ROW2) if retry else answer(CORRECTED)
    result=extract_native(wiki,pages,model,model_profile=None,max_workers=1)
    assert {r['quote'] for r in result['statements']}=={CORRECTED,ROW2,OTHER}
    assert calls==[('inventory',False,False),('control',False,False),('inventory',True,False)]


def test_withdrawn_prose_rejects_exact_old_text_but_allows_current_independent_claim():
    previous,_=bundle([OLD])
    current,_=bundle([CORRECTED])
    current['pages'][0]['content']+='\n'+OLD+'\n'
    with pytest.raises(ValueError,match='withdrawn native Claim retained verbatim'):
        validate_withdrawn_prose(previous,current)
    # Same statement remains grounded in distinct *current* source proof.
    current['openwiki']['resolved_claims'].append(
        {'id':'independent-current','page':'inventory.md','text':OLD,'status':'resolved_locator',
         'resolved_provenance':[{'source_id':'independent-current-source'}]})
    validate_withdrawn_prose(previous,current)


@pytest.mark.skipif(not os.environ.get('KNOWLEDGE_ATLAS_OPENWIKI_ROOT'),reason='explicit pinned OpenWiki runtime required')
def test_actual_native_retraction_stale_markdown_rejected_and_current_independent_proof_allowed(tmp_path):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    from test_openwiki_stage import source_set, WHEN

    stale_prose=False
    async def author(request):
        async with stdio_client(StdioServerParameters(**request['mcp'])) as (read,write):
            async with ClientSession(read,write) as session:
                await session.initialize()
                async def call(name,**args):
                    result=await session.call_tool(name,args)
                    assert not result.is_error,result.content
                    return result.structured_content or json.loads(result.content[0].text)
                begin=await call('openwiki_begin',root=request['root'],mode=request['mode'],force=request['force'])
                run=begin['runId'];claims=[]
                for source in request['sources']:
                    path=source['producer_path']
                    text=(await call('atlas_read_source',path=path))['content']
                    claims.append({'statement':text.strip(),'evidence':[{'resource':'repo://'+path+'#L1'}]})
                await call('openwiki_submit_plan',runId=run,pages=[{'path':'/openwiki/quickstart.md',
                    'title':'Inventory','purpose':'Current literal source facts',
                    'seedPaths':[s['producer_path'] for s in request['sources']]}])
                pending=await call('openwiki_next_page',runId=run);job=pending['job'];jid=job['id']
                old=(await call('openwiki_inspect_page_claims',runId=run,jobId=jid))['claims']
                existing={c['statement']:c for c in old}
                new={c['statement'] for c in claims}
                revisions=[];retracted=[c['id'] for c in old if c['statement'] not in new];confirmed=[]
                for claim in claims:
                    prior=existing.get(claim['statement'])
                    if prior is None:revisions.append(claim)
                    elif claim['statement']==OLD and request['mode']=='update':
                        # Native retraction of old source identity + a new
                        # independent selected source stating the same text.
                        retracted.append(prior['id'])
                        revisions.append(claim)
                    elif prior.get('issue'):confirmed.append(prior['id'])
                body='\n'.join('- '+c['statement'] for c in claims)
                if stale_prose:body+='\n- '+OLD
                markdown=('---\ntype: Concept\ntitle: Inventory\ndescription: Literal selected facts\n'
                          'tags: [inventory]\n---\n\n# Inventory\n\n'+body+'\n')
                await call('atlas_write_page',runId=run,jobId=jid,content=markdown)
                await call('openwiki_submit_page',runId=run,jobId=jid,claims=revisions,
                           retractedClaimIds=retracted,confirmedClaimIds=confirmed)
                assert (await call('openwiki_next_page',runId=run))['status']=='complete'
                assert (await call('openwiki_finish',runId=run))['status']=='complete'
        return {'status':'completed'}

    ss,rows=source_set({'old':OLD+'\n','control':OTHER+'\n'})
    previous=asyncio.run(OpenWikiStage(tmp_path/'initial').run_agent(ss,rows,author,recorded_at=WHEN))
    old_claim=next(c for c in previous['openwiki']['resolved_claims'] if c['text']==OLD)
    frozen=copy.deepcopy(previous)
    stale_prose=True
    withdrawn,rows=source_set({'control':OTHER+'\n'},'b'*40)
    work=tmp_path/'stale-prose'
    with pytest.raises(ValueError,match='withdrawn native Claim retained verbatim'):
        asyncio.run(OpenWikiStage(work).run_agent(withdrawn,rows,author,recorded_at=WHEN,previous=previous))
    rejected=json.loads((work/'unadmitted-stage-result.json').read_text())
    assert OLD in rejected['pages'][0]['content']
    assert {c['text'] for c in rejected['openwiki']['resolved_claims']}=={OTHER}
    assert rejected['native_responses']['native_completion']['result']['status']=='complete'
    assert previous==frozen

    stale_prose=False
    independent,rows=source_set({'independent':OLD+'\n','control':OTHER+'\n'},'c'*40)
    accepted=asyncio.run(OpenWikiStage(tmp_path/'independent').run_agent(independent,rows,author,
                              recorded_at=WHEN,previous=previous))
    supported=next(c for c in accepted['openwiki']['resolved_claims'] if c['text']==OLD)
    assert supported['id']!=old_claim['id']
    assert supported['status']=='resolved_locator'
    assert {proof['source_id'] for proof in supported['resolved_provenance']}=={'independent'}
    assert OLD in accepted['pages'][0]['content']
    assert previous==frozen


@pytest.mark.skipif(not os.environ.get('POC9_EXTRACT_BIN'),reason='explicit pinned native Utopia parser required')
def test_c3_recorded_six_depot_omission_recovers_native_numeric_literal_rows():
    """Reproduce the concrete C3-r3 retained response shape, not just row count."""
    from knowledge_atlas.core.relations import resolve_relations

    depots=list(range(13,19))
    quotes=[f'Depot {i} inventory limit is {100+i} units.' for i in depots]
    wiki,pages=bundle(quotes)
    entities=[[f'Depot {i}','depot',1] for i in depots]
    # Actual failed C3-r3 wire pattern: six entities, one material quote,
    # empty object and null literal. Native parser considers it complete.
    incomplete={'e':entities,'s':[[quotes[0],'Depot 13','inventory limit','',None,None,None,None]],'n':[],'t':[]}
    repaired={'e':entities,'s':[[quote,f'Depot {i}','inventory limit',None,f'{100+i} units',None,None,None]
                             for i,quote in zip(depots,quotes)],'n':[],'t':[]}
    calls=[];retained={}
    def model(req):
        page,retry,incremental=request_kind(req);calls.append((page,retry,incremental))
        if page=='control':return answer(OTHER)
        return repaired if retry else incomplete
    result=extract_native(wiki,pages,model,model_profile=PROFILE,max_workers=1,
                          retain=lambda k,v:retained.update({k:copy.deepcopy(v)}))
    first=retained['extraction-first-attempt']
    assert first['skipped']==0 and not first['truncated']
    original_rows=[r for r in first['statements'] if r['wiki_page']==A]
    assert len(original_rows)==1 and original_rows[0]['value'] is None
    missing=retained['extraction-quality-first-attempt']['unrepresented_verbatim_claims'][A]
    assert [r['statement'] for r in missing]==quotes[1:]
    assert calls==[('inventory',False,False),('control',False,False),('inventory',True,False)]
    resolved_rows=[r for r in result['statements'] if r['wiki_page']==A]
    assert [(r['subject'],r['object'],r['value']) for r in resolved_rows]==[
        (f'Depot {i}',None,f'{100+i} units') for i in depots]
    assert not result['native_claim_coverage']['affected_pages']

    # Actual native phrase alignment must be able to bind the repaired value
    # wire shape as the existing literal attribute type; no custom remapping.
    def align(request):
        # Optional native typed enrichment may follow a valid literal binding.
        # In this replay no more specific type is proposed; raw rows must remain.
        if request['operation']=='proposal':return {'p':[],'existing':[]}
        assert request['operation']=='phrase',request['operation']
        return {'b':[[i,'has_property','forward'] for i in range(6)]+[[6,'positive:uses','forward']]}
    relations=resolve_relations(result,align)
    for row,i in zip(relations['relations'][:6],depots):
        assert (row['status'],row['type_id'],row['subject'],row['value'])==(
            'resolved','has_property',f'Depot {i}',f'{100+i} units')


@pytest.mark.skipif(not os.environ.get('POC9_EXTRACT_BIN'),reason='explicit pinned native Utopia parser required')
@pytest.mark.parametrize('retry_repairs',[True,False])
def test_c3_all_verbatim_rows_but_unlisted_literal_object_retries_or_fails_closed(retry_repairs):
    """Actual C3 retest had all six quotations but an invalid native wire shape."""
    depots=list(range(13,19))
    quotes=[f'Depot {i} inventory limit is {100+i} units.' for i in depots]
    wiki,pages=bundle(quotes)
    entities=[[f'Depot {i}','depot',1] for i in depots]
    # Real C3 retest pattern: numeric strings in object slot, absent from
    # native entities. Quote completeness alone is not a valid wire.
    malformed={'e':entities,'s':[[quote,f'Depot {i}','inventory limit',f'{100+i} units',None,None,None,None]
                               for i,quote in zip(depots,quotes)],'n':[],'t':[]}
    repaired={'e':entities,'s':[[quote,f'Depot {i}','inventory limit',None,f'{100+i} units',None,None,None]
                              for i,quote in zip(depots,quotes)],'n':[],'t':[]}
    calls=[];retained={}
    def model(req):
        page,retry,incremental=request_kind(req);calls.append((page,retry,incremental))
        if page=='control':return answer(OTHER)
        if retry:
            system=req['messages'][0]['content']
            assert 'object_not_declared' not in system
            assert 'object_not_declared' in req['messages'][1]['content'] and '113 units' in req['messages'][1]['content']
        return repaired if retry and retry_repairs else malformed
    kwargs={'model_profile':PROFILE,'max_workers':1,
            'retain':lambda k,v:retained.update({k:copy.deepcopy(v)})}
    if retry_repairs:
        result=extract_native(wiki,pages,model,**kwargs)
        assert result['native_claim_coverage']['affected_pages']==[]
        assert [(r['object'],r['value']) for r in result['statements'] if r['wiki_page']==A]==[
            (None,f'{100+i} units') for i in depots]
    else:
        with pytest.raises(ValueError,match='native extraction'):
            extract_native(wiki,pages,model,**kwargs)
        assert retained['extraction-unadmitted']['native_claim_coverage']['affected_pages']==[A]
    assert calls==[('inventory',False,False),('control',False,False),('inventory',True,False)]
    first=retained['extraction-first-attempt']
    assert first['skipped']==0 and not first['truncated']
    assert [r['quote'] for r in first['statements'] if r['wiki_page']==A]==quotes
    diagnosis=retained['extraction-quality-first-attempt']
    assert diagnosis['unrepresented_verbatim_claims']=={}
    assert diagnosis['invalid_current_quotes']=={}
    assert diagnosis['affected_pages']==[A]
    invalid=diagnosis['invalid_native_statement_wire'][A]
    assert len(invalid)==6 and all(row['reasons']==['object_not_declared'] for row in invalid)


@pytest.mark.skipif(not os.environ.get('POC9_EXTRACT_BIN'),reason='explicit pinned native Utopia parser required')
@pytest.mark.parametrize(('object_slot','value_slot','entities','reason'),[
    (None,None,[['Warehouse A','entity',1]],'exactly_one_object_or_value_required'),
    ('130 red boxes','130 boxes',[['Warehouse A','entity',1],['130 red boxes','entity',1]],
     'exactly_one_object_or_value_required'),
    ('130 red boxes',None,[['130 red boxes','entity',1]],'subject_not_declared'),
])
def test_native_wire_diagnostic_distinguishes_unbound_rows_from_quote_coverage(object_slot,value_slot,entities,reason):
    wiki,pages=bundle([CORRECTED],control=False)
    bad={'e':entities,'s':[[CORRECTED,'Warehouse A','stores',object_slot,value_slot,None,None,None]],
         'n':[],'t':[]}
    retained={};calls=[]
    def model(req):
        page,retry,incremental=request_kind(req);calls.append((page,retry,incremental))
        assert page=='inventory' and not incremental
        if retry:
            assert reason not in req['messages'][0]['content']
            assert reason in req['messages'][1]['content']
        return answer(CORRECTED) if retry else bad
    result=extract_native(wiki,pages,model,model_profile=PROFILE,max_workers=1,
                          retain=lambda k,v:retained.update({k:copy.deepcopy(v)}))
    first=retained['extraction-quality-first-attempt']
    assert first['unrepresented_verbatim_claims']=={}
    assert first['invalid_current_quotes']=={}
    assert reason in first['invalid_native_statement_wire'][A][0]['reasons']
    assert result['native_claim_coverage']['invalid_native_statement_wire']=={}
    assert calls==[('inventory',False,False),('inventory',True,False)]


@pytest.mark.skipif(not os.environ.get('POC9_EXTRACT_BIN'), reason='explicit pinned native Utopia parser required')
def test_reported_literal_preserves_bearer_full_condition_and_native_alignment():
    """Actual native wire/align replay, not an asserted real LLM quality score."""
    from knowledge_atlas.core.openwiki_extraction import (
        REPORTING_GUIDANCE, ALIGNMENT_GUIDANCE, resolve_native_relations,
    )
    quote = "The sampler's test asserts sample(3) equals 6."
    bearer = "sampler's test"
    literal = "sample(3) equals 6"
    wiki, pages = bundle([quote], control=False)
    calls = []

    def provider(request):
        calls.append(request['operation'])
        if request['operation'] == 'open':
            assert REPORTING_GUIDANCE in request['messages'][0]['content']
            return {'e': [[bearer, 'test', 0]],
                    's': [[quote, bearer, 'asserts', None, literal, None, None, None]],
                    'n': [], 't': []}
        assert request['operation'] == 'phrase'
        assert ALIGNMENT_GUIDANCE in request['messages'][0]['content']
        # The native aligner receives the unchanged actual reporting subject
        # and proposition; only native parse controls the returned type.
        assert bearer in request['messages'][1]['content']
        assert literal in request['messages'][1]['content']
        return {'b': [[0, 'has_property', 'forward']]}

    extraction = extract_native(wiki, pages, provider, model_profile=PROFILE, max_workers=1)
    before = copy.deepcopy(extraction)
    result = resolve_native_relations(extraction, provider, model_profile=PROFILE)
    assert extraction == before
    assert calls == ['open', 'phrase']
    row = result['relations'][0]
    assert (row['status'], row['type_id'], row['subject'], row['phrase'], row['value'], row['object']) == (
        'resolved', 'has_property', bearer, 'asserts', literal, None)
    assert len(row['quote']) and row['quote'] == quote
    assert all(t['origin'] == 'builtin' for t in result['catalog'])
    assert not result['decisions']
    trace, = result['model_calls']
    assert trace['cache_contract']['model_profile']['openwiki_alignment_guidance_sha256']
    calls.clear()
    again = resolve_native_relations(extraction, provider, previous=result, model_profile=PROFILE)
    assert calls == []
    assert again['model_calls'][0]['reused']
    assert again['relations'] == result['relations']


@pytest.mark.skipif(not os.environ.get('POC9_EXTRACT_BIN'), reason='explicit pinned native Utopia parser required')
def test_exact_attribute_bearer_native_relation_and_empty_profile_no_cache():
    from knowledge_atlas.core.openwiki_extraction import (
        BEARER_GUIDANCE, ALIGNMENT_GUIDANCE, resolve_native_relations, profile_for_native,
    )
    quote = "The gauge's nominal rating does not imply measured consumption."
    subject = "gauge's nominal rating"
    obj = "measured consumption"
    wiki, pages = bundle([quote], control=False)
    calls = []

    def provider(request):
        calls.append(request['operation'])
        if request['operation'] == 'open':
            assert BEARER_GUIDANCE in request['messages'][0]['content']
            return {'e': [[subject, 'rating', 0], [obj, 'quantity', 0]],
                    's': [[quote, subject, 'does not imply', obj, None, None, None, None]],
                    'n': [], 't': []}
        assert request['operation'] == 'phrase'
        assert ALIGNMENT_GUIDANCE in request['messages'][0]['content']
        return {'b': [[0, 'negative:guarantees', 'forward']]}

    with pytest.raises(ValueError, match='nonempty object'):
        profile_for_native({})
    extraction = extract_native(wiki, pages, provider, model_profile=PROFILE, max_workers=1)
    first = resolve_native_relations(extraction, provider, model_profile={})
    assert first['relations'][0]['subject'] == subject
    assert first['relations'][0]['type_id'] == 'guarantees'
    assert first['relations'][0]['polarity'] == 'negative'
    assert first['relations'][0]['object'] == obj
    assert 'cache_contract' not in first['model_calls'][0]
    second = resolve_native_relations(extraction, provider, previous=first, model_profile={})
    assert calls == ['open', 'phrase', 'phrase']
    assert not second['model_calls'][0].get('reused')
    assert second['relations'] == first['relations']


@pytest.mark.skipif(not os.environ.get('POC9_EXTRACT_BIN'), reason='explicit pinned native Utopia parser required')
def test_direct_attribute_owner_and_distinct_description_replay():
    """Retained actual-model response on native wire; not an LLM quality guarantee."""
    import hashlib
    from knowledge_atlas.core.openwiki_extraction import (
        DIRECT_ATTRIBUTE_GUIDANCE, BEARER_GUIDANCE, REPORTING_GUIDANCE,
        QUALITY_VERSION, profile_for_native,
    )
    q1 = "Northwind's audited 2025 annual revenue was $5 billion (USD)."
    q2 = 'Its 2024 annual revenue was $4.2 billion (USD).'
    q3 = 'The 2026 forecast is not known.'
    q4 = "The gauge's nominal rating does not imply measured consumption."
    q5 = 'The gauge weighs 2 kg.'
    q6 = "The sampler's test asserts sample(3) equals 6."
    rows = [q1, q2, q3, q4, q5, q6]
    wiki, pages = bundle(rows, control=False)
    # Actual response from the scoped trial; retain the native meanings and
    # exercise ownership without collapsing a rating or reported expectation.
    raw = {'e': [['Northwind', 'company', 1], ['forecast', 'forecast', 1],
                 ["gauge's nominal rating", 'nominal rating', 0],
                 ['measured consumption', 'consumption', 1], ['gauge', 'gauge', 1],
                 ["sampler's test", 'test', 0]], 's': [
        [q1, 'Northwind', 'audited annual revenue was', None, '$5 billion (USD)', None, '2025', None],
        [q2, 'Northwind', 'annual revenue was', None, '$4.2 billion (USD)', None, '2024', None],
        [q3, 'forecast', 'is', None, 'not known', None, '2026', None],
        [q4, "gauge's nominal rating", 'does not imply', 'measured consumption', None, None, None, None],
        [q5, 'gauge', 'weighs', None, '2 kg', None, None, None],
        [q6, "sampler's test", 'asserts', None, 'sample(3) equals 6', None, None, None],
    ], 'n': [], 't': []}
    calls = []
    def provider(req):
        calls.append(req)
        assert req['operation'] == 'open'
        system = req['messages'][0]['content']
        assert GUIDANCE in system and DIRECT_ATTRIBUTE_GUIDANCE in system
        assert BEARER_GUIDANCE in system and REPORTING_GUIDANCE in system
        return {'raw_response': json.dumps(raw, ensure_ascii=False)}

    old_guidance = GUIDANCE.removesuffix('\n' + DIRECT_ATTRIBUTE_GUIDANCE)
    old_hash = hashlib.sha256((old_guidance + '\n' + RETRY_GUIDANCE).encode()).hexdigest()
    profile = profile_for_native(PROFILE)
    assert QUALITY_VERSION == 8
    assert profile['openwiki_extraction_quality_version'] == QUALITY_VERSION
    assert profile['openwiki_extraction_guidance_sha256'] != old_hash
    result = extract_native(wiki, pages, provider, model_profile=PROFILE, max_workers=1)
    assert len(calls) == 1
    assert result['native_claim_coverage']['affected_pages'] == []
    assert result['native_claim_coverage']['retried_pages'] == []
    assert [(r['quote'], r['subject'], r['phrase'], r['object'], r['value'], r['when'])
            for r in result['statements']] == [
        (r[0], r[1], r[2], r[3], r[4], r[6]) for r in raw['s']]
    assert result['model_calls'][0]['cache_contract']['model_profile'] == profile
    calls.clear()
    again = extract_native(wiki, pages, provider, previous=result, previous_wiki=pages,
                           model_profile=PROFILE, max_workers=1)
    assert not calls and again['model_calls'][0]['reused']


@pytest.mark.skipif(not os.environ.get('POC9_EXTRACT_BIN'), reason='explicit pinned native Utopia parser required')
@pytest.mark.parametrize('full_recovers', [True, False])
def test_bad_native_update_reference_gets_only_one_fresh_full_page_attempt(full_recovers):
    previous, old_pages = baseline()
    wiki, pages = bundle([CORRECTED])
    calls = []
    retained = {}
    invalid = {**answer(CORRECTED), 's': [{'ref': 999}]}

    def provider(request):
        page, retry, incremental = request_kind(request)
        calls.append((page, retry, incremental))
        assert page == 'inventory'
        return invalid if incremental else answer(CORRECTED if full_recovers else OLD)

    kwargs = {'model_profile': PROFILE, 'previous': previous, 'previous_wiki': old_pages,
              'max_workers': 1, 'retain': lambda k, v: retained.update({k: copy.deepcopy(v)})}
    if full_recovers:
        result = extract_native(wiki, pages, provider, **kwargs)
        assert {r['quote'] for r in result['statements']} == {CORRECTED, OTHER}
        assert result['native_claim_coverage']['affected_pages'] == []
    else:
        with pytest.raises(ValueError, match='quotes outside selected current Wiki passage'):
            extract_native(wiki, pages, provider, **kwargs)
        result = retained['extraction-unadmitted']
    assert calls == [('inventory', False, True), ('inventory', False, False)]
    trace = next(t for t in result['model_calls'] if t['filename'] == A)
    assert trace['mode'] == 'full_after_invalid_refs'
    assert trace['reference_fallback']['response'] == invalid
    assert trace['reference_fallback']['reason'] == 'invalid whole-statement reference'
    assert 'CURRENT DOCUMENT:' in trace['reference_fallback']['request']['messages'][-1]['content']
    assert 'CURRENT DOCUMENT:' not in trace['request']['messages'][-1]['content']
    assert result['native_claim_coverage']['reference_fallback_pages'] == [A]
    assert result['native_claim_coverage']['retried_pages'] == [A]


@pytest.mark.skipif(not os.environ.get('POC9_EXTRACT_BIN'), reason='explicit pinned native Utopia parser required')
def test_incomplete_full_native_parse_is_visible_and_does_not_admit_after_retry():
    wiki, pages = bundle([CORRECTED], control=False)
    retained = {}
    calls = []
    mixed = answer(CORRECTED)
    mixed['s'].append(['malformed native statement row'])

    def provider(request):
        calls.append(request_kind(request))
        return mixed

    with pytest.raises(ValueError, match='native extraction remained incomplete'):
        extract_native(wiki, pages, provider, model_profile=PROFILE, max_workers=1,
                       retain=lambda k, v: retained.update({k: copy.deepcopy(v)}))
    assert len(calls) == 2
    assert retained['extraction-quality-first-attempt']['incomplete_native_parse'][A]['skipped'] > 0
    assert retained['extraction-unadmitted']['native_claim_coverage']['incomplete_native_parse'][A]['skipped'] > 0


@pytest.mark.skipif(not os.environ.get('POC9_EXTRACT_BIN'), reason='explicit pinned native Utopia parser required')
def test_failed_full_reference_fallback_retains_rejected_update_and_failure():
    previous, old_pages = baseline()
    wiki, pages = bundle([CORRECTED], control=False)
    retained = {}
    invalid = {**answer(CORRECTED), 's': [{'ref': 999}]}

    def provider(request):
        if request_kind(request)[2]:
            return invalid
        raise RuntimeError('controlled full provider failure')

    with pytest.raises(RuntimeError, match='controlled full provider failure'):
        extract_native(wiki, pages, provider, previous=previous, previous_wiki=old_pages,
                       model_profile=PROFILE, max_workers=1,
                       retain=lambda k, v: retained.update({k: copy.deepcopy(v)}))
    failure, = [v for k, v in retained.items() if k.startswith('extraction-failure-')]
    assert failure['reference_fallback']['response'] == invalid
    assert failure['error'] == 'controlled full provider failure'
    assert 'response' not in failure  # no reply belongs to the failed full request


@pytest.mark.skipif(not os.environ.get('POC9_EXTRACT_BIN'), reason='explicit pinned native Utopia parser required')
def test_reference_fallback_incomplete_cannot_receive_third_call_during_other_page_retry():
    previous, old_pages = baseline()
    wiki, pages = bundle([CORRECTED])
    additional = "Depot Y stores clamps."
    pages[B] += '- ' + additional + '\n'
    wiki['pages'][1]['content'] = pages[B]
    wiki['openwiki']['resolved_claims'].append({
        'id': B+'1', 'page': 'control.md', 'text': additional, 'status': 'resolved_locator',
    })
    retained = {}
    calls = []
    invalid = {**answer(CORRECTED), 's': [{'ref':999}]}
    mixed = answer(CORRECTED)
    mixed['s'].append(['malformed native row'])

    def provider(request):
        kind = request_kind(request)
        calls.append(kind)
        page, retry, incremental = kind
        if page == 'inventory':
            return invalid if incremental else mixed
        # An unrelated changed page also needs a coverage retry. It must
        # not accidentally invoke the already exhausted hard-failed page.
        return answer(OTHER)

    with pytest.raises(ValueError, match='native extraction remained incomplete'):
        extract_native(wiki,pages,provider,previous=previous,previous_wiki=old_pages,
                       model_profile=PROFILE,max_workers=1,
                       retain=lambda k,v:retained.update({k:copy.deepcopy(v)}))
    assert calls == [('inventory',False,True),('inventory',False,False),('control',False,True)]
    quality = retained['extraction-unadmitted']['native_claim_coverage']
    assert quality['reference_fallback_pages'] == [A]
    assert quality['retried_pages'] == [A]
    assert quality['incomplete_native_parse'][A]['skipped'] > 0
    assert quality['unrepresented_verbatim_claims'][B][0]['statement'] == additional


@pytest.mark.skipif(not os.environ.get('POC9_EXTRACT_BIN'), reason='explicit pinned native Utopia parser required')
@pytest.mark.parametrize('bad_reference', [True, False])
def test_one_page_one_allowance(tmp_path, bad_reference):
    from test_provider_recovery import Scripted, models
    previous, old_pages = baseline()
    wiki, pages = bundle([CORRECTED])
    first = dict(answer(CORRECTED), s=[{'ref':999}]) if bad_reference else answer(OLD)
    provider = Scripted(first, answer(CORRECTED))
    result = extract_native(wiki, pages, models(tmp_path, provider), model_profile=PROFILE,
                            previous=previous, previous_wiki=old_pages, max_workers=1)
    assert {s['quote'] for s in result['statements']} == {CORRECTED, OTHER}
    if bad_reference:
        assert 'invalid whole-statement reference' in provider.calls[-1][0]['messages'][-1]['content']
    ledger, = (tmp_path/'calls').glob('attempts/*/state.json')
    state = json.loads(ledger.read_text())
    assert state['attempts'] == 2 and state['corrections'] == 1
