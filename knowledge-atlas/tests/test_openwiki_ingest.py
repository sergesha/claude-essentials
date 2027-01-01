"""Real pinned OpenWiki + native Utopia + Git review integration.

The author and Utopia responses are deterministic fixtures, not a model evaluation.
Projection is deliberately test-only; no claim of native graph/vector qualification.
"""
import asyncio
import base64
import copy
from dataclasses import asdict
import hashlib
from io import BytesIO
import json
import os
import re
import sys
from uuid import uuid4
import zipfile
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from acceptance_fixture import review_acceptance
from knowledge_atlas.actions.atlas import create_atlas
from knowledge_atlas.contracts import ActionContext, ActionRequest, ServiceContext
from knowledge_atlas.core.git_store import GitStore, git, package_identity
from knowledge_atlas.core.graph_stage import records_for
from knowledge_atlas.core.ingest import ingest
from knowledge_atlas.core.publication import Publications, commit_files
from knowledge_atlas.core.reader import AtlasReader
from knowledge_atlas.core.archive import export_atlas, restore_atlas
from knowledge_atlas.core.source_pipeline import assemble_sources

pytestmark=pytest.mark.skipif(
    not (os.environ.get('KNOWLEDGE_ATLAS_OPENWIKI_ROOT') and os.environ.get('POC9_EXTRACT_BIN')),
    reason='explicit pinned OpenWiki and native Utopia binaries required')

WHEN='2026-12-10T12:00:00Z'
PROFILE=json.loads((Path(__file__).parent/'fixtures/embedding-profile.json').read_text())
WIKI_PROFILE={'provider':'codex','model':'deterministic-native-host-fixture'}
EXTRACT_PROFILE={'model':'deterministic-native-extraction-fixture'}
RELATION_PROFILE={'model':'deterministic-native-alignment-fixture'}

A='Report A supports Luma under dry conditions.'
CORRECTED='Report A supports Sora under dry conditions.'
B='Trial B uses closed enclosure.'
C='Memo C describes policy.'


def make_docx(text,meta):
    from docx import Document
    doc=Document();doc.add_paragraph(text);doc.core_properties.subject=meta
    out=BytesIO();doc.save(out)
    raw=out.getvalue()
    return raw,{'source_id':'a','name':'report-a.docx','media_type':'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
                'original_b64':base64.b64encode(raw).decode(),'valid_from':'2026-01-01','source_time':'2026-10-01'}


def statement(quote):
    if quote in (A,CORRECTED):
        return [quote,'Report A','supports','Luma' if quote==A else 'Sora',None,
                {'condition':'dry conditions'},None,None]
    if quote==B:
        return [quote,'Trial B','uses','closed enclosure',None,None,None,None]
    assert quote==C
    return [quote,'Memo C','describes','policy',None,None,None,None]


def native_wire_answer(wires):
    # Actual standalone native Utopia wire requires current-page entity
    # declarations for all subject/object names; literal values are separate.
    names=sorted({name for row in wires for name in (row[1],row[3]) if name is not None})
    return {'e':[[name,'entity',1] for name in names],'n':[],'t':[],'s':wires}


class Fixture:
    """Host writes literal source text; extraction/alignment answers are frozen."""
    def __init__(self):
        self.author_calls=[]
        self.model_calls=[]
        self.current=[]
        self.claim_attention=[]

    async def author(self,request):
        assert self.current, 'empty selected set must not invoke native author'
        self.author_calls.append(request)
        async with stdio_client(StdioServerParameters(**request['mcp'])) as (read,write):
            async with ClientSession(read,write) as client:
                await client.initialize()
                async def call(name,**args):
                    result=await client.call_tool(name,args)
                    assert not result.is_error,result.content
                    return result.structured_content or json.loads(result.content[0].text)
                begin=await call('openwiki_begin',root=request['root'],mode=request['mode'],force=request['force'])
                assert begin['status']!='noop'
                run=begin['runId']
                claims=[]
                for source in request['sources']:
                    path=source['producer_path']
                    text=(await call('atlas_read_source',path=path))['content']
                    # Each fixture source is exactly one rendered paragraph/line.
                    claims.append({'statement':text.strip(),'evidence':[{'resource':'repo://'+path+'#L1'}]})
                assert sorted(c['statement'] for c in claims)==sorted(self.current)
                if begin['phase']=='planning':
                    await call('openwiki_submit_plan',runId=run,pages=[{
                        'path':'/openwiki/quickstart.md','title':'Inventory report',
                        'purpose':'Fixture material comparison','seedPaths':[s['producer_path'] for s in request['sources']]}])
                while True:
                    pending=await call('openwiki_next_page',runId=run)
                    if pending['status']=='complete':break
                    job=pending['job']; jid=job['id']
                    self.claim_attention.extend(job.get('claimsRequiringAttention',[]))
                    old=(await call('openwiki_inspect_page_claims',runId=run,jobId=jid))['claims']
                    by_statement={row['statement']:row for row in old}
                    new_statements={row['statement'] for row in claims}
                    markdown='---\ntype: Concept\ntitle: Inventory report\ndescription: Fixture material comparison\ntags: [inventory]\n---\n\n# Material comparison\n\n'+'\n'.join('- '+c['statement'] for c in claims)+'\n'
                    await call('atlas_write_page',runId=run,jobId=jid,content=markdown)
                    def resources(row):
                        return [re.sub(r'#L(\d+)$',r'#L\1-L\1',e if isinstance(e,str) else e['resource'])
                                for e in row['evidence']]
                    revisions=[];confirmed=[]
                    for claim in claims:
                        previous=by_statement.get(claim['statement'])
                        if previous is None:
                            revisions.append(claim)
                        elif resources(previous)!=resources(claim):
                            # Source-ID-preserving Git rename requires the
                            # native Claim resource to change, not duplicate.
                            revisions.append({**claim,'id':previous['id']})
                        elif previous.get('issue'):
                            confirmed.append(previous['id'])
                    await call('openwiki_submit_page',runId=run,jobId=jid,
                        claims=revisions,
                        retractedClaimIds=[row['id'] for row in old if row['statement'] not in new_statements],
                        confirmedClaimIds=confirmed)
                assert (await call('openwiki_finish',runId=run))['status']=='complete'
        return {'status':'completed','summary':'deterministic native protocol fixture'}

    def model(self,request):
        self.model_calls.append(request)
        if request['operation']=='open':
            # Reply to actual native Utopia messages, not direct typed record injection.
            current=request['messages'][-1]['content']
            if '\n\nCURRENT DOCUMENT:\n' in current:
                current=current.split('\n\nCURRENT DOCUMENT:\n',1)[1]
            assert all(quote in current for quote in self.current)
            assert all(quote not in current for quote in (A,CORRECTED,B,C) if quote not in self.current)
            return native_wire_answer([statement(quote) for quote in self.current])
        if request['operation']=='phrase':
            return {'b':[[i, 'positive:'+('uses' if quote==B else 'describes' if quote==C else 'supports'),'forward'] for i,quote in enumerate(self.current)]}
        pytest.fail('unexpected extension/review operation: '+request['operation'])


