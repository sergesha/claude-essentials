"""Regression checks for publication while the native index is still advancing."""
from types import SimpleNamespace

import pytest

from knowledge_atlas.core import native_projection as projection


class Clock:
    def __init__(self):
        self.now = 0.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


def status(commit, count):
    return {'branch_processing': {'current_commit': commit},
            'engine': {'processed_documents': count, 'total_documents': 1400}}


class Graph:
    database = 'admin/test'

    def __init__(self, clock):
        self.clock = clock
        self.writes = []

    def call(self, method, path, body=None):
        if method == 'POST':
            self.writes.append(path)
            return {'headers': {'terminusdb-data-version': 'branch:B'}}
        if path.startswith('/api/index/'):
            progress = status('B', int(self.clock.now * 4))
            if self.clock.now >= 325:
                progress['last_indexed_commit'] = 'B'
            return {'body': progress}
        if path.startswith('/api/plugin/'):
            return {'body': {'served_commit': 'B', 'doc_embeddings': {}}}
        return {'body': []}

    def documents(self, commit):
        assert commit == 'B'
        return []


@pytest.fixture
def builder(monkeypatch, tmp_path):
    clock = Clock()
    monkeypatch.setattr(projection, 'time', clock)
    monkeypatch.setattr(projection, 'git', lambda *_: '{"profile_id":"test"}')
    monkeypatch.setattr(projection, 'records_for', lambda *_: [])
    monkeypatch.setattr(projection, 'chunks_for', lambda *_: [])
    store = SimpleNamespace(root=tmp_path, read=lambda _: {'manifest': {'status': 'accepted'}})
    return projection.NativeProjection(store, Graph(clock), None, None, tmp_path / 'vectors')


def test_progress_outlives_both_minute_and_idle_period(builder):
    receipt = builder.build('accepted')
    assert receipt['ready'] and receipt['graph_commit'] == 'B'
    assert receipt['timing']['index_seconds'] >= 325
    assert len(builder.graph.writes) == 2


def test_target_high_water():
    from knowledge_atlas.core.index_progress import Progress
    progress = Progress('B')
    samples = [('A', 900), ('B', 900), ('B', 0), ('B', 32), ('B', 100),
               ('B', 20), ('B', 80), ('B', 100), ('B', 101)]
    assert [progress.observe(status(*pair), i) for i, pair in enumerate(samples)] == [
        False, False, False, True, True, False, False, False, True]
    assert progress.maximum == 101


@pytest.mark.parametrize('bad', [None, {}, {'engine': None}, status('A', 200),
                                 status('B', True), status('B', -1), status('B', 10.1)])
def test_bad_samples_do_not_refresh_or_bridge_gaps(bad):
    from knowledge_atlas.core.index_progress import Progress
    progress = Progress('B')
    for sample in [status('B', 20), bad, status('B', 99), status('B', 99)]:
        assert not progress.observe(sample, 1)
    assert progress.maximum is None


def test_estimate_requires_two_advances_and_consistent_total():
    from knowledge_atlas.core.index_progress import Progress
    p = Progress('B')
    p.observe(status('B', 0), 0)
    p.observe(status('B', 10), 1)
    assert p.rate is None and p.eta is None
    p.observe(status('B', 20), 3)
    assert p.rate == 5 and p.eta == 276
    moved = status('B', 30)
    moved['engine']['total_documents'] = 1500
    p.observe(moved, 5)
    assert p.rate == 5 and p.eta is None
    p.observe(status('B', 0), 6)
    assert p.rate is None and p.eta is None


@pytest.mark.parametrize('invalid', [0, -1, True, '2', float('nan'), float('inf')])
def test_idle_configuration_is_frozen_before_dispatch(invalid):
    from knowledge_atlas.contracts import AtlasError
    from knowledge_atlas.native_pipeline import projection_graph
    graph = {'url': 'http://127.0.0.1:9999', 'database': 'admin/test', 'index_idle_seconds': invalid}
    with pytest.raises(AtlasError, match='index_idle_seconds'):
        projection_graph({'graph': graph})


def test_idle_expiry_and_bounded_diagnostics(builder):
    events = []
    builder.index_event = events.append
    clock = builder.graph.clock
    builder.graph.call = scripted_call(builder.graph, lambda: {**status('B', 4), 'secret': 'sentinel'})
    with pytest.raises(RuntimeError, match='idle'):
        builder.build('accepted')
    assert clock.now == 300
    assert [e['elapsed'] for e in events if e['event'] == 'warning'] == [60]
    assert events[-1]['reason'] == 'idle'
    assert 'sentinel' not in repr(events)


