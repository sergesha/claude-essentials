"""Publication reads must not silently switch versions or invent citations."""
import json
import pytest
from test_reads import published, read_context
from test_decisions import projection
from acceptance_fixture import review_acceptance
from knowledge_atlas.actions.reads import read_action
from knowledge_atlas.core.publication import Publications
from knowledge_atlas.core.reader import AtlasReader
from knowledge_atlas.contracts import AtlasError


def test_pages_use_selected_publication_after_ready_advances(published):
    store, first, content, *_ = published
    original=store.read(content)
    wiki=original['wiki']; wiki['pages'][0]['content']='Changed later page.'
    from knowledge_atlas.core.feedback import revise_compilation
    candidate=revise_compilation(store,content,[],wiki,original['extraction'],{},actor='Fixture',
        method='Fixture',reason='Changed page',recorded_at='2026-11-14T00:00:00Z',base_publication=first)
    from knowledge_atlas.runtime import _assets
    accepted=review_acceptance(Publications(store), candidate,{'decision':'accept','actor':'Test','kind':'synthetic',
        'reason':'new version','accepted_at':'2026-11-14T01:00:00Z','base_publication':first},
        json.loads((_assets()/'embedding-profile.json').read_text()))
    Publications(store).publish(accepted,projection)
    pages=read_action(read_context(published,'wiki.pages',{},publication=first))
    page=pages.data['pages'][0]
    result=read_action(read_context(published,'wiki.read',{'page_id':page['id']},publication=first))
    assert result.publication==first
    assert result.data['page']['content']!='Changed later page.'
    assert pages.data['acceptance_channel'] == 'python' and pages.data['matching_decision_receipt']
    assert pages.data['accepted_at']=='2026-11-13T01:00:00Z'
    assert pages.data['recorded_at']=='2026-11-13T00:00:00Z'
    with pytest.raises(AtlasError):
        read_action(read_context(published,'wiki.read',{'page_id':'../../secret'},publication=first))


def test_question_without_evidence_does_not_invoke_model(published,monkeypatch):
    monkeypatch.setattr(AtlasReader,'search',lambda self,*a,**k:{'status':'no_matches','hits':[]})
    from knowledge_atlas.core import model_config
    monkeypatch.setattr(model_config,'ConfiguredModels',lambda **k:pytest.fail('no evidence must not call provider'))
    result=read_action(read_context(published,'question.ask',{'question':'unknown'}))
    assert result.data['status']=='insufficient_evidence'
    assert result.data['citations']==[]
    assert result.publication==published[1]


@pytest.mark.parametrize('foreign',[False,True])
def test_question_citations_are_bound_to_supplied_selected_evidence(published,monkeypatch,foreign):
    rid=published[3]
    monkeypatch.setattr(AtlasReader,'search',lambda self,*a,**k:{'status':'matches','hits':[{'record':self.records[rid]}]})
    from knowledge_atlas.core import model_config
    class Model:
        def __init__(self,**kwargs):pass
        def __call__(self,request):
            assert request['publication']==published[1]
            assert request['evidence'][0]['record_id']==rid
            return {'coverage':'answered','answer':'A bounded answer.','citations':['Record/foreign' if foreign else rid],'unknowns':[]}
    monkeypatch.setattr(model_config,'ConfiguredModels',Model)
    if foreign:
        with pytest.raises(AtlasError) as error:read_action(read_context(published,'question.ask',{'question':'What is supported?'}))
        assert error.value.code=='invalid_model_response'
    else:
        r=read_action(read_context(published,'question.ask',{'question':'What is supported?'}))
        assert r.data['citations']==[rid]
        assert r.data['answer']=='A bounded answer.'
        assert r.data['evidence'][0]['record_id']==rid


def test_question_failure_does_not_become_missing_evidence(published,monkeypatch):
    monkeypatch.setattr(AtlasReader,'search',lambda self,*a,**k:{'status':'technical_error','reason':'projection unavailable'})
    with pytest.raises(AtlasError) as error:read_action(read_context(published,'question.ask',{'question':'Anything?'}))
    assert error.value.code=='projection_unavailable'