def project(tmp_path):
    store=GitStore(tmp_path/'store')
    service=ServiceContext(tmp_path/'service')
    result=create_atlas(ActionContext(service,ActionRequest('atlas.create'),store.base,service.service_root,{}))
    return store,result.data['atlas_id'],result.data['content_commit']


def compile_phase(tmp_path,name,store,project_id,selected,fixture,inputs,removals,expected,
                  *, first=False, correction_instructions=None):
    previous=store.read(selected)
    attempt=tmp_path/name
    prepared=assemble_sources(previous,inputs,removals,[],project_id=project_id,selected=selected,
                              recorded_at=WHEN,evidence=attempt)
    fixture.current=list(expected)
    result=asyncio.run(ingest(store,attempt/'native',list(prepared.source_records),recorded_at=WHEN,
                            model=fixture.model,agent=fixture.author,previous_commit=None if first else selected,
                            remove_sources=prepared.removed_sources,source_set=prepared.source_set,
                            source_records=prepared.source_records,
                            openwiki_root=os.environ['KNOWLEDGE_ATLAS_OPENWIKI_ROOT'],
                            wiki_model_profile=WIKI_PROFILE,model_profile=EXTRACT_PROFILE,
                            relation_model_profile=RELATION_PROFILE,correction_instructions=correction_instructions))
    commit=result['candidate']['commit']
    git(store.root,'update-ref','refs/poc9/proposals/'+commit,commit)
    snapshot=store.read(commit)
    assert snapshot['manifest']['status']=='candidate'
    assert snapshot['source_capture']['base_content']==selected
    assert snapshot['source_capture']['semantic_identity']==prepared.source_set.semantic_identity
    assert snapshot['source_capture']['evidence_identity']==prepared.source_set.evidence_identity
    assert snapshot['originals']==dict(prepared.source_set.raw_assets)
    assert snapshot['wiki']['compiler']=='openwiki-code-brain'
    assert len(snapshot['wiki']['openwiki']['resolved_claims'])==len(expected)
    assert snapshot['extraction']['skipped']==0 and not snapshot['extraction']['truncated']
    assert {s['quote'] for s in snapshot['extraction']['statements']}==set(expected)
    assert len(snapshot['relations']['relations'])==len(expected)
    assert all(r['status']=='resolved' for r in snapshot['relations']['relations'])
    for row in snapshot['relations']['relations']:
        if row['quote'] in (A,CORRECTED):
            assert row['type_id']=='supports'
            assert ['condition','dry conditions'] in row['qualifiers']
        else:
            assert (row['quote'],row['type_id']) in ((B,'uses'),(C,'describes'))
    return commit,snapshot


