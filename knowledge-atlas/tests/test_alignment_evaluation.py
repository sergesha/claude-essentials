"""Signed phrase choices through the native parser and Atlas projection."""
import json
import os
import copy

import pytest

from knowledge_atlas.core import relations
from knowledge_atlas.core.graph_stage import records_for

pytestmark = pytest.mark.skipif(not os.environ.get('POC9_EXTRACT_BIN'),
                                reason='requires the pinned Utopia parser')


def claim(phrase='does not support'):
    return dict(subject='Report', phrase=phrase, object='Claim', value=None,
                quote=f'Report {phrase} Claim if dry.', qualifiers=[['condition', 'dry']],
                when='2025', ended='2026')


def graph(extraction, bundle):
    return records_for(dict(manifest=dict(package_id='fixture', recorded_at='2026-11-13T00:00:00Z',
                                          status='candidate'),
                            wiki=dict(sources=[], pages=[], references=[]), sources={},
                            extraction=extraction, relations=bundle), 'a' * 40)


def test_opposing_signs_survive_reverse_binding_and_projection():
    statements = [
        dict(claim(), subject='A', object='B', phrase='supplies', quote='A supplies B if dry.'),
        dict(claim(), subject='B', object='A', phrase='is not supplied by',
             quote='B is not supplied by A if dry.'),
    ]
    extraction = {'passage_version': 1, 'statements': statements, 'entities': []}
    votes = {'b': [[0, 'positive:supplies', 'forward'], [1, 'negative:supplies', 'reverse']]}
    result = relations.resolve_relations(extraction, model=lambda _: votes)
    assert [(r.get('type_id'), r.get('polarity'), r['subject'], r['object'])
            for r in result['relations']] == [
        ('supplies', 'positive', 'A', 'B'), ('supplies', 'negative', 'A', 'B')]
    assert len(result['model_calls']) == 1
    records = graph(extraction, result)
    assert 'negative:supplies' not in json.dumps(records)
    projected = [json.loads(d['payload']) for d in records if d['kind'] == 'relation']
    assert {(d['polarity'], d['quote']) for d in projected} == {
        ('positive', 'A supplies B if dry.'), ('negative', 'B is not supplied by A if dry.')}
    for row in projected:
        assert (row['when'], row['ended'], row['qualifiers']) == ('2025', '2026', [['condition','dry']])
    for change in ({'polarity':'positive'}, {'subject':'B'}, {'quote':'unrelated'}):
        altered = copy.deepcopy(result)
        altered['relations'][1].update(change)
        with pytest.raises(ValueError):
            relations.validate_bundle(altered, extraction)


@pytest.mark.parametrize('bad', [
    [{'id':0, 'key':'negative:supports', 'property':'positive:supports', 'direction':'forward'}],
    [[0,['positive:supports','forward'],'reverse']], [[0,'negative:support-s','forward']],
    [], [[0, 'supports', 'forward']], [[1, 'negative:supports', 'forward']],
    [[0, 'negative:uses', 'forward']], [[0, 'negative:supports', 'bad']],
    [[0, 'negative:supports', 'forward'], [0, 'positive:supports', 'forward']],
    [[0, 'negative:supports', 'forward']] * 2,
])
def test_invalid_or_unsigned_vote_cannot_create_a_fact(bad):
    result = relations.resolve_relations({'statements':[claim()]}, model=lambda _: {'b':bad},
                                         candidate_selector=lambda *_: {0:['supports']})
    row, = result['relations']
    assert row['status'] == 'unresolved' and row['quote'] == claim()['quote']
    assert result['model_calls'][0]['incomplete']


def test_signed_fallback_and_cache_reparse():
    raw = {'statements':[claim()]}
    votes = iter([{'b':[[0,None,None]]}, {'b':[[0,'negative:supports','forward']]}])
    args = dict(candidate_selector=lambda *_: {0:['uses']}, model_profile={'model':'fixture'})
    bundle = relations.resolve_relations(raw, model=lambda r:next(votes) if r['operation']=='phrase' else {'p':[],'existing':[]}, **args)
    assert bundle['candidate_selection']['fallback_indices'] == [0]
    assert bundle['relations'][0]['polarity'] == 'negative'
    assert len(bundle['model_calls']) == 2
    bundle['model_calls'][1]['parsed']['choices'][0]['key'] = 'positive:supports'
    cached = relations.resolve_relations(raw, model=lambda _:pytest.fail('cache missed'),
                                         previous=bundle, **args)
    assert cached['relations'][0]['polarity'] == 'negative'
    assert all(call['reused'] for call in cached['model_calls'])


@pytest.mark.parametrize('phrase,literal', [
    ('did not establish',False), ('did not perform',False), ('did not perform',True),
    ('might not support',False), ('was prohibited from establishing',False)])
def test_no_exact_choice_preserves_evidence(phrase,literal):
    row = claim(phrase)
    if literal:
        row.update(value=row['object'], object=None)
    def model(request):
        if request['operation']=='phrase':
            return {'b':[[0,None,None]]}
        return {'p':[], 'existing':[]}
    result = relations.resolve_relations({'statements':[row]}, model=model)
    saved, = result['relations']
    assert saved['status']=='unresolved' and 'polarity' not in saved
    assert all(saved[k]==v for k,v in row.items())


@pytest.mark.parametrize('phrase,mood', [
    ('can support','ability'), ('may support','permission'), ('may support','possibility'),
    ('need not support','no duty'), ('must not support','prohibition')])
def test_qualified_preservation(phrase, mood):
    statement = dict(claim(phrase), qualifiers=[['mood',mood]])
    extraction = {'passage_version': 1, 'statements':[statement], 'entities':[]}
    result = relations.resolve_relations(extraction, model=lambda _:pytest.fail('mood reached alignment'))
    row = result['relations'][0]
    assert row['status'] == 'unresolved'
    assert all(row[k] == v for k,v in statement.items())
    records = graph(extraction, result)
    assert not any(d['kind']=='relation' for d in records)
    record, = [d for d in records if d['kind']=='statement']
    assert json.loads(record['payload']) == dict(statement, modality=[mood])
    assert record['status'] == 'candidate'


def test_retained_vote_cannot_reverse_a_sign():
    extraction = {'statements':[claim()]}
    bundle = relations.resolve_relations(extraction, model=lambda _: {'b':[[0,'negative:supports','forward']]})
    bundle['model_calls'][0]['response']['b'][0][1] = 'positive:supports'
    with pytest.raises(ValueError):
        relations.validate_bundle(bundle, extraction)