def scripted_call(graph, read):
    original = graph.call
    def call(method, path, *args, **kwargs):
        if method == 'GET' and path.startswith('/api/index/'):
            return {'body': read()}
        return original(method, path, *args, **kwargs)
    return call


def test_engine_error_wins_over_ready(builder):
    builder.graph.call = scripted_call(builder.graph, lambda: {
        'last_indexed_commit': 'B', 'error': 'sentinel'})
    with pytest.raises(RuntimeError, match='engine') as failure:
        builder.build('accepted')
    assert 'sentinel' not in str(failure.value)


def test_blocked_read_cannot_hide_warning_or_expiry():
    from threading import Event
    from knowledge_atlas.core.index_progress import wait_for_index
    blocked, events = Event(), []
    calls = []
    def read():
        calls.append(True)
        blocked.wait(2)
        return {'last_indexed_commit': 'B'}
    try:
        with pytest.raises(RuntimeError, match='idle'):
            wait_for_index(read, 'B', idle_seconds=.15, warning_seconds=.05, emit=events.append)
        assert len(calls) == 1
        assert [e['event'] for e in events] == ['start', 'warning', 'exit']
    finally:
        blocked.set()


def test_cancel_before_dispatch():
    from knowledge_atlas.core.index_progress import wait_for_index
    events = []
    with pytest.raises(RuntimeError, match='cancel'):
        wait_for_index(lambda: pytest.fail('unexpected read'), 'B',
                       cancelled=lambda: True, emit=events.append)
    assert events[-1]['reason'] == 'cancelled'


def test_bounded_trace(tmp_path, monkeypatch):
    from io import BytesIO
    from knowledge_atlas.core.graph_stage import GraphStage
    from knowledge_atlas.core.index_progress import IndexEvidence
    import json
    def open_status(*args, **kwargs):
        reply = BytesIO(b'{"secret":"sentinel"}')
        reply.headers = {}
        reply.status = 200
        return reply
    monkeypatch.setattr('urllib.request.urlopen', open_status)
    graph = GraphStage('http://127.0.0.1:1234', 'admin/test', password='test')
    path = tmp_path / 'progress.json'
    emit = IndexEvidence(path, 'operation')
    for count in range(10000):
        graph.call('GET', '/api/index/admin/test')
        emit({'event': 'sample', 'elapsed': count / 4, 'processed': count})
    emit({'event': 'exit', 'reason': 'idle'})
    summary = json.loads(path.read_text())
    assert len(summary['samples']) == 64
    assert summary['samples'][-1]['processed'] == 9999
    assert summary['operation'] == 'operation'
    assert len(graph.trace) <= 1
    assert 'sentinel' not in repr(graph.trace)
    graph.call('GET', '/api/document/admin/test')
    assert graph.trace[-1]['body']['secret'] == 'sentinel'

@pytest.mark.parametrize('bad', ['{', b'\xff'])
@pytest.mark.parametrize('recover', [True, False])
def test_decode_gap_uses_idle_budget(bad, recover):
    import json
    from knowledge_atlas.core.index_progress import wait_for_index
    clock = Clock()
    events = []
    def read():
        if clock.now == 0:
            return status('B', 1)
        if recover and clock.now == .5:
            return status('B', 50)
        if recover and clock.now == .75:
            return {'last_indexed_commit': 'B'}
        return json.loads(bad)
    if recover:
        assert wait_for_index(read, 'B', clock=clock, idle_seconds=1, emit=events.append)
    else:
        with pytest.raises(RuntimeError, match='idle'):
            wait_for_index(read, 'B', clock=clock, idle_seconds=1, emit=events.append)
        assert clock.now == 1
    assert events[-1]['maximum'] is None
    assert any(e.get('error') == 'decode' for e in events)


@pytest.mark.parametrize('arrival', [1., 1.01])
def test_read_arrival_at_deadline(arrival):
    from knowledge_atlas.core.index_progress import wait_for_index
    clock = Clock()
    def read():
        clock.now = arrival
        return {'last_indexed_commit': 'B'}
    if arrival == 1:
        assert wait_for_index(read, 'B', clock=clock, idle_seconds=1)
    else:
        with pytest.raises(RuntimeError, match='idle'):
            wait_for_index(read, 'B', clock=clock, idle_seconds=1)


