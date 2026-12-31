"""Fresh project ontology language is independent of source language and native prompt."""
import uuid
import json
import pytest
from knowledge_atlas.api_models import parse_request
from knowledge_atlas.contracts import AtlasError, ServiceContext
from knowledge_atlas.core.git_store import git
from knowledge_atlas.core.relations import resolve_relations
from knowledge_atlas.project_registry import project_configuration, resolve_project
from knowledge_atlas.operations import submit, inspect_operation
from knowledge_atlas.worker import run_next


def _create(service,path,language=None):
    payload={'path':str(path)}
    if language is not None: payload['ontology_language']=language
    request=parse_request('atlas.create',{'request_id':str(uuid.uuid4()),'payload':payload})
    queued=submit(service,request);run_next(service)
    record=inspect_operation(service,queued.operation_id)
    assert record.state=='succeeded',record.error
    return record.result.data


def test_per_atlas_language_persisted_and_selected(tmp_path):
    service=ServiceContext(tmp_path/'service')
    en=_create(service,tmp_path/'english')
    explicit=_create(service,tmp_path/'explicit','en')
    assert en['ontology_language']=='en' and explicit['ontology_language']=='en'
    restarted=ServiceContext(service.service_root)
    for result,language in [(en,'en'),(explicit,'en')]:
        binding=resolve_project(restarted,result['atlas_id'])
        assert project_configuration(restarted,binding)['ontology_language']==language
        package=json.loads(git(binding.path/'atlas','show','HEAD:package.json'))
        assert package['ontology_language']==language
    for language in ('zh','ru'):
        with pytest.raises(AtlasError,match='ontology_language'):
            parse_request('atlas.create',{'request_id':str(uuid.uuid4()),'payload':{'path':str(tmp_path/'bad'),'ontology_language':language}})
    assert not (tmp_path/'bad').exists()


@pytest.mark.skipif(not __import__('os').environ.get('POC9_EXTRACT_BIN'),reason='explicit native Utopia binary required')
def test_actual_native_proposal_language_and_raw_quote_preservation():
    quote='Вес 5 кг; weight 5 kg; 重量5公斤'
    extraction={'statements':[{'subject':'sample','phrase':'weight','object':None,'value':'5 kg','quote':quote,'qualifiers':{}}]}
    def run(language, resolve=resolve_relations):
        calls=[]
        def model(request):
            calls.append(request)
            return {'b':[]} if request['operation']=='phrase' else {'p':[],'existing':[]}
        bundle=resolve(extraction,model=model,ontology_language=language)
        assert bundle['ontology_language']==language
        assert bundle['relations'][0]['quote']==quote
        return next(c for c in calls if c['operation']=='proposal')
    en=run('en')
    assert 'definition in English' in en['messages'][0]['content']
    assert quote in en['messages'][1]['content']
    from knowledge_atlas.core.openwiki_extraction import resolve_native_relations
    assert 'definition in English' in run('en',resolve_native_relations)['messages'][0]['content']
    for language in ('zh','ru'):
        with pytest.raises(ValueError,match='ontology_language'):
            resolve_relations(extraction,model=lambda req: {'b':[]},ontology_language=language)


def test_retained_language_is_bound_to_selected_package(tmp_path):
    from pathlib import Path
    from knowledge_atlas.core.git_store import GitStore
    from knowledge_atlas.core.publication import commit_files
    service=ServiceContext(tmp_path/'service')
    result=_create(service,tmp_path/'english','en')
    store=GitStore(tmp_path/'english')
    fixture=Path(__file__).parent/'fixtures/evidence'
    wiki=json.loads((fixture/'wiki-current.json').read_text())
    first=store.snapshot(wiki,{'statements':[]},{},recorded_at='2026-12-11T00:00:00Z')['commit']
    snapshot=store.read(first)
    assert snapshot['relations']['ontology_language']=='en'
    mismatched={**snapshot['relations'],'ontology_language':'zh'}
    tampered=commit_files(store.root,first,{'relations.json':mismatched},[first],'wrong language evidence')
    with pytest.raises(ValueError,match='ontology_language'):
        store.read(tampered)
    assert store.read(first)['relations']['ontology_language']=='en'


@pytest.mark.skipif(not __import__('os').environ.get('POC9_EXTRACT_BIN'),reason='explicit native Utopia binary required')
def test_native_phrase_cache_uses_language_identity():
    extraction={'statements':[{'subject':'Report','object':'Claim','phrase':'supports','quote':'Report supports Claim.','value':None,'qualifiers':{}}]}
    calls=[]
    def model(request):
        calls.append(request);return {'b':[[0,'positive:supports','forward']]}
    profile={'provider':'controlled','model':'fixed'}
    base=resolve_relations(extraction,model=model,model_profile=profile,ontology_language='en')
    assert len(calls)==1
    same=resolve_relations(extraction,model=model,previous=base,model_profile=profile,ontology_language='en')
    assert len(calls)==1 and same['model_calls'][0]['reused']
    with pytest.raises(ValueError,match='ontology_language'):
        resolve_relations(extraction,model=model,previous=base,model_profile=profile,ontology_language='zh')
    assert len(calls)==1 and base['ontology_language']=='en'
    assert base['relations'][0]['quote']==same['relations'][0]['quote']
