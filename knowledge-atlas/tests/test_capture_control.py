"""Control durability and transition checks against real Git refs."""
from dataclasses import replace
import hashlib
import json
import shutil
import uuid

import pytest

from knowledge_atlas.actions.decisions import decide_candidate, reconcile_decision
from knowledge_atlas.contracts import AtlasError
from knowledge_atlas.core import capture_control as control
from knowledge_atlas.core.capture_admission import admission_status
from knowledge_atlas.core.git_store import GitStore, git
from knowledge_atlas.core.knowledge import propose_records
from knowledge_atlas.core.publication import Publications
from knowledge_atlas.core.source_pipeline import assemble_sources
from test_connector_capture import batch, event
from test_decisions import context_for, projection

TIME = '2026-11-13T00:00:00Z'


@pytest.fixture
def project(tmp_path):
    store = GitStore(tmp_path / 'store')
    first = store.snapshot({'sources': [], 'pages': [], 'references': []}, {'statements': []}, {}, recorded_at=TIME)
    return store, first['package_id'], first['commit']


def deliver(project, *batches):
    store, identity, selected = project
    def bind(delivery):
        result = delivery.result
        request = replace(result.request, project_id=identity, content_commit=selected)
        return replace(delivery, result=replace(result, request=request))
    return assemble_sources(store.read(selected), [], [], [bind(b) for b in batches],
                            project_id=identity, selected=selected, recorded_at=TIME,
                            evidence=store.base / str(uuid.uuid4()), store=store)


def candidate(project, events):
    prepared = deliver(project, batch('a', events, next='2'))
    store, _, _ = project
    wiki = {'sources': list(prepared.source_records), 'pages': [], 'references': []}
    return store.snapshot(wiki, {'statements': []}, {}, recorded_at=TIME, source_set=prepared.source_set)['commit']


@pytest.mark.parametrize('reverse', [True, False])
def test_atomic_multi_route_dispute_before_failure_reporting(project, reverse, monkeypatch):
    store, identity, selected = project
    first = candidate(project, [event()])
    project = store, identity, first
    variants = [event(revision='2'), event(revision='2', logical='other', raw=b'other')]
    deliveries = [batch('a', variants[::-1] if reverse else variants, previous='2', next='3'),
                  batch('b', [event(revision='4'), event(revision='4', raw=b'other')])]
    original = control._write
    calls = []
    def fail(*args):
        calls.append(args[-1])
        raise OSError('failed before control commit')
    with monkeypatch.context() as patch:
        patch.setattr(control, '_write', fail)
        with pytest.raises(OSError, match='before control'):
            deliver(project, *deliveries)
    assert set(calls[0]['routes']) == {'a', 'b'}
    assert control.read_control(store.root, identity)[1]['routes'] == {}

    def crash(*args):
        original(*args)
        raise OSError('lost acknowledgement')
    with monkeypatch.context() as patch:
        patch.setattr(control, '_write', crash)
        with pytest.raises(OSError, match='acknowledgement'):
            deliver(project, *deliveries)
    git(store.root, 'gc', '--prune=now')
    _, state = control.read_control(store.root, identity)
    assert control.floors_for(state, 'a', 'a') == {'item': 2}
    assert control.floors_for(state, 'b', 'b') == {'item': 4}
    for variant in variants:
        with pytest.raises(AtlasError, match='capture_unresolved'):
            deliver(project, batch('a', [variant], previous='2', next='3'))
        assert store.read(first)['source_capture']['checkpoints'] == {'a': '2'}
    assert deliver(project, batch('a', [event(revision='3')], previous='2', next='3')).source_set.checkpoints['a'] == '3'


def test_stale_update_and_compatible_copy_merge(project, tmp_path, monkeypatch):
    store, identity, _ = project
    original = control._write
    def race(*args):
        monkeypatch.setattr(control, '_write', original)
        control.record_disputes(store.root, identity, {('r', 'docs'): {'item': 5}})
        return original(*args)
    monkeypatch.setattr(control, '_write', race)
    _, state = control.record_disputes(store.root, identity, {('r', 'docs'): {'item': 2, 'x': 3}})
    assert control.floors_for(state, 'r', 'docs') == {'item': 5, 'x': 3}
    for binding in [('r', 'other'), ('renamed', 'docs')]:
        with pytest.raises(AtlasError, match='capture_restricted'):
            control.floors_for(state, *binding)
    assert not control.floors_for(state, 'unrelated', 'other')
    copy = tmp_path / 'copy'
    shutil.copytree(store.base, copy)
    control.record_disputes(copy / 'atlas', identity, {('r', 'docs'): {'item': 7}})
    control.record_disputes(store.root, identity, {('r', 'docs'): {'x': 8}})
    control.recover_control(store.base, newer=copy, actor='Operator', reason='Continuing project')
    _, state = control.read_control(store.root, identity)
    assert control.floors_for(state, 'r', 'docs') == {'item': 7, 'x': 8}


