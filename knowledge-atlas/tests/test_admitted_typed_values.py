"""Actual native proposal/align/helper calls; controlled independent type review."""
import copy
import os
import pytest
from knowledge_atlas.core.relations import resolve_relations, validate_bundle

pytestmark=pytest.mark.skipif(not os.environ.get('POC9_EXTRACT_BIN'), reason='native Utopia binary required')


def fixture(raw='$5 billion', quote='Revenue was $5 billion (USD).', domains=()):
    extraction={'statements':[{'subject':'Northwind','object':None,'phrase':'annual revenue',
        'value':raw,'quote':quote,'qualifiers':{},'when':None,'ended':None}]}
    traces=[]
    def model(request):
        traces.append(copy.deepcopy(request))
        if request['operation']=='phrase':
            return {'b':[[0,'annual_revenue','forward']]} if 'annual_revenue' in request['messages'][1]['content'] else {'b':[]}
        if request['operation']=='proposal':
            return {'p':[{'kind':'property','key':'annual_revenue','label':'annual revenue',
                'definition':'Total annual revenue in USD million','value':True,'datatype':'number',
                'domains':list(domains),'ranges':[],'s':[0],'k':[],'q':[]}], 'existing':[]}
        return {'decision':'accept','uncertain':False,'reason':'Independent review of amount meaning',
            'sign_neutral':True,'why_existing_insufficient':'Typed revenue amount versus generic property','declared_unit':'USD million'}
    return extraction,model,traces


def test_native_admitted_type_yields_separate_evidence_bound_candidate_value():
    extraction,model,traces=fixture()
    original=copy.deepcopy(extraction)
    bundle=resolve_relations(extraction,model=model)
    assert extraction==original
    row=bundle['relations'][0]; definition=bundle['catalog'][-1]
    assert row['status']=='resolved' and row['value']=='$5 billion'
    assert definition['typed']['datatype']=='number' and definition['typed']['declared_unit']=='USD million'
    assert definition['label']=='annual revenue'
    reviewed=next(r for r in traces if r['operation']=='review_extension')
    assert reviewed['proposal']['typed']['datatype']=='number'
    view=row['typed_view']; assert view['normalization']['state']=='qualified'
    assert view['normalization']['value']['decimal']=='5000'
    assert view['normalization']['raw']==row['value'] and view['normalization']['quote']==row['quote']
    assert view['type_decision_id']==definition['decision_id'] and view['statement_index']==0
    assert view['native_sha256'] and len(view['native_sha256'])==64
    validate_bundle(bundle,extraction)
    bad=copy.deepcopy(bundle);bad['relations'][0]['typed_view']['normalization']['value']['decimal']='6000'
    with pytest.raises(ValueError,match='typed'):validate_bundle(bad,extraction)
    bad=copy.deepcopy(bundle);bad['relations'][0]['value']='5001'
    with pytest.raises(ValueError,match='typed projection raw'):validate_bundle(bad,extraction)
    bad=copy.deepcopy(bundle);bad['catalog'][-1]['typed']['declared_unit']='EUR million'
    with pytest.raises(ValueError,match='admitted'):validate_bundle(bad,extraction)


def test_invalid_normalization_retains_original_reviewable_raw_binding():
    extraction,model,_=fixture('€30 million','Revenue was €30 million.')
    row=resolve_relations(extraction,model=model)['relations'][0]
    assert row['status']=='resolved' and row['value']=='€30 million'
    assert row['typed_view']['normalization']['state']=='unnormalized'
    assert row['typed_view']['normalization']['reason']=='native_rejected'