class ArchiveFixture:
    # Same controlled tokenization/vector technique used by test_archives.py.
    # Native Wiki/Utopia/Git are real; graph and vectors are NOT qualified here.
    def __init__(self,tmp_path,monkeypatch):
        from tokenizers import Tokenizer,models,pre_tokenizers
        from knowledge_atlas import runtime
        from knowledge_atlas.core.embedding_provider import canonical
        self.monkeypatch=monkeypatch
        self.assets=tmp_path/'archive-assets';self.assets.mkdir()
        self.tokenizer=self.assets/'tokenizer.json'
        self.formatter=self.assets/'chunking.py'
        codec=Tokenizer(models.WordLevel({'[UNK]':0},unk_token='[UNK]'))
        codec.pre_tokenizer=pre_tokenizers.Whitespace()
        codec.save(str(self.tokenizer))
        self.formatter.write_bytes((runtime._assets()/'chunking.py').read_bytes())
        self.profile=copy.deepcopy(PROFILE)
        digest=hashlib.sha256(self.tokenizer.read_bytes()).hexdigest()
        self.profile['profile']['endpoint']['tokenizer_sha256']=digest
        self.profile['profile']['plugin_profile']['tokenizer_sha256']=digest
        self.profile['profile_id']=hashlib.sha256(canonical(self.profile['profile']).encode()).hexdigest()
        self.profile_path=self.assets/'embedding-profile.json'
        self.profile_path.write_text(json.dumps(self.profile))

    def projection(self,store,content):
        from knowledge_atlas import runtime
        from knowledge_atlas.core.vector_chunks import chunks_for
        records=records_for(store.read(content),content)
        with self.monkeypatch.context() as patch:
            patch.setattr(runtime,'_assets',lambda:self.assets)
            chunks=chunks_for([row for row in records if row['kind'] != 'source'],
                              self.profile_path,self.tokenizer,self.formatter)
        from knowledge_atlas.core.serving import chunk_manifest
        artifacts={}
        for chunk in chunks:
            text='title: none | text: '+chunk['text']
            digest=hashlib.sha256(text.encode()).hexdigest()
            artifacts[digest]={'profile_id':self.profile['profile_id'],'profile':self.profile['profile'],
                'role':'document','input':text,'input_sha256':digest,'raw768':[1.0]+[0.0]*767}
        return {'content_commit':content,'graph_commit':'fixture-'+content,'search_checkpoint':'fixture-'+content,
            'database':'fixture','ready':True,'test_only':True,'profile_id':self.profile['profile_id'],
            'record_count':len(records),'chunk_count':len(chunks),'vector_artifacts':artifacts,
            'projection_scope':'knowledge','serving_chunks':chunk_manifest(chunks)}

    def export_restore(self,store,tmp_path):
        from knowledge_atlas import runtime
        archive=tmp_path/'capture-atlas.zip'
        with self.monkeypatch.context() as patch:
            patch.setattr(runtime,'_assets',lambda:self.assets)
            manifest=export_atlas(store,archive,tokenizer=self.tokenizer,formatter=self.formatter)
            restored=restore_atlas(archive,tmp_path/'restored-atlas')
        return archive,manifest,restored

    def reject_tampered_original(self,archive,manifest,source_pin,digest,tmp_path):
        from knowledge_atlas import runtime
        # An altered source leaf and matching outer archive digest must still
        # fail immutable original verification. No mutation to selected store.
        tampered_work=tmp_path/'tamper';tampered_work.mkdir()
        member=next(p['bundle'] for p in manifest['packages'] if p['package_id']==source_pin['package_id'])
        original_bundle=tampered_work/'source.bundle'
        with zipfile.ZipFile(archive) as source:
            original_bundle.write_bytes(source.read(member))
        repo=tampered_work/'source'
        git(tampered_work,'clone','--mirror',str(original_bundle),str(repo))
        bad=commit_files(repo,source_pin['commit'],{'originals/'+digest:b'tampered original bytes'},
                         [source_pin['commit']],'Fixture invalid capture source leaf')
        git(repo,'update-ref','refs/poc9/tampered',bad)
        changed=tampered_work/'changed.bundle'
        git(repo,'bundle','create',str(changed),'--all')
        changed_bytes=changed.read_bytes()
        tampered_manifest=copy.deepcopy(manifest)
        tampered_manifest['sha256'][member]=hashlib.sha256(changed_bytes).hexdigest()
        damaged=tmp_path/'damaged-capture.zip'
        with zipfile.ZipFile(archive) as source,zipfile.ZipFile(damaged,'w') as destination:
            for name in source.namelist():
                payload=(json.dumps(tampered_manifest) if name=='archive.json' else
                         changed_bytes if name==member else source.read(name))
                destination.writestr(name,payload)
        with self.monkeypatch.context() as patch:
            patch.setattr(runtime,'_assets',lambda:self.assets)
            with pytest.raises(ValueError,match='digest|original|capture'):
                restore_atlas(damaged,tmp_path/'damaged-restore')
        assert not (tmp_path/'damaged-restore').exists()


def review_and_publish(store,candidate,base,when,archive_fixture):
    pubs=Publications(store)
    content=review_acceptance(pubs,candidate,{'decision':'accept','actor':'Deterministic integration fixture',
        'kind':'synthetic','reason':'Exercise exact selected Git review lifecycle; not real truth approval',
        'accepted_at':when,'base_publication':base},archive_fixture.profile)
    assert pubs.ready()==base
    assert store.read(content)['manifest']['status']=='accepted'
    # Deliberately test-only projection receipt. Separate native graph tests are required.
    publication=pubs.publish(content,lambda selected:archive_fixture.projection(store,selected))
    assert pubs.ready()==publication
    return content,publication


def assert_evidence(snapshot,raw,quote):
    digest=hashlib.sha256(raw).hexdigest()
    assert snapshot['originals'][digest]==raw
    claim=next(c for c in snapshot['wiki']['openwiki']['resolved_claims'] if c['text']==quote)
    proof=claim['resolved_provenance'][0]
    assert proof['source_id']=='a'
    assert proof['quote']==quote+'\n'
    assert all(row['original_sha256']==digest for row in proof['origin_map'])
    assert any(row['original_locator']['kind']=='docx_paragraph' for row in proof['origin_map'])
    assert snapshot['sources'][proof['filename']].decode()[proof['start']:proof['end']]==proof['quote']