def test_question_marks_truncated_evidence_and_preserves_bound(published,monkeypatch):
    rid=published[3]
    monkeypatch.setattr(AtlasReader,'search',lambda self,*a,**k:{'status':'matches','hits':[{'record':self.records[rid]}]})
    original=AtlasReader.retrieve_evidence
    def retrieve(self,key):
        result=original(self,key)
        result['record']={**result['record'],'text':'x'*100000,'payload':'y'*100000}
        return result
    monkeypatch.setattr(AtlasReader,'retrieve_evidence',retrieve)
    from knowledge_atlas.core import model_config
    class Model:
        def __init__(self,**kwargs):pass
        def __call__(self,request):
            assert request['truncated'] is True
            assert sum(len(x['text'])+len(x['payload']) for x in request['evidence'])<=48000
            return {'coverage':'partial','answer':'Partial evidence only.','citations':[rid],'unknowns':['Evidence was truncated.']}
    monkeypatch.setattr(model_config,'ConfiguredModels',Model)
    result=read_action(read_context(published,'question.ask',{'question':'What is known?'}))
    assert result.data['bounds']['truncated'] is True


def test_composed_pages_retain_distinct_canonical_ids(published,tmp_path):
    from knowledge_atlas.core.git_store import GitStore
    from knowledge_atlas.runtime import _assets
    store,first,content,*_=published
    snapshot=store.read(content)
    child=GitStore(tmp_path/'child')
    child_commit=child.snapshot(snapshot['wiki'],snapshot['extraction'],{},recorded_at='2026-11-14T00:00:00Z')['commit']
    from test_packages import layout, publish, selection
    from knowledge_atlas.project_registry import register_project
    selected_child = selection(store, child, publish(child, child_commit))
    register_project(published[4], selected_child['package_id'], child.base)
    candidate = layout(store, selected_child)
    accepted=review_acceptance(Publications(store), candidate,{'decision':'accept','actor':'Test','kind':'synthetic',
        'reason':'composition','accepted_at':'2026-11-14T01:00:00Z','base_publication':first},
        json.loads((_assets()/'embedding-profile.json').read_text()))
    selected=Publications(store).publish(accepted,lambda oid:{**projection(oid),'graph_commit':oid,'search_checkpoint':oid,'database':'admin/fixture'})
    pages=read_action(read_context(published,'wiki.pages',{},publication=selected)).data['pages']
    assert len(pages)==2*len(snapshot['wiki']['pages'])
    assert len({p['id'] for p in pages})==len(pages)
    for page in pages:
        result=read_action(read_context(published,'wiki.read',{'page_id':page['id']},publication=selected))
        assert result.publication==selected and result.data['page']['id']==page['id']

def test_retrieved_evidence_can_still_be_insufficient(published, monkeypatch):
    from knowledge_atlas.core import model_config
    rid = published[3]
    monkeypatch.setattr(AtlasReader, 'search', lambda self, *a, **k: {
        'hits': [{'record': self.records[rid]}]})
    monkeypatch.setattr(model_config, 'ConfiguredModels', lambda **k: lambda request: {
        'coverage': 'insufficient', 'answer': 'The publication does not cover this.',
        'unknowns': ['Material strength'], 'citations': [rid]})
    result = read_action(read_context(published, 'question.ask', {'question': 'Material strength?'}))
    assert result.data['status'] == 'insufficient_evidence'
    assert result.data['citations'] == [rid]