def retained_fixture(tmp_path):
    """Fresh canonical Git candidate from actual native extraction and retained source."""
    import hashlib
    from knowledge_atlas.core.extract_stage import extract_wiki
    from knowledge_atlas.core.git_store import GitStore
    quote='Revenue was $5 billion (USD).'
    wiki={'sources':[{'filename':'revenue.txt','source_id':'revenue-source','id':'source',
                     'content':quote,'sha256':hashlib.sha256(quote.encode()).hexdigest(),
                     'recorded_at':'2026-12-11T00:00:00Z'}],
          'pages':[{'filename':'revenue.md','path':'/wiki/','id':'page','content':quote}],
          'references':[{'source_id':'page','target_id':'source'}]}
    extraction=extract_wiki({'/wiki/revenue.md':quote},model=lambda request:{
        'e':[['Northwind','company',1]],'s':[[quote,'Northwind','annual revenue',None,'$5 billion',{},None,None]],'n':[],'t':[]})
    _,model,_=fixture()
    bundle=resolve_relations(extraction,model=model)
    store=GitStore(tmp_path/'atlas')
    candidate=store.snapshot(wiki,extraction,{'controlled':True},recorded_at='2026-12-11T00:00:00Z',relation_bundle=bundle)['commit']
    return store,candidate


def test_retained_view_and_reviewed_graph_projection(tmp_path):
    import json
    from knowledge_atlas.core.graph_stage import records_for,record_schema
    from knowledge_atlas.core.publication import Publications
    from knowledge_atlas.runtime import _assets
    from acceptance_fixture import review_acceptance
    store,candidate=retained_fixture(tmp_path)
    raw_candidate=store.read(candidate)
    assert raw_candidate['relations']['relations'][0]['typed_view']['normalization']['value']['decimal']=='5000'
    candidate_rows=records_for(raw_candidate,candidate)
    assert not any('normalized_number' in d for d in candidate_rows)
    content=review_acceptance(Publications(store),candidate,{'decision':'accept','kind':'synthetic','actor':'Fixture',
        'reason':'Controlled candidate review for typed projection','accepted_at':'2026-12-11T00:01:00Z','base_publication':None},
        json.loads((_assets()/'embedding-profile.json').read_text()))
    snap=store.read(content)
    rows=records_for(snap,content)
    value=next(d for d in rows if d['kind']=='attribute')
    assert value['status']=='accepted' and value['normalized_number']=='5000'
    assert value['normalized_unit']=='USD' and value['normalized_scale']=='6'
    assert value['normalized_type_scope'].startswith(snap['manifest']['package_id']+':annual_revenue:')
    payload=json.loads(value['payload'])
    assert payload['value']=='$5 billion' and payload['quote']=='Revenue was $5 billion (USD).'
    statement=next(d for d in rows if d['kind']=='statement')
    assert statement['@id'] in value['links']
    assert next(d for d in rows if d['kind']=='wiki')['@id'] in statement['links']
    assert record_schema(embed=False)['normalized_number']['@class']=='xsd:decimal'


def test_typed_view_requires_exact_native_occurrence_artifact_and_raw_context():
    extraction,model,_=fixture()
    bundle=resolve_relations(extraction,model=model)
    for update in ({'native_binding':{'id':9,'key':'annual_revenue','direction':'forward','marks':None}},
                   {'native_binding':{'id':0,'key':'different','direction':'forward','marks':None}},
                   {'polarity':'negative'},{'phrase':'changed'},{'quote':'changed'}):
        bad=copy.deepcopy(bundle);bad['relations'][0].update(update)
        with pytest.raises(ValueError,match='typed'):validate_bundle(bad,extraction)
    bad=copy.deepcopy(bundle);bad['relations'][0]['typed_view']['native_sha256']='a'*64
    with pytest.raises(ValueError,match='native binding trace'):validate_bundle(bad,extraction)
    extraction['statements'][0]['qualifiers']={'approximate':True}
    row=resolve_relations(extraction,model=model)['relations'][0]
    assert row['typed_view']['normalization']['reason']=='unrepresented_statement_uncertainty'
    assert row['status']=='resolved'


