"""Native raw capture and pure selected-state reconciliation."""
import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from knowledge_atlas.core.connector_capture import CaptureBatch, capture_route, reconcile_capture
from knowledge_atlas.core.source_intake import CaptureEvent, CaptureRequest, CaptureResult, SourceAsset

BASE = 'a' * 40


def batch(route, events, *, previous=None, next='1', complete=True):
    request = CaptureRequest(route, 'custom-mcp', route, 'project', BASE, previous, None, None)
    return CaptureBatch(CaptureResult(request, f'{route}-{next}', complete, next, tuple(events)),
                        b'native batch ' + route.encode() + next.encode())


def event(item='item', revision='1', logical='shared', raw=b'fact', *, operation='upsert', temporal=None):
    asset = None if operation == 'tombstone' else SourceAsset(logical, 'fact.txt', 'text/plain', raw, temporal or {})
    return CaptureEvent(item, revision, logical, operation, {'item_id':item}, asset,
                        json.dumps([item, revision, logical, operation]).encode())


def carry(state):
    return dict(routes=json.loads(json.dumps(state.routes)), checkpoints=dict(state.checkpoints),
                raw_assets=dict(state.raw_assets))


def test_equal_routes_deduplicate_and_explicit_tombstones_only_remove_last_support():
    initial = reconcile_capture([batch('a', [event()]), batch('b', [event()])])
    assert [asset.source_id for asset in initial.sources] == ['shared']
    assert len(initial.routes) == 2
    assert len(initial.raw_assets) >= 3
    one = reconcile_capture([batch('a', [event(revision='2', operation='tombstone')], previous='1', next='2')], **carry(initial))
    assert [asset.raw for asset in one.sources] == [b'fact']
    assert not one.withdrawn_source_ids
    final = reconcile_capture([batch('b', [event(revision='2', operation='tombstone')], previous='1', next='2')], **carry(one))
    assert not final.sources
    assert final.withdrawn_source_ids == ('shared',)
    assert len(final.routes) == 2


@pytest.mark.parametrize('second', [event(raw=b'different'), event(temporal={'valid_to':'2026-01-01'})])
def test_divergent_routes_are_visible_unresolved_not_arbitrary_winner(second):
    # Absent temporal value cannot be established as compatible with a bound.
    state = reconcile_capture([batch('a', [event()]), batch('b', [second])])
    assert not state.sources
    assert state.unresolved_source_ids == ('shared',)
    assert any(row['status'] == 'divergent' for row in state.decisions)
    assert reconcile_capture([], **carry(state)).unresolved_source_ids == ('shared',)


def test_partial_feed_preserves_previous_items_and_checkpoint_until_complete():
    initial = reconcile_capture([batch('a', [event(), event('other', logical='other')])])
    partial = reconcile_capture([batch('a', [event(revision='2', operation='tombstone')], previous='1', next='2', complete=False)], **carry(initial))
    assert {a.source_id for a in partial.sources} == {'shared', 'other'}
    assert partial.checkpoints == {'a':'1'}
    assert len(partial.raw_assets) > len(initial.raw_assets)
    complete = reconcile_capture([batch('a', [event(revision='2', operation='tombstone')], previous='1', next='2')], **carry(partial))
    assert [a.source_id for a in complete.sources] == ['other']


def test_duplicate_and_out_of_order_revision_are_distinct():
    initial = reconcile_capture([batch('a', [event(revision='2')], next='2')])
    duplicate = reconcile_capture([batch('a', [event(revision='2')], previous='2', next='2')], **carry(initial))
    assert duplicate.routes == initial.routes
    assert duplicate.raw_assets == initial.raw_assets
    stale = reconcile_capture([batch('a', [event(revision='1', raw=b'stale')], previous='2', next='3')], **carry(initial))
    assert stale.checkpoints == initial.checkpoints
    assert stale.unresolved_source_ids == ('shared',)
    assert not stale.sources
    assert any(row['status'] == 'revision_conflict' for row in stale.decisions)


def git(repo, *args):
    return subprocess.check_output(['git','-C',str(repo),*args]).decode().strip()