def test_cancel_during_blocked_read():
    from threading import Event
    from knowledge_atlas.core.index_progress import wait_for_index
    started, release = Event(), Event()
    def read():
        started.set()
        release.wait(2)
        return {'last_indexed_commit': 'B'}
    try:
        with pytest.raises(RuntimeError, match='cancel'):
            wait_for_index(read, 'B', cancelled=started.is_set)
        assert not release.is_set()
    finally:
        release.set()


def test_resumed_attempt_uses_frozen_index_limit(tmp_path):
    import json
    import uuid
    from knowledge_atlas.contracts import ServiceContext, ActionRequest
    from knowledge_atlas.operations import submit, database, resume
    service = ServiceContext(tmp_path / 'service', configuration={'graph': {'index_idle_seconds': 8}})
    request = ActionRequest('atlas.create', request_id=str(uuid.uuid4()),
                            payload={'path': str(tmp_path / 'atlas')})
    op = submit(service, request)
    with database(service) as db:
        db.execute("UPDATE operations SET state='interrupted' WHERE operation_id=?", (op.operation_id,))
    # Exercise frozen configuration with a supported recovery handler.
    service.recoveries['atlas.create'] = lambda _: None
    service.configuration['graph']['index_idle_seconds'] = 77
    attempt = resume(service, op.operation_id, str(uuid.uuid4()))
    config = json.loads((attempt.evidence / 'input.json').read_text())['configuration']
    assert config['graph']['index_idle_seconds'] == 8

@pytest.mark.parametrize('point', ['waiting', 'ack', 'indexed'])
def test_resume_verified_target_never_writes_again(builder, tmp_path, point):
    builder.operation_root = tmp_path / 'operation'
    builder.operation_root.mkdir()
    builder.graph.url = 'http://127.0.0.1:8123'
    original = builder.graph.call
    reads = iter([status('B', 0), status('B', 100), RuntimeError('disconnect')])
    def interrupted(method, path, *args):
        if path.startswith('/api/index/'):
            if method == 'GET':
                value = next(reads)
                if isinstance(value, Exception):
                    raise value
                return {'body': value}
            if point == 'ack':
                original(method, path, *args)
                raise RuntimeError('lost acknowledgement')
        return original(method, path, *args)
    builder.graph.call = interrupted
    with pytest.raises(RuntimeError):
        builder.build('accepted')
    writes = list(builder.graph.writes)
    events = []
    attempt = projection.NativeProjection(builder.store, builder.graph, None, None, tmp_path / 'vectors')
    attempt.operation_root = builder.operation_root
    attempt.index_event = events.append
    count = iter([20, 80, 90])
    ready = {'last_indexed_commit':'B', 'branch_head_commit':'B'}
    def read():
        value = next(count, None)
        if value is None or point == 'indexed':
            return ready
        return dict(status('B', value), branch_head_commit='B')
    builder.graph.call = scripted_call(builder.graph, read)
    assert attempt.build('accepted')['ready']
    assert builder.graph.writes == writes
    if point == 'waiting':
        assert events and all(e['maximum'] == 100 for e in events)


@pytest.mark.parametrize(('phase', 'already_ready'), [
    ('materialized', True), ('waiting', False), ('dispatching', False), ('dispatching', True),
])
@pytest.mark.parametrize('compatible', [True, False])
def test_resume_legacy_source_projection_checks_it_without_reindexing(
        builder, tmp_path, monkeypatch, phase, already_ready, compatible):
    import json
    from knowledge_atlas.core.projection_checkpoint import ProjectionCheckpoint
    from knowledge_atlas.core.serving import source_metadata

    builder.operation_root = tmp_path / 'operation'
    builder.graph.url = 'http://127.0.0.1:8123'
    builder.graph.clock.now = 330 if already_ready else 1
    builder.resuming = True
    directory = builder.operation_root / 'projection'
    directory.mkdir(parents=True)
    state = {
        'phase': phase, 'target': 'B', 'maximum': 100 if phase == 'waiting' else None,
        'binding': {'content': 'accepted', 'atlas': None, 'endpoint': builder.graph.url,
                    'database': builder.graph.database, 'profile': 'test', 'base': None,
                    'operation': 'operation'},
    }
    (directory / 'checkpoint.json').write_text(json.dumps({
        'state': state, 'digest': ProjectionCheckpoint.digest(state),
    }))
    source = {'@type': 'Record', '@id': 'Record/source-one', 'key': 'source-one', 'kind': 'source',
              'text': 'Original text', 'payload': '{"content":"Original text"}', 'links': []}
    monkeypatch.setattr(projection, 'records_for', lambda *_: [source])
    builder.graph.documents = lambda _: [source if compatible else source_metadata(source)]
    if compatible:
        receipt = builder.build('accepted')
        assert receipt['ready'] and receipt['graph_commit'] == 'B'
        assert 'projection_scope' not in receipt
    else:
        with pytest.raises(ValueError, match='graph records do not match'):
            builder.build('accepted')
    assert builder.graph.writes == []