def test_actual_native_wiki_utopia_review_lifecycle(tmp_path,monkeypatch):
    store,project_id,base=project(tmp_path)
    fixture=Fixture();pubs=Publications(store)
    archive_fixture=ArchiveFixture(tmp_path,monkeypatch)
    raw,input_a=make_docx(A,'initial')
    c0,s0=compile_phase(tmp_path,'initial',store,project_id,base,fixture,[input_a,
        {'source_id':'b','name':'trial-b.md','content':B+'\n'}],[],[A,B],first=True)
    assert_evidence(s0,raw,A)
    assert pubs.ready() is None
    source_id=next(s['id'] for s in s0['wiki']['sources'] if s['source_id']=='a')
    page_id=s0['wiki']['pages'][0]['id']
    relations=[r for r in records_for(s0,c0) if r['kind']=='relation']
    assert len(relations)==2
    assert all(r['status']=='candidate' for r in relations)
    assert not any(r['@id'].startswith('Record/knowledge-') for r in records_for(s0,c0))
    accepted0,p0=review_and_publish(store,c0,None,'2026-12-10T12:01:00Z',archive_fixture)

    raw2,input_a2=make_docx(CORRECTED,'correction')
    c1,s1=compile_phase(tmp_path,'correction',store,project_id,accepted0,fixture,[input_a2],[],[CORRECTED,B])
    assert pubs.ready()==p0
    assert_evidence(s1,raw2,CORRECTED)
    assert s1['wiki']['pages'][0]['id']==page_id
    assert next(s['id'] for s in s1['wiki']['sources'] if s['source_id']=='a')==source_id
    assert fixture.claim_attention
    assert s1['manifest']['proposal_base_publication']==p0
    assert store.read(c0)==s0
    assert_evidence(store.read(accepted0),raw,A)
    accepted1,p1=review_and_publish(store,c1,p0,'2026-12-10T12:02:00Z',archive_fixture)

    c2,s2=compile_phase(tmp_path,'withdrawal',store,project_id,accepted1,fixture,[],['b'],[CORRECTED])
    assert pubs.ready()==p1
    assert_evidence(s2,raw2,CORRECTED)
    assert {s['source_id'] for s in s2['wiki']['sources']}=={'a'}
    assert B not in s2['wiki']['pages'][0]['content']
    assert any(r['logical_source_id']=='b' and not r['active'] for r in s2['source_capture']['routes'])
    accepted2,p2=review_and_publish(store,c2,p1,'2026-12-10T12:03:00Z',archive_fixture)

    before=(len(fixture.author_calls),len(fixture.model_calls))
    c3,s3=compile_phase(tmp_path,'exact-noop',store,project_id,accepted2,fixture,[],[],[CORRECTED])
    assert (len(fixture.author_calls),len(fixture.model_calls))==before
    assert s3['wiki']['openwiki']['mode']=='noop'
    assert s3['wiki']['openwiki']['native_files']==s2['wiki']['openwiki']['native_files']
    assert s3['extraction']['cache']['reused_pages']==1
    assert pubs.ready()==p2

    raw3,input_a3=make_docx(CORRECTED,'raw metadata correction')
    assert raw3!=raw2
    c4,s4=compile_phase(tmp_path,'provenance-rebind',store,project_id,accepted2,fixture,[input_a3],[],[CORRECTED])
    assert (len(fixture.author_calls),len(fixture.model_calls))==before
    assert s4['wiki']['openwiki']['mode']=='rebind'
    assert s4['wiki']['openwiki']['native_files']==s2['wiki']['openwiki']['native_files']
    assert s4['source_capture']['semantic_identity']==s2['source_capture']['semantic_identity']
    assert s4['source_capture']['evidence_identity']!=s2['source_capture']['evidence_identity']
    assert_evidence(s4,raw3,CORRECTED)

    # Explicit correction guidance reauthoring can change only generated/verified
    # stamps; Utopia semantic request should still be identical.
    c5,s5=compile_phase(tmp_path,'guidance-only',store,project_id,accepted2,fixture,[],[],[CORRECTED],
                        correction_instructions='Recheck current source; retain identical material meaning.')
    assert len(fixture.author_calls)==before[0]+1
    assert s5['wiki']['pages'][0]['content']!=s2['wiki']['pages'][0]['content']
    assert len(fixture.model_calls)==before[1]
    assert s5['extraction']['cache']['reused_pages']==1

    # Native upstream cannot complete a factual quickstart without a Claim
    # and cannot delete it. An empty selected set is a distinct mechanical
    # withdrawal (no authored page, model call, or fabricated native finish).
    before_empty=(len(fixture.author_calls),len(fixture.model_calls))
    c6,s6=compile_phase(tmp_path,'final-withdrawal',store,project_id,accepted2,fixture,[],['a'],[])
    assert (len(fixture.author_calls),len(fixture.model_calls))==before_empty
    assert s6['wiki']['sources']==[] and s6['wiki']['pages']==[]
    assert s6['wiki']['openwiki']['mode']=='empty-withdrawal'
    assert not s6['wiki']['openwiki']['native_files'] and not s6['wiki']['native_claims']
    assert s6['wiki']['native_responses'].get('native_completion') is None
    assert s6['extraction']['statements']==[] and s6['relations']['relations']==[]
    assert pubs.ready()==p2
    accepted3,p3=review_and_publish(store,c6,p2,'2026-12-10T12:04:00Z',archive_fixture)
    assert records_for(store.read(accepted3),accepted3)==[]

    # Reintroducing a source after a reviewed empty set starts a new native
    # init and remains pending review; it cannot resurrect old current Claims.
    c7,s7=compile_phase(tmp_path,'reintroduction',store,project_id,accepted3,fixture,[input_a2],[],[CORRECTED])
    assert len(fixture.author_calls)==before_empty[0]+1
    assert s7['wiki']['openwiki']['mode']=='init'
    assert_evidence(s7,raw2,CORRECTED)
    assert pubs.ready()==p3

    # Native output remains retrieval-only without explicitly proposed/admitted
    # semantic knowledge, even after a synthetically reviewed publication.
    for publication,accepted,quote,original in [(p0,accepted0,A,raw),(p1,accepted1,CORRECTED,raw2),(p2,accepted2,CORRECTED,raw2)]:
        snapshot=store.read(accepted)
        assert_evidence(snapshot,original,quote)
        records=records_for(snapshot,accepted)
        reader=AtlasReader(store,'http://127.0.0.1:1',lambda:{r['@id'] for r in records},publication=publication)
        assert all(reader.answer(r['@id'],{})['status']=='retrieval_only' for r in records)
    assert pubs.ready()==p3

    archive,manifest,restored=archive_fixture.export_restore(store,tmp_path)
    assert manifest['root_package_id']==project_id and manifest['ready']==p3
    assert Publications(restored).ready()==p3
    assert restored.read(accepted3)==store.read(accepted3)
    assert restored.read(accepted3)['wiki']['openwiki']['mode']=='empty-withdrawal'
    for accepted,selected,quote,original in [(accepted0,base,A,raw),
            (accepted1,accepted0,CORRECTED,raw2),(accepted2,accepted1,CORRECTED,raw2)]:
        archived=restored.read(accepted)
        assert archived==store.read(accepted)
        assert archived['source_capture']['project_id']==project_id
        assert archived['source_capture']['base_content']==selected
        git(restored.root,'merge-base','--is-ancestor',selected,accepted)
        assert_evidence(archived,original,quote)
        pin=archived['manifest']['modules']['sources']
        owner=restored.module_path(restored.root,pin)
        assert package_identity(owner,pin['commit'])==pin['package_id']
        digest=hashlib.sha256(original).hexdigest()
        assert git(owner,'show',pin['commit']+':originals/'+digest,binary=True)==original
    archive_fixture.reject_tampered_original(archive,manifest,s2['manifest']['modules']['sources'],
                                             hashlib.sha256(raw2).hexdigest(),tmp_path)
    assert Publications(store).ready()==p3