def request(kind, route='r', previous=None, revision=None):
    return CaptureRequest(route, kind, route, 'project', BASE, previous, revision, None)


DIST = Path(os.environ.get('ATLAS_TEST_OPENWIKI_DIST', '/nonexistent'))


@pytest.mark.skipif(not (DIST / 'connectors/registry.js').is_file(), reason='qualified native OpenWiki dist required')
def test_actual_native_git_manifest_and_pinned_blob_rename_tombstone(tmp_path):
    repo = tmp_path / 'repo'; repo.mkdir()
    git(repo, 'init'); git(repo, 'config','user.name','fixture'); git(repo, 'config','user.email','fixture@example.invalid')
    (repo/'docs').mkdir(); (repo/'docs'/'old.txt').write_bytes(b'pinned fact\r\n')
    git(repo,'add','.'); git(repo,'commit','-m','initial')
    first = git(repo,'rev-parse','HEAD')
    git(repo,'mv','docs/old.txt','docs/new.txt'); git(repo,'commit','-m','rename')
    second = git(repo,'rev-parse','HEAD')
    (repo/'docs'/'new.txt').write_bytes(b'uncommitted different bytes')
    config = {'connector_kind':'git-repo','configured_route_ref':'r','repository_id':'repo','repo_path':str(repo)}
    workspace = tmp_path/'capture'; workspace.mkdir()
    captured = capture_route(request('git-repo',revision=first), config, openwiki_dist=DIST, workspace=workspace)
    envelope = json.loads(captured.raw_envelope)
    assert envelope['repos'][0]['head'] == first
    assert captured.result.events[0].asset.raw == b'pinned fact\r\n'
    first_state = reconcile_capture([captured])
    second_capture = capture_route(request('git-repo', previous=first,revision=second), config,
                                   openwiki_dist=DIST, workspace=workspace, previous_routes=first_state.routes)
    assert second_capture.result.events[0].operation == 'rename'
    state = reconcile_capture([second_capture], **carry(first_state))
    assert state.sources[0].source_id == first_state.sources[0].source_id
    assert state.routes[0]['locator']['path'] == 'docs/new.txt'
    assert state.sources[0].raw == b'pinned fact\r\n'
    assert (repo/'docs'/'new.txt').read_bytes() == b'uncommitted different bytes'
    assert not list(workspace.rglob('wiki/*.md'))
    git(repo,'rm','-f','docs/new.txt'); git(repo,'commit','-m','remove')
    third = git(repo,'rev-parse','HEAD')
    withdrawn = reconcile_capture([capture_route(request('git-repo', previous=second,revision=third), config,
                                     openwiki_dist=DIST, workspace=workspace, previous_routes=state.routes)], **carry(state))
    assert not withdrawn.sources
    assert withdrawn.withdrawn_source_ids == (state.sources[0].source_id,)


@pytest.mark.skipif(not (DIST / 'connectors/registry.js').is_file(), reason='qualified native OpenWiki dist required')
def test_actual_native_custom_mcp_uses_raw_only_configured_read(tmp_path):
    provider = tmp_path/'fixture.py'
    provider.write_text("""import json, sys
for line in sys.stdin:
    q=json.loads(line)
    if 'id' not in q: continue
    if q['method']=='initialize':
        result={'protocolVersion':q['params']['protocolVersion'],'capabilities':{'tools':{}},'serverInfo':{'name':'fixture','version':'1'}}
    elif q['method']=='tools/call' and q['params']['name']=='list_documents':
        page={'previous_checkpoint':None,'next_checkpoint':'1','complete':True,'events':[{'item_id':'document','revision':'1','logical_source_id':'shared','operation':'upsert','locator':{'document':'document'},'name':'doc.txt','media_type':'text/plain','original_b64':'ZmFjdA=='}]}
        result={'content':[{'type':'text','text':json.dumps(page)}]}
    else: raise RuntimeError(q)
    print(json.dumps({'jsonrpc':'2.0','id':q['id'],'result':result}),flush=True)
""")
    config={'connector_kind':'custom-mcp','configured_route_ref':'r','revision_order':'integer',
            'connector_config':{'enabled':True,'mode':'mcp-stdio','transport':{'type':'stdio','command':sys.executable,'args':[str(provider)]},
                                'readOnlyOperations':[{'type':'tool','name':'list_documents','args':{}}]}}
    workspace=tmp_path/'capture';workspace.mkdir()
    captured = capture_route(request('custom-mcp'),config,openwiki_dist=DIST,workspace=workspace)
    assert json.loads(captured.raw_envelope)['operations'][0]['name'] == 'list_documents'
    state = reconcile_capture([captured])
    assert state.sources[0].raw == b'fact'
    assert state.checkpoints == {'r':'1'}
    assert not list(workspace.rglob('wiki/*.md'))


