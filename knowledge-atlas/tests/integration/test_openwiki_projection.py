"""Actual capture-to-Code-Brain/Utopia-to-graph/vector qualification.

Author and extraction/alignment replies are deterministic fixtures; native
capture, compiler, Utopia parser/alignment, Git review, TerminusDB, VectorLink,
Gemma inference, search and archive replay are real. Fixture acceptance is
synthetic, not a claim of real-world truth or model quality.
"""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import urllib.request

import pytest

from knowledge_atlas.core.archive import export_atlas, rebuild_projections
from knowledge_atlas.core.connector_capture import capture_route
from knowledge_atlas.core.git_store import GitStore, git
from knowledge_atlas.core.graph_stage import GraphStage, records_for
from knowledge_atlas.core.ingest import ingest
from knowledge_atlas.core.knowledge import propose_records
from knowledge_atlas.core.native_projection import NativeProjection, canonical_record
from knowledge_atlas.core.publication import Publications
from knowledge_atlas.core.reader import AtlasReader
from knowledge_atlas.core.serving import source_metadata
from knowledge_atlas.core.source_intake import CaptureRequest
from knowledge_atlas.core.source_pipeline import assemble_sources


@pytest.mark.skipif(not (os.environ.get('KNOWLEDGE_ATLAS_OPENWIKI_ROOT') and os.environ.get('POC9_EXTRACT_BIN')),
                    reason='actual OpenWiki and Utopia runtimes required')