def test_legacy_current_format_reconstructed_without_claim_fabrication(tmp_path):
    store,project_id,base=project(tmp_path)
    fixture=Fixture()
    legacy_wiki={'stage':'wiki','status':'candidate','recorded_at':WHEN,'accepted_at':None,
        'sources':[{'source_id':'b','name':'trial-b.md','filename':'legacy-b.txt','content':B+'\n',
          'sha256':hashlib.sha256((B+'\n').encode()).hexdigest(),'recorded_at':WHEN,'id':'legacy-source-id'}],
        'pages':[{'id':'legacy-page-id','filename':'quickstart.md','path':'/wiki/','content':'# Legacy report\n'+B+'\n',
          'title':'Legacy report','file_type':'md','tags':[]}],'references':[],'compiler':'native-mcp-agent'}
    legacy=store.snapshot(legacy_wiki,{'entities':[],'statements':[]}, {},recorded_at=WHEN)['commit']
    assert 'source_capture' not in store.read(legacy)
    c,s=compile_phase(tmp_path,'legacy-conversion',store,project_id,legacy,fixture,[],[],[B])
    assert s['wiki']['openwiki']['mode']=='init'
    assert s['wiki']['sources'][0]['id']=='legacy-source-id'
    assert s['wiki']['pages'][0]['id']=='legacy-page-id'
    assert len(s['wiki']['native_claims'])==1
    assert len(fixture.author_calls)==1 and not fixture.author_calls[0]['previous']
    assert store.read(legacy)['wiki']==legacy_wiki
    assert 'source_capture' not in store.read(legacy)


