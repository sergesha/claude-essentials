"""One production service with three independently routed native projections."""
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
import asyncio
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import uuid

from knowledge_atlas import __version__
from knowledge_atlas.client import AtlasClient
from knowledge_atlas.contracts import ActionRequest, AtlasError
from knowledge_atlas.core.feedback import revise_compilation
from knowledge_atlas.core.git_store import GitStore, git
from knowledge_atlas.core.graph_stage import GraphStage, records_for
from knowledge_atlas.core.publication import Publications
from knowledge_atlas.locks import FileLock
from knowledge_atlas.providers.config import default_profiles

PACKAGE = Path(__file__).resolve().parents[2]
SOURCE_TEXT = 'Synthetic calibration observations retained for provenance.\n'


@contextmanager
def running_stack(data, runtime, log_path, *, packaged):
    if packaged:
        command = [sys.executable, str(PACKAGE / 'docker/entrypoint.py'), 'start']
        env = {**os.environ, 'ATLAS_DATA_ROOT': str(data), 'ATLAS_RUNTIME_ROOT': str(runtime)}
    else:
        command = [sys.executable, '-m', 'knowledge_atlas.cli', 'serve', '--config',
                   str(data / 'service-config.json')]
        env = os.environ.copy()
    with log_path.open('a') as log:
        process = subprocess.Popen(command, env=env, stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 150
            while time.monotonic() < deadline:
                assert process.poll() is None, log_path.read_text()
                try:
                    client = AtlasClient(data / 'service')
                    assert client.verify_ready() == __version__
                    break
                except AtlasError:
                    time.sleep(.2)
            else:
                raise AssertionError('Atlas service did not start; see ' + str(log_path))
            yield client, process
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=60)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


def interrupt_service(process, service_root, *, packaged):
    """Stop this fixture without draining the acknowledged queue."""
    assert process.poll() is None
    pid = json.loads((service_root / 'discovery.json').read_text())['pid']
    if packaged:
        status = Path(f'/proc/{pid}/status').read_text()
        parent = next(line.split()[1] for line in status.splitlines() if line.startswith('PPid:'))
        assert int(parent) == process.pid
    else:
        assert pid == process.pid
    os.kill(pid, signal.SIGKILL)
    # In the image the real supervisor cleans up the other native children.
    assert process.wait(timeout=60) != 0


def mutation(action, identity=None, /, *, expected=None, **payload):
    return ActionRequest(action, atlas_id=identity, request_id=str(uuid.uuid4()),
                         expected_publication=expected, payload=payload)


def completed(client, operation):
    deadline = time.monotonic() + 240
    while operation.state in ('queued', 'running') and time.monotonic() < deadline:
        time.sleep(.2)
        operation = client.operation(operation.operation_id)
    assert operation.state == 'succeeded', (operation.state, operation.error, operation.evidence)
    return operation.result


def candidate(path, label, previous=None):
    store = GitStore(path)
    now = datetime.now(timezone.utc).isoformat()
    source = {'id': 'provenance', 'source_id': 'provenance', 'filename': 'observations.md',
              'name': 'Synthetic observations', 'content': SOURCE_TEXT, 'recorded_at': now,
              'sha256': hashlib.sha256(SOURCE_TEXT.encode()).hexdigest()}
    wiki = {'sources': [source], 'pages': [{'id': 'page', 'path': '', 'filename': 'notes',
                                          'content': label}],
            'references': [{'source_id': 'page', 'target_id': 'provenance',
                            'reference_type': 'citation', 'page': None}]}
    extraction = {'entities': [], 'statements': []}
    if previous:
        base = Publications(store).read(previous)['content_commit']
        return revise_compilation(store, base, [], wiki, extraction, {},
                                  actor='Fixture', method='Synthetic', reason='Changed page',
                                  recorded_at=now, base_publication=previous)
    return store.snapshot(wiki, extraction, {}, recorded_at=now)['commit']


def decision(identity, proposed, previous=None):
    return mutation('candidate.decide', identity, expected=previous, candidate=proposed, action='accept',
                    actor='Fixture', kind='synthetic', reason='Independent native projection',
                    decided_at=datetime.now(timezone.utc).isoformat())


def published(result):
    assert result.data['status'] == 'published' and result.publication, result.data.get('publication_error', result.data)
    return result.publication