def test_generic_attribute_is_enriched_only_through_native_review_and_alignment():
    extraction,proposal_model,_=fixture('$5 billion (USD)','Revenue was $5 billion (USD).')
    def model(request):
        if request['operation']=='phrase' and 'annual_revenue' not in request['messages'][1]['content']:
            return {'b':[[0,'has_property','forward']]}
        if request['operation']=='proposal':
            from knowledge_atlas.core.relations import TYPED_QUERY_QUESTION
            assert 'generic has_property' in request['messages'][0]['content']
            assert '- has_property ·' not in request['messages'][1]['content']
            assert 'q0: '+TYPED_QUERY_QUESTION in request['messages'][1]['content']
            from knowledge_atlas.core.typed_values import DECLARED_UNIT_GUIDANCE
            assert DECLARED_UNIT_GUIDANCE in request['messages'][0]['content']
            assert 'not a unit and scale in separate clauses' in request['messages'][0]['content']
            reply=proposal_model(request)
            reply['p'][0]['q']=[0]
            return reply
        return proposal_model(request)
    result=resolve_relations(extraction,model=model)
    row=result['relations'][0]
    assert row['status']=='resolved' and row['type_id']=='annual_revenue'
    assert row['typed_view']['normalization']['value']['decimal']=='5000'
    assert row['typed_refinement']['original_native_binding']['key']=='has_property'
    assert result['catalog'][-1]['native_proposal']['questions']==[0]


def test_generic_attribute_survives_failed_or_human_typed_refinement():
    from knowledge_atlas.core.relations import human_decision
    extraction,proposal_model,_=fixture()
    def model(request):
        if request['operation']=='phrase':return {'b':[[0,'has_property','forward']]}
        if request['operation']=='review_extension':return {'decision':'human','uncertain':True,'reason':'Unit needs review','question':'Confirm unit'}
        return proposal_model(request)
    bundle=resolve_relations(extraction,model=model);row=bundle['relations'][0]
    assert row['status']=='resolved' and row['type_id']=='has_property' and 'typed_view' not in row
    assert row['typed_refinement']['status']=='needs_human'
    rejected=human_decision(bundle,extraction,row['typed_refinement']['decision_id'],action='reject',actor='Fixture',reason='Keep raw')
    assert rejected['relations'][0]['status']=='resolved' and rejected['relations'][0]['type_id']=='has_property'
    assert rejected['relations'][0]['typed_refinement']['status']=='rejected'


def test_optional_typed_refinement_transport_error_leaves_raw_valid():
    extraction,_,_=fixture()
    def model(req):
        if req['operation']=='phrase':return {'b':[[0,'has_property','forward']]}
        raise RuntimeError('optional proposal unavailable')
    result=resolve_relations(extraction,model=model)
    assert result['relations'][0]['status']=='resolved' and result['relations'][0]['type_id']=='has_property'
    assert result['model_calls'][-1]['optional_refinement'] and result['model_calls'][-1]['error']


def test_overlapping_typed_proposals_do_not_replace_pending_question():
    from knowledge_atlas.core.relations import human_decision
    extraction,proposal_model,_=fixture()
    def model(req):
        if req['operation']=='phrase':return {'b':[[0,'has_property','forward']]}
        if req['operation']=='proposal':
            response=proposal_model(req);second={**response['p'][0],'key':'fiscal_revenue','label':'Fiscal revenue'}
            response['p'].append(second);return response
        return {'decision':'human','uncertain':True,'reason':'Review needed','question':'Confirm'}
    bundle=resolve_relations(extraction,model=model)
    assert len(bundle['decisions'])==1
    row=bundle['relations'][0];assert row['typed_refinement']['decision_id']==bundle['decisions'][0]['id']
    assert row['typed_refinement']['status']=='needs_human'
    rejected=human_decision(bundle,extraction,bundle['decisions'][0]['id'],action='reject',actor='Fixture',reason='Keep raw')
    assert rejected['relations'][0]['type_id']=='has_property'