def test_public_operations_execute_native_capture_and_revision(tmp_path,monkeypatch):
    """Actual worker/operation bindings and native capture+compile dispatch.

    Only the provider response and subprocess transport are controlled: the
    public operation worker, real native entry function, Git/MCP capture,
    Code Brain, Utopia, inspection, receipts and retained Git are exercised.
    """
    from knowledge_atlas import native_pipeline
    from knowledge_atlas.actions.decisions import inspect_candidate
    from knowledge_atlas.api_models import Sources, Revision
    from knowledge_atlas.core import model_config
    from knowledge_atlas.operations import submit, inspect_operation
    from knowledge_atlas.worker import run_next

    store,project_id,base=project(tmp_path)
    fixture=Fixture()
    repo=tmp_path/'configured-git';repo.mkdir()
    git(repo,'init');git(repo,'config','user.name','Fixture');git(repo,'config','user.email','fixture@example.invalid')
    (repo/'docs').mkdir();(repo/'docs'/'trial.md').write_bytes((B+'\n').encode())
    git(repo,'add','.');git(repo,'commit','-m','Initial pinned source')
    first_git=git(repo,'rev-parse','HEAD')
    git(repo,'mv','docs/trial.md','docs/renamed.md');git(repo,'commit','-m','Rename logical source')
    second_git=git(repo,'rev-parse','HEAD')
    # The connector must acquire the selected blob, not this working-tree text.
    (repo/'docs'/'renamed.md').write_text('Never current uncommitted text.\n')

    provider=tmp_path/'mcp-fixture.py'
    provider.write_text("""import json, sys
from pathlib import Path
page = json.loads(Path(sys.argv[1]).read_text())
for line in sys.stdin:
    q=json.loads(line)
    if 'id' not in q: continue
    if q['method']=='initialize':
        result={'protocolVersion':q['params']['protocolVersion'],'capabilities':{'tools':{}},'serverInfo':{'name':'capture-fixture','version':'1'}}
    elif q['method']=='tools/call' and q['params']['name']=='list_documents':
        assert q['params']['arguments']['checkpoint']==page['previous_checkpoint'], q
        result={'content':[{'type':'text','text':json.dumps(page)}]}
    else: raise RuntimeError(q)
    print(json.dumps({'jsonrpc':'2.0','id':q['id'],'result':result}),flush=True)
""")
    provider_page=tmp_path/'provider-page.json'
    def page(checkpoint,next_checkpoint,event):
        provider_page.write_text(json.dumps({'previous_checkpoint':checkpoint,'next_checkpoint':next_checkpoint,
                                              'complete':True,'events':[event]}))
    page(None,'1',{'item_id':'memo','revision':'1','logical_source_id':'c','operation':'upsert',
                    'locator':{'document':'memo'},'name':'memo.md','media_type':'text/plain',
                    'original_b64':base64.b64encode((C+'\n').encode()).decode()})
    routes={
        'git-route':{'connector_kind':'git-repo','configured_route_ref':'git-route','repository_id':'fixture-repo',
                     'repo_path':str(repo),'logical_source_ids':{'docs/trial.md':'b'}},
        'mcp-route':{'connector_kind':'custom-mcp','configured_route_ref':'mcp-route','revision_order':'integer',
                     'checkpoint_argument':'checkpoint','connector_config':{'enabled':True,'mode':'mcp-stdio',
                     'transport':{'type':'stdio','command':sys.executable,'args':[str(provider),str(provider_page)]},
                     'readOnlyOperations':[{'type':'tool','name':'list_documents','args':{}}]}},
    }
    service=ServiceContext(tmp_path/'service',configuration={'connector_routes':routes})
    provider_profiles=[]
    class ConfiguredFixture:
        def __init__(self,*,config,evidence,recovery,operation_id,recovery_root):
            from knowledge_atlas.core.provider_recovery import Recovery, Policy
            self.recovery = Recovery(Policy.parse(recovery), recovery_root, operation_id)
            provider_profiles.append((copy.deepcopy(config),str(evidence)))
        def effective_profile(self,operation):
            return {'wiki':WIKI_PROFILE,'open':EXTRACT_PROFILE,'phrase':RELATION_PROFILE}[operation]
        async def wiki(self,request): return await fixture.author(request)
        def __call__(self,request): return fixture.model(request)
    monkeypatch.setattr(model_config,'ConfiguredModels',ConfiguredFixture)
    actual_execute=native_pipeline.execute_native
    dispatches=[]
    def controlled_transport(context):
        payload={'request':asdict(context.request),'atlas_path':str(context.atlas_path),
                 'evidence':str(context.evidence),'configuration':context.configuration,
                 'service_root':str(context.service.service_root),'runtime_root':str(tmp_path/'runtime-unused'),
                 'operation_id':context.operation_id,'vector_cache':str(context.service.service_root/'vectors')}
        # Same persisted attempt identity and fields used by run_native; route
        # to native execute in-process solely to inject the frozen provider.
        dispatches.append(copy.deepcopy(payload))
        return actual_execute(payload)
    monkeypatch.setattr(native_pipeline,'run_native',controlled_transport)

    def operation(action,body,stage):
        request=ActionRequest(action,atlas_id=project_id,request_id=str(uuid4()),payload=body)
        queued=submit(service,request)
        run_next(service)
        completed=inspect_operation(service,queued.operation_id)
        assert completed.state=='succeeded',(stage,completed.error,
            (completed.evidence/'traceback.txt').read_text() if (completed.evidence/'traceback.txt').exists() else '')
        assert completed.result.data['status']=='pending_review'
        assert Publications(store).ready() is None
        return completed

    actual_raw,direct=make_docx(A,'dispatch source')
    fixture.current=[A,B,C]
    initial_body=Sources.model_validate({'sources':[direct],'recorded_at':WHEN,'captures':[
                    {'route_id':'git-route','requested_revision':first_git},{'route_id':'mcp-route'}]}).model_dump(exclude_unset=True)
    initial=operation('sources.submit',initial_body,'initial')
    c0=initial.result.data['candidate']; s0=store.read(c0)
    assert s0['source_capture']['base_content']==base
    assert set(s['source_id'] for s in s0['wiki']['sources'])=={'a','b','c'}
    assert s0['source_capture']['checkpoints']=={'git-route':first_git,'mcp-route':'1'}
    assert {row['connector_kind'] for row in s0['source_capture']['routes']}=={'direct','git-repo','custom-mcp'}
    assert_evidence(s0,actual_raw,A)
    old_git_source=next(s for s in s0['wiki']['sources'] if s['source_id']=='b')
    old_git_claim=next(c for c in s0['wiki']['openwiki']['resolved_claims'] if c['text']==B)
    assert len(s0['relations']['relations'])==3 and all(r['status']=='resolved' for r in s0['relations']['relations'])
    first_routes={row['route_id']:row for row in s0['source_capture']['routes']}
    assert json.loads(s0['originals'][first_routes['git-route']['batch_envelope_sha256']])['repos'][0]['head']==first_git
    assert json.loads(s0['originals'][first_routes['mcp-route']['batch_envelope_sha256']])['operations'][0]['name']=='list_documents'

    # Real read handler serializes exact original bytes, not binary-to-UTF8 conversion.
    def inspect(candidate):
        action=ActionRequest('candidate.inspect',atlas_id=project_id,payload={'candidate':candidate})
        response=inspect_candidate(ActionContext.for_read(service,action))
        json.dumps(asdict(response),ensure_ascii=False)
        return response.data
    decoded=inspect(c0)
    original_digest=hashlib.sha256(actual_raw).hexdigest()
    assert base64.b64decode(decoded['snapshot']['originals'][original_digest]['original_b64'])==actual_raw
    assert decoded['snapshot']['source_capture']==s0['source_capture']

    # Revise selected, still-unpublished candidate: Git rename, native MCP
    # tombstone, direct DOCX correction occur within one operation attempt.
    page('1','2',{'item_id':'memo','revision':'2','logical_source_id':'c','operation':'tombstone',
                      'locator':{'document':'memo'}})
    corrected_raw,corrected_direct=make_docx(CORRECTED,'dispatch correction')
    fixture.current=[CORRECTED,B]
    revision_body=Revision.model_validate({'candidate':c0,'actor':'Fixture reviewer','kind':'synthetic',
                         'reason':'Deterministic selected revision','decided_at':WHEN,
                         'instructions':'Reconcile correction, rename and withdrawal against current source set.',
                         'sources':[corrected_direct],'captures':[{'route_id':'git-route','requested_revision':second_git},
                                                                {'route_id':'mcp-route'}]}).model_dump(exclude_unset=True)
    revised=operation('candidate.revise',revision_body,'revision')
    c1=revised.result.data['candidate'];s1=store.read(c1)
    assert revised.result.data['decision']['candidate']==c0
    assert revised.result.data['decision']['revised_candidate']==c1
    assert s1['source_capture']['base_content']==c0
    assert s1['source_capture']['checkpoints']=={'git-route':second_git,'mcp-route':'2'}
    assert {s['source_id'] for s in s1['wiki']['sources']}=={'a','b'}
    new_git_source=next(s for s in s1['wiki']['sources'] if s['source_id']=='b')
    assert new_git_source['id']==old_git_source['id']
    new_git_claim=next(c for c in s1['wiki']['openwiki']['resolved_claims'] if c['text']==B)
    assert new_git_claim['id']==old_git_claim['id']
    assert new_git_claim['resolved_provenance'][0]['resource'].split('#')[0].endswith('/docs/renamed.md')
    assert s1['sources'][new_git_source['filename']]==(B+'\n').encode()
    assert (repo/'docs'/'renamed.md').read_text()=='Never current uncommitted text.\n'
    assert_evidence(s1,corrected_raw,CORRECTED)
    assert C not in s1['wiki']['pages'][0]['content']
    assert any(not row['active'] and row['logical_source_id']=='c' for row in s1['source_capture']['routes'])
    assert store.read(c0)==s0
    representation=inspect(c1)
    assert representation['base_content']==c0
    assert representation['before']['source_capture']==s0['source_capture']
    assert base64.b64decode(representation['snapshot']['originals'][hashlib.sha256(corrected_raw).hexdigest()]['original_b64'])==corrected_raw
    assert len(dispatches)==2 and all(d['operation_id'] for d in dispatches)
    assert [d['request']['action'] for d in dispatches]==['sources.submit','candidate.revise']
    assert len(provider_profiles)==2

    # Explicit synthetic fixture review only. Exact original provenance and
    # current Claim locator inventory appear in native graph record payloads.
    archive_fixture=ArchiveFixture(tmp_path,monkeypatch)
    accepted,publication=review_and_publish(store,c1,None,'2026-12-10T12:05:00Z',archive_fixture)
    accepted_snapshot=store.read(accepted)
    records=records_for(accepted_snapshot,accepted)
    graph_source_payloads=[json.loads(r['payload']) for r in records if r['kind']=='source']
    source_a=next(row for row in graph_source_payloads if row['source_id']=='a')
    source_b=next(row for row in graph_source_payloads if row['source_id']=='b')
    assert source_a['original_provenance']['original_digests']==[hashlib.sha256(corrected_raw).hexdigest()]
    assert source_b['original_provenance']['producer_path'].endswith('/docs/renamed.md')
    graph_page=next(json.loads(r['payload']) for r in records if r['kind']=='wiki')
    assert graph_page['native_claims']==accepted_snapshot['wiki']['openwiki']['resolved_claims']
    assert all(r['status']=='accepted' for r in records if r['kind'] in ('source','wiki','relation'))
    assert Publications(store).ready()==publication

    # A forged locator in an otherwise unchanged immutable native bundle
    # must fail readback; neither Git object creation nor a valid outer
    # package identity is permission to admit false proof.
    forged_wiki=copy.deepcopy(accepted_snapshot['wiki'])
    forged_wiki['openwiki']['resolved_claims'][0]['resolved_provenance'][0]['start']+=1
    forged_manifest=copy.deepcopy(accepted_snapshot['manifest'])
    knowledge=forged_manifest['modules']['knowledge']
    owner=store.module_path(store.root,knowledge)
    previous_pin=knowledge['commit']
    knowledge['commit']=commit_files(owner,previous_pin,{'wiki.json':forged_wiki},[previous_pin],
        'Fixture invalid retained locator')
    forged=commit_files(store.root,accepted,{'manifest.json':forged_manifest},[accepted],
        'Fixture pin invalid retained locator',gitlinks={knowledge['mount']:knowledge['commit']})
    with pytest.raises(ValueError,match='locator'):
        store.read(forged)
    assert Publications(store).ready()==publication
    assert store.read(accepted)==accepted_snapshot