def test_conflicting_revision_remains_unresolved_on_replay_until_new_revision():
    initial = reconcile_capture([batch('a',[event(revision='2')],next='2')])
    conflict = reconcile_capture([batch('a',[event(revision='2',raw=b'changed')],previous='2',next='3')],**carry(initial))
    replay = reconcile_capture([batch('a',[event(revision='2')],previous='2',next='2')],**carry(conflict))
    assert replay.unresolved_source_ids == ('shared',)
    resolved = reconcile_capture([batch('a',[event(revision='3',raw=b'corrected')],previous='2',next='3')],**carry(replay))
    assert not resolved.unresolved_source_ids
    assert resolved.sources[0].raw == b'corrected'


def test_invalid_initial_revision_is_never_current_and_valid_redelivery_recovers():
    malformed = reconcile_capture([batch('a',[event(revision='unknown')])])
    assert not malformed.sources and malformed.checkpoints == {}
    assert malformed.unresolved_source_ids == ('shared',)
    recovered = reconcile_capture([batch('a',[event(revision='1')])],**carry(malformed))
    assert [asset.raw for asset in recovered.sources] == [b'fact']


def test_ambiguous_cursor_transition_does_not_admit_changed_items():
    initial = reconcile_capture([batch('a',[event()])])
    changed = reconcile_capture([batch('a',[event(revision='2',raw=b'new')],previous='1',next='1')],**carry(initial))
    assert changed.checkpoints == initial.checkpoints
    assert changed.unresolved_source_ids == ('shared',)
    assert not changed.sources


@pytest.mark.skipif(not (DIST / 'connectors/registry.js').is_file(), reason='qualified native OpenWiki dist required')
def test_git_old_path_reintroduced_after_rename_gets_new_identity(tmp_path):
    repo=tmp_path/'repo';repo.mkdir()
    git(repo,'init');git(repo,'config','user.name','fixture');git(repo,'config','user.email','fixture@example.invalid')
    (repo/'old.txt').write_text('original')
    git(repo,'add','.');git(repo,'commit','-m','initial')
    first=git(repo,'rev-parse','HEAD')
    config={'connector_kind':'git-repo','configured_route_ref':'r','repository_id':'repo','repo_path':str(repo)}
    workspace=tmp_path/'capture';workspace.mkdir()
    one=reconcile_capture([capture_route(request('git-repo',revision=first),config,openwiki_dist=DIST,workspace=workspace)])
    git(repo,'mv','old.txt','new.txt');git(repo,'commit','-m','rename')
    second=git(repo,'rev-parse','HEAD')
    two=reconcile_capture([capture_route(request('git-repo',previous=first,revision=second),config,
                            openwiki_dist=DIST,workspace=workspace,previous_routes=one.routes)],**carry(one))
    (repo/'old.txt').write_text('separate source')
    git(repo,'add','.');git(repo,'commit','-m','add at obsolete path')
    third=git(repo,'rev-parse','HEAD')
    three=reconcile_capture([capture_route(request('git-repo',previous=second,revision=third),config,
                              openwiki_dist=DIST,workspace=workspace,previous_routes=two.routes)],**carry(two))
    assert len(three.sources)==2
    assert {s.raw for s in three.sources}=={b'original',b'separate source'}
    assert two.sources[0].source_id in {s.source_id for s in three.sources}


