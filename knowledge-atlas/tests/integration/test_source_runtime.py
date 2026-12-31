"""Native producer/runtime boundaries; deterministic host fixtures, no model quality claim."""
import asyncio
import os
import json
from pathlib import Path
import tempfile
import unittest


def register_native_project(root, store):
    from knowledge_atlas.contracts import ServiceContext
    from knowledge_atlas.project_registry import register_project, repository_identity
    return register_project(ServiceContext(root/'service'), repository_identity(store.base), store.base).atlas_id


OPENWIKI_RUNTIME = bool(os.environ.get('KNOWLEDGE_ATLAS_OPENWIKI_ROOT') and os.environ.get('POC9_EXTRACT_BIN'))
PREPARED_ROOT = Path(os.environ.get('KNOWLEDGE_ATLAS_RUNTIME_ROOT') or
                     Path(os.environ.get('KNOWLEDGE_ATLAS_OPENWIKI_ROOT','/nonexistent/openwiki')).parent)


async def author_native(request, *, title, selected_ids=None, expected_correction=None):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    if expected_correction is not None:
        assert request['correction_instructions']==expected_correction
    async with stdio_client(StdioServerParameters(**request['mcp'])) as (read,write):
        async with ClientSession(read,write) as session:
            await session.initialize()
            async def call(name,**args):
                result=await session.call_tool(name,args)
                assert not result.is_error,result.content
                return result.structured_content or json.loads(result.content[0].text)
            begin=await call('openwiki_begin',root=request['root'],mode=request['mode'],force=request['force'])
            assert begin['status']!='noop'
            run=begin['runId'];claims=[]
            for source in request['sources']:
                if selected_ids is not None and source['source_id'] not in selected_ids:continue
                path=source['producer_path']
                text=(await call('atlas_read_source',path=path))['content']
                # This fixture uses literal one-line source observations, never
                # adds an unsupported factual correction note.
                claims.append({'statement':text.strip(),'evidence':[{'resource':'repo://'+path+'#L1'}]})
            if begin['phase']=='planning':
                await call('openwiki_submit_plan',runId=run,pages=[{'path':'/openwiki/quickstart.md',
                    'title':title,'purpose':'Selected source observations',
                    'seedPaths':[s['producer_path'] for s in request['sources']]}])
            while True:
                pending=await call('openwiki_next_page',runId=run)
                if pending['status']=='complete':break
                job=pending['job'];jid=job['id']
                old=(await call('openwiki_inspect_page_claims',runId=run,jobId=jid))['claims']
                existing={row['statement']:row for row in old}
                fresh={c['statement'] for c in claims}
                markdown=f'---\ntype: Concept\ntitle: {title}\ndescription: Selected source observations\ntags: [trial]\n---\n\n# {title}\n\n'+'\n'.join('- '+c['statement'] for c in claims)+'\n'
                await call('atlas_write_page',runId=run,jobId=jid,content=markdown)
                await call('openwiki_submit_page',runId=run,jobId=jid,
                           claims=[c for c in claims if c['statement'] not in existing],
                           retractedClaimIds=[row['id'] for row in old if row['statement'] not in fresh],
                           confirmedClaimIds=[row['id'] for row in old if row['statement'] in fresh and row.get('issue')])
            assert (await call('openwiki_finish',runId=run))['status']=='complete'
    return {'status':'completed','summary':'deterministic native fixture'}