def test_openwiki_capture_native_projection_history_rebuild(runtime_configuration, native_graph_session, tmp_path, monkeypatch):
    # Reuse the deterministic author oracle from the compile-boundary suite,
    # never its controlled graph/vector projection fixture.
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from test_openwiki_ingest import (Fixture, A, CORRECTED, B, WHEN, WIKI_PROFILE,
        EXTRACT_PROFILE, RELATION_PROFILE, make_docx, project, assert_evidence)
    from acceptance_fixture import review_acceptance

    package=Path(__file__).resolve().parents[2]
    profile=json.loads((package/'runtime/embedding-profile.json').read_text())
    source_root=tmp_path/'source-run';source_root.mkdir()
    restore_root=tmp_path/'restore-run';restore_root.mkdir()
    archive=tmp_path/'captured.zip'
    fixture=Fixture()
    source_git=tmp_path/'configured-git';source_git.mkdir()
    git(source_git,'init');git(source_git,'config','user.name','Synthetic fixture');git(source_git,'config','user.email','fixture@example.invalid')
    (source_git/'docs').mkdir()
    source_path=source_git/'docs'/'trial.md'
    source_path.write_bytes((B+'\n').encode())
    git(source_git,'add','.');git(source_git,'commit','-m','Selected Git original')
    initial_git=git(source_git,'rev-parse','HEAD')
    git(source_git,'rm','docs/trial.md');git(source_git,'commit','-m','Explicit Git withdrawal')
    withdrawn_git=git(source_git,'rev-parse','HEAD')
    route={'connector_kind':'git-repo','configured_route_ref':'native-git','repository_id':'fixture-repo',
           'repo_path':str(source_git),'logical_source_ids':{'docs/trial.md':'b'}}
    dist=Path(os.environ['KNOWLEDGE_ATLAS_OPENWIKI_ROOT'])/'dist'
    evidence=[]
    allowed=set()

    def stats(endpoint):
        with urllib.request.urlopen(endpoint+'/stats',timeout=10) as response:
            return json.load(response)

    def compile_selected(store,identity,selected,stage,inputs,expected,revision=None):
        previous=store.read(selected)
        attempt=source_root/stage;attempt.mkdir()
        prior=previous.get('source_capture',{})
        batches=[]
        if revision:
            request=CaptureRequest('native-git','git-repo','native-git',identity,selected,
                prior.get('checkpoints',{}).get('native-git'),revision,None)
            batches=[capture_route(request,route,openwiki_dist=dist,workspace=attempt/'capture',
                                   previous_routes=prior.get('routes',()))]
        prepared=assemble_sources(previous,inputs,[],batches,project_id=identity,selected=selected,
                                  recorded_at=WHEN,evidence=attempt)
        fixture.current=list(expected)
        result=asyncio.run(ingest(store,attempt/'native',list(prepared.source_records),recorded_at=WHEN,
            model=fixture.model,agent=fixture.author,
            previous_commit=selected if 'wiki' in previous else None,
            source_set=prepared.source_set,source_records=prepared.source_records,
            remove_sources=prepared.removed_sources,
            openwiki_root=os.environ['KNOWLEDGE_ATLAS_OPENWIKI_ROOT'],wiki_model_profile=WIKI_PROFILE,
            model_profile=EXTRACT_PROFILE,relation_model_profile=RELATION_PROFILE))
        candidate=result['candidate']['commit']
        git(store.root,'update-ref','refs/poc9/proposals/'+candidate,candidate)
        saved=store.read(candidate)
        assert saved['manifest']['status']=='candidate'
        assert saved['source_capture']['base_content']==selected
        assert {r['quote'] for r in saved['extraction']['statements']}==set(expected)
        assert len(saved['wiki']['openwiki']['resolved_claims'])==len(expected)
        assert all(r['status']=='resolved' for r in saved['relations']['relations'])
        return candidate,saved

    def governed_proposal(store,candidate,quote,base_pub):
        # Separate attributed, explicitly proposed knowledge record, not
        # promotion of a native Claim or Utopia statement.
        saved=store.read(candidate)
        source=next(s for s in saved['wiki']['sources'] if s['source_id']=='a')
        source_record=next(r for r in records_for(saved,candidate) if r['kind']=='source'
                           and json.loads(r['payload'])['source_id']=='a')
        assert source_record['text'][:len(quote)]==quote
        return propose_records(store,candidate,[{'id':'conditioned-support','kind':'statement',
            'text':quote,'conditions':{'dry':True},
            'valid_time':{'from':'2026-01-01','to':'2027-01-01'},
            'provenance':[{'record_id':source_record['@id'],'start':0,'end':len(quote),'quote':quote}]}],
            actor='Deterministic technical reviewer',method='Explicit selected-source review',
            reason='Exercise separate evidence and application gates',recorded_at=WHEN,base_publication=base_pub)

    def actual_publish(store,graph,runtime,cache,candidate,when,*,legacy=False):
        pubs=Publications(store);prior=pubs.ready()
        content=review_acceptance(pubs,candidate,{'decision':'accept','kind':'synthetic','actor':'Technical fixture',
            'reason':'Explicit technical acceptance only, not real-world quality review','accepted_at':when,
            'base_publication':prior},profile)
        assert pubs.ready()==prior
        projection=NativeProjection(store,graph,runtime/'model/tokenizer.json',runtime/'chunking.py',cache)
        publication=pubs.publish(content,lambda oid: projection.build(oid, knowledge_only=not legacy))
        assert pubs.ready()==publication
        receipt=pubs.read(publication)
        assert receipt['content_commit']==content and receipt['ready'] is True
        assert receipt['search_checkpoint']==receipt['graph_commit']
        assert receipt['vector_artifacts'] and receipt['vector_max_error']<=1e-6
        assert not receipt.get('test_only')
        return publication,content

    def exact_graph_read(store,url,publication,quote,raw, *, withdrawn=False):
        pubs=Publications(store)
        receipt=pubs.read(publication);content=receipt['content_commit'];snapshot=store.read(content)
        expected={r['@id']:r for r in records_for(snapshot,content)}
        allowed.update(expected)
        reader=AtlasReader(store,url,lambda:allowed,publication=publication,ordinary=True)
        knowledge_only = receipt.get('projection_scope') == 'knowledge'
        expected_native = {rid: source_metadata(row) if knowledge_only and row['kind'] == 'source' else row
                           for rid, row in expected.items()}
        # Exact actual native commit, including metadata in every graph Record.
        actual={canonical_record(d)['@id']:canonical_record(d) for d in
                reader.graph.documents(reader.receipt['graph_commit']) if d['@type']=='Record'}
        assert actual=={rid:canonical_record(record) for rid,record in expected_native.items()}
        source_id=next(rid for rid,r in expected.items() if r['kind']=='source' and json.loads(r['payload'])['source_id']=='a')
        page_id=next(rid for rid,r in expected.items() if r['kind']=='wiki')
        proof=json.loads(actual[source_id]['payload'])['original_provenance']
        assert proof['original_digests']==[hashlib.sha256(raw).hexdigest()]
        assert_evidence(snapshot,raw,quote)
        native_claims=json.loads(actual[page_id]['payload'])['native_claims']
        assert native_claims==snapshot['wiki']['openwiki']['resolved_claims']
        source = reader.retrieve_evidence(source_id)
        assert source['record']['text'] == ''
        assert reader.inspect_source(source)['record']['text'] == quote + '\n'
        assert reader.answer(source_id,{})['status']=='retrieval_only'
        assert reader.answer(page_id,{})['status']=='retrieval_only'
        semantic=next(rid for rid in expected if rid.startswith('Record/knowledge-'))
        supported=reader.answer(semantic,{'dry':True},valid_at='2026-10-01')
        assert supported['status']=='supported' and supported['result']==quote
        assert reader.answer(semantic,{'dry':False})['status']=='inapplicable'
        assert reader.answer(semantic,{})['status']=='conditional'
        assert reader.answer(semantic,{'dry':True},valid_at='2027-02-01')['status']=='inapplicable'
        # Use the actual native FTS, vector and hybrid readers with explicit
        # eligibility. We assert exact binding, not a numerical ranking score.
        ranked_chunks = set()
        for mode in ('fts','vector','hybrid'):
            query = 'Report A '+('Luma' if quote==A else 'Sora')
            result=reader.search(query,mode=mode,count=1,eligible=[page_id])
            assert result['status']=='matches',result
            assert result['graph_commit']==reader.receipt['graph_commit']
            assert result['hits'][0]['record']['@id']==page_id
            assert quote in result['hits'][0]['record']['text']
            ranked_chunks.update(reader.graph.trace[-1]['request_body']['doc_id'])
            evidence.append({'publication':publication,'mode':mode,'result':result,
                             'native_search_trace':reader.graph.trace[-1]})
            if not knowledge_only:
                archived = reader.search(query, mode=mode, count=1, eligible=[source_id])
                assert archived['status'] == 'matches'
                assert archived['graph_commit'] == reader.receipt['graph_commit']
                assert archived['hits'][0]['record']['text'] == quote + '\n'
        # Current policy still applies to historical material and its derived
        # page. Denying selected source proof cannot expose its dependent page.
        allowed.remove(source_id)
        assert reader.retrieve_evidence(source_id) is None
        assert reader.retrieve_evidence(page_id) is None
        assert reader.search('Report A',mode='hybrid',count=1,eligible=[page_id])['status']=='no_eligible_records'
        allowed.add(source_id)
        git_sources=[rid for rid,r in expected.items() if r['kind']=='source' and json.loads(r['payload'])['source_id']=='b']
        assert len(git_sources)==(0 if withdrawn else 1)
        if git_sources:
            assert reader.inspect_source(reader.retrieve_evidence(git_sources[0]))['record']['text']==B+'\n'
        return {'publication':publication,'content':content,'page':page_id,'source':source_id,
                'git_source':git_sources[0] if git_sources else None,'semantic':semantic,
                'record_count':len(expected),'receipt':receipt,'ranked_chunks':sorted(ranked_chunks)}

    # Each projection must be built from real retained candidate bytes, in the
    # same native database, using the actual model and plugin.
    with native_graph_session(runtime_configuration,source_root) as native:
        store,identity,base=project(source_root)
        runtime=native['runtime'];graph=native['graph'];cache=native['cache']
        raw,docx=make_docx(A,'initial native graph original')
        c0,s0=compile_selected(store,identity,base,'initial',[docx],[A,B],initial_git)
        assert s0['source_capture']['checkpoints']=={'native-git':initial_git}
        assert Publications(store).ready() is None
        p0,a0=actual_publish(store,graph,runtime,cache,governed_proposal(store,c0,A,None),
                             '2026-12-10T12:01:00Z',legacy=True)
        first=exact_graph_read(store,graph.url,p0,A,raw)
        assert stats(native['bridge'])['inference_calls']>0

        raw2,docx2=make_docx(CORRECTED,'corrected native graph original')
        c1,s1=compile_selected(store,identity,a0,'correction',[docx2],[CORRECTED,B])
        assert Publications(store).ready()==p0
        # Unaccepted correction must not replace old searchable publication.
        pending_reader=AtlasReader(store,graph.url,lambda:allowed)
        assert pending_reader.retrieve_evidence(first['source'])['record']['text']==A+'\n'
        p1,a1=actual_publish(store,graph,runtime,cache,governed_proposal(store,c1,CORRECTED,p0),'2026-12-10T12:02:00Z')
        corrected=exact_graph_read(store,graph.url,p1,CORRECTED,raw2)
        assert corrected['source']==first['source'] and corrected['page']==first['page']
        assert corrected['receipt']['graph_commit']!=first['receipt']['graph_commit']
        assert set(corrected['ranked_chunks']).isdisjoint(first['ranked_chunks'])

        c2,s2=compile_selected(store,identity,a1,'withdrawal',[],[CORRECTED],withdrawn_git)
        assert s2['source_capture']['checkpoints']=={'native-git':withdrawn_git}
        assert s2['wiki']['openwiki']['resolved_claims'][0]['text']==CORRECTED
        assert Publications(store).ready()==p1
        p2,a2=actual_publish(store,graph,runtime,cache,c2,'2026-12-10T12:03:00Z')
        current=exact_graph_read(store,graph.url,p2,CORRECTED,raw2,withdrawn=True)
        current_reader=AtlasReader(store,graph.url,lambda:allowed,ordinary=True)
        assert current_reader.retrieve_evidence(first['git_source']) is None
        assert current_reader.search('Trial B',mode='hybrid',count=1,eligible=[first['git_source']])['status']=='no_eligible_records'
        historical=exact_graph_read(store,graph.url,p0,A,raw)
        assert historical['receipt']['graph_commit']==first['receipt']['graph_commit']
        exact_graph_read(store,graph.url,p1,CORRECTED,raw2)
        before_stats=stats(native['bridge'])
        assert source_path.exists() is False
        manifest=export_atlas(store,archive,tokenizer=runtime/'model/tokenizer.json',formatter=runtime/'chunking.py')
        assert manifest['ready']==p2
        (tmp_path/'native-before-rebuild.json').write_text(json.dumps({'first':first,'corrected':corrected,
            'current':current,'bridge_stats':before_stats,'searches':evidence,'archive':manifest},indent=2))
    # Fresh graph service and verified document vector cache reconstructed from
    # the actual archived receipts, without document inference or old graph state.
    with native_graph_session({**runtime_configuration,'archive':str(archive)},restore_root) as rebuilt:
        restored=GitStore(rebuilt['atlas']);pubs=Publications(restored)
        assert pubs.ready()==p2
        graph=rebuilt['graph'];cache=rebuilt['cache']
        before=stats(rebuilt['bridge']);assert before['inference_calls']==0
        result=rebuild_projections(restored,NativeProjection(restored,graph,
            restored.base/'assets/tokenizer.json',restored.base/'assets/chunking.py',cache))
        assert result['publications']==3 and result['ready']==p2
        after=stats(rebuilt['bridge'])
        assert after['inference_calls']==0 and after['cache_hits']>0
        for pub,quote,original,withdrawn in [(p0,A,raw,False),(p1,CORRECTED,raw2,False),(p2,CORRECTED,raw2,True)]:
            checked=exact_graph_read(restored,graph.url,pub,quote,original,withdrawn=withdrawn)
            assert checked['receipt']['content_commit']==pubs.read(pub)['content_commit']
        assert Publications(restored).ready()==p2
        (tmp_path/'native-after-rebuild.json').write_text(json.dumps({'result':result,'before':before,
            'document_rebuild_stats':after,'final_query_stats':stats(rebuilt['bridge']),'searches':evidence},indent=2))