@pytest.mark.skipif(not (DIST / 'connectors/registry.js').is_file(), reason='qualified native OpenWiki dist required')
def test_git_code_config_and_extensionless_text_are_supported(tmp_path):
    repo=tmp_path/'repo';repo.mkdir()
    git(repo,'init');git(repo,'config','user.name','fixture');git(repo,'config','user.email','fixture@example.invalid')
    for path,text in [('Dockerfile','FROM scratch\n'),('README','Hello\n'),('service.ts','const x = 1;\n'),('module.py','value = 1\n'),('payload.json','{"x":1}\n'),('table.csv','x,y\n')]:
        (repo/path).write_text(text)
    (repo/'asset.bin').write_bytes(b'\x00\xff')
    git(repo,'add','.');git(repo,'commit','-m','sources')
    config={'connector_kind':'git-repo','configured_route_ref':'r','repository_id':'repo','repo_path':str(repo)}
    state=reconcile_capture([capture_route(request('git-repo'),config,openwiki_dist=DIST,workspace=tmp_path/'capture')])
    media={source.name:source.media_type for source in state.sources}
    assert media == {'Dockerfile':'text/plain','README':'text/plain','service.ts':'text/plain','module.py':'text/plain',
                     'payload.json':'application/json','table.csv':'text/csv','asset.bin':'application/octet-stream'}


@pytest.mark.skipif(not (DIST / 'connectors/registry.js').is_file(), reason='qualified native OpenWiki dist required')
def test_unrelated_git_history_is_unresolved_not_a_replacement(tmp_path):
    repo=tmp_path/'repo';repo.mkdir()
    git(repo,'init');git(repo,'config','user.name','fixture');git(repo,'config','user.email','fixture@example.invalid')
    (repo/'source.txt').write_text('original')
    git(repo,'add','.');git(repo,'commit','-m','initial')
    first=git(repo,'rev-parse','HEAD')
    config={'connector_kind':'git-repo','configured_route_ref':'r','repository_id':'repo','repo_path':str(repo)}
    workspace=tmp_path/'capture';workspace.mkdir()
    previous=reconcile_capture([capture_route(request('git-repo',revision=first),config,openwiki_dist=DIST,workspace=workspace)])
    git(repo,'checkout','--orphan','other')
    (repo/'source.txt').write_text('unrelated')
    git(repo,'add','.');git(repo,'commit','-m','unrelated root')
    other=git(repo,'rev-parse','HEAD')
    blocked=reconcile_capture([capture_route(request('git-repo',previous=first,revision=other),config,
                            openwiki_dist=DIST,workspace=workspace,previous_routes=previous.routes)],**carry(previous))
    assert blocked.unresolved_source_ids==(previous.sources[0].source_id,)
    assert blocked.checkpoints==previous.checkpoints
    assert not blocked.sources
    assert blocked.routes[0]['raw_sha256']==previous.routes[0]['raw_sha256']
    repaired=reconcile_capture([capture_route(request('git-repo',previous=first,revision=first),config,
                            openwiki_dist=DIST,workspace=workspace,previous_routes=blocked.routes)],**carry(blocked))
    assert [a.raw for a in repaired.sources]==[b'original']
    assert not repaired.unresolved_source_ids


def test_equal_effective_temporal_metadata_omitted_and_explicit_null():
    state=reconcile_capture([batch('a',[event()]),batch('b',[event(temporal={'valid_to':None})])])
    assert [x.source_id for x in state.sources]==['shared']
    assert not state.unresolved_source_ids


def test_batch_identity_includes_original_metadata_and_native_envelope():
    from knowledge_atlas.core.connector_capture import _make_batch
    req=request('custom-mcp',revision='1')
    a=_make_batch(req,b'one','1',[event()])
    b=_make_batch(req,b'two','1',[event()])
    c=_make_batch(req,b'one','1',[event(temporal={'valid_to':'2026-01-01'})])
    assert len({a.result.batch_id,b.result.batch_id,c.result.batch_id})==3