def test_missing_unknown_legacy_and_interrupted_migration(project, monkeypatch):
    store, identity, _ = project
    assert control.read_control(store.root, identity)[1]['known']
    git(store.root, 'update-ref', '-d', control.CONTROL)
    with pytest.raises(AtlasError, match='capture_restricted'):
        deliver(project, batch('a', []))
    directory = store.base / 'capture-disputes'
    directory.mkdir()
    def key(route):
        return hashlib.sha256(json.dumps([identity, route, route]).encode()).hexdigest()
    for route in 'ab':
        (directory / (key(route) + '.json')).write_text('{"item":2}')
    original = control._write
    def fail(*args):
        original(*args)
        raise OSError('interrupted')
    with monkeypatch.context() as patch:
        patch.setattr(control, '_write', fail)
        with pytest.raises(OSError):
            control.migrate(store.root, identity, [('a', 'a')])
    migrated = control.migrate(store.root, identity, [('a', 'a')])
    assert migrated == control.migrate(store.root, identity)
    assert migrated[1]['legacy'] == {key('b'): {'item': 2}}
    assert len(list(directory.iterdir())) == 2
    with pytest.raises(ValueError, match='unmapped'):
        control.recover_control(store.base, actor='Operator', reason='Legacy recovery')
    control.recover_control(store.base, actor='Operator', reason='Verified history', bindings=[('b', 'b')])
    _, state = control.migrate(store.root, identity)
    assert state['rebaseline']['actor'] == 'Operator'
    for route in 'ab':
        assert control.floors_for(state, route, route) == {'item': 2}


@pytest.mark.parametrize('events', [[], [event(revision='2')]])
def test_late_dispute_blocks_review_revision_resume_and_final_cas(project, monkeypatch, tmp_path, events):
    store, identity, _ = project
    proposed = candidate(project, events)
    context = context_for(tmp_path, store, proposed, 'accept')
    def racing_build(_, content):
        control.record_disputes(store.root, identity, {('a', 'a'): {'item': 2}})
        return projection(content)
    monkeypatch.setattr('knowledge_atlas.actions.decisions.build_projection', racing_build)
    result = decide_candidate(context)
    assert result.data['status'] == 'accepted_pending_publication'
    assert result.data['publication_error']['code'] == 'capture_unresolved'
    monkeypatch.setattr('knowledge_atlas.actions.decisions.build_projection', lambda *_: pytest.fail('unsafe build'))
    resumed = reconcile_decision(replace(context, previous_evidence=context.evidence))
    assert resumed.data['publication_error']['code'] == 'capture_unresolved'
    with pytest.raises(AtlasError, match='capture_unresolved'):
        decide_candidate(context_for(tmp_path, store, proposed, 'accept'))
    with pytest.raises(AtlasError, match='capture_unresolved'):
        propose_records(store, proposed, [], actor='A', method='Manual', reason='Test', recorded_at=TIME)
    with pytest.raises(AtlasError, match='capture_unresolved'):
        deliver((store, identity, proposed))
    assert Publications(store).ready() is None


def test_published_history_is_readable_and_unrelated_review_allowed(project, monkeypatch, tmp_path):
    store, identity, _ = project
    proposed = candidate(project, [event()])
    context = context_for(tmp_path, store, proposed, 'accept')
    monkeypatch.setattr('knowledge_atlas.actions.decisions.build_projection', lambda _, oid: projection(oid))
    first = decide_candidate(context)
    assert first.publication
    control.record_disputes(store.root, identity, {('a', 'a'): {'item': 1}})
    assert admission_status(store, identity, first.publication)['disputed_current']
    content = first.data['accepted_content']
    assert Publications(store).publish(content, lambda _: pytest.fail('republished')) == first.publication
    control.record_disputes(store.root, identity, {('a', 'a'): {'item': 2}})
    revised = propose_records(store, content, [], actor='A', method='Manual', reason='Test',
                              recorded_at=TIME, base_publication=first.publication)
    next_result = decide_candidate(context_for(tmp_path, store, revised, 'accept', first.publication))
    assert next_result.publication and next_result.publication != first.publication
    assert reconcile_decision(context).publication == first.publication
    assert Publications(store).read(first.publication)['content_commit'] == content


def test_bound_conflict_survives_independent_invalid_route(project):
    store, identity, _ = project
    first = candidate(project, [])
    project = store, identity, first
    # The empty completed checkpoint retains the original route identity.
    bad = batch('a', [], previous='2', next='3')
    bad = replace(bad, result=replace(bad.result, request=replace(bad.result.request, configured_route_ref='other')))
    variants = [event(revision='2', raw=x) for x in (b'A', b'B')]
    with pytest.raises(AtlasError, match='invalid_request'):
        deliver(project, batch('x', variants, next='2'), bad)
    with pytest.raises(AtlasError, match='capture_unresolved'):
        deliver(project, batch('x', variants[:1], next='2'))
    assert store.read(first)['source_capture']['checkpoints'] == {'a': '2'}