@pytest.mark.skipif(not (os.environ.get('KNOWLEDGE_ATLAS_OPENWIKI_ROOT') and os.environ.get('POC9_EXTRACT_BIN')),
                    reason='actual OpenWiki and Utopia runtimes required')
def test_native_wiki_retains_material_decision_context_without_archives(native_graph, tmp_path, monkeypatch):
    from dataclasses import replace
    from knowledge_atlas.actions.reads import read_action
    from knowledge_atlas.contracts import ActionContext, ActionRequest, ServiceContext
    from knowledge_atlas.core import model_config
    from knowledge_atlas.core.openwiki_extraction import extract_native
    from knowledge_atlas.core.openwiki_stage import OpenWikiStage
    from knowledge_atlas.runtime import _assets

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from acceptance_fixture import review_acceptance
    from test_openwiki_ingest import Fixture, WHEN, native_wire_answer, project
    from test_openwiki_stage import source_set

    material = {
        'fallback': 'Adopted: Cedar is available only if the primary trial fails.',
        'exception': 'No fallback is permitted during a safety suspension.',
        'proposal': 'Birch is a proposed alternative awaiting review.',
        'pending': 'The handover condition remains unresolved.',
    }
    store, identity, base = project(tmp_path)
    sources, rows = source_set({key: value + '\n' for key, value in material.items()}, commit=base)
    sources = replace(sources, project_id=identity)
    author = Fixture()
    author.current = list(material.values())
    wiki = asyncio.run(OpenWikiStage(tmp_path / 'wiki').run_agent(sources, rows, author.author, recorded_at=WHEN))
    assert {row['text'] for row in wiki['openwiki']['resolved_claims']} == set(material.values())
    pages = {row['path'] + row['filename']: row['content'] for row in wiki['pages']}
    text, = pages.values()
    assert all(value in text for value in material.values())

    def extract(request):
        assert all(value in request['messages'][-1]['content'] for value in material.values())
        spans = [('Cedar', 'primary trial'), ('fallback', 'safety suspension'),
                 ('Birch', 'proposed alternative'), ('handover condition', 'unresolved')]
        return native_wire_answer([[quote, subject, 'describes', obj, None, None, None, None]
                                   for quote, (subject, obj) in zip(material.values(), spans)])

    extraction = extract_native(wiki, pages, extract, model_profile={'model': 'fixture'}, max_workers=1)
    assert {row['quote'] for row in extraction['statements']} == set(material.values())
    candidate = store.snapshot(wiki, extraction, {}, recorded_at=WHEN, source_set=sources)['commit']
    pubs = Publications(store)
    profile = json.loads((_assets() / 'embedding-profile.json').read_text())
    content = review_acceptance(pubs, candidate, {'decision': 'accept', 'kind': 'synthetic', 'actor': 'Fixture',
        'reason': 'Verify knowledge-only evidence with synthetic qualifiers', 'accepted_at': WHEN,
        'base_publication': None}, profile)
    runtime = native_graph['runtime']
    graph = native_graph['graph']
    builder = NativeProjection(store, graph, runtime / 'model/tokenizer.json', runtime / 'chunking.py',
                               native_graph['cache'])
    publication = pubs.publish(content, builder.build)
    module = store.read(content)['manifest']['modules']['sources']
    archive = store.module_path(store.root, module)
    archive.rename(archive.with_name(archive.name + '-offline'))

    def answer(request):
        assert request['publication'] == publication
        assert all(row['kind'] != 'source' for row in request['evidence'])
        page = next(row for row in request['evidence'] if row['kind'] == 'wiki')
        assert all(value in page['text'] for value in material.values())
        return {'coverage': 'partial', 'answer': 'Cedar requires a failed trial and no suspension.',
                'citations': [page['record_id']], 'unknowns': ['Approval expiration is unspecified.']}

    monkeypatch.setattr(model_config, 'ConfiguredModels', lambda **kwargs: answer)
    configuration = {'graph': {'url': graph.url}}
    service = ServiceContext(tmp_path / 'service', configuration=configuration)
    request = ActionRequest('question.ask', publication=publication, payload={
        'question': 'Compare the fallback conditions and proposal. Is there an approval expiration?', 'count': 10,
    })
    result = read_action(ActionContext(service, request, store.base, service.service_root, configuration))
    assert result.publication == publication
    assert result.data['coverage'] == 'partial'
    assert result.data['unknowns'] == ['Approval expiration is unspecified.']
    page_id, = result.data['citations']
    page = read_action(ActionContext(service, ActionRequest('wiki.read', publication=publication,
        payload={'page_id': page_id}), store.base, service.service_root, configuration))
    assert all(value in page.data['page']['content'] for value in material.values())