def test_complete_batch_requires_checkpoint():
    req=request('custom-mcp')
    with pytest.raises(ValueError,match='checkpoint'):
        CaptureBatch(CaptureResult(req,'batch',True,None,()),b'{}')


@pytest.mark.parametrize("prior", [None, "1"])
@pytest.mark.parametrize("body", [b"A", b"B"])
def test_disputed_new_revision_requires_strictly_newer_delivery(prior, body):
    state = carry(reconcile_capture([batch("a", [event()])])) if prior else {}
    dispute = [event(revision="2", raw=x) for x in (b"A", b"B")]
    blocked = reconcile_capture([batch("a", dispute, previous=prior, next="2")], **state)
    retry = reconcile_capture([batch("a", [event(revision="2", raw=body)],
                                    previous=prior, next="2")], **carry(blocked))
    assert retry.unresolved_source_ids == ("shared",)
    assert retry.checkpoints.get("a") == prior
    fixed = reconcile_capture([batch("a", [event(revision="3", raw=b"C")],
                                    previous=prior, next="3")], **carry(retry))
    assert [source.raw for source in fixed.sources] == [b"C"]


def test_disputed_identity_and_complete_recovery_delta():
    first = event(revision="2", raw=b"A")
    second = event(revision="2", logical="wrong", raw=b"B")
    conflict = reconcile_capture([batch("a", [first, second], next="2")])
    retry = reconcile_capture([batch("a", [first], next="2")], **carry(conflict))
    assert retry.checkpoints == {}
    correction = event(revision="3", raw=b"C")
    resolved = reconcile_capture([batch("a", [first, second, correction], next="3")], **carry(retry))
    assert [s.raw for s in resolved.sources] == [b"C"]
    assert resolved.checkpoints == {"a": "3"}


def test_unresolved_dispute_cannot_be_skipped_by_empty_delta():
    result = reconcile_capture([batch("a", [], next="2")], disputes={("a", "a"): {"item": 2}})
    assert result.checkpoints == {}
    assert result.decisions[0]["status"] == "revision_conflict"


@pytest.mark.parametrize('reverse', [False, True])
def test_rejected_identity_also_counts_as_revision_evidence(reverse):
    base = carry(reconcile_capture([batch('a', [event()])]))
    variants = [event(revision='2', raw=b'A'), event(revision='2', logical='other', raw=b'B')]
    blocked = reconcile_capture([batch('a', variants[::-1] if reverse else variants, previous='1', next='2')], **base)
    assert blocked.routes[0]['disputed_revision'] == '2'
    assert blocked.checkpoints == {'a': '1'}
    for variant in variants:
        retry = reconcile_capture([batch('a', [variant], previous='1', next='2')], **carry(blocked))
        assert retry.unresolved_source_ids and retry.checkpoints == {'a': '1'}


def test_replay_validates_per_item_order_before_suppression():
    base = carry(reconcile_capture([batch('a', [event()])]))
    def replay(events):
        return reconcile_capture([batch('a', events, previous='1', next='3')],
                                 disputes={('a', 'a'): {'item': 2}}, **base)
    one, two, three = [event(revision=r) for r in '123']
    assert replay([two, one, three]).checkpoints == {'a': '1'}
    ordered = replay([one, two, two, event('other', logical='other'), three])
    assert ordered.checkpoints == {'a': '3'} and len(ordered.sources) == 2
    empty = reconcile_capture([batch('a', [])])
    assert empty.decisions[0]['connector_kind'] == 'custom-mcp'
    assert empty.decisions[0]['configured_route_ref'] == 'a'


@pytest.mark.parametrize('op', ['rename', 'tombstone'])
@pytest.mark.parametrize('known', [True, False])
def test_resolution_requires_known_item(op, known):
    base = carry(reconcile_capture([batch('a', [event()])])) if known else {}
    history = [event(revision='2'), event(revision='3', operation=op)]
    state = reconcile_capture([batch('a', history, previous='1' if known else None, next='3')],
                              disputes={('a', 'a'): {'item': 2}}, **base)
    assert (state.checkpoints == {'a': '3'}) == known
    assert bool(state.sources) == (known and op == 'rename')
