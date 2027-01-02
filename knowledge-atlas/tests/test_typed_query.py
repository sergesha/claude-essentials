"""Typed retrieval policy and native query contract (transport doubles only here)."""
import pytest
from knowledge_atlas.core.typed_query import validate_normalized_filter,native_normalized_query,normalized_matches
from knowledge_atlas.core.graph_stage import GraphStage
from knowledge_atlas.core.reader import AtlasReader
from knowledge_atlas.api_models import parse_request

SCOPE='12345678-1234-1234-1234-123456789abc:income:'+'a'*64
SPEC={'type_scope':SCOPE,'kind':'number','unit':'USD','scale_power':6,'ge':'100'}


def record(key,**fields):
    return {'@id':'Record/'+key,'key':key,'kind':'attribute','status':'accepted','links':[],
            'normalized_type_scope':SCOPE,'normalized_datatype':'number','normalized_unit':'USD',
            'normalized_scale':'6','normalized_uncertainty':'exact','normalized_number':'125.25',**fields}


@pytest.mark.parametrize('change',[{'type_scope':'income'},{'unit':'kg/day'},{'scale_power':None},{'ge':100},
    {'ge':'NaN'},{'eq':'5'},{'kind':'calendar'},{'precision':'month'}])
def test_predicate_rejects_unsupported_or_ambiguous_input(change):
    with pytest.raises(ValueError):validate_normalized_filter({**SPEC,**change})


def test_number_predicate_and_native_variable_binding():
    spec=validate_normalized_filter(SPEC)
    assert normalized_matches(record('a'),spec)
    for change in ({'normalized_type_scope':SCOPE.replace('income','expense')},{'normalized_scale':'9'},
                   {'normalized_unit':'EUR'},{'status':'candidate'},{'normalized_uncertainty':'approximate'}, {'normalized_number':'90'}):
        assert not normalized_matches(record('b',**change),spec)
    body=native_normalized_query(spec)
    assert 'BigFloat!' in body['query'] and '100' in body['variables'].values() and SCOPE not in body['query']
    req=parse_request('search',{'payload':{'normalized_filter':SPEC}})
    assert req.payload['normalized_filter']==SPEC


def test_calendar_instant_and_text_precision():
    month=validate_normalized_filter({'type_scope':SCOPE,'kind':'calendar','precision':'month','ge':'2020-01','lt':'2021-01'})
    assert normalized_matches(record('m',normalized_datatype='date',normalized_precision='month',normalized_date_text='2020-09'),month)
    assert not normalized_matches(record('m',normalized_datatype='date',normalized_precision='day',normalized_date_text='2020-09-01'),month)
    instant=validate_normalized_filter({'type_scope':SCOPE,'kind':'instant','precision':'second','eq':'2025-09-30T14:32:21+02:00'})
    assert instant['eq']=='2025-09-30T12:32:21+00:00'
    assert normalized_matches(record('i',normalized_datatype='date',normalized_precision='second',normalized_instant=instant['eq']),instant)
    with pytest.raises(ValueError):validate_normalized_filter({'type_scope':SCOPE,'kind':'instant','precision':'second','eq':'2025-09-30T14:32:21'})


def test_graphql_transport_checks_selected_commit_even_on_http_200(monkeypatch):
    graph=GraphStage('http://127.0.0.1:1','admin/fixture','fixture')
    spec=validate_normalized_filter(SPEC)
    for header,body in [('commit:c',{'errors':[{'message':'bad'}]}),('commit:other',{'data':{'Record':[{'key':'a'}]}})]:
        monkeypatch.setattr(graph,'call',lambda *a:{'headers':{'terminusdb-data-version':header},'body':body})
        with pytest.raises(ValueError): graph.normalized_keys('c',spec)
    monkeypatch.setattr(graph,'call',lambda *a:{'headers':{'terminusdb-data-version':'commit:c'},'body':{'data':{'Record':[{'key':'a'}]}}})
    assert graph.normalized_keys('c',spec)=={'Record/a'}


def test_typed_only_search_intersects_policy_and_native_result_before_returning():
    reader=AtlasReader.__new__(AtlasReader)
    reader.publication='p';reader.receipt={'graph_commit':'c','acceptance_kind':'synthetic'}
    reader.records={r['@id']:r for r in [record('a'),record('b'),record('c',normalized_unit='EUR')]}
    reader.serving={'grounds': [], 'chunks': []}
    reader.policy=lambda:{'Record/a','Record/c'}
    class Native:
        def normalized_keys(self,commit,spec):
            assert commit=='c';return {'Record/a','Record/b'}
    reader.graph=Native()
    result=reader.search(normalized_filter=SPEC)
    assert result['score_type']=='typed_filter' and [h['record']['@id'] for h in result['hits']]==['Record/a']
    result=reader.search(normalized_filter=SPEC,eligible=['Record/c'])
    assert result['status']=='no_matches' and not result['hits']
    reader.graph.normalized_keys=lambda *a:{'Record/a'} # incomplete native result is not a fallback
    assert reader.search(normalized_filter=SPEC)['status']=='technical_error'


def test_invalid_zone_offset_is_not_normalized_into_different_bound():
    with pytest.raises(ValueError,match='timezone offset'):
        validate_normalized_filter({'type_scope':SCOPE,'kind':'instant','precision':'second','eq':'2025-09-30T14:32:21+01:99'})


def test_native_graph_json_preserves_exact_decimal_readback():
    from knowledge_atlas.core.graph_stage import decode_graph_json
    from knowledge_atlas.core.native_projection import canonical_record
    body=decode_graph_json('[{"@id":"Record/a","links":[],"normalized_number":0.10000000000000001,"other_float":0.1}]')
    assert body[0]['normalized_number']=='0.10000000000000001' and body[0]['other_float']==0.1
    assert canonical_record(body[0])['normalized_number']!='0.1'