@pytest.mark.skipif(not (os.environ.get('KNOWLEDGE_ATLAS_OPENWIKI_ROOT') and os.environ.get('POC9_EXTRACT_BIN')),
                    reason='actual OpenWiki and Utopia runtimes required')
def test_openwiki_native_governance_outcomes_and_feedback(runtime_configuration, native_graph_session, tmp_path, monkeypatch):
    """Exercise retained PoC9 application/feedback cases on new producer bytes.

    The unchanged applicability implementation exposes ten distinct status
    strings including both attributed_only and undetermined. Test all of them
    and retrieval-only source evidence, with actual published graph reads.
    """
    import copy
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    from knowledge_atlas.core.feedback import record_case_outcome

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from test_openwiki_ingest import project, WHEN, WIKI_PROFILE, EXTRACT_PROFILE, RELATION_PROFILE, native_wire_answer
    from retained_semantics import proposal_records
    from acceptance_fixture import review_acceptance

    package=Path(__file__).resolve().parents[2]
    profile=json.loads((package/'runtime/embedding-profile.json').read_text())
    original=(package/'tests/fixtures/fixtures/printlab/review.txt').read_bytes()
    original_sha=hashlib.sha256(original).hexdigest()
    assert original_sha=='43ef6a269e7c8491e8a2ff9032a09449570b154792551b0e915267bd06f23f83'
    original_text=original.decode('utf-8')
    first_line,second_line=original_text.splitlines()
    context={'feedstock':'dried','enclosure':'closed','ambient_c':22}
    # Separate, explicitly synthetic and conflicting source; never invent a
    # contradictory assertion from the retained original alone.
    counter_text=('Synthetic counter-review by Reviewer Mira: Prefer Sora instead of Luma for QL-7 warping '
                  'only with dried feedstock, closed enclosure and ambient temperature 20-24 C.')
    repo=tmp_path/'counter-repository';repo.mkdir()
    git(repo,'init');git(repo,'config','user.name','Synthetic reviewer');git(repo,'config','user.email','fixture@example.invalid')
    (repo/'counter.md').write_text(counter_text+'\n')
    git(repo,'add','.');git(repo,'commit','-m','Explicit synthetic conflicting opinion')
    counter_revision=git(repo,'rev-parse','HEAD')
    route={'connector_kind':'git-repo','configured_route_ref':'counter','repository_id':'synthetic-counter',
           'repo_path':str(repo),'logical_source_ids':{'counter.md':'counter'}}
    dist=Path(os.environ['KNOWLEDGE_ATLAS_OPENWIKI_ROOT'])/'dist'
    model_calls=[];author_calls=[]

    async def author(request):
        author_calls.append(request)
        async with stdio_client(StdioServerParameters(**request['mcp'])) as (read,write):
            async with ClientSession(read,write) as session:
                await session.initialize()
                async def call(name,**args):
                    result=await session.call_tool(name,args)
                    assert not result.is_error,result.content
                    return result.structured_content or json.loads(result.content[0].text)
                begin=await call('openwiki_begin',root=request['root'],mode=request['mode'],force=request['force'])
                assert begin['phase']=='planning'
                run=begin['runId'];claims=[]
                for source in request['sources']:
                    path=source['producer_path']
                    text=(await call('atlas_read_source',path=path))['content']
                    for index,line in enumerate(text.splitlines(),1):
                        assert line.strip()
                        claims.append({'statement':line,'evidence':[{'resource':'repo://'+path+'#L'+str(index)}]})
                assert {c['statement'] for c in claims}=={first_line,second_line,counter_text}
                await call('openwiki_submit_plan',runId=run,pages=[{'path':'/openwiki/quickstart.md',
                    'title':'Printlab attributed observations','purpose':'Selected limited observations and separate counter-review',
                    'seedPaths':[s['producer_path'] for s in request['sources']]}])
                pending=await call('openwiki_next_page',runId=run);job=pending['job']
                markdown=('---\ntype: Concept\ntitle: Printlab attributed observations\n'
                          'description: Selected source reports, qualifications and opposing opinion\n'
                          'tags: [printlab]\n---\n\n# Selected reports\n\n'+'\n\n'.join(c['statement'] for c in claims)+'\n')
                await call('atlas_write_page',runId=run,jobId=job['id'],content=markdown)
                await call('openwiki_submit_page',runId=run,jobId=job['id'],claims=claims)
                assert (await call('openwiki_next_page',runId=run))['status']=='complete'
                assert (await call('openwiki_finish',runId=run))['status']=='complete'
        return {'status':'completed','summary':'Literal attribution-preserving source fixture'}

    # Frozen fixture responses run through actual native Utopia prepare,
    # parse, phrase_align and controlled relation catalogue.
    nia_quote='Reviewer Nia accepted this limited conclusion.'
    kez_quote='Technician Kez: Sora is usually easier to clean; this is my attributed opinion, not an adopted lab recommendation.'
    wires=[
        [nia_quote,'Reviewer Nia','accepted','limited warping conclusion',None,{'criterion':'warping'},None,None],
        [kez_quote,'Technician Kez','evaluates','Sora',None,{'criterion':'ease of cleaning','adoption':'attributed opinion'},None,None],
        [counter_text,'Reviewer Mira','evaluates','Sora',None,{'criterion':'warping','condition':'dried feedstock, closed enclosure, ambient 20-24 C'},None,None],
    ]
    def model(request):
        model_calls.append(request)
        if request['operation']=='open':
            assert all(row[0] in request['messages'][-1]['content'] for row in wires)
            return native_wire_answer(wires)
        assert request['operation']=='phrase',request['operation']
        return {'b':[[0,'positive:adopts','forward'],[1,'positive:evaluates','forward'],[2,'positive:evaluates','forward']]}

    with native_graph_session(runtime_configuration,tmp_path) as native:
        store,identity,base=project(tmp_path)
        request=CaptureRequest('counter','git-repo','counter',identity,base,None,counter_revision,None)
        batch=capture_route(request,route,openwiki_dist=dist,workspace=tmp_path/'capture')
        attempt=tmp_path/'source-intake-attempt';attempt.mkdir()
        prepared=assemble_sources(store.read(base),[{'source_id':'printlab','name':'review.txt','content':original_text}],
            [],[batch],project_id=identity,selected=base,recorded_at=WHEN,evidence=attempt)
        execution=asyncio.run(ingest(store,attempt/'native',list(prepared.source_records),recorded_at=WHEN,
            model=model,agent=author,source_set=prepared.source_set,source_records=prepared.source_records,
            openwiki_root=os.environ['KNOWLEDGE_ATLAS_OPENWIKI_ROOT'],wiki_model_profile=WIKI_PROFILE,
            model_profile=EXTRACT_PROFILE,relation_model_profile=RELATION_PROFILE))
        compiled=execution['candidate']['commit'];snapshot=store.read(compiled)
        git(store.root,'update-ref','refs/poc9/proposals/'+compiled,compiled)
        assert snapshot['originals'][original_sha]==original
        assert not snapshot.get('knowledge_records')
        assert len(snapshot['wiki']['openwiki']['resolved_claims'])==3
        assert all(r['status']=='resolved' for r in snapshot['relations']['relations'])
        assert len(author_calls)==1 and len(model_calls)==2
        docs={json.loads(r['payload'])['source_id']:r for r in records_for(snapshot,compiled) if r['kind']=='source'}
        assert json.loads(docs['printlab']['payload'])['original_provenance']['original_digests']==[original_sha]

        entries=proposal_records({'sources':{'review.txt':original}})
        # Preserve the exact retained PoC9 semantic fixture; replace only its
        # legacy fixed filename record locator with the new stable source ID.
        for entry in entries:
            for proof in entry['provenance']:
                proof['record_id']=docs['printlab']['@id']
        entries[0]['author']='Ivo';entries[1]['author']='Ada'
        provenance_first=copy.deepcopy(entries[0]['provenance'])
        second_start=original_text.index(second_line)
        provenance_second=[{'record_id':docs['printlab']['@id'],'start':second_start,
                            'end':second_start+len(second_line),'quote':second_line}]
        provenance_counter=[{'record_id':docs['counter']['@id'],'start':0,
                             'end':len(counter_text),'quote':counter_text}]
        # A retelling of the same episode is not new independent evidence.
        entries.append({**copy.deepcopy(entries[0]),'id':'retelling',
                        'text':'The retelling of P-14 is not an independent trial.'})
        entries[2]['support_sets']=[['p14'],['retelling'],['p22']]
        conditions=copy.deepcopy(entries[2]['conditions'])
        entries.extend([
            {'id':'summary','kind':'wiki','text':entries[2]['text'],'depends_on':['warping'],
             'provenance':copy.deepcopy(provenance_first)},
            {'id':'unresolved-proof','kind':'lesson','text':'No cause of P-31 is established.',
             'support_sets':[['missing-cause']],'provenance':copy.deepcopy(provenance_second)},
            {'id':'attributed','kind':'judgment','text':'Kez finds Sora easier to clean.',
             'author':'Kez','adoption':'attributed_only','provenance':copy.deepcopy(provenance_second)},
            {'id':'undetermined','kind':'judgment','text':'Cause of P-31 remains undetermined.',
             'adoption':'undetermined','provenance':copy.deepcopy(provenance_second)},
            {'id':'gap','kind':'gap','text':'P-31 humidity and causal outcome are missing.',
             'missing_conditions':['humidity','cause'],'provenance':copy.deepcopy(provenance_second)},
            {'id':'opposing-luma','kind':'judgment','text':entries[2]['text'],'author':'Nia',
             'adoption':'adopted','conditions':conditions,'conflicts_with':['opposing-sora'],
             'provenance':copy.deepcopy(provenance_first)},
            {'id':'opposing-sora','kind':'judgment','text':counter_text,'author':'Mira',
             'adoption':'adopted','conditions':conditions,'conflicts_with':['opposing-luma'],
             'provenance':provenance_counter},
        ])
        def propose(base_content,selected,changes,reason):
            return propose_records(store,base_content,changes,actor='Synthetic technical curator',
                method='Explicit source-grounded curation',reason=reason,recorded_at=WHEN,base_publication=selected)

        candidate=propose(compiled,None,entries,'Preserve PoC9 conditions, uncertainty and independent support')
        pubs=Publications(store)
        assert pubs.ready() is None and store.read(candidate)['manifest']['status']=='candidate'
        projection=NativeProjection(store,native['graph'],native['runtime']/'model/tokenizer.json',
                                    native['runtime']/'chunking.py',native['cache'])
        allowed=set();trace=[]
        def publish(candidate,when):
            before=pubs.ready()
            content=review_acceptance(pubs,candidate,{'decision':'accept','actor':'Synthetic technical reviewer',
                'kind':'synthetic','reason':'Exercise technical governance only','accepted_at':when,
                'base_publication':before},profile)
            assert pubs.ready()==before
            publication=pubs.publish(content,projection.build)
            assert pubs.ready()==publication
            receipt=pubs.read(publication)
            assert receipt['vector_artifacts'] and not receipt.get('test_only')
            assert receipt['search_checkpoint']==receipt['graph_commit']
            records=records_for(store.read(content),content);allowed.update(r['@id'] for r in records)
            return publication,content
        def reader(publication):
            return AtlasReader(store,native['graph'].url,lambda:allowed,publication=publication)
        def cases(publication):
            selected=reader(publication)
            lookup={json.loads(r['payload'])['local_id']:rid for rid,r in selected.records.items()
                    if rid.startswith('Record/knowledge-')}
            def verify(name,status,ctx=None,reason=None,valid_at=None):
                result=selected.answer(lookup[name],context if ctx is None else ctx,valid_at=valid_at)
                assert result['status']==status,(name,status,result)
                assert result['graph_commit']==selected.receipt['graph_commit']
                if reason is not None:assert reason in result['reasons'],result
                trace.append({'publication':publication,'record':name,'expected_status':status,'result':result})
                return result
            return selected,lookup,verify

        p0,a0=publish(candidate,'2026-12-10T12:01:00Z')
        r0,ids0,verify0=cases(p0)
        initial=verify0('warping','supported')
        assert initial['assessment']['independent_episodes']==['P-14','P-22']
        assert initial['assessment']['usable_support_sets']==[0,1,2]
        conditional=verify0('warping','conditional',{'enclosure':'closed','ambient_c':22},
                            reason='conditions_unconfirmed_in_grounds')
        assert 'feedstock' in conditional['unknowns']
        verify0('warping','inapplicable',{**context,'ambient_c':30},reason='condition_mismatch:ambient_c')
        insufficient=verify0('unresolved-proof','insufficient',reason='required_ground_unavailable')
        assert insufficient['assessment']['missing_grounds']
        conflict=verify0('opposing-luma','conflict',reason='conflicting_record')
        assert conflict['assessment']['conflicts']==[ids0['opposing-sora']]
        verify0('opposing-sora','conflict',reason='conflicting_record')
        verify0('attributed','attributed_only',reason='judgment_not_adopted')
        verify0('undetermined','undetermined',reason='judgment_not_adopted')
        gap=verify0('gap','unknown',reason='declared_gap')
        assert {'humidity','cause'}==set(gap['unknowns'])
        temporal=verify0('warping','conditional',valid_at='2026-03-01')
        assert 'valid_time' in temporal['unknowns']
        assert r0.answer(docs['printlab']['@id'],{})['status']=='retrieval_only'
        source_payload=json.loads(r0.retrieve_evidence(docs['printlab']['@id'])['record']['payload'])
        assert source_payload['original_provenance']['original_digests']==[original_sha]

        # Same retained feedback report as PoC9 fixture, via existing feedback
        # proposal and explicit separate review, never silently rewrite claim.
        report='{"case_id":"P-40", "description":"New brackets warped; humidity was not measured.", "result":"failed", "context":{"feedstock":"dried","enclosure":"closed","ambient_c":22}, "observed_at":null}'
        feedback=record_case_outcome(store,a0,ids0['warping'],report,actor='Synthetic operator',
            recorded_at=WHEN,base_publication=p0,application_publication=p0)
        pending=store.read(feedback)
        outcome=next(row for row in pending['knowledge_records'] if row['kind']=='outcome')
        assert pending['manifest']['status']=='candidate' and pubs.ready()==p0
        assert outcome['raw_report']==report and outcome['source_time'] is None
        assert outcome['application_publication']==p0
        assert outcome['provenance'][0]['source_commit']==a0 and outcome['provenance'][0]['role']=='applied_claim'
        assert next(row for row in pending['knowledge_records'] if row['id']=='warping')['state']=='active'
        assert json.loads(git(store.root,'show',feedback+':proposal.json'))['revision_targets']==[ids0['warping']]
        p1,a1=publish(feedback,'2026-12-10T12:02:00Z')
        r1,ids1,verify1=cases(p1)
        assert verify1('warping','supported')['assessment']['independent_episodes']==['P-14','P-22']
        outcome_id=ids1[outcome['id']]
        assert json.loads(r1.retrieve_evidence(outcome_id)['record']['payload'])['raw_report']==report
        assert r0.retrieve_evidence(outcome_id) is None

        # Explicit reviewed withdrawal invalidates the same-episode retelling
        # and dependent summary, while preserving independent P-22 support.
        by_local={row['id']:row for row in store.read(a1)['knowledge_records']}
        changes=[{**by_local[name],'state':'withdrawn','reason':'Unreconciled negative application; not proof of falsehood'}
                 for name in ('p14','retelling')]
        revised=propose(a1,p1,changes,'Explicit reviewed withdrawal after retained feedback')
        assert pubs.ready()==p1 and store.read(revised)['manifest']['status']=='candidate'
        p2,a2=publish(revised,'2026-12-10T12:03:00Z')
        r2,ids2,verify2=cases(p2)
        assert verify2('warping','supported')['assessment']['independent_episodes']==['P-22']
        verify2('p14','withdrawn',reason='withdrawn_record')
        verify2('retelling','withdrawn',reason='withdrawn_record')
        verify2('summary','needs_review',reason='record_not_accepted')
        assert json.loads(r2.retrieve_evidence(outcome_id)['record']['payload'])['raw_report']==report
        assert store.read(a2)['source_capture']==snapshot['source_capture']
        assert store.read(a2)['wiki']==snapshot['wiki']
        historical=reader(p0)
        assert historical.answer(ids0['warping'],context)['assessment']['independent_episodes']==['P-14','P-22']
        assert historical.answer(ids0['p14'],context)['status']=='supported'
        assert historical.retrieve_evidence(outcome_id) is None
        seen={row['expected_status'] for row in trace}
        assert seen=={'supported','conditional','inapplicable','insufficient','conflict','attributed_only',
                      'undetermined','unknown','withdrawn','needs_review'}
        assert pubs.ready()==p2 and len(author_calls)==1
        (tmp_path/'native-governance-evidence.json').write_text(json.dumps({
            'publications':[p0,p1,p2],'accepted_contents':[a0,a1,a2],'original_sha256':original_sha,
            'application_statuses':sorted(seen),'cases':trace,'retained_feedback':outcome,
            'historical_independent_support':['P-14','P-22'],'current_independent_support':['P-22'],
            'native_graph_receipts':[pubs.read(p) for p in (p0,p1,p2)]},indent=2))