class NativeSourceTests(unittest.TestCase):
    @unittest.skipUnless(os.environ.get('KNOWLEDGE_ATLAS_WIKI_ROOT'), 'explicit historical B0-only native LLM Wiki runtime required')
    def test_removal_reconciles_native_page_without_changing_history(self):
        from knowledge_atlas.core.wiki_stage import WikiStage
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        async def check():
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                first_source, second_source = root/'first.txt', root/'second.txt'
                first_source.write_text('The first trial used wet cleaning.')
                second_source.write_text('The second trial used dry cleaning.')
                initial = 'Wet cleaning in first trial.[^1]\nDry cleaning in second trial.[^2]\n\n[^1]: first.txt\n[^2]: second.txt'
                corrected = 'Dry cleaning in second trial.[^2]\n\n[^2]: second.txt'
                async def create_trial_page(request):
                    async with stdio_client(StdioServerParameters(**request['mcp'])) as (read, write):
                        async with ClientSession(read, write) as session:
                            await session.initialize()
                            result = await session.call_tool('create', {
                                'knowledge_base': request['knowledge_base'], 'path': '/wiki/',
                                'title': 'Trials', 'content': initial, 'tags': ['trial'],
                            })
                            self.assertFalse(result.is_error, result)
                            self.assertNotIn('Error:', str(result))
                    return {'status': 'completed'}

                first = await WikiStage(root/'initial').run_agent([
                    {'path': str(first_source), 'source_id': 'one', 'name': 'note.txt'},
                    {'path': str(second_source), 'source_id': 'two', 'name': 'note.txt'},
                ], create_trial_page, recorded_at='2026-11-13T00:00:00Z')
                async def agent(request):
                    self.assertEqual(request['removed_sources'], ['first.txt'])
                    async with stdio_client(StdioServerParameters(**request['mcp'])) as (read,write):
                        async with ClientSession(read,write) as session:
                            await session.initialize()
                            result = await session.call_tool('edit', {
                                'knowledge_base':request['knowledge_base'],'path':'/wiki/trials.md',
                                'old_string':initial,'new_string':corrected})
                            self.assertFalse(result.is_error, result)
                            self.assertNotIn('Error:', str(result))
                            metadata = await session.call_tool('edit', {
                                'knowledge_base':request['knowledge_base'],'path':'/wiki/trials.md',
                                'old_string':'description: Wet cleaning in first trial.[^1]',
                                'new_string':'description: Dry cleaning in second trial.[^2]'})
                            self.assertFalse(metadata.is_error, metadata)
                            self.assertNotIn('Error:', str(metadata))
                    return {'status':'completed'}
                second = await WikiStage(root/'update').run_agent([], agent, previous=first,
                    remove_sources=['first.txt'], recorded_at='2026-11-13T01:00:00Z')
                self.assertEqual([s['source_id'] for s in second['sources']], ['two'])
                self.assertNotIn('Wet cleaning', second['pages'][0]['content'])
                self.assertIn('Dry cleaning', second['pages'][0]['content'])
                self.assertIn('Wet cleaning', first['pages'][0]['content'])
                self.assertEqual(second['pages'][0]['id'], first['pages'][0]['id'])
                self.assertEqual(second['sources'][0]['id'], first['sources'][1]['id'])
                self.assertEqual(second['sources'][0]['recorded_at'], first['recorded_at'])
                self.assertFalse((root/'update/first.txt').exists())
                valid_ids = {d['id'] for d in second['pages'] + second['sources']}
                self.assertTrue(all(edge['source_id'] in valid_ids and edge['target_id'] in valid_ids for edge in second['references']))
        asyncio.run(check())

    @unittest.skipUnless(OPENWIKI_RUNTIME, 'explicit native OpenWiki and Utopia runtimes required')
    def test_packaged_pipeline_reuses_native_wiki_and_extractor(self):
        import json
        from unittest.mock import patch
        from knowledge_atlas.contracts import ActionContext, ActionRequest, ServiceContext
        from knowledge_atlas.actions.atlas import create_atlas
        from knowledge_atlas.native_pipeline import execute_native
        from knowledge_atlas.core.git_store import GitStore
        from knowledge_atlas.core.publication import Publications
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        class DeterministicModel:
            def __init__(self, **_): pass
            def effective_profile(self, stage): return {'model':'deterministic-native-boundary-fixture','stage':stage}
            def __call__(self, request):
                if request['operation'] != 'open': raise AssertionError('unexpected alignment for empty extraction')
                return {'e':[], 's':[], 'n':[], 't':[]}
            async def wiki(self, request):
                return await author_native(request,title='Observations')

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve(); evidence = root/'attempt'; evidence.mkdir()
            service = ServiceContext(root/'service')
            created = create_atlas(ActionContext(service, ActionRequest('atlas.create'), root/'atlas', evidence, {}))
            payload = {'request':{'action':'sources.submit','atlas_id':created.data['atlas_id'],'payload':{
                'sources':[{'source_id':'one','name':'note.md','content':'First observation.'},
                           {'source_id':'two','name':'note.md','content':'Second observation.'}],
                'recorded_at':'2026-11-13T00:00:00Z'}}, 'configuration':{},
                'service_root':str(root/'service'), 'vector_cache':str(root/'service/vectors'), 'atlas_path':str(root/'atlas'),'evidence':str(evidence)}
            with patch('knowledge_atlas.core.model_config.ConfiguredModels', DeterministicModel):
                result = execute_native(payload)
            store = GitStore(root/'atlas')
            saved = store.read(result.data['candidate'])
            self.assertEqual(result.data['status'],'pending_review')
            self.assertEqual({row['source_id'] for row in saved['wiki']['sources']}, {'one','two'})
            self.assertEqual(len(saved['sources']),2)
            self.assertIsNone(saved['manifest']['proposal_base_publication'])
            self.assertTrue(all(row['recorded_at'] == saved['wiki']['recorded_at'] for row in saved['wiki']['sources']))
            self.assertEqual(saved['manifest']['status'],'candidate')
            self.assertIsNone(Publications(store).ready())
            self.assertEqual(saved['extraction']['passage_version'], 1)
            self.assertEqual(len(saved['extraction']['model_calls']),1)
            self.assertEqual(saved['wiki']['compiler'],'openwiki-code-brain')
            self.assertEqual(len(saved['wiki']['openwiki']['resolved_claims']),2)
            self.assertEqual(len(saved['wiki']['native_claims']),1)
            self.assertTrue((evidence/'native/execution.json').is_file())

    @unittest.skipUnless(OPENWIKI_RUNTIME, 'explicit native OpenWiki and Utopia runtimes required')
    def test_native_revision_preserves_candidate_and_passes_correction(self):
        import uuid
        from dataclasses import asdict
        from unittest.mock import patch
        from knowledge_atlas.contracts import ActionRequest, ActionContext, ServiceContext
        from knowledge_atlas.actions.atlas import create_atlas
        from knowledge_atlas.native_pipeline import execute_native
        from knowledge_atlas.core.git_store import GitStore
        from knowledge_atlas.core.publication import Publications

        correction='Include the second source dry-cleaning observation.'
        first_text='The first trial used wet cleaning.'
        second_text='The second trial used dry cleaning.'
        class CorrectionModel:
            def __init__(self, **_): pass
            def effective_profile(self, stage):return {'provider':'codex','model':'native-revision-fixture','stage':stage}
            def __call__(self, request):return {'e':[], 's':[], 'n':[], 't':[]}
            async def wiki(self, request):
                if request.get('correction_instructions'):
                    return await author_native(request,title='Trials',selected_ids={'one','two'},
                                               expected_correction=correction)
                return await author_native(request,title='Trials',selected_ids={'one'})

        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve();evidence=root/'attempt';evidence.mkdir()
            store=GitStore(root/'atlas');service=ServiceContext(root/'service')
            created=create_atlas(ActionContext(service,ActionRequest('atlas.create'),store.base,evidence,{}))
            identity=created.data['atlas_id']
            common={'service_root':str(root/'service'),'vector_cache':str(root/'service/vectors'),
                    'atlas_path':str(store.base),'configuration':{'attribution_channel':'python'}}
            initial={'action':'sources.submit','atlas_id':identity,'payload':{'recorded_at':'2026-11-13T00:00:00Z',
                'sources':[{'source_id':'one','name':'first.txt','content':first_text},
                           {'source_id':'two','name':'second.txt','content':second_text}]}}
            with patch('knowledge_atlas.core.model_config.ConfiguredModels',CorrectionModel):
                original=execute_native({**common,'request':initial,'evidence':str(evidence) }).data['candidate']
            previous=store.read(original)
            self.assertIn(first_text,previous['wiki']['pages'][0]['content'])
            self.assertNotIn(second_text,previous['wiki']['pages'][0]['content'])
            request=ActionRequest('candidate.revise',atlas_id=identity,request_id=str(uuid.uuid4()),payload={
                'candidate':original,'actor':'Fixture','kind':'synthetic','reason':'Grounded correction',
                'decided_at':'2026-11-13T01:00:00Z','instructions':correction})
            revised_evidence=root/'revision';revised_evidence.mkdir()
            with patch('knowledge_atlas.core.model_config.ConfiguredModels',CorrectionModel):
                result=execute_native({**common,'request':asdict(request),'evidence':str(revised_evidence)})
            revised=store.read(result.data['candidate'])
            self.assertNotEqual(result.data['candidate'],original)
            self.assertEqual(store.read(original),previous)
            self.assertIn(second_text,revised['wiki']['pages'][0]['content'])
            self.assertEqual(revised['wiki']['sources'],previous['wiki']['sources'])
            self.assertEqual(revised['wiki']['pages'][0]['id'],previous['wiki']['pages'][0]['id'])
            claim=next(c for c in revised['wiki']['openwiki']['resolved_claims'] if c['text']==second_text)
            proof=claim['resolved_provenance'][0]
            self.assertEqual(proof['source_id'],'two')
            self.assertEqual(proof['quote'],second_text)
            self.assertEqual(revised['sources'][proof['filename']].decode()[proof['start']:proof['end']],second_text)
            self.assertIsNone(Publications(store).ready())

    @unittest.skipUnless((PREPARED_ROOT/'runtime.json').is_file(), 'fully prepared candidate Atlas runtime required for subprocess failure test')
    def test_native_process_failure_retains_evidence_without_host_calls(self):
        from knowledge_atlas.contracts import ActionContext, ActionRequest, AtlasError, RuntimeConfig, ServiceContext
        from knowledge_atlas.actions.sources import submit_sources
        from knowledge_atlas.actions.atlas import create_atlas
        from knowledge_atlas.core.git_store import git
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            runtime = RuntimeConfig(PREPARED_ROOT)
            service = ServiceContext(root/'service', runtime=runtime)
            created = create_atlas(ActionContext(service, ActionRequest('atlas.create'), root/'atlas', root/'attempt', {}))
            refs = git(root/'atlas/atlas', 'show-ref')
            context = ActionContext(service, ActionRequest('sources.submit',atlas_id=created.data['atlas_id'],
                                                         payload={'recorded_at':'invalid'}),
                                    root/'atlas', root/'attempt', {})
            with self.assertRaises(AtlasError) as error:
                submit_sources(context)
            self.assertEqual(error.exception.code,'invalid_request')
            self.assertTrue((root/'attempt/native-stderr.txt').is_file())
            self.assertTrue((root/'attempt/native-result.json').is_file())
            self.assertEqual(git(root/'atlas/atlas', 'show-ref'), refs)

    @unittest.skipUnless(os.environ.get('POC9_EXTRACT_BIN'), 'explicit native Utopia runtime required')
    def test_type_handler_realigns_without_accepting_knowledge(self):
        import json
        from unittest.mock import patch
        from knowledge_atlas.native_pipeline import execute_native
        from knowledge_atlas.core.git_store import GitStore
        from knowledge_atlas.core.graph_stage import records_for
        from knowledge_atlas.core.publication import Publications
        from knowledge_atlas.core.relations import resolve_relations
        fixture = Path(__file__).resolve().parents[1]/'fixtures/evidence'
        raw = json.loads((fixture/'extraction-current.json').read_text())
        def pending_model(request):
            if request['operation'] == 'phrase': return {'b':[[0,None,None]]}
            if request['operation'] == 'proposal': return {'p':[{'kind':'property','key':'outperforms','label':'outperforms',
                'definition':'One machine performs better than another in the stated criterion.',
                'value':False,'domains':[],'ranges':[],'s':[0],'k':[],'q':[]}], 'existing':[]}
            return {'decision':'human','uncertain':True,'reason':'Needs explicit type decision','question':'Is lookup distinct?'}
        class AlignmentModel:
            def __init__(self, **_): pass
            def __call__(self, request):
                if request['operation'] != 'phrase': raise AssertionError(request['operation'])
                return {'b':[[0,'positive:outperforms','forward']]}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve(); evidence=root/'attempt'; evidence.mkdir()
            store = GitStore(root/'atlas')
            wiki = json.loads((fixture/'wiki-current.json').read_text())
            pending = resolve_relations(raw, pending_model)
            before = store.snapshot(wiki,raw,{},recorded_at='2026-11-13T00:00:00Z',relation_bundle=pending)['commit']
            payload = {'request':{'action':'type.decide','atlas_id':register_native_project(root, store),'payload':{'candidate':before,
                'decision_id':pending['decisions'][0]['id'],'action':'accept','actor':'Synthetic test fixture',
                'reason':'Exercise explicit type decision without knowledge acceptance','recorded_at':'2026-11-13T01:00:00Z'}},
                'configuration':{},'service_root':str(root/'service'), 'vector_cache':str(root/'service/vectors'), 'atlas_path':str(store.base),'evidence':str(evidence)}
            with patch('knowledge_atlas.core.model_config.ConfiguredModels', AlignmentModel):
                result = execute_native(payload)
            after = store.read(result.data['candidate'])
            self.assertEqual(after['relations']['relations'][0]['status'],'resolved')
            self.assertEqual(after['manifest']['status'],'candidate')
            original = store.read(before)
            self.assertEqual(original['relations']['relations'][0]['status'], 'needs_human')
            modal = next(r for r in records_for(original, before) if r['kind'] == 'statement'
                         and json.loads(r['payload']).get('modality') == ['requires'])
            retained = next(r for r in records_for(after, result.data['candidate']) if r['@id'] == modal['@id'])
            self.assertEqual(retained['payload'], modal['payload'])
            self.assertIsNone(Publications(store).ready())