def state(client, path, identity, graph_url):
    status = client.call(ActionRequest('atlas.status', atlas_id=identity))
    assert status.data['atlas_id'] == identity and status.data['matching_decision_receipt']
    ready = status.publication
    receipt = Publications(GitStore(path)).read(ready)
    assert receipt['content_commit'] in status.data['accepted_content']
    graph = GraphStage(graph_url, receipt['database'])
    documents = graph.documents(receipt['graph_commit'])
    assert receipt['vector_artifacts'] and any(row['@type'] == 'Chunk' for row in documents)
    head = graph.call('GET', '/api/document/' + graph.database + '?as_list=true')
    vectors = graph.call('GET', '/api/plugin/search-embeddings/' + graph.database + '/local/commit/'
                         + receipt['graph_commit'] + '?compress_ids=false')['body']
    assert vectors['served_commit'] == receipt['graph_commit'] and vectors['doc_embeddings']
    return {'atlas_id': identity, 'publication': ready, 'database': graph.database,
            'content_commit': receipt['content_commit'], 'graph_commit': receipt['graph_commit'],
            'head': head['headers']['terminusdb-data-version'],
            'vectors_sha256': hashlib.sha256(json.dumps(vectors['doc_embeddings'], sort_keys=True).encode()).hexdigest(),
            'documents_sha256': hashlib.sha256(json.dumps(documents, sort_keys=True).encode()).hexdigest()}


async def mcp_projects(config_path, expected):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(command=sys.executable,
        args=['-m', 'knowledge_atlas.cli', 'mcp', '--config', str(config_path)], env=dict(os.environ))
    async with stdio_client(params) as (reader, writer):
        async with ClientSession(reader, writer) as session:
            initialized = await session.initialize()
            assert initialized.server_info.version == __version__
            listed = await session.call_tool('atlas_atlas_list', {'payload': {}})
            assert not listed.is_error, listed.structured_content
            rows = listed.structured_content['data']['projects']
            assert {row['atlas_id']: row['publication'] for row in rows} == expected
            for atlas_id, publication in expected.items():
                opened = await session.call_tool('atlas_atlas_open', {'atlas_id': atlas_id, 'payload': {}})
                assert not opened.is_error, opened.structured_content
                assert opened.structured_content['data']['atlas_id'] == atlas_id
                assert opened.structured_content['publication'] == publication
                pages = await session.call_tool('atlas_wiki_pages', {'atlas_id': atlas_id,
                    'payload': {}})
                assert not pages.is_error, pages.structured_content
                assert pages.structured_content['publication'] == publication
                page_id = pages.structured_content['data']['pages'][0]['id']
                page = await session.call_tool('atlas_wiki_read', {'atlas_id': atlas_id,
                    'payload': {'page_id': page_id}})
                assert not page.is_error, page.structured_content
                assert page.structured_content['publication'] == publication
                assert page.structured_content['data']['page']['content']
            rejected = await session.call_tool('atlas_atlas_list', {'payload': {'project': 'obsolete'}})
            assert rejected.is_error and rejected.structured_content['error']['code'] == 'invalid_request'
            listed_again = await session.call_tool('atlas_atlas_list', {'payload': {}})
            assert listed_again.structured_content == listed.structured_content
            return rows