def test_lost_replacement_receipt_cannot_be_replayed(builder, tmp_path):
    builder.operation_root = tmp_path / 'operation'
    builder.operation_root.mkdir()
    builder.graph.url = 'http://127.0.0.1:8123'
    original = builder.graph.call
    def crash(method, path, *args):
        result = original(method, path, *args)
        if 'full_replace' in path:
            raise RuntimeError('lost reply')
        return result
    builder.graph.call = crash
    with pytest.raises(RuntimeError, match='lost reply'):
        builder.build('accepted')
    builder.graph.call = original
    with pytest.raises(ValueError, match='checkpoint'):
        builder.build('accepted')
    assert len(builder.graph.writes) == 1


@pytest.mark.parametrize('change', ['url', 'content', 'corrupt', 'missing', 'wrong_graph'])
def test_mismatched_resume_is_refused(builder, tmp_path, change):
    builder.operation_root = tmp_path / 'operation'
    builder.operation_root.mkdir()
    builder.graph.url = 'http://127.0.0.1:8123'
    builder.graph.clock.now = 330
    assert builder.build('accepted')['ready']
    checkpoint = builder.operation_root / 'projection' / 'checkpoint.json'
    if change == 'url':
        builder.graph.url = 'http://127.0.0.1:9999'
    elif change == 'corrupt':
        checkpoint.write_text('{}')
    elif change == 'missing':
        checkpoint.unlink()
    elif change == 'wrong_graph':
        builder.graph.documents = lambda _: [{'@type':'Record', '@id':'Record/x', 'key':'x'}]
    with pytest.raises(ValueError):
        builder.build('different' if change == 'content' else 'accepted')
    assert len(builder.graph.writes) == 2


@pytest.mark.parametrize('fault,reason', [('commit','served commit'), ('chunk','chunk contents'),
                                          ('vector','vectors missing')])
def test_unverified_index_is_not_ready(builder, monkeypatch, fault, reason):
    builder.graph.clock.now = 330
    chunk = {'@type':'Chunk', 'key':'one', 'text':'verified', 'record':'Record/one'}
    monkeypatch.setattr(projection, 'chunks_for', lambda *_:[chunk])
    builder.graph.documents = lambda _: [dict(chunk, text='wrong') if fault == 'chunk' else chunk]
    call = builder.graph.call
    def reply(method, path, *args):
        result = call(method, path, *args)
        if fault == 'commit' and path.startswith('/api/plugin/'):
            result['body']['served_commit'] = 'A'
        return result
    builder.graph.call = reply
    with pytest.raises(ValueError, match=reason):
        builder.build('accepted')


@pytest.mark.parametrize('first', ['ready', 'late', 'absent', 'unknown'])
def test_first_status_after_materialization_obeys_wait_budget(builder, tmp_path, monkeypatch, first):
    builder.operation_root = tmp_path / 'operation'
    builder.operation_root.mkdir()
    builder.graph.url = 'http://127.0.0.1:8123'
    materialize = builder._materialize
    def interrupt(*args):
        materialize(*args)
        raise RuntimeError('interrupted before dispatch')
    monkeypatch.setattr(builder, '_materialize', interrupt)
    with pytest.raises(RuntimeError, match='interrupted before dispatch'):
        builder.build('accepted')
    writes = list(builder.graph.writes)
    events, reads = [], []
    builder.index_event = events.append
    builder.index_idle_seconds = 3
    builder.resuming = True
    def read():
        reads.append(True)
        if first == 'late':
            builder.graph.clock.sleep(4)
        if first == 'absent' and len(reads) == 1:
            return {'status': 'not_found', 'branch_head_commit': 'B'}
        if first == 'unknown':
            return {'branch_head_commit': 'B'}
        return {'last_indexed_commit':'B'}
    builder.graph.call = scripted_call(builder.graph, read)
    if first == 'late':
        with pytest.raises(RuntimeError, match='idle'):
            builder.build('accepted')
        assert events[-1]['reason'] == 'idle'
    elif first == 'unknown':
        with pytest.raises(ValueError, match='unverified'):
            builder.build('accepted')
    else:
        assert builder.build('accepted')['ready']
    assert len(reads) == (2 if first == 'absent' else 1)
    assert builder.graph.writes == writes + (['/api/index/admin/test'] if first == 'absent' else [])