def test_mixed_malformed_phrase_cannot_create_candidate(tmp_path, monkeypatch):
    store, project_id, base = project(tmp_path)
    fixture = Fixture()
    original = fixture.model
    def malformed(request):
        result = original(request)
        if request['operation'] == 'phrase':
            result['b'].append(['bad'])
        return result
    fixture.model = malformed
    before = Publications(store).ready()
    created = []
    snapshot = store.snapshot
    def record(*args, **kwargs):
        created.append(True)
        return snapshot(*args, **kwargs)
    monkeypatch.setattr(store, 'snapshot', record)
    with pytest.raises(RuntimeError, match='incomplete mandatory'):
        compile_phase(tmp_path, 'mixed', store, project_id, base, fixture,
                      [{'source_id':'b','name':'trial-b.md','content':B+'\n'}], [], [B], first=True)
    assert not created and Publications(store).ready() == before


@pytest.mark.parametrize('stop, attempts', [('once', 2), ('twice', 2), ('page', 1), ('exhausted', 1)])
def test_initial_wiki_stop(tmp_path, stop, attempts):
    from knowledge_atlas.core.model_config import ConfiguredModels
    from knowledge_atlas.providers.base import ProviderError
    from test_provider_recovery import Scripted
    store, aid, base = project(tmp_path)
    items = [dict(source_id='a', name='report.md', content=A)]
    prepared = assemble_sources(store.read(base), items, [], [], project_id=aid, selected=base,
                                recorded_at=WHEN, evidence=tmp_path/'input')
    fixture = Fixture()
    fixture.current = [A]

    class Author(Scripted):
        async def wiki(self, request, profile, evidence):
            self.calls.append(request)
            if stop == 'once' and len(self.calls) == 2:
                return await fixture.author(request)
            async with stdio_client(StdioServerParameters(**request['mcp'])) as (read, write):
                async with ClientSession(read, write) as client:
                    await client.initialize()
                    result = await client.call_tool('openwiki_begin', dict(
                        root=request['root'], mode=request['mode'], force=request['force']))
                    assert not result.is_error
            if stop == 'page':
                (Path(request['root'])/'openwiki/draft.md').write_text('unfinished')
            return {'status': 'blocked', 'summary': 'source_review_incomplete: private body', 'returncode': 0}

        def structured(self, request, profile, evidence):
            return fixture.model(request)

    author = Author()
    model = ConfiguredModels(providers={'codex':author}, evidence=tmp_path/'calls',
                             operation_id='import', recovery={'max_attempts':1 if stop=='exhausted' else 4})
    work = ingest(store, tmp_path/'native', list(prepared.source_records), recorded_at=WHEN,
                  model=model, agent=model.wiki, source_set=prepared.source_set,
                  source_records=prepared.source_records, wiki_model_profile=WIKI_PROFILE)
    if stop == 'once':
        assert asyncio.run(work)['status'] == 'completed'
    else:
        with pytest.raises(ProviderError) as err:
            asyncio.run(work)
        assert err.value.code == 'wiki_blocked'
        assert 'private body' not in str(err.value)
        assert 'incomplete source review' in str(err.value)
        assert {'twice':'again', 'page':'unverified', 'exhausted':'budget'}[stop] in str(err.value)
    assert len(author.calls) == attempts
    assert Publications(store).ready() is None
    if attempts == 2:
        assert author.calls[1]['correction_instructions']
        assert author.calls[0]['workspace'] != author.calls[1]['workspace']
        assert len(list((tmp_path/'native').glob('*/agent-result.json'))) == 2