def test_unqualified_refinement_attempt_is_retained_and_verified_but_not_projected():
    extraction,proposal_model,_=fixture('€30 million','Revenue was €30 million.')
    def model(request):
        if request['operation']=='phrase' and 'annual_revenue' not in request['messages'][1]['content']:
            return {'b':[[0,'has_property','forward']]}
        return proposal_model(request)
    bundle=resolve_relations(extraction,model=model);row=bundle['relations'][0]
    assert row['type_id']=='has_property' and 'typed_view' not in row
    assert row['typed_refinement']['attempt']['view']['normalization']['reason']=='native_rejected'
    assert row['typed_refinement']['status']=='unqualified'
    validate_bundle(bundle,extraction)
    bad=copy.deepcopy(bundle);bad['relations'][0]['typed_refinement']['attempt']['view']['normalization']['raw']='500'
    with pytest.raises(ValueError,match='typed'):validate_bundle(bad,extraction)


@pytest.mark.parametrize('human',[False,True])
def test_typed_refinement_reuse_of_untyped_specific_type_preserves_generic_raw(human):
    from knowledge_atlas.core.relations import core_catalog,human_decision
    extraction,proposal_model,_=fixture()
    definition={'id':'raw_revenue','kind':'attribute','definition':'Raw revenue description',
                'subject_role':'bearer','object_role':'raw text'}
    previous={'catalog':core_catalog()+[{**definition,'origin':'automatic','decision_id':'prior'}],
              'decisions':[{'id':'prior','proposal':definition,'review':{'decision':'accept','uncertain':False,
                  'reason':'Reviewed raw semantics','sign_neutral':True,'why_existing_insufficient':'Raw specialization'}}]}
    count=0
    def model(request):
        nonlocal count
        if request['operation']=='phrase':
            count+=1;return {'b':[[0,'has_property' if count==1 else 'raw_revenue','forward']]}
        if request['operation']=='review_extension':
            return {'decision':'human' if human else 'reuse','uncertain':human,'reason':'Keep raw',
                    'question':'Use the existing raw type?','type_id':'raw_revenue','meaning_preserved':True}
        return proposal_model(request)
    bundle=resolve_relations(extraction,model=model,previous=previous)
    if human:
        bundle=human_decision(bundle,extraction,bundle['relations'][0]['typed_refinement']['decision_id'],
                action='reuse',actor='Fixture',reason='Keep raw semantics',type_id='raw_revenue',model=lambda req:{'b':[[0,'raw_revenue','forward']]})
    row=bundle['relations'][0]
    assert row['status']=='resolved' and row['type_id']=='has_property' and 'typed_view' not in row
    assert row['typed_refinement']['status']=='reused_raw'


def test_two_native_existing_alternatives_preserve_first_qualified_binding():
    extraction,model,_=fixture()
    first=resolve_relations(extraction,model=model)
    from knowledge_atlas.core.relations import digest
    second=copy.deepcopy(first['catalog'][-1]);second['id']='quarterly_revenue';second['decision_id']='second';second['native_proposal']['key']='quarterly_revenue'
    proposal={k:v for k,v in second.items() if k not in ('origin','decision_id')}
    previous=copy.deepcopy(first);previous['catalog'].append(second);previous['decisions'].append({'id':'second','proposal':proposal,
        'review':{'decision':'accept','uncertain':False,'reason':'Independent test definition','sign_neutral':True,'why_existing_insufficient':'Different type','declared_unit':'USD million'}})
    calls=[]
    def answer(req):
        if req['operation']=='proposal':return {'p':[],'existing':[{'key':'annual_revenue','dir':'forward','s':[0],'k':[]},{'key':'quarterly_revenue','dir':'forward','s':[0],'k':[]}]}
        calls.append(req);return {'b':[[0,'has_property' if len(calls)==1 else 'annual_revenue' if len(calls)==2 else 'quarterly_revenue','forward']]}
    bundle=resolve_relations(extraction,model=answer,previous=previous);row=bundle['relations'][0]
    assert row['type_id']=='annual_revenue' and len(calls)==2
    assert row['typed_refinement']['decision_id']==first['catalog'][-1]['decision_id']