@pytest.mark.skipif(os.environ.get('ATLAS_SLOW_INDEX_TEST') != '1',
                    reason='explicit isolated slow-index qualification only')
def test_slow_index_resume(runtime_configuration, native_graph_session, tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from acceptance_fixture import review_acceptance
    package = Path(__file__).resolve().parents[2]
    profile = json.loads((package/'runtime/embedding-profile.json').read_text())
    store = GitStore(tmp_path/'atlas')
    pages = [dict(id=str(i), path='', filename=f'note{i}', content=f'Synthetic evidence record {i}.')
             for i in range(160)]
    candidate = store.snapshot(dict(sources=[], pages=pages, references=[]),
                               dict(entities=[], statements=[]), {}, recorded_at='2026-11-16T01:00:00Z')['commit']
    pubs = Publications(store)
    content = review_acceptance(pubs, candidate, dict(decision='accept', kind='synthetic',
        actor='Fixture', reason='Slow index qualification', accepted_at='2026-11-16T02:00:00Z',
        base_publication=None), profile)
    root = tmp_path/'operation'
    root.mkdir()
    with native_graph_session(runtime_configuration, tmp_path, delay_embeddings=True) as native:
        graph = native['graph']
        writes = []
        call = graph.call
        def count(method, path, *args, **kwargs):
            if method == 'POST' and ('full_replace' in path or path.startswith('/api/index/')):
                writes.append(path)
            return call(method, path, *args, **kwargs)
        monkeypatch.setattr(graph, 'call', count)
        def builder(resuming):
            projection = NativeProjection(store, graph, native['runtime']/'model/tokenizer.json',
                                          native['runtime']/'chunking.py', native['cache'])
            projection.operation_root = root
            projection.resuming = resuming
            return projection
        first = builder(False)
        warnings = []
        def interrupt(event):
            if event['event'] == 'warning':
                warnings.append(event)
                print('watchdog', event, flush=True)
            if warnings and event['event'] == 'sample' and event['maximum']:
                print('interruption', event, flush=True)
                raise InterruptedError('simulated worker interruption')
        first.index_event = interrupt
        try:
            pubs.publish(content, first.build)
        except InterruptedError as exc:
            assert 'simulated worker' in str(exc)
        else:
            pytest.skip('no confirmed advance observed across 60 seconds')
        assert len(warnings) == 1 and pubs.ready() is None
        publication = pubs.publish(content, builder(True).build)
        assert pubs.ready() == publication and pubs.read(publication)['graph_commit'] == warnings[0]['target']
        assert len(writes) == 2
        print('verified READY', publication, flush=True)