def test_continue_after_wiki_reuses_validated_page(tmp_path, monkeypatch):
    from knowledge_atlas import native_pipeline
    from knowledge_atlas.contracts import AtlasError, RuntimeConfig
    from knowledge_atlas.core import model_config, openwiki_extraction
    from knowledge_atlas.operations import submit, inspect_operation, resume
    from knowledge_atlas.worker import run_next
    from test_provider_recovery import Scripted

    store, aid, base = project(tmp_path)
    service = ServiceContext(tmp_path/'service', runtime=RuntimeConfig(tmp_path/'runtime'))
    fixture = Fixture()
    fixture.current = [A]

    class Local(Scripted):
        async def wiki(self, request, profile, evidence):
            return await fixture.author(request)

        def structured(self, request, profile, evidence):
            return fixture.model(request)

    def transport(context):
        payload = dict(request=asdict(context.request), atlas_path=str(store.base), evidence=str(context.evidence),
                       configuration=context.configuration, service_root=str(service.service_root),
                       runtime_root=str(service.runtime.runtime_root), operation_id=context.operation_id,
                       vector_cache=str(service.service_root/'vectors'))
        (context.evidence/'native-request.json').write_text(json.dumps(payload))
        try:
            return native_pipeline.execute_native(payload)
        except RuntimeError:
            (context.evidence/'native-result.json').write_text('{"code":"native_failed"}')
            raise

    def stop_before_alignment(*args, **kwargs):
        raise RuntimeError('interrupted before alignment')

    monkeypatch.setattr(native_pipeline, 'run_native', transport)
    monkeypatch.setattr(model_config, 'provider_for', lambda _: Local())
    with monkeypatch.context() as m:
        m.setattr(openwiki_extraction, 'resolve_native_relations', stop_before_alignment)
        req = ActionRequest('sources.submit', atlas_id=aid, request_id=str(uuid4()),
            payload=dict(sources=[dict(source_id='a', name='report.md', content=A)], recorded_at=WHEN))
        oid = submit(service, req).operation_id
        run_next(service)
    first = inspect_operation(service, oid)
    assert first.state == 'failed' and 'interrupted before alignment' in (first.evidence/'traceback.txt').read_text()
    native = first.evidence/'native'
    page, = native.glob('extraction-page-*.json')
    saved = page.read_text()
    receipt = native/'workspace/native-completion.json'
    for file, value in [(receipt, '{}'),
                        (page, json.dumps({**json.loads(saved), 'native_response':'{}'})),
                        (page, json.dumps({**json.loads(saved), 'filename':'other.md'})),
                        (native/'relations.json', '{}')]:
        original = file.read_text() if file.exists() else None
        file.write_text(value)
        with pytest.raises(AtlasError, match='unsafe_resume'):
            resume(service, oid, str(uuid4()))
        assert inspect_operation(service, oid) == first
        if original is None:
            file.unlink()
        else:
            file.write_text(original)
    with monkeypatch.context() as m:
        m.setattr(openwiki_extraction, 'resolve_native_relations', stop_before_alignment)
        resume(service, oid, str(uuid4()))
        run_next(service)
    assert inspect_operation(service, oid).state == 'failed'
    fixture.model_calls.clear()
    resume(service, oid, str(uuid4()))
    run_next(service)
    done = inspect_operation(service, oid)
    assert done.state == 'succeeded', done.error
    assert done.result.data['recovery'] == 'continue'
    assert [r['operation'] for r in fixture.model_calls] == ['phrase']
    assert len(fixture.author_calls) == 1
    assert Publications(store).ready() is None