async def mcp_cold_wiki(config_path, atlas_id, selected, archive_paths, expected_records):
    """Make the first ordinary reads on a fresh service and MCP connection."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    assert all(not path.exists() for path in archive_paths)
    params = StdioServerParameters(command=sys.executable,
        args=['-m', 'knowledge_atlas.cli', 'mcp', '--config', str(config_path)], env=dict(os.environ))
    async with stdio_client(params) as (reader, writer):
        async with ClientSession(reader, writer) as session:
            await session.initialize()
            opened = await session.call_tool('atlas_atlas_open', {'atlas_id': atlas_id, 'payload': {}})
            assert not opened.is_error, opened.structured_content
            ready = opened.structured_content['publication']
            expected = selected or ready
            request = {'atlas_id': atlas_id, 'payload': {}}
            if selected is not None:
                request['publication'] = selected
            pages = await session.call_tool('atlas_wiki_pages', request)
            assert not pages.is_error and pages.structured_content['publication'] == expected, pages.structured_content
            page_id, source_id, page_content = expected_records
            page_metadata, = pages.structured_content['data']['pages']
            assert page_metadata['id'] == page_id and source_id in page_metadata['links']
            assert {row['id'] for row in pages.structured_content['data']['sources']} == {source_id}
            page = await session.call_tool('atlas_wiki_read', {**request, 'payload': {'page_id': page_id}})
            assert not page.is_error and page.structured_content['publication'] == expected, page.structured_content
            assert page.structured_content['data']['page']['content'] == page_content
            return {'ready': ready, 'first_wiki_request': request, 'pages_publication': pages.structured_content['publication'],
                    'page_publication': page.structured_content['publication'], 'page_id': page_id,
                    'source_id': source_id, 'page_content': page.structured_content['data']['page']['content'],
                    'unavailable_archive_roots': len(archive_paths)}


def search(client, identity, query, publication=None):
    result = client.call(ActionRequest('search', atlas_id=identity, publication=publication,
                                      payload={'query': query, 'mode': 'fts'}))
    assert result.publication == result.data['publication_commit']
    if publication:
        assert result.publication == publication
    return result.data


def test_production_two_projects_independent_and_restart(runtime_configuration, native_graph_session,
                                                         tmp_path, monkeypatch):
    # Composition records local time. Native xsd:dateTime output uses UTC.
    monkeypatch.setenv('TZ', 'UTC-01')
    runtime = Path(runtime_configuration['runtime_root'])
    packaged = (runtime / 'runtime.json').resolve() == Path('/opt/atlas-seed/runtime.json')
    with tempfile.TemporaryDirectory(prefix='atlas-multiproject-') as private:
        data = Path(private)
        graph_fixture = nullcontext(None) if packaged else native_graph_session(runtime_configuration, data)
        with graph_fixture as native:
            config_path = data / 'service-config.json'
            profiles = default_profiles()
            if packaged:
                monkeypatch.setenv('KNOWLEDGE_ATLAS_GRAPH_KEY_FILE', str(data / 'graph/admin.key'))
                (data / 'profiles.json').write_text(json.dumps(profiles))
            else:
                config_path.write_text(json.dumps({'service_root': str(data / 'service'),
                    'runtime': runtime_configuration,
                    'configuration': {'profiles': profiles, 'graph': {'url': native['graph'].url}}}))

            def stack():
                return running_stack(data, runtime, tmp_path / 'supervisor.log', packaged=packaged)

            def configure(child_publication, expected):
                return mutation('packages.configure', composite, expected=expected,
                                includes=[{'package_id': a, 'mount': 'packages/child',
                                           'publication': child_publication}])

            paths = [data / 'projects' / name for name in ('A', 'B', 'Composite')]
            with stack() as (client, process):
                config = json.loads(config_path.read_text())
                graph = config['configuration']['graph']
                assert set(graph) == {'url'} and client.atlas_list().data['projects'] == []
                ids = [completed(client, client.call(mutation('atlas.create', path=str(path)))).data['atlas_id']
                       for path in paths]
                a, b, composite = ids
                assert len(set(ids)) == 3
                initial = []
                labels = ('Saffron calibrates the sensor.', 'Cobalt marks the inventory.',
                          'Orchard tracks the composite notebook.')
                for path, identity, label in zip(paths, ids, labels):
                    initial.append(published(completed(client, client.call(decision(identity, candidate(path, label))))))
                a0, b0, own = initial
                before = [state(client, path, identity, graph['url']) for path, identity in zip(paths, ids)]
                assert len({item['database'] for item in before}) == 3
                assert search(client, b, 'saffron')['hits'] == []
                own_store = GitStore(paths[2])
                own_wiki = own_store.read(before[2]['content_commit'])['wiki']

                propose = completed(client, client.call(configure(a0, own)))
                assert propose.data['status'] == 'pending_review' and propose.publication == own
                child_update = decision(a, candidate(paths[0], 'Juniper replaces the calibration sample.', a0), a0)
                with FileLock(data / 'service' / 'writer.lock'):
                    compose = client.call(decision(composite, propose.data['candidate'], own))
                    advance = client.call(child_update)
                    assert compose.state == advance.state == 'queued'
                    assert client.call(ActionRequest('atlas.status', atlas_id=composite)).publication == own
                    assert search(client, a, 'saffron')['hits']
                    assert search(client, b, 'cobalt')['hits']
                seen = []
                deadline = time.monotonic() + 240
                while time.monotonic() < deadline:
                    # Read the later operation first so a serial transition between
                    # polls cannot be mistaken for a concurrent writer.
                    second = client.operation(advance.operation_id)
                    first = client.operation(compose.operation_id)
                    seen.append((first.state, second.state))
                    if second.state != 'queued':
                        assert first.state == 'succeeded', seen
                        break
                    if first.state not in ('queued', 'running'):
                        assert first.state == 'succeeded', first.error
                    time.sleep(.1)
                c0 = published(completed(client, compose))
                a1 = published(completed(client, advance))
                assert seen and seen[-1][0] == 'succeeded' and seen[-1][1] in ('running', 'succeeded')
                assert a0 != a1 and own != c0
                assert search(client, a, 'juniper')['hits'] and search(client, a, 'saffron', a0)['hits']
                c_before = search(client, composite, 'saffron')
                assert c_before['publication_commit'] == c0 and c_before['hits']
                assert search(client, composite, 'juniper')['hits'] == []

                refs = git(own_store.root, 'show-ref')
                stale = client.call(configure(a1, own))
                deadline = time.monotonic() + 60
                while stale.state in ('queued', 'running') and time.monotonic() < deadline:
                    time.sleep(.1)
                    stale = client.operation(stale.operation_id)
                assert stale.state == 'failed' and stale.error['code'] == 'stale_publication'
                assert git(own_store.root, 'show-ref') == refs
                assert client.call(ActionRequest('atlas.status', atlas_id=composite)).publication == c0

                repin = completed(client, client.call(configure(a1, c0)))
                c1 = published(completed(client, client.call(decision(composite, repin.data['candidate'], c0))))
                composed = state(client, paths[2], composite, graph['url'])
                assert c1 != c0 and composed['publication'] == c1
                snapshot = own_store.read(composed['content_commit'])
                assert snapshot['wiki'] == own_wiki
                included, = snapshot['included_packages']
                assert included['package_id'] == a
                assert included['inclusions'] == [{'mount': 'packages/child', 'publication': a1}]
                assert search(client, composite, 'orchard')['hits']
                assert search(client, composite, 'juniper')['hits']
                assert search(client, composite, 'saffron', c0) == c_before
                assert search(client, composite, 'saffron')['hits'] == []
                listed = asyncio.run(mcp_projects(config_path, {a: a1, b: b0, composite: c1}))
                before_restart = [state(client, path, identity, graph['url']) for path, identity in zip(paths, ids)]
                assert before_restart[1] == before[1]

                restart_candidate = candidate(paths[0], 'Willow replaces the calibration sample.', a1)
                with FileLock(data / 'service' / 'writer.lock'):
                    queued = client.call(decision(a, restart_candidate, a1))
                    assert queued.state == 'queued'
                    assert client.operation(queued.operation_id).state == 'queued'
                    interrupt_service(process, data / 'service', packaged=packaged)

            with stack() as (client, _):
                resumed = client.operation(queued.operation_id)
                assert resumed.operation_id == queued.operation_id
                a2 = published(completed(client, resumed))
                after = [state(client, path, identity, graph['url']) for path, identity in zip(paths, ids)]
                assert after[1:] == before_restart[1:]
                assert after[0]['database'] == before_restart[0]['database']
                assert after[0]['publication'] == a2 != a1
                for key in ('head', 'graph_commit', 'documents_sha256', 'vectors_sha256'):
                    assert after[0][key] != before_restart[0][key], key
                assert search(client, a, 'willow')['hits']
                assert search(client, composite, 'juniper')['hits']
                assert search(client, composite, 'willow')['hits'] == []
            a_store = GitStore(paths[0])
            archive_paths = set()
            expected_records = []
            for content, expected_text in (
                    (after[0]['content_commit'], 'Willow replaces the calibration sample.'),
                    (before_restart[0]['content_commit'], 'Juniper replaces the calibration sample.')):
                snapshot = a_store.read(content)
                assert snapshot['sources']['observations.md'].decode() == SOURCE_TEXT
                rows = records_for(snapshot, content)
                page, = [row for row in rows if row['kind'] == 'wiki']
                source, = [row for row in rows if row['kind'] == 'source']
                assert page['text'] == expected_text and source['@id'] in page['links']
                expected_records.append((page['@id'], source['@id'], expected_text))
                module = snapshot['manifest']['modules']['sources']
                archive_paths.add(a_store.module_path(a_store.root, module))
            for archive in archive_paths:
                archive.rename(archive.with_name(archive.name + '-offline'))

            cold_wiki = []
            for selected, records in zip((None, a1), expected_records):
                with stack():
                    cold_wiki.append(asyncio.run(mcp_cold_wiki(config_path, a, selected, archive_paths, records)))
            assert cold_wiki[0]['pages_publication'] == a2
            assert cold_wiki[1]['pages_publication'] == a1
            (tmp_path / 'multi-project.json').write_text(json.dumps({
                'version': __version__, 'packaged_supervisor': packaged, 'projects': listed,
                'initial': before, 'before_restart': before_restart, 'after_restart': after,
                'cold_wiki': cold_wiki, 'historical_composite': c0, 'stale_operation': stale.operation_id,
                'queue_observation': seen, 'restart_operation': queued.operation_id}, indent=2))