def test_question_uses_distinct_visible_passages_in_rank_order(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from knowledge_atlas.actions.viewer_reads import ask
    from knowledge_atlas.core import model_config

    reader = AtlasReader.__new__(AtlasReader)
    reader.publication = 'p'
    reader.receipt = {'graph_commit': 'g', 'acceptance_kind': 'synthetic'}
    reader.records = {}
    for rid, kind, page, package in [
        ('label', 'entity', None, None), ('a', 'statement', 'one', None),
        ('b', 'relation', 'one', None), ('c', 'attribute', 'two', None),
        ('d', 'statement', 'one', 'child'), ('e', 'statement', None, None),
        ('f', 'statement', None, None), ('hidden', 'statement', 'secret', None),
    ]:
        reader.records[rid] = {'@id': rid, 'kind': kind, 'text': 'Same words',
                               'payload': json.dumps(dict(wiki_page=page, package_id=package,
                                                          quote='Same words'))}
    reader.policy = lambda: set(reader.records) - {'hidden'}
    # The first eligible page is filled by two records of the same passage.
    order = ['label', 'a'] + ['b'] * 999 + ['c', 'd', 'e', 'f', 'hidden']
    docs = [{'@type': 'Chunk', '@id': str(i), 'record': rid, 'start': 0, 'end': 10}
            for i, rid in enumerate(order)]

    def search(method, path, body):
        assert path.endswith('/commit/g') and body['exact_commit']
        assert str(len(order) - 1) not in body['doc_id']
        start = body['start']
        ids = sorted(body['doc_id'], key=int)[start:start + body['count']]
        return {'headers': {'terminusdb-data-version': 'commit:g'},
                'body': [{'id': cid} for cid in ids]}

    reader.graph = SimpleNamespace(database='fixture', trace=[{}], documents=lambda _: docs, call=search)
    assert [h['record']['@id'] for h in reader.search('what', count=3)['hits']] == ['label', 'a', 'b']
    calls = []

    def answer(request):
        calls.append(request)
        return dict(coverage='answered', answer='Same words', citations=['a'], unknowns=[])

    monkeypatch.setattr(model_config, 'ConfiguredModels', lambda **kw: answer)
    context = SimpleNamespace(request=SimpleNamespace(payload={'question': 'what', 'count': 5}),
                              service=SimpleNamespace(service_root=tmp_path), configuration={})
    result = ask(context, reader)
    assert [r['record_id'] for r in result.data['evidence']] == ['a', 'c', 'd', 'e', 'f']
    assert reader.retrieve_evidence('b')['record']['@id'] == 'b'
    reader.policy = lambda: {'label'}
    assert ask(context, reader).data['status'] == 'insufficient_evidence'
    assert len(calls) == 1


def test_question_bounds_text_around_matching_characters(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from knowledge_atlas.actions.viewer_reads import ask
    from knowledge_atlas.core import model_config

    text = 'я' * 2396 + 'test only if allowed' + 'x' * 2000 + 'не разрешено' + 'z' * 300
    late = text.index('не')
    spans = [(late, late + 2), (2396, 2400), (200, 3000), (0, 3),
             (-1, 2), (3000, 2999), (3000, len(text) + 1), (3000.0, 3010),
             None, (late, late + 2)]
    records = {str(i): {'@id': str(i), 'kind': 'statement', 'text': text, 'payload': 'p' * 2500}
               for i in range(len(spans))}
    records['3']['text'] = '短い文'
    hits = [{'record': records[str(i)], 'matched_span': dict(zip(('start', 'end'), span)) if span else None}
            for i, span in enumerate(spans)]
    hits[-1]['record'] = dict(records['9'], text='different ' + text)
    reader = SimpleNamespace(publication='p', records=records, search=lambda *a, **k: {'hits': hits},
                             retrieve_evidence=lambda rid: {'record': records[rid]})
    context = SimpleNamespace(request=SimpleNamespace(payload={'question': 'what', 'count': 10}),
                              service=SimpleNamespace(service_root=tmp_path), configuration={})

    def answer(request):
        evidence = request['evidence']
        assert 'не разрешено' in evidence[0]['text']
        assert 'test only if allowed' in evidence[1]['text']
        assert evidence[0]['text'] == text[-2400:]
        assert evidence[1]['text'] == text[1198:3598]
        assert evidence[2]['text'] == text[200:2600]
        assert evidence[3]['text'] == '短い文'
        assert all(r['text'] == text[:2400] for r in evidence[4:])
        assert all(r['payload'] == 'p' * 2400 for r in evidence)
        assert request['truncated']
        return dict(coverage='partial', answer='test', citations=['1'], unknowns=[])

    monkeypatch.setattr(model_config, 'ConfiguredModels', lambda **kw: answer)
    assert ask(context, reader).data['citations'] == ['1']


def test_question_model_only_receives_distilled_evidence(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from knowledge_atlas.actions.viewer_reads import ask
    from knowledge_atlas.core import model_config

    records = {
        'source': {'@id': 'source', 'kind': 'source', 'text': 'Full original rendering', 'payload': '{}'},
        'wiki': {'@id': 'wiki', 'kind': 'wiki', 'text': 'The fallback requires a failed trial.', 'payload': '{}'},
    }

    def search(*args, eligible, **kwargs):
        return {'hits': [{'record': row} for rid, row in records.items() if rid in eligible]}

    reader = SimpleNamespace(publication='p', records=records, search=search,
                             retrieve_evidence=lambda rid: {'record': records[rid]})
    context = SimpleNamespace(request=SimpleNamespace(payload={'question': 'When is fallback allowed?'}),
                              service=SimpleNamespace(service_root=tmp_path), configuration={})
    requests = []

    def answer(request):
        requests.append(request)
        return dict(coverage='answered', answer='After a failed trial.', citations=['wiki'], unknowns=[])

    monkeypatch.setattr(model_config, 'ConfiguredModels', lambda **kwargs: answer)
    result = ask(context, reader)
    assert result.data['citations'] == ['wiki']
    assert [row['record_id'] for row in requests[0]['evidence']] == ['wiki']
